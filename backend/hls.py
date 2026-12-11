import re
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from math import isfinite

MICROSECONDS_PER_SECOND = 1_000_000
PLAYLIST_NAME = "tab.m3u8"
SEGMENT_NAME = re.compile(r"segment-([0-9]{6,19})\.ts")
RETAINED_SEGMENTS = 4
MAX_MEDIA_BYTES = 640 * 1024 * 1024
MAX_PLAYLIST_BYTES = 64 * 1024


def microseconds(seconds):
    return round(seconds * MICROSECONDS_PER_SECOND)


def window_seconds(segments):
    return sum(microseconds(segment.seconds) for segment in segments) / MICROSECONDS_PER_SECOND


@dataclass(frozen=True)
class Segment:
    name: str
    seconds: float
    size: int


@dataclass
class Media:
    data: bytes
    readers: int = 0
    cached: bool = True


class HlsLimitExceeded(ValueError):
    def __init__(self):
        super().__init__("The HLS buffer reached its memory limit.")


def playlist_entries(body, playlist_size):
    lines = body.decode().splitlines()
    if not lines or lines[0] != "#EXTM3U":
        raise ValueError("Invalid HLS playlist.")
    entries = []
    seconds = None
    for line in lines[1:]:
        if line.startswith("#EXTINF:"):
            seconds = float(line[8:].split(",", 1)[0])
        elif line and not line.startswith("#"):
            if not SEGMENT_NAME.fullmatch(line) or seconds is None or not isfinite(seconds) or seconds <= 0:
                raise ValueError("Invalid HLS segment entry.")
            if entries and segment_number(line) != segment_number(entries[-1][0]) + 1:
                raise ValueError("HLS segments must be consecutive.")
            entries.append((line, seconds))
            seconds = None
    if not 0 < len(entries) <= playlist_size or seconds is not None:
        raise ValueError("Invalid HLS playlist size.")
    return entries


def segment_number(name):
    return int(SEGMENT_NAME.fullmatch(name)[1])


class HlsBuffer:
    def __init__(self, playlist_size, max_media_bytes=MAX_MEDIA_BYTES):
        self._playlist_size = playlist_size
        self._max_media_bytes = max_media_bytes
        self._max_segments = 2 * playlist_size + RETAINED_SEGMENTS
        self._lock = threading.Lock()
        self._upload_lock = threading.Lock()
        self._segments = {}
        self._media_bytes = 0
        self._playlist = None
        self._pending = None
        self._window = ()
        self._error = None
        self._closed = False

    @property
    def error(self):
        with self._lock:
            return self._error

    def receive(self, name, read_body):
        with self._upload_lock:
            try:
                body = read_body(lambda size: self._reserve_upload(name, size))
                if not body:
                    raise ValueError("Empty HLS upload.")
                self._store(name, body)
            except HlsLimitExceeded as error:
                with self._lock:
                    if name not in self._segments:
                        self._error = str(error)
                raise

    def _reserve_upload(self, name, size):
        with self._lock:
            if self._closed:
                raise FileNotFoundError(name)
            if self._error:
                raise HlsLimitExceeded()
            if name == PLAYLIST_NAME:
                if size > MAX_PLAYLIST_BYTES:
                    raise HlsLimitExceeded()
                return
            if name not in self._segments and len(self._segments) >= self._max_segments:
                raise HlsLimitExceeded()
            self._make_room(name, size)

    def _make_room(self, upload_name, size):
        if self._window and self._media_bytes + size > self._max_media_bytes:
            first = segment_number(self._window[0].name)
            for name in sorted(self._segments, key=segment_number):
                if segment_number(name) >= first or self._media_bytes + size <= self._max_media_bytes:
                    break
                if name != upload_name and not self._segments[name].readers:
                    self._evict(name)
        if self._media_bytes + size > self._max_media_bytes:
            raise HlsLimitExceeded()

    def _store(self, name, body):
        entries = playlist_entries(body, self._playlist_size) if name == PLAYLIST_NAME else None
        with self._lock:
            if self._closed:
                raise FileNotFoundError(name)
            if entries is not None:
                self._stage_playlist(body, entries)
            else:
                self._store_segment(name, body)
            self._publish_if_ready()

    def _stage_playlist(self, body, entries):
        last_number = segment_number(entries[-1][0])
        if self._window and last_number < segment_number(self._window[-1].name):
            return
        if self._pending and last_number < segment_number(self._pending[1][-1][0]):
            return
        self._pending = (body, entries)

    def _store_segment(self, name, body):
        if self._window and segment_number(name) < self._retention_start():
            return
        existing = self._segments.get(name)
        if existing is None:
            self._segments[name] = Media(body)
            self._media_bytes += len(body)
        elif body != existing.data:
            raise ValueError("Conflicting HLS segment upload.")

    def _publish_if_ready(self):
        if self._pending is None:
            return
        playlist, entries = self._pending
        if not all(name in self._segments for name, _ in entries):
            return
        self._window = tuple(Segment(name, seconds, len(self._segments[name].data)) for name, seconds in entries)
        self._playlist = playlist
        self._pending = None
        start = self._retention_start()
        for name in tuple(self._segments):
            if segment_number(name) < start:
                self._evict(name)

    def _evict(self, name):
        media = self._segments.pop(name)
        media.cached = False
        if not media.readers:
            self._media_bytes -= len(media.data)

    def _release(self, media):
        if media is not None:
            with self._lock:
                media.readers -= 1
                if not media.cached and not media.readers:
                    self._media_bytes -= len(media.data)

    def _retention_start(self):
        return segment_number(self._window[0].name) - RETAINED_SEGMENTS

    @contextmanager
    def read(self, name):
        with self._lock:
            media = self._segments.get(name)
            body = self._playlist if name == PLAYLIST_NAME else None
            if media is not None:
                body = media.data
                media.readers += 1
            if body is None:
                raise FileNotFoundError(name)
        try:
            yield body
        finally:
            self._release(media)

    @contextmanager
    def window(self):
        with self._lock:
            segments = self._window
            media = self._segments[segments[-1].name] if segments else None
            if media is not None:
                media.readers += 1
        try:
            yield segments, media.data if media is not None else None
        finally:
            self._release(media)

    def close(self):
        with self._lock:
            self._closed = True
            for name in tuple(self._segments):
                self._evict(name)
            self._playlist = None
            self._pending = None
            self._window = ()
