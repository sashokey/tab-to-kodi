import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from kodi import Kodi
from pipeline import Buffering, HlsSettings, Stream


class StreamStatusTest(unittest.TestCase):
    def setUp(self):
        with patch("subprocess.Popen") as launch:
            launch.return_value.poll.return_value = None
            self.stream = Stream("ffmpeg", HlsSettings.from_request({}), Kodi("127.0.0.1", 9090), 8090)
        self.addCleanup(self.stream.close)

    def publish(self, last):
        for number in range(last + 1):
            self.stream.hls.receive(f"segment-{number:06d}.ts", lambda reserve: b"media")
        lines = ["#EXTM3U", "#EXT-X-TARGETDURATION:2", "#EXT-X-MEDIA-SEQUENCE:0"]
        for number in range(last + 1):
            lines.extend(["#EXTINF:2,", f"segment-{number:06d}.ts"])
        self.stream.hls.receive("tab.m3u8", lambda reserve: "\n".join(lines).encode())

    @patch("time.monotonic")
    def test_only_a_new_publication_refreshes_playback_readiness(self, clock):
        clock.return_value = 0
        self.assertIsNone(self.stream.status()["latest"])
        self.publish(2)
        clock.return_value = 6
        self.publish(2)
        self.assertTrue(self.stream.status()["ready"])
        clock.return_value = 6.001
        self.assertFalse(self.stream.status()["ready"])
        with self.assertRaises(Buffering):
            self.stream.play()
        self.publish(3)
        self.assertTrue(self.stream.has_start_buffer())
        self.assertEqual(self.stream.status()["latest"]["ageSeconds"], 0)

    @patch("time.monotonic")
    def test_status_tracks_complete_media_without_an_analyzer(self, clock):
        clock.return_value = 12
        with patch("threading.Thread") as thread, patch("subprocess.run") as command:
            self.publish(2)
            self.stream.hls.receive("segment-000003.ts", lambda reserve: b"future")
            self.stream.telemetry.record(ingestedChunks=2, segmentsServed=1)
            clock.return_value = 13.25
            status = self.stream.status()
            thread.assert_not_called()
            command.assert_not_called()
        self.assertEqual(status["latest"], {"segment": "segment-000002.ts", "sampleSeconds": 2, "ageSeconds": 1.25})
        self.assertEqual(status["segmentCount"], 3)
        self.assertEqual(status["bufferSeconds"], 6)
        self.assertEqual(status["targetSeconds"], 4)
        self.assertEqual(status["transfer"]["ingestedChunks"], 2)
        self.assertEqual(status["transfer"]["segmentsServed"], 1)

    def test_average_bitrate_uses_published_bytes_and_duration_only(self):
        self.stream.hls.receive("segment-000000.ts", lambda reserve: bytes(1_000_000))
        playlist = b"#EXTM3U\n#EXTINF:2,\nsegment-000000.ts\n"
        self.stream.hls.receive("tab.m3u8", lambda reserve: playlist)
        self.stream.hls.receive("segment-000001.ts", lambda reserve: bytes(2_000_000))
        self.assertEqual(self.stream.status()["averageMbps"], 4)

    def test_a_higher_first_target_must_fit_even_if_the_playlist_arrives_first(self):
        playlist = b"#EXTM3U\n#EXT-X-TARGETDURATION:6\n#EXTINF:6,\nsegment-000000.ts\n"
        for order in ("media", "playlist"):
            with self.subTest(first=order), patch("subprocess.Popen") as launch:
                launch.return_value.poll.return_value = None
                settings = HlsSettings.from_request({"videoBitsPerSecond": 100000000,
                                                     "playlistSize": 3, "startBufferSeconds": 5})
                stream = Stream("ffmpeg", settings, Kodi("127.0.0.1", 9090), 8090)
                self.addCleanup(stream.close)
                parts = [("segment-000000.ts", b"video"), ("tab.m3u8", playlist)]
                if order == "playlist":
                    parts.reverse()
                with self.assertRaisesRegex(ValueError, "6 s.*memory"):
                    for name, body in parts:
                        stream.hls.receive(name, lambda reserve: body)
                state = stream.status()
                self.assertIn("640 MiB", state["error"])
                self.assertIsNone(state["latest"])
                self.assertFalse(state["ready"])
                with self.assertRaises(ValueError) as later:
                    stream.upload(b"late")
                self.assertEqual(str(later.exception), state["error"])

    def test_affordable_first_target_is_reported_by_the_live_window(self):
        self.stream.hls.receive("segment-000000.ts", lambda reserve: b"media")
        self.stream.hls.receive("tab.m3u8", lambda reserve: b"#EXTM3U\n#EXT-X-TARGETDURATION:5\n#EXTINF:5,\nsegment-000000.ts\n")
        self.assertEqual(self.stream.status()["targetSeconds"], 5)
