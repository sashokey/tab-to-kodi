from collections import Counter
from threading import Lock


class Telemetry:
    def __init__(self):
        self._lock = Lock()
        self._counts = Counter(ingestedChunks=0, ingestedBytes=0, uploadErrors=0,
                               segmentsServed=0, bytesServed=0, missingSegments=0,
                               interruptedSegments=0)

    def record(self, **counts):
        with self._lock:
            self._counts.update(counts)

    def transfer(self):
        with self._lock:
            return dict(self._counts)

    def summary(self, window):
        segments = window.segments
        duration = window.seconds
        byte_count = sum(segment.size for segment in segments)
        latest = None
        if segments:
            latest = {
                "segment": segments[-1].name,
                "sampleSeconds": segments[-1].seconds,
                "ageSeconds": round(window.age_seconds, 3),
            }
        return {
            "bufferSeconds": round(duration, 1),
            "averageMbps": round(byte_count * 8 / duration / 1_000_000, 3) if duration else None,
            "segmentCount": len(segments),
            "targetSeconds": window.target_seconds,
            "latest": latest,
            "transfer": self.transfer(),
        }
