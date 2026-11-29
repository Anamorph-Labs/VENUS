import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from alvenus import grow, motion

W, H, FPS = 192, 108, 10


class Grow(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.bg = self.dir / "table.png"
        Image.new("RGB", (W, H), (150, 110, 70)).save(self.bg)
        self.nxt = self.dir / "next.png"
        Image.new("RGB", (W, H), (20, 60, 200)).save(self.nxt)

    def test_box_on_a_pinned_panel_follows_the_panel(self):
        sc = {"type": "image", "file": str(self.bg), "pin": {"file": str(self.nxt), "corners": [[0.2, 0.2], [0.8, 0.2], [0.8, 0.8], [0.2, 0.8]]},
              "grow": {"pin": 0, "box": [0, 0, 1, 1]}}
        q, shape = grow.quad(sc, W, H)
        self.assertAlmostEqual(q[0][0], 0.2 * W, places=3)
        self.assertAlmostEqual(q[2][1], 0.8 * H, places=3)
        self.assertAlmostEqual(shape, W / H, places=3)
        end = grow._target(q, shape, W, H)
        for x, y in end:
            self.assertTrue(0.2 * W - 1 <= x <= 0.8 * W + 1 and 0.2 * H - 1 <= y <= 0.8 * H + 1)

    def test_only_where_asked_and_checked(self):
        self.assertFalse(grow.has_grow({"type": "image"}))
        self.assertEqual(grow.problems({"type": "image"}, 0, False), [])
        self.assertTrue(grow.problems({"grow": {"box": [0, 0, 1]}}, 0, False))
        self.assertTrue(any("after it" in p for p in grow.problems({"grow": {}}, 0, True)))
        scenes = [{"type": "image", "file": "a.png", "grow": {}}, {"type": "image", "file": "b.png", "from": 2}]
        grow.link(scenes)
        self.assertEqual(scenes[0]["_grow_to"], ["b.png", 2.0])
        self.assertEqual(scenes[1]["transition"], "cut")

    def test_ends_on_the_next_shot(self):
        out = self.dir / "s.mp4"
        wr = motion.Writer(out, W, H, FPS)
        for f in motion.frames_of(str(self.bg), W, H, FPS, 0, 2.0):
            wr.put(f)
        wr.close()
        sc = {"type": "image", "file": str(self.bg), "grow": {"box": [0.3, 0.3, 0.4, 0.4], "at": 0.8},
              "_grow_to": [str(self.nxt), 0]}
        grow.apply(out, sc, 2.0, W, H, FPS)
        f = list(motion.frames_of(str(out), W, H, FPS, 0, 2.0))
        self.assertLess(np.abs(f[0].astype(int) - [150, 110, 70]).mean(), 12)  # before: the table
        self.assertLess(np.abs(f[-1].astype(int) - [20, 60, 200]).mean(), 15)  # by the cut: the next shot


if __name__ == "__main__":
    unittest.main()
