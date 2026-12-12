import re
import unittest
from unittest.mock import patch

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
        self.upload(f"segment-{index:06d}.ts", b"video")
        self.send_playlist(index)
        return self.read_playlist()

    def send_playlist(self, index):
        first = max(0, index - 2)
        target = int(max(self.durations[first:index + 1]) + 0.5)
        lines = ["#EXTM3U", "#EXT-X-VERSION:6", f"#EXT-X-TARGETDURATION:{target}",
                 f"#EXT-X-MEDIA-SEQUENCE:{first}", "#EXT-X-INDEPENDENT-SEGMENTS"]
        for n in range(first, index + 1):
            lines.extend((f"#EXTINF:{self.durations[n]:.6f},", f"segment-{n:06d}.ts"))
        self.upload(PLAYLIST_NAME, ("\n".join(lines) + "\n").encode())

    def read_playlist(self):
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

    def test_early_keyframe_can_push_the_next_cut_past_the_nominal_interval(self):
        settings = HlsSettings.from_request({})
        self.buffer = HlsBuffer(settings.playlist_size, target_seconds=settings.target_seconds)
        playlists = [self.publish(duration) for duration in (2, 3.5, 2)]
        for playlist in playlists:
            self.assertIn("#EXT-X-TARGETDURATION:4\n", playlist)
        self.check_window(playlists[-1], 0, (2, 3.5, 2))
        self.assertIsNone(self.buffer.error)

    def test_irregular_cuts_reserve_space_for_live_and_retired_segments(self):
        with self.assertRaisesRegex(ValueError, "memory"):
            HlsSettings.from_request({"segmentSeconds": 3, "keyframeMs": 3000,
                                      "playlistSize": 4, "videoBitsPerSecond": 89_000_000})

    def test_one_late_frame_keeps_the_first_hls_target(self):
        settings = HlsSettings.from_request({"segmentSeconds": 1.4, "keyframeMs": 1400,
                                             "fps": 10, "playlistSize": 3, "startBufferSeconds": 4.2})
        self.buffer = HlsBuffer(3, target_seconds=settings.target_seconds)
        self.assertIn("#EXT-X-TARGETDURATION:3", self.publish(1.4))
        self.assertIn("#EXT-X-TARGETDURATION:3", self.publish(1.5))
        self.assertIsNone(self.buffer.error)

    def test_slower_capture_than_requested_can_still_publish_a_late_frame(self):
        settings = HlsSettings.from_request({"segmentSeconds": 1.4, "keyframeMs": 1400})
        self.buffer = HlsBuffer(3, target_seconds=settings.target_seconds)
        self.assertIn("#EXT-X-TARGETDURATION:3", self.publish(1.4))
        self.assertIn("#EXT-X-TARGETDURATION:3", self.publish(1.5))

    def test_window_budget_covers_frame_alignment_and_transport(self):
        options = {"segmentSeconds": 1.3, "keyframeMs": 1300, "playlistSize": 20}
        for fps, bitrate in ((24, 95_000_000), (24, 86_000_000), (60, 87_000_000)):
            with self.subTest(fps=fps, bitrate=bitrate), self.assertRaisesRegex(ValueError, "memory"):
                HlsSettings.from_request({**options, "fps": fps, "videoBitsPerSecond": bitrate})
        self.assertEqual(HlsSettings.from_request({**options, "fps": 60, "videoBitsPerSecond": 86_000_000}).playlist_size, 20)

    def test_each_keyframe_can_be_a_frame_late_in_a_long_playlist(self):
        options = {"fps": 5, "keyframeMs": 1600, "segmentSeconds": 1, "playlistSize": 20}
        with self.assertRaisesRegex(ValueError, "memory"):
            HlsSettings.from_request({**options, "videoBitsPerSecond": 71_400_000})
        self.assertEqual(HlsSettings.from_request({**options, "videoBitsPerSecond": 65_000_000}).playlist_size, 20)

    def test_fractional_frame_rate_can_push_a_fragment_over_the_queue_limit(self):
        options = {"segmentSeconds": 1.5, "keyframeMs": 3000, "playlistSize": 4, "videoBitsPerSecond": 89_400_000}
        with self.assertRaisesRegex(ValueError, "queue"):
            HlsSettings.from_request({**options, "fps": 59.94})
        self.assertEqual(HlsSettings.from_request({**options, "fps": 60}).target_seconds, 5)

    def test_invalid_fps_is_rejected_before_timing_calculation(self):
        for fps in (0, True, 61, "24"):
            with self.subTest(fps=fps), self.assertRaisesRegex(ValueError, "fps"):
                HlsSettings.from_request({"fps": fps})

    def test_late_segment_restores_a_short_window_after_several_updates(self):
        for _ in range(3):
            before = self.publish(1.5)
        self.durations.extend([1.5] * 4)
        self.send_playlist(3)
        for index in (4, 5, 6):
            self.upload(f"segment-{index:06d}.ts", b"video")
            self.send_playlist(index)
        self.assertEqual(self.read_playlist(), before)
        self.upload("segment-000003.ts", b"video")
        self.check_window(self.read_playlist(), 3, (1.5,) * 4)
        for _ in range(4):
            latest = self.publish(1.5)
        self.check_window(latest, 7, (1.5,) * 4)
        self.assertIsNone(self.buffer.error)

    def fill_gap(self, capacity, seconds=2, ahead=6):
        self.durations = []
        self.buffer = HlsBuffer(3, max_media_bytes=capacity, target_seconds=4)
        for _ in range(6):
            self.publish(seconds)
        before = self.read_playlist()
        self.durations.append(seconds)
        self.send_playlist(6)
        for _ in range(ahead):
            self.publish(seconds)
        self.assertEqual(self.read_playlist(), before)

    @patch("time.monotonic")
    def test_partial_reorder_queue_also_keeps_the_recovered_segment(self, clock):
        for seconds, ahead, lifetime in [(3, 4, 18), (2.4, 5, 16.8)]:
            with self.subTest(seconds=seconds):
                clock.return_value = 10
                self.fill_gap(70, seconds, ahead)
                self.upload("segment-000006.ts", b"video")
                self.check_window(self.read_playlist(), 6, (seconds,) * (ahead + 1))
                clock.return_value = 12
                self.publish(seconds)
                clock.return_value = 12 + lifetime - 0.001
                with self.buffer.read("segment-000006.ts") as data:
                    self.assertEqual(data, b"video")
                clock.return_value += 0.002
                with self.assertRaises(FileNotFoundError), self.buffer.read("segment-000006.ts"):
                    self.fail("Recovered segment outlived its deadline")

    @patch("time.monotonic")
    def test_reserved_segment_is_published_and_retained_until_its_deadline(self, clock):
        clock.return_value = 10
        self.fill_gap(70)
        self.upload("segment-000006.ts", b"video")
        self.check_window(self.read_playlist(), 6, (2,) * 7)
        clock.return_value = 12
        self.check_window(self.publish(2), 8, (2,) * 6)
        clock.return_value = 27.999
        with self.buffer.read("segment-000006.ts") as data:
            self.assertEqual(data, b"video")
        clock.return_value = 28
        with self.assertRaises(FileNotFoundError), self.buffer.read("segment-000006.ts"):
            self.fail("Recovered segment outlived its deadline")

    def test_recovery_fits_exact_byte_limit(self):
        self.fill_gap(65)
        self.upload("segment-000006.ts", b"video")
        self.check_window(self.read_playlist(), 6, (2,) * 7)

    def test_recovery_never_bypasses_the_byte_limit(self):
        self.fill_gap(64)
        with self.assertRaisesRegex(HlsLimitExceeded, "memory"):
            self.upload("segment-000006.ts", b"video")

    def test_unrelated_segment_cannot_use_the_reserve(self):
        self.fill_gap(70)
        with self.assertRaisesRegex(ValueError, "reorder"):
            self.upload("segment-000013.ts", b"video")

    def test_late_playlist_can_supply_a_missing_prefix_without_rolling_back(self):
        for _ in range(3):
            before = self.publish(1.5)
        self.durations.extend([1.5] * 4)
        for index in range(3, 7):
            self.upload(f"segment-{index:06d}.ts", b"video")
        self.send_playlist(6)
        self.assertEqual(self.read_playlist(), before)
        for index in (3, 4, 5):
            self.send_playlist(index)
            self.check_window(self.read_playlist(), 3, (1.5,) * 4)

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

    def test_duration_error_reports_actual_and_fixed_target(self):
        self.buffer = HlsBuffer(3, target_seconds=4)
        self.publish(2)
        with self.assertRaisesRegex(ValueError, "5.000 s.*4 s.*keyframe"):
            self.publish(5)
