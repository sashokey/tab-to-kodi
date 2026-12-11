import threading
import time
import uuid
from contextlib import contextmanager

from encoder import FFmpegProcess
from hls import HlsBuffer, PLAYLIST_NAME, microseconds, window_seconds
from sessions import Ended
from stream_settings import HlsSettings
from telemetry import Telemetry


class Buffering(RuntimeError):
    pass


class StreamFailed(RuntimeError):
    pass


class Stream:
    def __init__(self, ffmpeg, settings: HlsSettings, kodi, port):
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
        self.encoder = FFmpegProcess(ffmpeg, settings, port, self.playlist_path)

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

    def check_upload(self):
        if self._closed:
            raise ValueError("This capture has ended.")
        error = self.hls.error
        if error:
            raise ValueError(error)

    def _begin_upload(self):
        self.check_upload()
        self.last_upload = time.monotonic()

    def upload(self, data):
        self.encoder.write(data, self._begin_upload)
        self.telemetry.record(ingestedChunks=1, ingestedBytes=len(data))

    def process_error(self):
        return self.hls.error or self.encoder.error()

    def has_start_buffer(self, duration=None):
        if duration is None:
            duration = window_seconds(self.hls.window())
        return microseconds(duration) >= microseconds(self.settings.start_buffer_seconds)

    def status(self):
        segments = self.hls.window()
        duration = window_seconds(segments)
        error = self.process_error()
        return {
            "ready": error is None and self.has_start_buffer(duration),
            "error": error,
            **self.telemetry.summary(segments, duration),
        }

    def close(self):
        with self._play_lock:
            self._closed = True
        try:
            self.encoder.close()
        finally:
            self.telemetry.close()
            self.hls.close()
