from dataclasses import dataclass
from fractions import Fraction
from math import ceil, floor
from typing import Optional

from capture_limits import MAX_QUEUE_BYTES, NUMBER_RULES, bit_rate, capture_number
from hls import MAX_MEDIA_BYTES, MIN_LIVE_TARGETS, microseconds


TS_PACKET_BYTES = 188
TS_PAYLOAD_BYTES = 184
MS_PER_SECOND = 1000
BITS_PER_BYTE = 8
MIB = 1024 * 1024
MBPS = 1_000_000
QUEUE_WARNING_BYTES = MAX_QUEUE_BYTES // 100


@dataclass(frozen=True)
class CaptureBudget:
    requested_ms: int
    count: int
    keyframe_ms: int
    frame_ms: Fraction
    bitrate: int
    audio_bitrate: int

    @classmethod
    def from_request(cls, settings, default_bitrate, segment, window):
        fps = capture_number(settings, "fps", 60, "fps")
        keyframe = capture_number(settings, "keyframeMs", 2000, "keyframe-ms")
        video = bit_rate(settings, "videoBitsPerSecond", default_bitrate, "video-mbps", MBPS)
        audio = bit_rate(settings, "audioBitsPerSecond", 0, "audio-kbps", 1000)
        frame_ms = MS_PER_SECOND / Fraction(str(fps))
        return cls(round(segment * MS_PER_SECOND), window, keyframe, frame_ms, video + audio, audio)

    def aligned_ms(self, keyframe_ms):
        return ceil(keyframe_ms / self.frame_ms) * self.frame_ms

    @property
    def cut_delay_ms(self):
        return self.aligned_ms(self.keyframe_ms) + self.frame_ms

    @property
    def target_seconds(self):
        segment_ms = self.requested_ms + self.cut_delay_ms
        return floor(segment_ms / MS_PER_SECOND + Fraction(1, 2))

    def fragment_bytes(self, duration_ms):
        return ceil(duration_ms * self.bitrate / (BITS_PER_BYTE * MS_PER_SECOND))

    def hls_bytes(self, duration_ms):
        return ceil(self.fragment_bytes(duration_ms) / TS_PAYLOAD_BYTES) * TS_PACKET_BYTES

    def reserved_ms(self, target, first_seconds=0):
        delay = self.cut_delay_ms
        segment = max(self.requested_ms + delay, Fraction(microseconds(first_seconds), 1000))
        playlist = max(self.count * self.requested_ms + delay, self.count * delay + self.requested_ms)
        extended = MIN_LIVE_TARGETS * target * MS_PER_SECOND + segment
        window = max(playlist, extended)
        retained = window + segment
        return window + retained + segment

    def check_target(self, target, first_seconds=0):
        duration = self.reserved_ms(target, first_seconds)
        required = self.hls_bytes(duration)
        if required <= MAX_MEDIA_BYTES:
            return
        payload_bits = MAX_MEDIA_BYTES // TS_PACKET_BYTES * TS_PAYLOAD_BYTES * BITS_PER_BYTE
        hls_limit = payload_bits * MS_PER_SECOND / duration
        queue_limit = MAX_QUEUE_BYTES * BITS_PER_BYTE * MS_PER_SECOND / self.aligned_ms(self.keyframe_ms)
        video_limit = min(hls_limit, queue_limit) - self.audio_bitrate
        tenths = floor(video_limit * 10 / MBPS)
        advice = "Reduce the HLS window."
        if tenths >= 10:
            advice = f"Try at most {tenths / 10:.1f} Mbps video."
        raise ValueError(f"Estimated HLS memory {required / MIB:.2f} MiB exceeds {MAX_MEDIA_BYTES // MIB} MiB. {advice}")

    def validate(self):
        self.check_target(self.target_seconds)
        if self.fragment_bytes(self.aligned_ms(self.keyframe_ms)) > MAX_QUEUE_BYTES:
            raise ValueError("The estimated MP4 fragment exceeds the upload queue. Reduce the bitrate or keyframe interval.")

    def shorter_interval(self):
        rule = NUMBER_RULES["keyframe-ms"]
        for interval in range(self.keyframe_ms - rule["step"], rule["min"] - 1, -rule["step"]):
            nominal = self.aligned_ms(interval)
            if (self.fragment_bytes(nominal) < MAX_QUEUE_BYTES - QUEUE_WARNING_BYTES
                    and self.fragment_bytes(nominal + self.frame_ms) <= MAX_QUEUE_BYTES):
                return interval
        return None

    def estimate(self):
        target = self.target_seconds
        window = max(self.count * self.requested_ms, MIN_LIVE_TARGETS * target * MS_PER_SECOND)
        nominal = 2 * (window + self.requested_ms)
        fragment = self.fragment_bytes(self.aligned_ms(self.keyframe_ms))
        late = self.fragment_bytes(self.cut_delay_ms)
        free = MAX_QUEUE_BYTES - fragment
        low = free <= QUEUE_WARNING_BYTES
        risk = late > MAX_QUEUE_BYTES
        return {
            "hls": {
                "requestedSeconds": self.requested_ms / MS_PER_SECOND,
                "targetSeconds": target,
                "nominalBytes": self.hls_bytes(nominal),
                "maximumBytes": self.hls_bytes(self.reserved_ms(target)),
            },
            "fragmentBytes": fragment,
            "freeBytes": free,
            "lateFrameBytes": late,
            "queueWarning": low,
            "frameRisk": risk,
            "suggestedKeyframeMs": self.shorter_interval() if low or risk else None,
        }


@dataclass(frozen=True)
class HlsSettings:
    segment_seconds: float = 1.8
    playlist_size: int = 8
    start_buffer_seconds: float = 5.5
    budget: Optional[CaptureBudget] = None

    @property
    def target_seconds(self):
        return self.budget.target_seconds if self.budget else 0

    @classmethod
    def from_request(cls, settings, default_bitrate=20_000_000):
        defaults = cls()
        segment = capture_number(settings, "segmentSeconds", defaults.segment_seconds, "segment-seconds")
        window = capture_number(settings, "playlistSize", defaults.playlist_size, "playlist-size")
        startup = capture_number(settings, "startBufferSeconds", defaults.start_buffer_seconds, "start-buffer")
        if microseconds(startup) > microseconds(segment) * window:
            raise ValueError("The start buffer exceeds the HLS window.")
        budget = CaptureBudget.from_request(settings, default_bitrate, segment, window)
        budget.validate()
        return cls(segment, window, startup, budget)

    def to_dict(self):
        return {
            "segmentSeconds": self.segment_seconds,
            "playlistSize": self.playlist_size,
            "startBufferSeconds": self.start_buffer_seconds,
        }
