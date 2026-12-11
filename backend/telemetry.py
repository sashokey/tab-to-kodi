import json
import shutil
import statistics
import subprocess
import threading
from collections import Counter


def bitrate(byte_count, seconds):
    return round(byte_count * 8 / seconds / 1_000_000, 3) if seconds else None


def probe_records(report, key):
    rows = report.get(key, [])
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise ValueError(f"Invalid ffprobe {key}.")
    return rows


def packet_stats(report, seconds, total_bytes, warnings):
    if not isinstance(report, dict):
        raise ValueError("Invalid ffprobe report.")
    packets = probe_records(report, "packets")
    video = [packet for packet in packets if packet["codec_type"] == "video"]
    audio = [packet for packet in packets if packet["codec_type"] == "audio"]
    streams = {stream["codec_type"]: stream for stream in probe_records(report, "streams")}
    video_bytes = sum(int(packet["size"]) for packet in video)
    audio_bytes = sum(int(packet["size"]) for packet in audio)
    pts = sorted(float(packet["pts_time"]) for packet in video if packet.get("pts_time") not in (None, "N/A"))
    gaps = [b - a for a, b in zip(pts, pts[1:]) if b > a]
    cadence = statistics.median(gaps) if gaps else 0
    return {
        "sampleSeconds": round(seconds, 3),
        "video": streams.get("video"),
        "audio": streams.get("audio"),
        "videoMbps": bitrate(video_bytes, seconds),
        "audioMbps": bitrate(audio_bytes, seconds),
        "overheadMbps": bitrate(max(0, total_bytes - video_bytes - audio_bytes), seconds),
        "videoFrames": len(video),
        "keyFrames": sum("K" in packet.get("flags", "") for packet in video),
        "audioPackets": len(audio),
        "measuredFps": round(len(video) / seconds, 2),
        "maxVideoGapMs": round(max(gaps) * 1000, 1) if gaps else None,
        "longVideoGaps": sum(gap > cadence * 1.8 for gap in gaps) if len(gaps) > 2 else None,
        "corruptPackets": sum("C" in packet.get("flags", "") for packet in packets),
        "demuxWarnings": warnings,
    }


class Telemetry:
    def __init__(self):
        self._ffprobe = shutil.which("ffprobe")
        self._work = threading.Condition()
        self._worker = None
        self._closed = False
        self._pending = None
        self._requested = None
        self._counts_lock = threading.Lock()
        self._counts = Counter(ingestedChunks=0, ingestedBytes=0, uploadErrors=0,
                               segmentsServed=0, bytesServed=0, missingSegments=0,
                               interruptedSegments=0)
        self._last_segment = None
        self._last_sample = None

    def record(self, **counts):
        with self._counts_lock:
            self._counts.update(counts)

    def transfer(self):
        with self._counts_lock:
            return dict(self._counts)

    def summary(self, segments, duration):
        byte_count = sum(segment.size for segment in segments)
        return {
            "bufferSeconds": round(duration, 1),
            "averageMbps": bitrate(byte_count, duration),
            "peakSegmentMbps": max((bitrate(segment.size, segment.seconds) for segment in segments), default=None),
            "segmentCount": len(segments),
            "latest": self.latest(segments),
            "transfer": self.transfer(),
        }

    def schedule(self, segment, hls):
        with self._work:
            if self._closed or self._ffprobe is None or self._requested == segment:
                return
            self._requested = segment
            self._pending = (segment, hls)
            if self._worker is None:
                self._worker = threading.Thread(target=self._measure, daemon=True)
                self._worker.start()
            self._work.notify()

    def latest(self, segments):
        with self._work:
            return self._last_sample if self._last_segment in segments else None

    def _measure(self):
        while True:
            with self._work:
                self._work.wait_for(lambda: self._closed or self._pending is not None)
                if self._closed:
                    return
                segment, hls = self._pending
                self._pending = None
            sample = self._inspect_cached(hls, segment)
            with self._work:
                self._last_segment = segment
                self._last_sample = sample

    def _inspect_cached(self, hls, segment):
        try:
            with hls.read(segment.name) as data:
                return self._inspect(segment, data)
        except FileNotFoundError:
            return None

    def close(self):
        with self._work:
            self._closed = True
            self._pending = None
            self._work.notify()
        if self._worker is not None:
            self._worker.join()

    def _inspect(self, segment, data):
        try:
            result = subprocess.run(
                [self._ffprobe, "-v", "warning", "-f", "mpegts", "-show_entries",
                 "stream=codec_name,codec_type,width,height,profile,pix_fmt,channels,channel_layout,sample_rate"
                 ":packet=codec_type,size,pts_time,flags",
                 "-of", "json=compact=1", "pipe:0"],
                input=data, capture_output=True, check=True, timeout=2,
            )
            report = json.loads(result.stdout)
            sample = packet_stats(report, segment.seconds, segment.size, len(result.stderr.splitlines()))
        except (OSError, ValueError, KeyError, TypeError, OverflowError, subprocess.SubprocessError):
            return None
        return {"segment": segment.name, **sample}
