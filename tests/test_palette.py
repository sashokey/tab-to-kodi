import re
import unittest
from pathlib import Path

PAGE = Path(__file__).resolve().parents[1] / "backend" / "index.html"
STYLE = PAGE.read_text().split("<style>", 1)[1].split("</style>", 1)[0]


def luminance(gray):
    value = int(gray[:2], 16) / 255
    return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4


class PaletteTest(unittest.TestCase):
    def test_explicit_colors_have_equal_red_green_and_blue_channels(self):
        colors = re.findall(r"#([0-9a-f]{6})\b", STYLE, re.IGNORECASE)
        self.assertTrue(colors)
        chromatic = {color for color in colors if len({color[0:2], color[2:4], color[4:6]}) != 1}
        self.assertEqual(chromatic, set())

    def test_text_and_focus_have_contrast(self):
        colors = dict(re.findall(r"(--[a-z-]+):\s*#([0-9a-f]{6});", STYLE))
        combinations = (
            ("--text", "--page", 4.5),
            ("--text", "--surface", 4.5),
            ("--text", "--control", 4.5),
            ("--muted", "--surface", 4.5),
            ("--label", "--surface", 4.5),
            ("--on-accent", "--accent", 4.5),
            ("--accent", "--surface", 3.0),
        )
        for first, second, minimum in combinations:
            with self.subTest(first=first, second=second):
                dark, light = sorted((luminance(colors[first]), luminance(colors[second])))
                self.assertGreaterEqual((light + 0.05) / (dark + 0.05), minimum)


if __name__ == "__main__":
    unittest.main()
