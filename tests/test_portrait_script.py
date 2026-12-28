"""Tests for scripts/image_to_portrait.py (offline photo -> compact portrait grid).

Uses only a synthetic Pillow-generated image, so no real photo is needed.
Skipped automatically if Pillow is not installed.
"""
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "image_to_portrait.py"

try:
    from PIL import Image, ImageDraw  # noqa: F401
    HAS_PIL = True
except Exception:
    HAS_PIL = False


def parse_payload(js_text: str) -> dict:
    marker = "window.PORTRAIT_DATA = "
    start = js_text.index(marker) + len(marker)
    body = js_text[start:].strip()
    if body.endswith(";"):
        body = body[:-1]
    return json.loads(body)


@unittest.skipUnless(HAS_PIL, "Pillow is required for scripts/image_to_portrait.py")
class ImageToPortraitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.photo = self.dir / "local_photo.jpg"
        # Synthetic grayscale portrait-like image: bright oval face on dark background + bright shoulders.
        img = Image.new("L", (150, 200), 40)
        d = ImageDraw.Draw(img)
        d.ellipse((30, 25, 120, 135), fill=205)
        d.ellipse((48, 62, 70, 76), fill=30)   # eye
        d.ellipse((82, 64, 104, 78), fill=30)  # eye
        d.rectangle((0, 165, 150, 200), fill=250)  # shoulders / shirt
        img.save(self.photo)

    def tearDown(self):
        self.tmp.cleanup()

    def test_generates_compact_grid_and_lines(self):
        out = self.dir / "portrait_data.js"
        res = subprocess.run(
            [sys.executable, str(SCRIPT), str(self.photo), "--out", str(out), "--cols", "24", "--rows", "32"],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertTrue(out.is_file())
        text = out.read_text(encoding="utf-8")
        self.assertIn("window.PORTRAIT_DATA = ", text)
        data = parse_payload(text)
        cells = 24 * 32
        self.assertEqual(data["cols"], 24)
        self.assertEqual(data["rows"], 32)
        self.assertAlmostEqual(data["aspect"], 150 / 200, places=3)
        self.assertEqual(len(data["vals"]), cells * 2)
        self.assertEqual(len(data["glyphs"]), cells)
        self.assertEqual(len(data["lines"]["top"]), 24)
        self.assertEqual(len(data["lines"]["bottom"]), 24)
        ramp = data["ramp"]
        visible = 0
        for i in range(cells):
            for ch in data["vals"][i * 2:i * 2 + 2]:
                self.assertIn(ch, "0123456789abcdefghijklmnopqrstuvwxyz")
            g = data["glyphs"][i]
            self.assertTrue(g == " " or g in ramp, f"unexpected glyph {g!r}")
            if g != " ":
                visible += 1
        self.assertGreater(visible, cells // 3, "synthetic portrait should produce a visible letter grid")
        # Image bytes must never be embedded into the generated data file.
        self.assertLess(len(text.encode("utf-8")), 20000)

    def test_crop_and_default_lines(self):
        out = self.dir / "cropped.js"
        res = subprocess.run(
            [sys.executable, str(SCRIPT), str(self.photo), "--out", str(out), "--cols", "16", "--rows", "20", "--crop", "25,25,125,165"],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        self.assertEqual(res.returncode, 0, res.stderr)
        data = parse_payload(out.read_text(encoding="utf-8"))
        self.assertEqual((data["cols"], data["rows"]), (16, 20))
        self.assertAlmostEqual(data["aspect"], 100 / 140, places=3)

    def test_missing_photo_fails_cleanly(self):
        res = subprocess.run(
            [sys.executable, str(SCRIPT), str(self.dir / "nope.jpg"), "--out", str(self.dir / "x.js")],
            cwd=str(ROOT), capture_output=True, text=True, encoding="utf-8", errors="replace",
        )
        self.assertEqual(res.returncode, 2)
        self.assertIn("фото не найдено", res.stderr)
        self.assertFalse((self.dir / "x.js").exists())


if __name__ == "__main__":
    unittest.main()
