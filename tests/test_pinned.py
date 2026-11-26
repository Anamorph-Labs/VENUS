import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from alvenus import motion, pinned

W, H, FPS = 192, 108, 10


class Pinned(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.bg = self.dir / "table.png"
        Image.new("RGB", (192, 108), (150, 110, 70)).save(self.bg)
        self.panel = self.dir / "panel.png"
        Image.new("RGB", (160, 90), (250, 250, 250)).save(self.panel)

    def test_tilted_back_the_far_edge_is_narrower(self):
        c = pinned.corners({"x": 0.5, "y": 0.5, "w": 0.6, "tilt": 45}, W, H, 16 / 9)
        top, bottom = c[1][0] - c[0][0], c[2][0] - c[3][0]
        self.assertLess(top, bottom)
        self.assertLess(c[0][1], c[3][1])
        flat = pinned.corners({"x": 0.5, "y": 0.5, "w": 0.6}, W, H, 16 / 9)
        self.assertAlmostEqual(flat[1][0] - flat[0][0], 0.6 * W, places=3)
        exact = pinned.corners({"corners": [[0, 0], [1, 0], [1, 1], [0, 1]]}, W, H, 1)
        self.assertEqual(exact[2], (W, H))

    def test_panel_lands_on_the_shot_after_its_time(self):
        out = self.dir / "s.mp4"
        sc = {"type": "image", "file": str(self.bg), "pin": [{"file": str(self.panel), "w": 0.5, "tilt": 30, "at": 0.5}]}
        w = motion.Writer(out, W, H, FPS)
        for f in motion.frames_of(str(self.bg), W, H, FPS, 0, 1.5):
            w.put(f)
        w.close()
        pinned.apply(out, sc, 1.5, W, H, FPS)
        f = list(motion.frames_of(str(out), W, H, FPS, 0, 1.5))
        self.assertLess(abs(int(f[0][54, 96].mean()) - 110), 15)  # not there yet: the table
        self.assertGreater(f[-1][54, 96].mean(), 190)  # then the light panel lies on it
        self.assertLess(abs(int(f[-1][5, 5].mean()) - 110), 15)  # the table around it is untouched

    def test_problems(self):
        self.assertEqual(pinned.problems({"type": "image", "pin": {"file": "a.png"}}, 0), [])
        self.assertIn("needs", " ".join(pinned.problems({"type": "image", "pin": {"x": 0.5}}, 0)))
        self.assertIn("corners", " ".join(pinned.problems({"type": "image", "pin": {"file": "a", "corners": [[0, 0]]}}, 0)))
        self.assertIn("clip or image", " ".join(pinned.problems({"type": "stat", "pin": {"file": "a"}}, 0)))
        self.assertTrue(pinned.has_pin({"pin": "a.png"}))


if __name__ == "__main__":
    unittest.main()
