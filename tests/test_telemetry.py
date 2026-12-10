import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))


class TelemetryTest(unittest.TestCase):
    def setUp(self):
        from telemetry import packet_stats
        self.packet_stats = packet_stats

    def test_video_audio_and_container_rates_use_the_same_interval(self):
        packets = [
            {"codec_type": "video", "size": "1000", "pts_time": "1.0", "flags": "K__"},
            {"codec_type": "video", "size": "2000", "pts_time": "1.05", "flags": "_C_"},
            {"codec_type": "video", "size": "1000", "pts_time": "1.016667"},
            {"codec_type": "audio", "size": "100", "pts_time": "1.0", "duration_time": ".02"},
            {"codec_type": "audio", "size": "100", "pts_time": "1.02", "duration_time": ".02"},
        ]
        status = self.packet_stats({"packets": packets, "streams": []}, 0.06, 4400, 0)
        self.assertEqual(status["videoFrames"], 3)
        self.assertEqual(status["measuredFps"], 50)
        self.assertEqual(status["videoMbps"], round(4000 * 8 / .06 / 1e6, 3))
        self.assertEqual(status["audioMbps"], round(200 * 8 / .06 / 1e6, 3))
        self.assertEqual(status["overheadMbps"], round(200 * 8 / .06 / 1e6, 3))
        self.assertAlmostEqual(status["maxVideoGapMs"], 33.3, delta=0.1)
        self.assertEqual(status["corruptPackets"], 1)


if __name__ == "__main__":
    unittest.main()
