import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class WebAssetsTest(unittest.TestCase):
    def test_browser_and_test_sources_use_typescript(self):
        sources = ("backend", "frontend", "tests")
        javascript = [
            str(path.relative_to(ROOT))
            for folder in sources
            for path in (ROOT / folder).rglob("*")
            if path.suffix in {".js", ".cjs", ".mjs", ".jsx"}
        ]
        self.assertEqual(javascript, [])
        self.assertTrue((ROOT / "frontend" / "app.ts").is_file())
        self.assertTrue((ROOT / "tests" / "test_controls.ts").is_file())

    def test_page_declares_favicon(self):
        page = (ROOT / "backend" / "index.html").read_text()
        self.assertIn('rel="icon" href="/favicon.png"', page)

    def test_dashboard_groups_contain_only_live_stream_statistics(self):
        page = (ROOT / "backend" / "index.html").read_text()
        groups = re.findall(r'<h2>([^<]+)</h2>\s*<dl class="stats">(.*?)</dl>', page, re.S)
        self.assertEqual({title: re.findall(r"<dt>(.*?)</dt>", body) for title, body in groups}, {
            "Chrome capture": ["Captured video", "Captured audio", "Local audio", "Queued upload",
                               "Accepted upload", "Upload errors"],
            "HLS stream": ["HLS average", "Playlist window", "Latest segment", "Last update",
                           "Segments sent to Kodi", "Missing / interrupted"],
            "Kodi playback": ["State", "Position / cache", "Video", "Audio"],
        })
        self.assertNotIn("HLS frame rate", page)

    def test_new_window_url_is_optional_and_accepts_a_hostname(self):
        page = (ROOT / "backend" / "index.html").read_text()
        url_input = re.search(r'<input\b[^>]*\bid="window-url"[^>]*>', page)
        self.assertIsNotNone(url_input)
        self.assertNotRegex(url_input.group(), r'\brequired\b|\btype="url"')

    def test_new_window_has_no_separate_resolution_selector(self):
        page = (ROOT / "backend" / "index.html").read_text()
        self.assertNotIn('id="window-resolution"', page)


if __name__ == "__main__":
    unittest.main()
