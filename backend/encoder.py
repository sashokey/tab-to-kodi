import os
import subprocess
import tempfile
import threading


class FFmpegProcess:
    def __init__(self, ffmpeg, settings, port, playlist_path):
        self._errors = tempfile.TemporaryFile()
        self._source_lock = threading.Lock()
        try:
            self._process = subprocess.Popen(
                self._command(ffmpeg, settings, port, playlist_path), stdin=subprocess.PIPE, stderr=self._errors,
                stdout=subprocess.DEVNULL, env={**os.environ, "no_proxy": "127.0.0.1"},
            )
        except OSError:
            self._errors.close()
            raise

    @staticmethod
    def _command(ffmpeg, settings, port, playlist_path):
        playlist = f"http://127.0.0.1:{port}{playlist_path}"
        segments = playlist.rsplit("/", 1)[0] + "/segment-%06d.ts"
        return [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
            "-probesize", "1000000", "-analyzeduration", "1000000",
            "-f", "mp4", "-i", "pipe:0",
            "-map", "0:v:0", "-map", "0:a:0?", "-c", "copy",
            "-f", "hls", "-hls_time", str(settings.segment_seconds),
            "-hls_list_size", str(settings.playlist_size),
            "-hls_flags", "independent_segments+omit_endlist",
            "-method", "PUT",
            "-hls_segment_filename", segments,
            playlist,
        ]

    @property
    def returncode(self):
        return self._process.returncode

    def write(self, data, before_write):
        with self._source_lock:
            before_write()
            self._process.stdin.write(data)
            self._process.stdin.flush()

    def error(self):
        if self._process.poll() is None:
            return None
        try:
            self._errors.seek(0)
            detail = self._errors.read(2048).decode(errors="replace").strip()
        except ValueError:
            detail = ""
        return f"FFmpeg stopped. {detail}".strip()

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
        try:
            self._finish_process()
        finally:
            self._errors.close()
