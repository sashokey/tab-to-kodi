import json
from collections import OrderedDict
from pathlib import Path
from tempfile import NamedTemporaryFile
from threading import Lock
from urllib.parse import urlsplit

from capture_limits import NUMBER_RULES, valid_number
from kodi import local_kodi_host


DEFAULT_PATH = Path.home() / "Library" / "Application Support" / "Tab to Kodi" / "settings.json"
MAX_EDITORS = 128


def valid_preference(name, value):
    if name in NUMBER_RULES:
        return valid_number(name, value)
    if name in ("send-audio", "mute-local", "match-kodi-display"):
        return isinstance(value, bool)
    if not isinstance(value, str):
        return False
    if name == "source":
        return value in ("existing", "new")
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
        return {key: value for key, value in saved.items() if valid_preference(key, value)}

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
