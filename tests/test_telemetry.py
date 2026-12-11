import json
import subprocess
import sys
import unittest
from concurrent.futures import ThreadPoolExecutor
from threading import Event
from types import SimpleNamespace
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))


class TelemetryTest(unittest.TestCase):
    def setUp(self):
        from telemetry import packet_stats
        self.packet_stats = packet_stats

    def test_window_summary_reports_rates_and_transfer_without_starting_ffmpeg(self):
        from hls import Segment
        from telemetry import Telemetry

        telemetry = Telemetry()
        telemetry.record(ingestedChunks=2)
        report = telemetry.summary([Segment("part.ts", 2, 1_000_000)], 2)
        self.assertEqual(report["segmentCount"], 1)
        self.assertEqual(report["averageMbps"], 4)
        self.assertEqual(report["peakSegmentMbps"], 4)
        self.assertEqual(report["transfer"]["ingestedChunks"], 2)
        self.assertIsNone(report["latest"])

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


class ProbeTest(unittest.TestCase):
    def test_probe_selects_only_required_fields(self):
        from hls import Segment
        from telemetry import Telemetry, packet_stats

        data = subprocess.check_output([
            "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=size=320x180:rate=10",
            "-f", "lavfi", "-i", "anullsrc=channel_layout=stereo:sample_rate=48000",
            "-t", "1", "-c:v", "libx264", "-threads:v", "1", "-c:a", "aac", "-f", "mpegts", "-",
        ], timeout=5)
        segment = Segment("segment-000000.ts", 1, len(data))
        reports = []
        run = subprocess.run

        def inspect(command, **options):
            result = run(command, **options)
            reports.append(result.stdout)
            return result

        with patch("telemetry.subprocess.run", side_effect=inspect):
            sample = Telemetry()._inspect(segment, data)
        verbose = [
            "ffprobe", "-v", "warning", "-f", "mpegts", "-show_packets", "-show_streams", "-show_entries",
            "stream=codec_name,codec_type,width,height,profile,pix_fmt,channels,channel_layout,sample_rate"
            ":stream_tags=:stream_disposition=:packet=codec_type,size,pts_time,flags",
            "-of", "json", "pipe:0",
        ]
        reference = run(verbose, input=data, capture_output=True, check=True, timeout=5)
        expected = packet_stats(json.loads(reference.stdout), 1, len(data), len(reference.stderr.splitlines()))
        self.assertEqual(sample, {"segment": segment.name, **expected})
        self.assertEqual(sample["videoFrames"], 10)
        self.assertGreater(sample["audioPackets"], 0)
        self.assertLess(len(reports[0]), len(reference.stdout))

    def test_malformed_stream_records_are_rejected_before_sampling(self):
        from telemetry import packet_stats
        for report in (None, [], {"streams": [None]}, {"packets": 3}):
            with self.subTest(report=report), self.assertRaises(ValueError):
                packet_stats(report, 1, 188, 0)

    def test_publication_starts_inspection_before_status_and_skips_superseded_work(self):
        from kodi import Kodi
        from pipeline import HlsSettings, Stream

        entered, release, completed = Event(), Event(), Event()
        inspected = []

        def inspect(*args, **kwargs):
            inspected.append(kwargs["input"])
            if len(inspected) == 1:
                entered.set()
                release.wait(3)
                return SimpleNamespace(stdout=b"null", stderr=b"")
            completed.set()
            return SimpleNamespace(stdout=b"{}", stderr=b"")

        with patch("subprocess.Popen") as process, patch("telemetry.shutil.which", return_value="ffprobe"), \
                patch("telemetry.subprocess.run", side_effect=inspect), ThreadPoolExecutor(1) as pool:
            process.return_value.poll.return_value = None
            stream = Stream("ffmpeg", HlsSettings(1, 3, 1), Kodi("127.0.0.1", 9090), 8090)

            def publish(index):
                name = f"segment-{index:06d}.ts"
                stream.hls.receive(name, lambda reserve: bytes([index]))
                playlist = f"#EXTM3U\n#EXTINF:1,\n{name}\n".encode()
                stream.hls.receive("tab.m3u8", lambda reserve: playlist)

            try:
                publish(1)
                self.assertTrue(entered.wait(1))
                result = pool.submit(stream.status)
                self.assertTrue(result.result(timeout=0.5)["ready"])
                for index in (2, 3):
                    publish(index)
                self.assertIsNone(stream.status()["latest"])
                release.set()
                self.assertTrue(completed.wait(1))
            finally:
                release.set()
                stream.close()
            self.assertEqual(inspected, [b"\x01", b"\x03"])

    def test_status_only_reads_the_last_result_if_the_buffer_has_no_publisher(self):
        from hls import HlsBuffer
        from kodi import Kodi
        from pipeline import HlsSettings, Stream

        with patch("subprocess.Popen") as process, patch("telemetry.shutil.which", return_value="ffprobe"), \
                patch("telemetry.threading.Thread") as worker:
            process.return_value.poll.return_value = None
            stream = Stream("ffmpeg", HlsSettings(1, 3, 1), Kodi("127.0.0.1", 9090), 8090)
            stream.hls = HlsBuffer(3)
            try:
                stream.hls.receive("segment-000001.ts", lambda reserve: b"media")
                stream.hls.receive("tab.m3u8", lambda reserve: b"#EXTM3U\n#EXTINF:1,\nsegment-000001.ts\n")
                self.assertIsNone(stream.status()["latest"])
                worker.assert_not_called()
            finally:
                stream.close()


if __name__ == "__main__":
    unittest.main()
