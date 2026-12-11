from dataclasses import dataclass
from fractions import Fraction
from math import ceil, floor

from capture_limits import MAX_QUEUE_BYTES, bit_rate, capture_number
from hls import MAX_MEDIA_BYTES, MIN_LIVE_TARGETS, microseconds


TS_PACKET_BYTES = 188
TS_PAYLOAD_BYTES = 184
BITS_PER_BYTE = 8
MS_PER_SECOND = 1000


def media_bitrate(settings, default_bitrate):
    video = bit_rate(settings, "videoBitsPerSecond", default_bitrate, "video-mbps", 1_000_000)
    audio = bit_rate(settings, "audioBitsPerSecond", 0, "audio-kbps", 1000)
    return video + audio


def check_fragment_size(duration_ms, bitrate):
    if duration_ms * bitrate > MAX_QUEUE_BYTES * BITS_PER_BYTE * MS_PER_SECOND:
        raise ValueError("The estimated MP4 fragment exceeds the upload queue. Reduce the bitrate or keyframe interval.")


def check_hls_size(duration_ms, bitrate):
    payload_bytes = duration_ms * bitrate / (BITS_PER_BYTE * MS_PER_SECOND)
    if ceil(payload_bytes / TS_PAYLOAD_BYTES) * TS_PACKET_BYTES > MAX_MEDIA_BYTES:
        raise ValueError("The estimated HLS memory use is too high. Reduce the bitrate or window size.")


@dataclass(frozen=True)
class FrameTiming:
    frame_ms: Fraction
    keyframe_ms: Fraction

    @classmethod
    def from_capture(cls, fps, keyframe_ms):
        frame = MS_PER_SECOND / Fraction(str(fps))
        return cls(frame, ceil(keyframe_ms / frame) * frame)

    def align(self, milliseconds):
        return ceil(milliseconds / self.keyframe_ms) * self.keyframe_ms

    def check_capacity(self, requested_ms, count, bitrate):
        segment_ms = self.align(requested_ms)
        late_frame_target = floor((segment_ms + self.frame_ms) / MS_PER_SECOND + Fraction(1, 2))
        target = max(ceil(segment_ms / MS_PER_SECOND), late_frame_target)
        minimum = self.align(MIN_LIVE_TARGETS * target * MS_PER_SECOND)
        extended = minimum + segment_ms - self.keyframe_ms
        window = max(self.align(max(requested_ms, self.keyframe_ms) * count), extended)
        retained = window + segment_ms
        check_hls_size(window + retained + segment_ms, bitrate)
        check_fragment_size(self.keyframe_ms, bitrate)
        return target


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
        fps = capture_number(settings, "fps", 60, "fps")
        keyframe = capture_number(settings, "keyframeMs", 2000, "keyframe-ms")
        rate = media_bitrate(settings, default_bitrate)
        timing = FrameTiming.from_capture(fps, keyframe)
        target = timing.check_capacity(round(segment * 1000), window, rate)
        return cls(segment, window, startup, target)

    def to_dict(self):
        return {
            "segmentSeconds": self.segment_seconds,
            "playlistSize": self.playlist_size,
            "startBufferSeconds": self.start_buffer_seconds,
        }
