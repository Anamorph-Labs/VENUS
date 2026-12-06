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
        for kind in ("strip", "slash", "sweep", "rect", "circle", "boxes"):
            small = rapid.window(kind, 0.2, 90, 160).mean()
            big = rapid.window(kind, 0.9, 90, 160).mean()
            self.assertLess(small, big, kind)
            self.assertEqual(float(rapid.window(kind, 0.0, 90, 160).max()), 0.0, kind)
        self.assertEqual(float(rapid.window("full", 0.1, 90, 160).mean()), 1.0)

    def test_rotating_rect_grows_from_zero_to_full(self):
        self.assertEqual(float(rapid.window("rect", 0.0, 160, 90, angle=25).max()), 0.0)
        mid = rapid.window("rect", 0.4, 160, 90, angle=35)
        self.assertGreater(float(mid.mean()), 0.05)
        self.assertLess(float(mid.mean()), 0.95)
        self.assertEqual(float(rapid.window("rect", 1.0, 160, 90, angle=45).min()), 1.0)

    def test_circle_closes_at_exact_frame_centre(self):
        self.assertEqual(rapid._parse_anchor("center", np.zeros((10, 10)), "circle"), (0.5, 0.5))
        m_full = rapid.window("circle", 1.0, 160, 90, anchor=(0.5, 0.5))
        self.assertEqual(float(m_full.min()), 1.0)
        m_small = rapid.window("circle", 0.15, 160, 90, anchor=(0.5, 0.5))
        ys, xs = np.nonzero(m_small > 0.5)
        self.assertAlmostEqual(xs.mean() / 160, 0.5, delta=0.02)
        self.assertAlmostEqual(ys.mean() / 90, 0.5, delta=0.02)
        self.assertEqual(float(rapid.window("circle", 0.0, 160, 90, anchor=(0.5, 0.5)).max()), 0.0)

    def test_sweep_travels_across_and_fills_frame(self):
        self.assertEqual(float(rapid.window("sweep", 0.0, 160, 90).max()), 0.0)
        early = rapid.window("sweep", 0.15, 160, 90, angle=62)
        late = rapid.window("sweep", 0.65, 160, 90, angle=62)
        self.assertLess(float(early.mean()), float(late.mean()))
        _, xs_e = np.nonzero(early > 0.5)
        _, xs_l = np.nonzero(late > 0.5)
        self.assertNotAlmostEqual(float(xs_e.mean()), float(xs_l.mean()), delta=5.0)
        self.assertEqual(float(rapid.window("sweep", 1.0, 160, 90, angle=62).min()), 1.0)

    def test_sliding_band_moves_across_frame(self):
        a0 = rapid.window("band", 0.0, 160, 90, angle=0, size=0.25, slide=True)
        a1 = rapid.window("band", 1.0, 160, 90, angle=0, size=0.25, slide=True)
        ys0, _ = np.nonzero(a0 > 0.5)
        ys1, _ = np.nonzero(a1 > 0.5)
        self.assertLess(float(ys0.mean()), 30.0)
        self.assertGreater(float(ys1.mean()), 60.0)
        self.assertAlmostEqual(float(a0.mean()), float(a1.mean()), delta=0.03)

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

    def test_motion_blur_smears_edges_only_when_enabled(self):
        fr = np.zeros((40, 120, 3), np.uint8)
        fr[:, 60:] = 240
        np.testing.assert_array_equal(rapid.motion_blur(fr, 0.0), fr)
        blurred = rapid.motion_blur(fr, 0.5)
        self.assertGreater(float(blurred[20, 59, 0]), 10.0)
        self.assertLess(float(blurred[20, 60, 0]), 230.0)
        self.assertEqual(float(blurred[:, 10, 0].std()), 0.0)

    def test_rapid_run_blurs_bg_while_subject_stays_sharp(self):
        from alvenus import fx

        frames = np.zeros((6, 60, 100, 3), np.uint8)
        frames[:, :, 50:] = 220  # sharp vertical edge in background
        frames[:, 15:45, 35:65] = (40, 160, 220)  # plain-cutout subject block
        # With plain cutout, border_colour is mixed, so test with alternating left/right plain frames
        bg = np.zeros((6, 60, 100, 3), np.uint8)
        bg[:, :, :] = (20, 20, 20)
        bg[:, 15:45, 35:65] = (200, 120, 60)
        alt = np.zeros((6, 60, 100, 3), np.uint8)
        alt[:, :, 50:] = 240
        sh = fx.Shot(bg, 30.0, {"window": "full", "every": 1, "blur": "0.6", "cutout": "plain", "grow": "0", "base": "live"})
        # Override original[1:] for background flips when clips is empty:
        sh.original = np.concatenate([bg[:1], alt[1:]], axis=0)
        rapid.run(sh)
        # Background edge is smeared horizontally, while the subject centre stays exact
        self.assertGreater(float(sh.frames[2, 5, 49, 0]), 10.0)
        self.assertLess(float(sh.frames[2, 5, 50, 0]), 230.0)
        np.testing.assert_array_equal(sh.frames[2, 30, 50], np.array([200, 120, 60], np.uint8))

    def test_live_subject_moves_frame_by_frame(self):
        from alvenus import fx

        frames = np.full((6, 60, 100, 3), 20, np.uint8)
        for k in range(6):
            x0 = 10 + k * 12  # 10..70
            frames[k, 15:45, x0:x0 + 20] = (210, 130, 70)
        sh_live = fx.Shot(frames, 30.0, {"window": "full", "every": 1, "cutout": "plain", "grow": "0", "live": "1"})
        sh_live.original = np.concatenate([frames[:1], np.full((5, 60, 100, 3), 240, np.uint8)], axis=0)
        # Keep moving subject frames in sh_live.original? Note: without clips, bgs comes from s.original, so test with a separate bg clip:
        from PIL import Image
        with tempfile.TemporaryDirectory() as d:
            bg_p = Path(d) / "bg.png"
            Image.fromarray(np.full((60, 100, 3), 180, np.uint8)).save(bg_p)
            sh_live = fx.Shot(frames, 30.0, {"window": "full", "every": 1, "cutout": "plain", "grow": "0",
                                             "live": "1", "clips": [[str(bg_p), 0.0]]})
            rapid.run(sh_live)
            # Frame 0 subject on left (x=20), Frame 5 subject moved right (x=80)
            np.testing.assert_array_equal(sh_live.frames[0, 30, 20], np.array([210, 130, 70], np.uint8))
            np.testing.assert_array_equal(sh_live.frames[5, 30, 80], np.array([210, 130, 70], np.uint8))
            np.testing.assert_array_equal(sh_live.frames[5, 30, 15], np.array([180, 180, 180], np.uint8))

            sh_frozen = fx.Shot(frames, 30.0, {"window": "full", "every": 1, "cutout": "plain", "grow": "0",
                                               "live": "0", "clips": [[str(bg_p), 0.0]]})
            rapid.run(sh_frozen)
            np.testing.assert_array_equal(sh_frozen.frames[5, 30, 20], np.array([210, 130, 70], np.uint8))

    def test_smooth_masks_repairs_dropout_and_end_frame(self):
        raw = np.full((6, 40, 40), 0.9, np.float32)
        raw[2, 10:30, 10:30] = 0.1  # mid-shot dropout
        raw[5, 10:30, 10:30] = 0.1  # end-frame dropout
        sm = rapid.smooth_masks(raw)
        self.assertGreater(float(sm[2, 20, 20]), 0.8)
        self.assertGreater(float(sm[5, 20, 20]), 0.8)

    def test_defringe_removes_bright_edge_halo(self):
        fr = np.full((40, 40, 3), 25, np.uint8)
        fr[:, 20] = 250  # bright white halo pixel on the right edge
        m = np.zeros((40, 40), np.float32)
        m[5:35, 5:20] = 1.0  # dark interior
        m[5:35, 20] = 0.5    # semi-transparent edge with bright halo
        out = rapid.defringe(fr, m)
        self.assertLess(float(out[20, 20, 0]), 120.0)
        self.assertAlmostEqual(float(out[20, 10, 0]), 25.0, delta=1.0)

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

    def test_diamond_opens_from_centre(self):
        out = rapid.into("diamond", self.prev, self.frames, None)
        self.assertEqual(int(out[0][32, 18].mean()), 200)  # centre opens first
        self.assertEqual(int(out[0][0, 0].mean()), 30)  # corner stays on previous shot
        np.testing.assert_array_equal(out[-1], self.frames[-1])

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

    def test_bg_crop_filter_formats_crop(self):
        self.assertEqual(rapid._crop_vf(None), "")
        self.assertEqual(rapid._crop_vf([0, 0, 0.88, 0.88]), "crop=iw*0.8800:ih*0.8800:iw*0.0000:ih*0.0000,")
        self.assertEqual(rapid._crop_vf("0.05,0,0.9,0.85"), "crop=iw*0.9000:ih*0.8500:iw*0.0500:ih*0.0000,")
        self.assertEqual(rapid._crop_vf({"x": 0, "y": 0, "w": 0.9, "h": 0.9}), "crop=iw*0.9000:ih*0.9000:iw*0.0000:ih*0.0000,")

    def test_plan_sheet_renders_composited_rapid_stills(self):
        from PIL import Image
        from alvenus import plangate

        with tempfile.TemporaryDirectory() as d:
            dp = Path(d)
            fg = np.full((180, 320, 3), 20, np.uint8)
            fg[40:140, 110:210] = (210, 140, 90)
            fg_path = dp / "fg.png"
            Image.fromarray(fg).save(fg_path)
            bg = np.full((180, 320, 3), 43, np.uint8)
            bg[:, 160:] = (246, 242, 234)
            bg_path = dp / "bg.png"
            Image.fromarray(bg).save(bg_path)
            shots = [
                montage.Shot(clip=str(fg_path), start=0.0, length=1.2, fx=["rapid"],
                             fxo={"window": "sweep", "open": "grow", "cutout": "plain", "every": 1,
                                  "blur": 0.4, "bg_crop": [0, 0, 0.88, 0.88], "clips": [[str(bg_path), 0.0]]},
                             why="sweep pose"),
                montage.Shot(clip=str(bg_path), start=0.0, length=1.0, why="plain shot"),
            ]
            out_sheet = dp / "plan.jpg"
            ok = plangate.shot_sheet(shots, out_sheet, aspect="16:9", look="natural")
            self.assertTrue(ok)
            self.assertTrue(out_sheet.exists())
            im = Image.open(out_sheet)
            self.assertGreater(im.width, 900)
            self.assertGreater(im.height, 400)
            # Ivory background around margin
            px = im.getpixel((5, 5))
            self.assertGreater(px[0], 235)

    def test_venus_endcard_resolves_to_ivory_card(self):
        from PIL import Image

        self.assertEqual(montage.resolve_clip("a.mp4", (320, 180)), "a.mp4")
        p = Path(montage.resolve_clip("venus:endcard", (320, 180)))
        self.assertTrue(p.exists())
        im = Image.open(p)
        self.assertEqual(im.size, (320, 180))
        self.assertEqual(im.getpixel((4, 4)), (246, 242, 234))  # exact brand ivory
        # Centre region contains darker designer lockup pixels
        arr = np.asarray(im)
        self.assertLess(int(arr[55:105, 80:240].min()), 140)

    def test_keep_audio_survives_plan_and_mixes(self):
        import subprocess
        from alvenus.media import load_audio

        with tempfile.TemporaryDirectory() as d:
            dp = Path(d)
            talk = dp / "talk.mp4"
            music = dp / "music.wav"
            out = dp / "out.mp4"
            subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error",
                            "-f", "lavfi", "-i", "color=c=black:s=160x90:r=10:d=1.2",
                            "-f", "lavfi", "-i", "sine=frequency=440:duration=1.2",
                            "-pix_fmt", "yuv420p", "-c:a", "aac", str(talk)], check=True)
            subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error",
                            "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "1.0", str(music)], check=True)
            sh = montage.Shot(clip=str(talk), start=0.0, length=1.0, keep_audio=True)
            plan_p = dp / "p.montage.json"
            montage.save_plan(plan_p, [sh], {"music": str(music), "out": str(out), "aspect": "16:9"})
            loaded, _ = montage.load_plan(plan_p)
            self.assertTrue(loaded[0].keep_audio)
            montage.render(loaded, music, out, "160x90", fps=10.0)
            y = load_audio(out, 16000)
            self.assertGreater(float(np.sqrt((y ** 2).mean())), 0.05)

    def test_into_lead_uses_live_outgoing_frames_and_custom_steps_hold(self):
        # 12 live outgoing frames whose background brightness increases every frame
        prev_live = np.stack([np.full((60, 80, 3), 20 + k * 8, np.uint8) for k in range(12)])
        frames = np.full((15, 60, 80, 3), (30, 60, 200), np.uint8)
        mask = np.zeros((60, 80), np.float32)
        mask[20:40, 30:50] = 1.0
        lead = rapid.into("outline", prev_live, frames, mask, steps=4, hold=3, lead=True)
        self.assertEqual(lead.shape, (12, 60, 80, 3))
        # Outside mask, each lead-in frame keeps its own live outgoing background
        self.assertNotEqual(int(lead[0, 5, 5, 0]), int(lead[11, 5, 5, 0]))
        self.assertEqual(int(lead[5, 5, 5, 0]), int(prev_live[5, 5, 5, 0]))
        # Inside mask on step starts (0, 3, 6, 9): solid white (~246); on hold frame 2: fading toward incoming
        self.assertGreater(int(lead[9, 30, 40, 0]), 235)
        self.assertLess(int(lead[11, 30, 40, 0]), int(lead[10, 30, 40, 0]))

    def test_into_frames_override_and_plan_roundtrip(self):
        self.assertEqual(rapid.into_span("boxes", frames_n=5), 5)
        self.assertEqual(rapid.into_span("outline", steps=2, hold=3), 6)
        prev_live = np.full((8, 60, 80, 3), 25, np.uint8)
        frames = np.full((10, 60, 80, 3), 180, np.uint8)
        lead = rapid.into("boxes", prev_live, frames, None, frames_n=5, lead=True)
        self.assertEqual(lead.shape, (5, 60, 80, 3))
        with tempfile.TemporaryDirectory() as d:
            plan_p = Path(d) / "p.montage.json"
            sh = montage.Shot(clip="a.png", start=0.0, length=1.0, into="outline-edge",
                              into_steps=4, into_hold=3, into_frames=0, into_lead=True)
            montage.save_plan(plan_p, [sh], {"music": "m.wav", "out": "o.mp4", "aspect": "16:9"})
            loaded, _ = montage.load_plan(plan_p)
            self.assertEqual(loaded[0].into_steps, 4)
            self.assertEqual(loaded[0].into_hold, 3)
            self.assertTrue(loaded[0].into_lead)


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
