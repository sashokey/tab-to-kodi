import os
import subprocess
import tempfile
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from math import ceil

from capture_limits import MAX_QUEUE_BYTES, bit_rate, capture_number
from hls import MAX_MEDIA_BYTES, MIN_LIVE_TARGETS, HlsBuffer, PLAYLIST_NAME, microseconds, window_seconds
from sessions import Ended
from telemetry import Telemetry, bitrate


@dataclass(frozen=True)
class HlsSettings:
    segment_seconds: float = 1.8
    playlist_size: int = 8
    start_buffer_seconds: float = 5.5
    target_seconds: int = 0

    @classmethod
    def from_request(cls, settings, default_bitrate=20_000_000):
        defaults = cls()
        segment = capture_number(settings, "segmentSeconds", defaults.segment_seconds, "segment-seconds")
        window = capture_number(settings, "playlistSize", defaults.playlist_size, "playlist-size")
        startup = capture_number(settings, "startBufferSeconds", defaults.start_buffer_seconds, "start-buffer")
        if microseconds(startup) > microseconds(segment) * window:
            raise ValueError("The start buffer exceeds the HLS window.")
        video = bit_rate(settings, "videoBitsPerSecond", default_bitrate, "video-mbps", 1_000_000)
        audio = bit_rate(settings, "audioBitsPerSecond", 0, "audio-kbps", 1000)
        keyframe = capture_number(settings, "keyframeMs", 2000, "keyframe-ms")
        target_ms = max(round(segment * 1000), keyframe)
        window_ms = ceil(target_ms * window / keyframe) * keyframe
        segment_ms = ceil(target_ms / keyframe) * keyframe
        target_seconds = max(1, (segment_ms + 500) // 1000)
        minimum_ms = MIN_LIVE_TARGETS * target_seconds * 1000
        extended_ms = ceil(minimum_ms / keyframe) * keyframe + segment_ms - keyframe
        window_ms = max(window_ms, extended_ms)
        retained_ms = window_ms + segment_ms
        total_ms = window_ms + retained_ms + segment_ms
        if total_ms * (video + audio) > MAX_MEDIA_BYTES * 8 * 1000:
            raise ValueError("The estimated HLS memory use is too high. Reduce the bitrate or window size.")
        if keyframe * (video + audio) > MAX_QUEUE_BYTES * 8 * 1000:
            raise ValueError("The estimated MP4 fragment exceeds the upload queue. Reduce the bitrate or keyframe interval.")
        return cls(segment, window, startup, target_seconds)

    def to_dict(self):
        return {
            "segmentSeconds": self.segment_seconds,
            "playlistSize": self.playlist_size,
            "startBufferSeconds": self.start_buffer_seconds,
        }


class Buffering(RuntimeError):
    pass


class StreamFailed(RuntimeError):
    pass


class Stream:
    def __init__(self, ffmpeg, settings, kodi, port):
        self.id = uuid.uuid4().hex
        self.settings = settings
        self.kodi = kodi
        self._port = port
        self._play_lock = threading.Lock()
        self._closed = False
        self.telemetry = Telemetry()
        self.last_upload = time.monotonic()
        self.hls = HlsBuffer(settings.playlist_size, target_seconds=settings.target_seconds,
                             on_publish=self.telemetry.schedule)
        self._errors = tempfile.TemporaryFile()
        self._source_lock = threading.Lock()
        try:
            self._process = subprocess.Popen(
                self._command(ffmpeg, port), stdin=subprocess.PIPE, stderr=self._errors,
                stdout=subprocess.DEVNULL, env={**os.environ, "no_proxy": "127.0.0.1"},
            )
        except OSError:
            self._errors.close()
            raise

    def _command(self, ffmpeg, port):
        playlist = f"http://127.0.0.1:{port}{self.playlist_path}"
        segments = playlist.rsplit("/", 1)[0] + "/segment-%06d.ts"
        return [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
            "-probesize", "1000000", "-analyzeduration", "1000000",
            "-f", "mp4", "-i", "pipe:0",
            "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy",
            "-f", "hls", "-hls_time", str(self.settings.segment_seconds),
            "-hls_list_size", str(self.settings.playlist_size),
            "-hls_flags", "independent_segments+omit_endlist",
            "-method", "PUT",
            "-hls_segment_filename", segments,
            playlist,
        ]

    @property
    def playlist_path(self):
        return f"/hls/{self.id}/{PLAYLIST_NAME}"

    @contextmanager
    def _active_playback(self):
        with self._play_lock:
            if self._closed:
                raise Ended
            yield

    def playback(self):
        try:
            return self.kodi.telemetry(self.playlist_path)
        except OSError:
            return None

    def play(self):
        with self._active_playback():
            error = self.process_error()
            if error:
                raise StreamFailed(error)
            if not self.has_start_buffer():
                raise Buffering("Waiting for enough HLS video to start.")
        self.kodi.play(self._port, self.playlist_path, self._active_playback)

    def upload(self, data):
        with self._source_lock:
            if self._closed:
                raise ValueError("This capture has ended.")
            self.last_upload = time.monotonic()
            self._process.stdin.write(data)
            self._process.stdin.flush()
            self.telemetry.record(ingestedChunks=1, ingestedBytes=len(data))

    def process_error(self):
        error = self.hls.error
        if error:
            return error
        if self._process.poll() is None:
            return None
        try:
            self._errors.seek(0)
            detail = self._errors.read(2048).decode(errors="replace").strip()
        except ValueError:
            detail = ""
        return f"FFmpeg stopped. {detail}".strip()

    def has_start_buffer(self, duration=None):
        if duration is None:
            duration = window_seconds(self.hls.window())
        return microseconds(duration) >= microseconds(self.settings.start_buffer_seconds)

    def status(self):
        segments = self.hls.window()
        duration = window_seconds(segments)
        byte_count = sum(segment.size for segment in segments)
        error = self.process_error()
        return {
            "ready": error is None and self.has_start_buffer(duration),
            "error": error,
            "bufferSeconds": round(duration, 1),
            "averageMbps": bitrate(byte_count, duration),
            "peakSegmentMbps": max((bitrate(segment.size, segment.seconds) for segment in segments), default=None),
            "segmentCount": len(segments),
            "latest": self.telemetry.latest(segments),
            "transfer": self.telemetry.transfer(),
        }

    def _end_input(self):
        try:
            self._process.stdin.close()
        except BrokenPipeError:
            pass

    def _finish_process(self):
        if self._source_lock.acquire(blocking=False):
            try:
                self._end_input()
            finally:
                self._source_lock.release()
        elif self._process.poll() is None:
            self._process.terminate()
        if self._process.poll() is None:
            try:
                self._process.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait()
        with self._source_lock:
            if not self._process.stdin.closed:
                self._end_input()

    def close(self):
        with self._play_lock:
            self._closed = True
        self._finish_process()
        self._errors.close()
        self.telemetry.close()
        self.hls.close()
