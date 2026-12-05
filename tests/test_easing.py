import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from alvenus import archive, cut, easing, flow, media, story, storycheck


def _solid_mp4(path: Path, seconds: float = 0.6, color: str = "#224466", size: str = "320x180", fps: float = 10.0) -> None:
    media.run([
        "ffmpeg", "-y", "-f", "lavfi", "-i", f"color={color}:s={size}:r={fps}:d={seconds}",
        "-f", "lavfi", "-i", f"anullsrc=r=44100:cl=stereo:d={seconds}", "-shortest",
        "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path),
    ])


def _solid_png(path: Path, color: str = "#335577", size: tuple[int, int] = (320, 180)) -> None:
    Image.new("RGB", size, color).save(path)


class EasingUnitTests(unittest.TestCase):
    def test_spring_presets_and_physics(self):
        for name in ("spring", "snappy", "bouncy", "gentle", "heavy"):
            fn = easing.get_easing(name)
            self.assertAlmostEqual(fn(0.0), 0.0, places=6)
            self.assertAlmostEqual(fn(1.0), 1.0, places=6)
        bouncy_vals = [easing.ease("bouncy", i / 20.0) for i in range(21)]
        self.assertGreater(max(bouncy_vals), 1.0)
        gentle_vals = [easing.ease("gentle", i / 20.0) for i in range(21)]
        self.assertLessEqual(max(gentle_vals), 1.05)
        custom = easing.get_easing({"stiffness": 300, "damping": 18, "mass": 1.2})
        self.assertAlmostEqual(custom(0.0), 0.0, places=6)
        self.assertAlmostEqual(custom(1.0), 1.0, places=6)

    def test_cubic_bezier_and_named_easings(self):
        bz = easing.cubic_bezier(0.25, 0.1, 0.25, 1.0)
        bz_str = easing.get_easing("cubic-bezier(0.25, 0.1, 0.25, 1.0)")
        for u in (0.0, 0.2, 0.5, 0.8, 1.0):
            self.assertAlmostEqual(bz(u), bz_str(u), places=5)
        for name in easing.EASING_NAMES:
            fn = easing.get_easing(name)
            self.assertAlmostEqual(fn(0.0), 0.0, places=5)
            self.assertAlmostEqual(fn(1.0), 1.0, places=5)
        self.assertTrue(easing.is_valid_easing("snappy"))
        self.assertTrue(easing.is_valid_easing("cubic-bezier(0.4, 0.0, 0.2, 1.0)"))
        self.assertFalse(easing.is_valid_easing("not_a_curve"))
        with self.assertRaises(ValueError):
            easing.get_easing("not_a_curve")

    def test_keyframe_track(self):
        tr = easing.Track([
            easing.Keyframe(0.0, (0.0, 100.0), "linear"),
            easing.Keyframe(1.0, (100.0, 200.0), "linear"),
            (2.0, (100.0, 300.0), "out_cubic"),
        ])
        self.assertEqual(tr.duration, 2.0)
        self.assertEqual(tr.at(-1.0), (0.0, 100.0))
        self.assertEqual(tr.at(3.0), (100.0, 300.0))
        v = tr.at(0.5)
        self.assertAlmostEqual(v[0], 50.0, places=4)
        self.assertAlmostEqual(v[1], 150.0, places=4)
        scalar = easing.Track([(0.0, 0.0), (1.0, 10.0, "linear")])
        self.assertAlmostEqual(scalar.at(0.25), 2.5, places=4)

    def test_subpixel_compositing_and_shutter_blur(self):
        bg = Image.new("RGBA", (60, 40), (0, 0, 0, 255))
        fg = Image.new("RGBA", (10, 10), (255, 255, 255, 255))
        res_int = np.asarray(easing.composite_subpixel(bg.copy(), fg, 10.0, 10.0))
        res_half = np.asarray(easing.composite_subpixel(bg.copy(), fg, 10.5, 10.5))
        self.assertEqual(int(res_int[10, 9, 0]), 0)
        self.assertGreater(int(res_half[10, 10, 0]), 0)
        self.assertLess(int(res_half[10, 10, 0]), 255)

        calls = []

        def render_dot(tau: float) -> Image.Image:
            calls.append(tau)
            im = Image.new("RGBA", (80, 40), (0, 0, 0, 255))
            dr = ImageDraw.Draw(im)
            x = int(10 + tau * 40)
            dr.rectangle([x, 10, x + 10, 30], fill=(255, 255, 255, 255))
            return im

        no_blur = easing.motion_blur_frame(render_dot, 0.5, 20.0, shutter_angle=0.0, samples=5)
        self.assertEqual(len(calls), 1)
        calls.clear()
        blurred = np.asarray(easing.motion_blur_frame(render_dot, 0.5, 20.0, shutter_angle=360.0, samples=5))
        self.assertEqual(len(calls), 5)
        no_blur_arr = np.asarray(no_blur)
        # Motion blur should smear edges to intermediate values rather than crisp binary pixels.
        mids = np.sum((blurred[..., 0] > 10) & (blurred[..., 0] < 245))
        mids_raw = np.sum((no_blur_arr[..., 0] > 10) & (no_blur_arr[..., 0] < 245))
        self.assertGreater(int(mids), int(mids_raw))


class MotionWiringFFmpegTests(unittest.TestCase):
    def test_swish_and_ffmpeg_easing_filters_render(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            a = tdir / "a.mp4"
            b = tdir / "b.mp4"
            pic = tdir / "pic.png"
            _solid_mp4(a, seconds=0.8, color="#cc3322", size="320x180", fps=10.0)
            _solid_mp4(b, seconds=0.8, color="#2266cc", size="320x180", fps=10.0)
            _solid_png(pic, "#445566")

            # 1. Swish transition via cut.join_pair
            out_swish = tdir / "swish.mp4"
            fc = cut.join_pair("0:v", "1:v", "vo", "swish", 0.3, 0.5, "320x180", 10.0, 0)
            media.run([
                "ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(a), "-i", str(b),
                "-filter_complex", fc, "-map", "[vo]", "-an",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(out_swish),
            ])
            self.assertAlmostEqual(media.duration(out_swish), 1.3, delta=0.15)

            # 2. clip_filters with easing
            c = cut.Clip(source=0, start=0.0, end=0.5, line=0, push=(1.0, 1.08), easing="snappy")
            vf, af = cut._clip_filters(c, (320, 180), 320, 180, 10.0, True)
            out_clip = tdir / "eased_clip.mp4"
            media.run([
                "ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(a),
                "-filter_complex", f"{vf}[vo];[0:a]{af}[ao]", "-map", "[vo]", "-map", "[ao]",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", str(out_clip),
            ])
            self.assertTrue(out_clip.exists())

            # 3. flow.ffmpeg_move + archive.scene_video with easing
            mv_flt = flow.ffmpeg_move(0.5, 10.0, [1.0, 1.08, 0.5, 0.5, 0.52, 0.48], easing="spring")
            out_flow = tdir / "flow.mp4"
            media.run([
                "ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(a),
                "-vf", f"fps=10{mv_flt}", "-an",
                "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p", str(out_flow),
            ])
            self.assertTrue(out_flow.exists())

            out_arch = tdir / "arch.mp4"
            archive.scene_video({"type": "archive", "file": str(pic), "easing": "ease_in_out"}, 0.5, 320, 180, 10.0, out_arch, 0, "#CC3322")
            self.assertTrue(out_arch.exists())

            # 4. story.build end-to-end with swish + easing + shutter blur stamp
            out_story = tdir / "story_motion.mp4"
            sb = {
                "size": "320x180",
                "fps": 10.0,
                "transition": "swish",
                "transition_seconds": 0.3,
                "easing": "snappy",
                "_no_cache": True,
                "scenes": [
                    {"type": "clip", "file": str(a), "seconds": 0.6, "stamp": {"text": "HIT", "at": 0.1, "shutter_angle": 180, "motion_samples": 3}},
                    {"type": "clip", "file": str(b), "seconds": 0.6},
                ],
            }
            story.build(sb, out_story, "320x180", fps=10.0)
            self.assertAlmostEqual(media.duration(out_story), 1.2, delta=0.2)

    def test_story_load_validates_easing_swish_and_blur(self):
        with tempfile.TemporaryDirectory() as tmp:
            sb_ok = {
                "transition": "swish",
                "easing": "cubic-bezier(0.2, 0.8, 0.2, 1.0)",
                "shutter_angle": 180,
                "motion_samples": 5,
                "scenes": [{"type": "text", "text": "Hello", "seconds": 1.0, "easing": "snappy"}],
            }
            p_ok = Path(tmp) / "ok.json"
            import json
            p_ok.write_text(json.dumps(sb_ok))
            loaded = story.load(p_ok)
            self.assertEqual(loaded["transition"], "swish")
            self.assertIn("swish", storycheck.REVEALS)

            for bad_field in (
                {"easing": "bogus_curve"},
                {"shutter_angle": 420},
                {"motion_samples": 0},
            ):
                sb_bad = dict(sb_ok)
                sb_bad.update(bad_field)
                p_bad = Path(tmp) / "bad.json"
                p_bad.write_text(json.dumps(sb_bad))
                with self.assertRaises(SystemExit):
                    story.load(p_bad)


if __name__ == "__main__":
    unittest.main()
