import re
import unittest

from hls import HlsBuffer, HlsLimitExceeded, PLAYLIST_NAME, window_seconds
from pipeline import HlsSettings


class LiveWindowTest(unittest.TestCase):
    def setUp(self):
        self.buffer = HlsBuffer(3)
        self.durations = []

    def upload(self, name, data):
        def read(reserve):
            reserve(len(data))
            return data
        self.buffer.receive(name, read)

    def publish(self, seconds):
        index = len(self.durations)
        self.durations.append(seconds)
        first = max(0, index - 2)
        target = int(max(self.durations[first:]) + 0.5)
        self.upload(f"segment-{index:06d}.ts", b"video")
        lines = ["#EXTM3U", "#EXT-X-VERSION:6", f"#EXT-X-TARGETDURATION:{target}",
                 f"#EXT-X-MEDIA-SEQUENCE:{first}", "#EXT-X-INDEPENDENT-SEGMENTS"]
        for n in range(first, index + 1):
            lines.extend((f"#EXTINF:{self.durations[n]:.6f},", f"segment-{n:06d}.ts"))
        self.upload(PLAYLIST_NAME, ("\n".join(lines) + "\n").encode())
        with self.buffer.read(PLAYLIST_NAME) as media:
            return media.decode()

    def check_window(self, body, first, lengths):
        self.assertIn(f"#EXT-X-MEDIA-SEQUENCE:{first}\n", body)
        self.assertIn("#EXT-X-INDEPENDENT-SEGMENTS", body)
        self.assertEqual(tuple(map(float, re.findall(r"#EXTINF:([\d.]+),", body))), lengths)
        names = [f"segment-{i:06d}.ts" for i in range(first, first + len(lengths))]
        self.assertEqual([line for line in body.splitlines() if not line.startswith("#")], names)
        self.assertEqual([s.name for s in self.buffer.window()], names)
        self.assertEqual(window_seconds(self.buffer.window()), sum(lengths))
        for name in names:
            with self.buffer.read(name) as media:
                self.assertEqual(media, b"video")

    def test_one_late_frame_keeps_the_first_hls_target(self):
        settings = HlsSettings.from_request({"segmentSeconds": 1.4, "keyframeMs": 1400,
                                             "fps": 10, "playlistSize": 3, "startBufferSeconds": 4.2})
        self.buffer = HlsBuffer(3, target_seconds=settings.target_seconds)
        self.assertIn("#EXT-X-TARGETDURATION:2", self.publish(1.4))
        self.assertIn("#EXT-X-TARGETDURATION:2", self.publish(1.5))
        self.assertIsNone(self.buffer.error)

    def test_slower_capture_than_requested_can_still_publish_a_late_frame(self):
        settings = HlsSettings.from_request({"segmentSeconds": 1.4, "keyframeMs": 1400})
        self.buffer = HlsBuffer(3, target_seconds=settings.target_seconds)
        self.assertIn("#EXT-X-TARGETDURATION:2", self.publish(1.4))
        self.assertIn("#EXT-X-TARGETDURATION:2", self.publish(1.5))

    def test_window_budget_covers_frame_alignment_and_transport(self):
        options = {"segmentSeconds": 1.3, "keyframeMs": 1300, "playlistSize": 20}
        for fps, bitrate in ((24, 98_300_000), (24, 95_000_000), (60, 98_000_000)):
            with self.subTest(fps=fps, bitrate=bitrate), self.assertRaisesRegex(ValueError, "memory"):
                HlsSettings.from_request({**options, "fps": fps, "videoBitsPerSecond": bitrate})
        self.assertEqual(HlsSettings.from_request({**options, "fps": 60, "videoBitsPerSecond": 95_000_000}).playlist_size, 20)

    def test_fractional_frame_rate_can_push_a_fragment_over_the_queue_limit(self):
        options = {"segmentSeconds": 3, "keyframeMs": 3000, "playlistSize": 4, "videoBitsPerSecond": 89_400_000}
        with self.assertRaisesRegex(ValueError, "queue"):
            HlsSettings.from_request({**options, "fps": 59.94})
        self.assertEqual(HlsSettings.from_request({**options, "fps": 60}).target_seconds, 3)

    def test_invalid_fps_is_rejected_before_timing_calculation(self):
        for fps in (0, True, 61, "24"):
            with self.subTest(fps=fps), self.assertRaisesRegex(ValueError, "fps"):
                HlsSettings.from_request({"fps": fps})

    def test_target_stays_fixed_after_long_segment_leaves(self):
        for seconds in (4, 2, 2, 2, 2, 2, 2):
            playlist = self.publish(seconds)
            self.assertIn("#EXT-X-TARGETDURATION:4\n", playlist)
        self.check_window(playlist, 1, (2, 2, 2, 2, 2, 2))

    def test_only_extend_when_a_removal_would_shorten_the_live_window(self):
        for seconds in (2, 2, 2, 2, 1):
            playlist = self.publish(seconds)
        self.check_window(playlist, 1, (2, 2, 2, 1))
        for _ in range(3):
            playlist = self.publish(2)
        self.check_window(playlist, 5, (2, 2, 2))

    def test_extension_cannot_bypass_media_capacity(self):
        self.buffer = HlsBuffer(3, max_media_bytes=20)
        for seconds in (2, 2, 2, 1):
            playlist = self.publish(seconds)
        self.check_window(playlist, 0, (2, 2, 2, 1))
        with self.assertRaises(HlsLimitExceeded):
            self.publish(2)

    def test_rejects_an_unaffordable_extended_window_before_start(self):
        with self.assertRaisesRegex(ValueError, "memory"):
            HlsSettings.from_request({"segmentSeconds": 6.1, "keyframeMs": 6000, "playlistSize": 3,
                                      "videoBitsPerSecond": 70000000})

    def test_late_oversized_segment_cannot_change_a_published_target(self):
        before = self.publish(2)
        with self.assertRaises(ValueError):
            self.publish(4)
        with self.buffer.read(PLAYLIST_NAME) as data:
            self.assertEqual(data.decode(), before)
        self.assertIn("duration", self.buffer.error)
        original_error = self.buffer.error
        with self.assertRaisesRegex(ValueError, "duration") as later:
            self.publish(2)
        self.assertNotIsInstance(later.exception, HlsLimitExceeded)
        self.assertEqual(self.buffer.error, original_error)
