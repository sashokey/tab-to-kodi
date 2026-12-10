import time
from threading import Lock


class Busy(Exception):
    pass


class Ended(Exception):
    pass


class Sessions:
    def __init__(self, start_stream, idle_seconds, clock=time.monotonic):
        self._start_stream = start_stream
        self._idle_seconds = idle_seconds
        self._clock = clock
        self._active = None
        self._lock = Lock()

    def start(self, options):
        with self._lock:
            if self._active is not None:
                raise Busy
            self._active = self._start_stream(options)
            return self._active

    def get(self, stream_id):
        with self._lock:
            if self._active is None or self._active.id != stream_id:
                raise Ended
            return self._active

    def stop(self, stream_id):
        self._release(lambda stream: stream.id == stream_id)

    def expire(self):
        self._release(lambda stream: self._clock() - stream.last_upload > self._idle_seconds)

    def close(self):
        self._release(lambda _: True)

    def _release(self, matches):
        with self._lock:
            stream = self._active
            if stream is None or not matches(stream):
                return
            self._active = None
        stream.close()
