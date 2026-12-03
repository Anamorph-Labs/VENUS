"""RAPID: a frozen subject with pictures flipping behind it. Run with: python -m unittest discover -s tests

All offline: no cut-out model is needed; masks and frames are drawn here."""

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from alvenus import montage, rapid, read


class Windows(unittest.TestCase):
    def test_every_window_is_a_mask(self):
        for kind in rapid.WINDOWS:
            m = rapid.window(kind, 0.5, 90, 160)
            self.assertEqual(m.shape, (160, 90), kind)
            self.assertGreaterEqual(float(m.min()), 0.0)
            self.assertLessEqual(float(m.max()), 1.0)

    def test_windows_open_with_the_amount(self):
        for kind in ("strip", "slash", "rect", "circle", "boxes"):
            small = rapid.window(kind, 0.2, 90, 160).mean()
            big = rapid.window(kind, 0.9, 90, 160).mean()
            self.assertLess(small, big, kind)
        self.assertEqual(float(rapid.window("full", 0.1, 90, 160).mean()), 1.0)

    def test_circle_sits_on_the_anchor(self):
        m = rapid.window("circle", 0.15, 100, 100, anchor=(0.7, 0.3))
        ys, xs = np.nonzero(m > 0.5)
        self.assertAlmostEqual(xs.mean() / 100, 0.7, delta=0.03)
        self.assertAlmostEqual(ys.mean() / 100, 0.3, delta=0.03)

    def test_unknown_window_is_refused(self):
        with self.assertRaises(SystemExit):
            rapid.window("star", 0.5, 10, 10)

    def test_opening_grows_shrinks_holds(self):
        self.assertEqual(rapid.amount("grow", 0.0), 0.0)
        self.assertEqual(rapid.amount("grow", 1.0), 1.0)
        self.assertEqual(rapid.amount("shrink", 0.0), 1.0)
        self.assertAlmostEqual(rapid.amount("shrink", 1.0, lo=0.1), 0.1)
        self.assertEqual(rapid.amount("hold", 0.4), 1.0)
        self.assertLess(rapid.amount("grow", 0.25), 0.25)  # eased: slow at the start


class Subject(unittest.TestCase):
    def test_solid_mask_has_no_ghosts(self):
        m = np.zeros((40, 40), np.float32)
        m[10:30, 10:30] = 0.8  # a soft cut-out
        m[0:5, 0:5] = 0.2  # a faint ghost
        s = rapid.solid(m)
        self.assertGreater(float(s[20, 20]), 0.95)
        self.assertLess(float(s[2, 2]), 0.05)

    def test_point_lands_in_the_frame(self):
        self.assertEqual(rapid.to_frame((0.5, 0.5), (1920, 1080), 9 / 16), (0.5, 0.5))
        x, y = rapid.to_frame((0.5, 0.2), (1920, 1080), 9 / 16)
        self.assertAlmostEqual(x, 0.5)
        self.assertAlmostEqual(y, 0.2)
        # a wide clip turned on its side: its top edge becomes the right edge
        x, y = rapid.to_frame((0.5, 0.0), (1920, 1080), 9 / 16, turn=90)
        self.assertAlmostEqual(x, 1.0, delta=0.01)
        self.assertAlmostEqual(y, 0.5, delta=0.01)


class Into(unittest.TestCase):
    def setUp(self):
        self.prev = np.full((64, 36, 3), 30, np.uint8)
        self.frames = np.full((14, 64, 36, 3), 200, np.uint8)
        self.mask = np.zeros((64, 36), np.float32)
        self.mask[20:44, 10:26] = 1

    def test_every_change_keeps_the_shape(self):
        for kind in rapid.INTO:
            out = rapid.into(kind, self.prev, self.frames, self.mask, seed=3)
            self.assertEqual(out.shape, self.frames.shape, kind)
            np.testing.assert_array_equal(out[-1], self.frames[-1], kind)  # the shot itself by the end

    def test_cut_changes_nothing(self):
        np.testing.assert_array_equal(rapid.into("cut", self.prev, self.frames, None), self.frames)

    def test_outline_starts_white_on_the_old_shot(self):
        out = rapid.into("outline", self.prev, self.frames, self.mask)
        self.assertGreater(int(out[0][32, 18].mean()), 230)  # inside the outline: white
        self.assertEqual(int(out[0][2, 2].mean()), 30)  # outside: still the shot before

    def test_unknown_change_is_refused(self):
        with self.assertRaises(SystemExit):
            rapid.into("melt", self.prev, self.frames, None)


class Plan(unittest.TestCase):
    def test_into_and_turn_survive_the_plan_file(self):
        sh = montage.Shot(clip="a.mp4", start=1.0, length=2.0, fx=["rapid"], fxo={"window": "slash"}, into="outline", turn=90)
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "reel.montage.json"
            montage.save_plan(p, [sh], {"music": "song.mp3", "fps": 30})
            shots, _ = montage.load_plan(p)
            self.assertEqual(shots[0].into, "outline")
            self.assertEqual(shots[0].turn, 90)
            self.assertEqual(json.loads(p.read_text())["shots"][0]["fxo"]["window"], "slash")

    def test_a_turned_shot_is_turned(self):
        sh = montage.Shot(clip="a.mp4", start=0, length=1.0, turn=90)
        vf = montage._shot_filter(sh, (1920, 1080), 1080, 1920, 30, "natural", None)
        self.assertIn("transpose=1", vf)
        sh.turn = 0
        self.assertNotIn("transpose", montage._shot_filter(sh, (1920, 1080), 1080, 1920, 30, "natural", None))

    def test_poses_line_up_face_on_face(self):
        a = montage.Shot(clip="a.jpg", start=0, length=1, fx=["rapid"])
        b = montage.Shot(clip="b.jpg", start=0, length=1, fx=["rapid"])
        looked = [(1.0, "a.jpg", 0, (0.45, 0.45), None), (1.0, "b.jpg", 0, (0.55, 0.55), None)]
        rapid._line_up([a, b], looked)
        self.assertIsNone(a.frame)
        z, x0, y0 = b.frame
        self.assertGreater(z, 1.0)
        # b's head, after the reframe, sits where a's was
        self.assertAlmostEqual(0.55 * z - x0, 0.45, delta=0.02)
        self.assertAlmostEqual(0.55 * z - y0, 0.45, delta=0.02)

    def test_a_far_face_moves_closer_without_a_huge_zoom(self):
        a = montage.Shot(clip="a.jpg", start=0, length=1, fx=["rapid"])
        b = montage.Shot(clip="b.jpg", start=0, length=1, fx=["rapid"])
        rapid._line_up([a, b], [(1.0, "a.jpg", 0, (0.3, 0.3), None), (1.0, "b.jpg", 0, (0.6, 0.6), None)])
        z, x0, _ = b.frame
        self.assertLessEqual(z, 1.35)
        self.assertLess(abs(0.6 * z - x0 - 0.3), 0.3)

    def test_the_deck_uses_every_window(self):
        used = {d["window"] for d in rapid.DECK}
        self.assertTrue({"strip", "slash", "full", "rect", "circle", "band"} <= used)

    def test_rapid_is_an_effect_and_a_preset(self):
        from alvenus import fx, presets

        self.assertIn("rapid", fx.EFFECTS)
        self.assertIn("rapid", fx.NEEDS_CUTOUT)
        self.assertTrue(presets.PRESETS["rapid"].get("rapid"))


class Reading(unittest.TestCase):
    def test_a_held_subject_is_counted(self):
        rng = np.random.default_rng(2)
        n, h, w = 24, 80, 48
        fr = np.zeros((n, h, w, 3), np.uint8)
        for k in range(n):
            pic = rng.integers(0, 255, (h // 8, w // 8, 3), dtype=np.uint8).repeat(8, 0).repeat(8, 1)
            fr[k] = pic if k % 2 == 0 or k == 0 else fr[k - 1]  # a new picture every 2 frames
            fr[k, 20:60, 14:34] = (200, 120, 90)  # the frozen subject
        held = read.held_of(fr)
        self.assertIsNotNone(held)
        self.assertGreaterEqual(held["changes"], 10)
        self.assertAlmostEqual(held["every_frames"], 2.0, delta=0.3)

    def test_an_ordinary_shot_is_not_held(self):
        fr = np.repeat(np.linspace(0, 255, 24).astype(np.uint8)[:, None, None, None], 1, 0) * np.ones((1, 40, 30, 3), np.uint8)
        self.assertIsNone(read.held_of(fr))


if __name__ == "__main__":
    unittest.main()
