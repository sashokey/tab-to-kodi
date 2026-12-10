import json
import shutil
import statistics
import subprocess
import threading
from collections import Counter


def bitrate(byte_count, seconds):
    return round(byte_count * 8 / seconds / 1_000_000, 3) if seconds else None


def packet_stats(report, seconds, total_bytes, warnings):
    packets = report.get("packets", [])
    video = [packet for packet in packets if packet["codec_type"] == "video"]
    audio = [packet for packet in packets if packet["codec_type"] == "audio"]
    streams = {stream["codec_type"]: stream for stream in report.get("streams", [])}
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
        self._probe_lock = threading.Lock()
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

    def sample(self, segment, data):
        if segment is None or self._ffprobe is None:
            return None
        with self._probe_lock:
            if self._last_segment != segment:
                self._last_sample = self._inspect(segment, data)
                self._last_segment = segment
            return self._last_sample

    def _inspect(self, segment, data):
        try:
            result = subprocess.run(
                [self._ffprobe, "-v", "warning", "-f", "mpegts", "-show_packets",
                 "-show_streams", "-show_entries",
                 "stream=codec_name,codec_type,width,height,profile,level,pix_fmt,channels,channel_layout,sample_rate"
                 ":stream_tags=:stream_disposition=:packet=codec_type,size,pts_time,flags",
                 "-of", "json", "pipe:0"],
                input=data, capture_output=True, check=True, timeout=2,
            )
            report = json.loads(result.stdout)
            sample = packet_stats(report, segment.seconds, segment.size, len(result.stderr.splitlines()))
        except (OSError, ValueError, subprocess.SubprocessError):
            return None
        return {"segment": segment.name, **sample}
