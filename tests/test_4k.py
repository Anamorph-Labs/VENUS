"""True 4K: drawn at 4K, laid out exactly as at 1080p, encoded with room for the detail."""

import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from alvenus import cli, media, plan, story


def _frame(p: Path, t: float, w: int, h: int) -> np.ndarray:
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-ss", f"{t:.3f}", "-i", str(p), "-frames:v", "1",
                          "-vf", f"scale={w}:{h}:flags=area", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                         capture_output=True, check=True).stdout
    return np.frombuffer(raw, np.uint8).reshape(h, w, 3).astype(np.int16)


class Sizes(unittest.TestCase):
    def test_4k_doubles_every_shape(self):
        self.assertEqual(cli.size_of("16:9"), "1920x1080")
        self.assertEqual(cli.size_of("16:9", "4k"), "3840x2160")
        self.assertEqual(cli.size_of("9:16", "4K"), "2160x3840")
        self.assertEqual(cli.size_of("4:5", "4k"), "2160x2700")
        self.assertEqual(cli.size_of("1:1", "1080"), "1080x1080")
        with self.assertRaises(SystemExit):
            cli.size_of("16:9", "8k")

    def test_drafts_stay_small(self):
        was = media.DRAFT
        media.DRAFT = True
        try:
            self.assertEqual(cli.size_of("16:9", "4k"), "1920x1080")
        finally:
            media.DRAFT = was

    def test_4k_encode_has_room_for_the_detail(self):
        hd, uhd = media.deliver(1920, 1080), media.deliver(3840, 2160)
        self.assertEqual(hd[hd.index("-maxrate") + 1], "14M")
        self.assertEqual(uhd[uhd.index("-maxrate") + 1], "45M")
        self.assertTrue(media.is_4k(2160, 3840) and not media.is_4k(1920, 1080))

    def test_commands_take_a_resolution_and_plans_keep_it(self):
        import sys

        for cmd in ("cut", "montage", "make", "blend"):
            out = subprocess.run([sys.executable, "-m", "alvenus", cmd, "-h"], capture_output=True, text=True).stdout
            self.assertIn("--resolution {1080,4k}", out, cmd)
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "x.plan.json"
            f.write_text('{"script": "s.txt", "takes": ["t.mp4"], "out": "x.mp4", "aspect": "16:9", "resolution": "4k"}')
            self.assertEqual(plan.load(f)["resolution"], "4k")

    def test_smaller_pictures_are_named(self):
        with tempfile.TemporaryDirectory() as d:
            small, big = Path(d) / "small.png", Path(d) / "big.png"
            Image.new("RGB", (1920, 1080)).save(small)
            Image.new("RGB", (3840, 2160)).save(big)
            got = media.below_frame([str(small), str(big), "icon:sun", None], 3840, 2160)
            self.assertEqual(len(got), 1)
            self.assertIn("small.png", got[0])


class SameLayout(unittest.TestCase):
    """Drawn at twice the size, then shrunk back, a video must look the same: every
    word, line, shadow and blur is measured from the frame, not fixed in pixels.
    (The same rule that makes 4K match 1080p, checked small so it runs quickly.)"""

    def test_twice_the_size_looks_the_same(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            pic = d / "p.png"
            yy, xx = np.mgrid[0:540, 0:960]
            Image.fromarray(np.stack([xx * 255 // 960, yy * 255 // 540, np.full_like(xx, 90)], -1).astype(np.uint8)).save(pic)
            sb = {"aspect": "16:9", "accent": "#2B4A78", "music": None, "end_card": None, "background": "grid",
                  "scenes": [{"type": "title", "text": "The night market", "seconds": 2},
                             {"type": "stat", "value": "500", "label": "stalls every night", "seconds": 2},
                             {"type": "image", "file": str(pic), "caption": "It opens late.", "seconds": 2}]}
            outs = {}
            for size in ("480x270", "960x540"):
                out = d / f"v{size}.mp4"
                story.build(story.load(d / "sb.json", {**sb, "scenes": [dict(x) for x in sb["scenes"]]}), out, size)
                outs[size] = out
            for t in (1.4, 3.4, 5.4):
                a, b = _frame(outs["480x270"], t, 480, 270), _frame(outs["960x540"], t, 480, 270)
                diff = np.abs(a - b).max(axis=2)
                self.assertLess(float((diff > 48).mean()), 0.01, f"layout differs at {t} s")


if __name__ == "__main__":
    unittest.main()
