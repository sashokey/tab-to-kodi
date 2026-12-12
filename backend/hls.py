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


@dataclass(frozen=True)
class PublishedWindow:
    segments: tuple
    target_seconds: int
    age_seconds: float

    @property
    def seconds(self):
        return window_seconds(self.segments)

    def ready(self, startup_seconds):
        if self.target_seconds and self.age_seconds > 1.5 * self.target_seconds:
            return False
        return microseconds(self.seconds) >= microseconds(startup_seconds)


@dataclass
class Media:
    data: bytes
    readers: int = 0
    cached: bool = True
    retain_seconds: float = 0
    expires_at: float = 0


class HlsFailure(ValueError):
    pass


class HlsLimitExceeded(HlsFailure):
    def __init__(self, message="The HLS buffer reached its memory limit."):
        super().__init__(message)


class HlsReorderExceeded(HlsFailure):
    pass


class HlsDurationExceeded(HlsFailure):
    pass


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


def live_window(previous, incoming, target, recover_from):
    remaining = target * MIN_LIVE_TARGETS * MICROSECONDS_PER_SECOND
    remaining -= sum(microseconds(item.seconds) for item in incoming)
    prefix = []
    first = segment_number(incoming[0].name)
    for item in reversed(previous):
        if remaining <= 0 and (recover_from is None or first <= recover_from):
            break
        number = segment_number(item.name)
        if number >= first:
            continue
        if number != first - 1:
            return None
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


class LivePlaylist:
    def __init__(self, target_seconds, pending_limit, check_target):
        self._target_seconds = target_seconds
        self._check_target = check_target
        self._pending_limit = pending_limit
        self._pending = {}
        self._published_at = None
        self.window = ()
        self.body = None

    def snapshot(self):
        age = 0 if self._published_at is None else time.monotonic() - self._published_at
        return PublishedWindow(self.window, self._target_seconds, age)

    def can_complete(self, name, segments):
        if not self.window or segment_number(name) != segment_number(self.window[-1].name) + 1:
            return False
        return any({key for key, _ in entries if key not in segments} == {name}
                   for _, entries in self._pending.values())

    def stage(self, body, entries):
        last = segment_number(entries[-1][0])
        if self.window and last <= segment_number(self.window[-1].name):
            return
        self._pending[last] = (body, entries)
        if len(self._pending) > self._pending_limit:
            del self._pending[min(self._pending)]

    def _initial_target(self, declared, longest):
        target = max(1, self._target_seconds, declared)
        if self._check_target and target > self._target_seconds:
            try:
                self._check_target(target, longest)
            except ValueError as error:
                raise HlsLimitExceeded(f"First target {target} s. {error}") from error
        return target

    def publish(self, resolve_segments, recover_from):
        window = self.window
        target = self._target_seconds
        latest = None
        for last in sorted(self._pending):
            body, entries = self._pending[last]
            incoming = resolve_segments(entries)
            if incoming is None:
                continue
            declared = TARGET_TAG.search(body)
            if declared:
                longest = max(item.seconds for item in incoming)
                if not window:
                    target = self._initial_target(int(declared[1]), longest)
                if microseconds(longest) >= (target + 0.5) * MICROSECONDS_PER_SECOND:
                    raise HlsDurationExceeded(
                        f"Segment duration {longest:.3f} s exceeds the fixed target {target} s. "
                        "Reduce the keyframe interval before restarting."
                    )
                extended = live_window(window, incoming, target, recover_from)
                if extended is None:
                    continue
                body = render_playlist(body, target, extended[:-len(incoming)])
                incoming = extended
            window = incoming
            latest = last, body
        if latest is None:
            return False
        last, self.body = latest
        self._published_at = time.monotonic()
        self._target_seconds = target
        self.window = window
        self._pending = {number: entry for number, entry in self._pending.items() if number > last}
        return True

    def clear(self):
        self._pending.clear()
        self._published_at = None
        self.window = ()
        self.body = None


class HlsBuffer:
    def __init__(self, playlist_size, max_media_bytes=MAX_MEDIA_BYTES, *, target_seconds=0, check_target=None):
        self._playlist_size = playlist_size
        self._pending_limit = 2 * playlist_size
        self._max_media_bytes = max_media_bytes
        self._lock = threading.Lock()
        self._upload_lock = threading.Lock()
        self._segments = {}
        self._media_bytes = 0
        self._playlist = LivePlaylist(target_seconds, self._pending_limit, check_target)
        self._failure = None
        self._closed = False

    @property
    def error(self):
        with self._lock:
            return self._failure[1] if self._failure else None

    def _admit(self, name):
        if self._closed:
            raise FileNotFoundError(name)
        if self._failure:
            kind, message = self._failure
            raise kind(message)
        if name == PLAYLIST_NAME:
            return None
        self._expire_media()
        if name in self._segments:
            return None
        pending = sum(not media.retain_seconds for media in self._segments.values())
        if pending <= self._pending_limit and self._playlist.can_complete(name, self._segments):
            return segment_number(name)
        if pending >= self._pending_limit:
            raise HlsReorderExceeded("The HLS reorder window is full. A segment is missing.")
        return None

    def receive(self, name, read_body):
        with self._upload_lock:
            duplicate = False
            try:
                with self._lock:
                    recover_from = self._admit(name)
                    duplicate = name in self._segments
                body = read_body(lambda size: self._reserve_upload(name, size))
                if not body:
                    raise ValueError("Empty HLS upload.")
                self._store(name, body, recover_from)
            except HlsFailure as error:
                with self._lock:
                    if self._failure is None and not duplicate:
                        self._failure = type(error), str(error)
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

    def _store(self, name, body, recover_from):
        entries = playlist_entries(body, self._playlist_size) if name == PLAYLIST_NAME else None
        with self._lock:
            if self._closed:
                raise FileNotFoundError(name)
            if entries is not None:
                self._playlist.stage(body, entries)
            else:
                self._store_segment(name, body)
            previous = self._playlist.window
            if self._playlist.publish(self._resolve_segments, recover_from):
                self._retain_window(previous, self._playlist.window)

    def _store_segment(self, name, body):
        window = self._playlist.window
        if window and segment_number(name) < segment_number(window[0].name):
            return
        existing = self._segments.get(name)
        if existing is None:
            self._segments[name] = Media(body)
            self._media_bytes += len(body)
        elif body != existing.data:
            raise ValueError("Conflicting HLS segment upload.")

    def _resolve_segments(self, entries):
        try:
            return tuple(Segment(name, seconds, len(self._segments[name].data)) for name, seconds in entries)
        except KeyError:
            return None

    def _retain_window(self, previous, window):
        duration = window_seconds(window)
        current = {segment.name for segment in window}
        now = time.monotonic()
        for segment in previous:
            if segment.name not in current:
                media = self._segments[segment.name]
                media.expires_at = now + media.retain_seconds
        for segment in window:
            media = self._segments[segment.name]
            media.retain_seconds = max(media.retain_seconds, duration + segment.seconds)
            media.expires_at = 0
        first = segment_number(window[0].name)
        for name, media in tuple(self._segments.items()):
            if not media.retain_seconds and segment_number(name) < first:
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

    @contextmanager
    def read(self, name):
        with self._lock:
            media = self._segments.get(name)
            if media is not None and media.expires_at and media.expires_at <= time.monotonic():
                self._evict(name)
                raise FileNotFoundError(name)
            body = self._playlist.body if name == PLAYLIST_NAME else None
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
            return self._playlist.window

    def snapshot(self):
        with self._lock:
            return self._playlist.snapshot()

    def close(self):
        with self._lock:
            self._closed = True
            for name in tuple(self._segments):
                self._evict(name)
            self._playlist.clear()
