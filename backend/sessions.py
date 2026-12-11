import time
from threading import Condition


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
        self._draining = None
        self._closed = False
        self._lock = Condition()

    def check_available(self):
        with self._lock:
            if self._closed:
                raise Ended
            if self._active is not None or self._draining is not None:
                raise Busy

    def start(self, options):
        with self._lock:
            self.check_available()
            self._active = self._start_stream(options)
            return self._active

    def get(self, stream_id):
        with self._lock:
            if self._active is None or self._active.id != stream_id:
                raise Ended
            return self._active

    def get_for_hls(self, stream_id):
        with self._lock:
            stream = self._active or self._draining
            if stream is None or stream.id != stream_id:
                raise Ended
            return stream

    def stop(self, stream_id):
        self._release(lambda stream: stream.id == stream_id)

    def expire(self, schedule=None):
        self._release(lambda stream: self._clock() - stream.last_upload > self._idle_seconds, schedule)

    def close(self):
        with self._lock:
            self._closed = True
        self._release(lambda _: True)
        with self._lock:
            self._lock.wait_for(lambda: self._draining is None)

    def _release(self, matches, schedule=None):
        with self._lock:
            stream = self._active
            if stream is None or not matches(stream):
                return
            self._active = None
            self._draining = stream

        def finish():
            try:
                stream.close()
            finally:
                with self._lock:
                    self._draining = None
                    self._lock.notify_all()

        if schedule is None:
            finish()
        else:
            schedule(finish)
