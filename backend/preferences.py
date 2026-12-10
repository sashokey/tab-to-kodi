import json
from collections import OrderedDict
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from urllib.parse import urlsplit

from kodi import local_kodi_host


DEFAULT_PATH = Path.home() / "Library" / "Application Support" / "Tab to Kodi" / "settings.json"
INTEGER_RANGES = {
    "max-width": (320, 1920), "max-height": (180, 1080),
    "audio-kbps": (32, 320), "kodi-port": (1, 65535), "keyframe-ms": (500, 6000),
    "chunk-ms": (250, 1000), "playlist-size": (3, 20),
}
NUMBER_RANGES = {"fps": (1, 60), "video-mbps": (1, 100), "segment-seconds": (1, 10), "start-buffer": (1, 200)}
MAX_EDITORS = 128


def valid_preference(name, value):
    if name in INTEGER_RANGES:
        low, high = INTEGER_RANGES[name]
        return type(value) is int and low <= value <= high
    if name in NUMBER_RANGES:
        low, high = NUMBER_RANGES[name]
        return type(value) in (int, float) and low <= value <= high
    if name in ("send-audio", "mute-local", "match-kodi-display"):
        return isinstance(value, bool)
    if not isinstance(value, str):
        return False
    if name == "source":
        return value in ("existing", "new")
    if name == "window-resolution":
        return value in ("1920x1080", "1600x900", "1280x720")
    try:
        if name == "kodi-host":
            local_kodi_host(value)
            return True
        if name == "window-url" and len(value) <= 2048:
            url = urlsplit(value)
            return not value or (url.scheme in ("http", "https") and bool(url.hostname))
    except ValueError:
        return False
    return False


class Preferences:
    def __init__(self, path):
        self.path = path
        self._lock = Lock()
        self._revisions = OrderedDict()

    def read(self):
        try:
            saved = json.loads(self.path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except ValueError as error:
            raise OSError("Invalid saved preferences.") from error
        if not isinstance(saved, dict):
            raise OSError("Invalid saved preferences.")
        return saved

    def update(self, editor, revision, changes):
        if not isinstance(editor, str) or len(editor) != 36 or type(revision) is not int or not 1 <= revision < 2**53:
            raise ValueError("Invalid edit revision.")
        if not isinstance(changes, dict) or not changes or not all(valid_preference(name, value) for name, value in changes.items()):
            raise ValueError("Invalid preferences.")
        with self._lock:
            revisions = self._revisions.get(editor, {})
            changes = {name: value for name, value in changes.items() if revision > revisions.get(name, 0)}
            if not changes:
                return
            saved = self.read()
            if any(saved.get(name) != value for name, value in changes.items()):
                self._write({**saved, **changes})
            self._revisions[editor] = {**revisions, **dict.fromkeys(changes, revision)}
            self._revisions.move_to_end(editor)
            if len(self._revisions) > MAX_EDITORS:
                self._revisions.popitem(last=False)

    def _write(self, saved):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = NamedTemporaryFile(dir=self.path.parent, mode="w", encoding="utf-8", delete=False)
        path = Path(temporary.name)
        try:
            with temporary:
                json.dump(saved, temporary)
            path.replace(self.path)
        finally:
            path.unlink(missing_ok=True)
