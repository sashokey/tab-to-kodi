import re
import threading
import time
from contextlib import contextmanager
from dataclasses import dataclass
from math import isfinite

MICROSECONDS_PER_SECOND = 1_000_000
PLAYLIST_NAME = "tab.m3u8"
SEGMENT_NAME = re.compile(r"segment-([0-9]{6,19})\.ts")
MAX_MEDIA_BYTES = 640 * 1024 * 1024
MAX_PLAYLIST_BYTES = 64 * 1024
TARGET_TAG = re.compile(rb"^#EXT-X-TARGETDURATION:(\d+)", re.MULTILINE)
SEQUENCE_TAG = re.compile(rb"^#EXT-X-MEDIA-SEQUENCE:(\d+)", re.MULTILINE)
MIN_LIVE_TARGETS = 3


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
    retain_seconds: float = 0
    expires_at: float = 0


class HlsLimitExceeded(ValueError):
    def __init__(self):
        super().__init__("The HLS buffer reached its memory limit.")


class HlsDurationExceeded(ValueError):
    def __init__(self):
        super().__init__("A segment exceeded the fixed HLS target duration. Restart the capture.")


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


def live_window(previous, incoming, target):
    remaining = target * MIN_LIVE_TARGETS * MICROSECONDS_PER_SECOND
    remaining -= sum(microseconds(item.seconds) for item in incoming)
    prefix = []
    first = segment_number(incoming[0].name)
    for item in reversed(previous):
        if remaining <= 0:
            break
        number = segment_number(item.name)
        if number >= first:
            continue
        if number != first - 1:
            raise ValueError("Missing segment in the live HLS window.")
        prefix.append(item)
        first = number
        remaining -= microseconds(item.seconds)
    return tuple(reversed(prefix)) + incoming


def render_playlist(body, target, prefix):
    body = TARGET_TAG.sub(f"#EXT-X-TARGETDURATION:{target}".encode(), body)
    if not prefix:
        return body
    sequence = SEQUENCE_TAG.search(body)
    if not sequence or int(sequence[1]) < len(prefix):
        raise ValueError("Invalid live HLS sequence.")
    first = int(sequence[1]) - len(prefix)
    body = SEQUENCE_TAG.sub(f"#EXT-X-MEDIA-SEQUENCE:{first}".encode(), body)
    insert = body.index(b"#EXTINF:")
    entries = "".join(f"#EXTINF:{item.seconds:.6f},\n{item.name}\n" for item in prefix)
    playlist = body[:insert] + entries.encode() + body[insert:]
    if len(playlist) > MAX_PLAYLIST_BYTES:
        raise HlsLimitExceeded()
    return playlist


class HlsBuffer:
    def __init__(self, playlist_size, max_media_bytes=MAX_MEDIA_BYTES, *, target_seconds=0, on_publish=None):
        self._playlist_size = playlist_size
        self._target_seconds = target_seconds
        self._on_publish = on_publish
        self._max_media_bytes = max_media_bytes
        self._lock = threading.Lock()
        self._upload_lock = threading.Lock()
        self._segments = {}
        self._media_bytes = 0
        self._playlist = None
        self._pending = None
        self._window = ()
        self._failure = None
        self._closed = False

    @property
    def error(self):
        with self._lock:
            return str(self._failure()) if self._failure else None

    def receive(self, name, read_body):
        with self._upload_lock:
            with self._lock:
                if self._closed:
                    raise FileNotFoundError(name)
                if self._failure:
                    raise self._failure()
            try:
                if name != PLAYLIST_NAME:
                    with self._lock:
                        self._expire_media()
                        pending = sum(not media.retain_seconds for media in self._segments.values())
                        if name not in self._segments and pending >= 2 * self._playlist_size:
                            raise HlsLimitExceeded()
                body = read_body(lambda size: self._reserve_upload(name, size))
                if not body:
                    raise ValueError("Empty HLS upload.")
                self._store(name, body)
            except (HlsDurationExceeded, HlsLimitExceeded) as error:
                with self._lock:
                    if isinstance(error, HlsDurationExceeded) or name not in self._segments:
                        self._failure = type(error)
                raise

    def _reserve_upload(self, name, size):
        with self._lock:
            if self._closed:
                raise FileNotFoundError(name)
            if name == PLAYLIST_NAME:
                if size > MAX_PLAYLIST_BYTES:
                    raise HlsLimitExceeded()
                return
            if self._media_bytes + size > self._max_media_bytes:
                self._expire_media()
                if self._media_bytes + size > self._max_media_bytes:
                    raise HlsLimitExceeded()

    def _expire_media(self):
        now = time.monotonic()
        for name, media in tuple(self._segments.items()):
            if media.expires_at and media.expires_at <= now:
                self._evict(name)

    def _store(self, name, body):
        entries = playlist_entries(body, self._playlist_size) if name == PLAYLIST_NAME else None
        with self._lock:
            if self._closed:
                raise FileNotFoundError(name)
            if entries is not None:
                self._stage_playlist(body, entries)
            else:
                self._store_segment(name, body)
            published = self._publish_if_ready()
        if published is not None and self._on_publish is not None:
            self._on_publish(published, self)

    def _stage_playlist(self, body, entries):
        last_number = segment_number(entries[-1][0])
        if self._window and last_number < segment_number(self._window[-1].name):
            return
        if self._pending and last_number < segment_number(self._pending[1][-1][0]):
            return
        self._pending = (body, entries)

    def _store_segment(self, name, body):
        if self._window and segment_number(name) < segment_number(self._window[0].name):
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
        window = tuple(Segment(name, seconds, len(self._segments[name].data)) for name, seconds in entries)
        declared = TARGET_TAG.search(playlist)
        if declared:
            if self._playlist is None:
                self._target_seconds = max(1, self._target_seconds, int(declared[1]))
            if any(microseconds(item.seconds) >= (self._target_seconds + 0.5) * MICROSECONDS_PER_SECOND
                   for item in window):
                raise HlsDurationExceeded()
            window = live_window(self._window, window, self._target_seconds)
            playlist = render_playlist(playlist, self._target_seconds, window[:-len(entries)])
        duration = window_seconds(window)
        current = {segment.name for segment in window}
        now = time.monotonic()
        for segment in self._window:
            if segment.name not in current:
                media = self._segments[segment.name]
                media.expires_at = now + media.retain_seconds
        for segment in window:
            media = self._segments[segment.name]
            media.retain_seconds = max(media.retain_seconds, duration + segment.seconds)
            media.expires_at = 0
        self._window = window
        self._playlist = playlist
        self._pending = None
        first = segment_number(window[0].name)
        for name, media in tuple(self._segments.items()):
            if not media.retain_seconds and segment_number(name) < first:
                self._evict(name)
        return window[-1]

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

    @contextmanager
    def read(self, name):
        with self._lock:
            media = self._segments.get(name)
            if media is not None and media.expires_at and media.expires_at <= time.monotonic():
                self._evict(name)
                raise FileNotFoundError(name)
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

    def window(self):
        with self._lock:
            return self._window

    def close(self):
        with self._lock:
            self._closed = True
            for name in tuple(self._segments):
                self._evict(name)
            self._playlist = None
            self._pending = None
            self._window = ()
