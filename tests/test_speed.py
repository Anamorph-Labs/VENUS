import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

from alvenus import cache, endmark, finish, media, montage, motion, selfcheck, story


def _solid_mp4(path: Path, seconds: float = 0.6, color: str = "#112233", size: str = "320x180", fps: float = 10.0, audio: bool = False) -> None:
    cmd = ["ffmpeg", "-y", "-f", "lavfi", "-i", f"color={color}:s={size}:r={fps}:d={seconds}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"anullsrc=r=44100:cl=stereo:d={seconds}", "-shortest"]
    cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
    if audio:
        cmd += ["-c:a", "aac"]
    cmd.append(str(path))
    media.run(cmd)


def _silent_wav(path: Path, seconds: float = 1.2) -> None:
    media.run([
        "ffmpeg", "-y", "-f", "lavfi", "-i", f"anullsrc=r=44100:cl=stereo:d={seconds}",
        str(path),
    ])


class SceneCacheTests(unittest.TestCase):
    def test_lru_eviction_and_atomic_commit(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "cache"
            # Max ~14 KB so 3 x 4000-byte entries fit before eviction triggers on k4.
            sc = cache.SceneCache(root=root, max_mb=0.014)
            self.assertTrue(sc.enabled)

            blobs = []
            for idx, key in enumerate(["k1", "k2", "k3"]):
                part = sc.part_path(key, ".mp4")
                part.write_bytes(bytes([idx + 1]) * 4000)
                committed = sc.commit(key, part, ".mp4")
                self.assertTrue(committed.exists())
                self.assertFalse(part.exists())
                # Give each file distinct nanosecond timestamps.
                ts = (1_700_000_000 + idx * 10) * 1_000_000_000
                os.utime(committed, ns=(ts, ts))
                blobs.append(committed)

            # Touch k1 via get() so k2 becomes the oldest unused item.
            later = 1_700_000_100 * 1_000_000_000
            with mock.patch("alvenus.cache.time.time_ns", return_value=later):
                hit = sc.get("k1", ".mp4")
            self.assertIsNotNone(hit)

            # Put k4 (4000 bytes), pushing total to 16000 > max_bytes; prune drops oldest (k2).
            src = Path(tmp) / "src.mp4"
            src.write_bytes(b"4" * 4000)
            sc.put("k4", src, ".mp4")

            self.assertTrue(sc.path_for("k1", ".mp4").exists())
            self.assertFalse(sc.path_for("k2", ".mp4").exists())
            self.assertTrue(sc.path_for("k4", ".mp4").exists())

            st = sc.stats()
            self.assertTrue(st["enabled"])
            self.assertLessEqual(st["bytes"], sc.max_bytes)

            removed = sc.clear()
            self.assertGreaterEqual(removed, 2)
            self.assertEqual(sc.stats()["files"], 0)

    def test_disable_via_env_var(self):
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.dict(os.environ, {"VENUS_CACHE_MB": "0"}):
                sc = cache.SceneCache(root=Path(tmp) / "disabled")
                self.assertFalse(sc.enabled)
                self.assertIsNone(sc.get("abc", ".mp4"))
                src = Path(tmp) / "clip.mp4"
                src.write_bytes(b"123")
                out = sc.put("abc", src, ".mp4")
                self.assertEqual(out, src)


class HardwareEncodeTests(unittest.TestCase):
    def setUp(self):
        self._old_hw = media.HW_MODE
        self._old_probed = media._HW_PROBED
        self._old_cached = media._HW_CACHED
        self._old_unavail = set(media._HW_UNAVAILABLE)
        self._old_draft = media.DRAFT

    def tearDown(self):
        media.HW_MODE = self._old_hw
        media._HW_PROBED = self._old_probed
        media._HW_CACHED = self._old_cached
        media._HW_UNAVAILABLE.clear()
        media._HW_UNAVAILABLE.update(self._old_unavail)
        media.DRAFT = self._old_draft

    def test_hw_args_for_all_encoders_and_off_mode(self):
        for enc in media.HW_ENCODERS:
            args_1080 = media.hw_encode_args(enc, 1920, 1080, crf=20, intermediate=False)
            self.assertIn(enc, args_1080)
            self.assertIn("-maxrate", args_1080)
            self.assertIn("14M", args_1080)

            args_4k = media.hw_encode_args(enc, 3840, 2160, crf=18, intermediate=False)
            self.assertIn("45M", args_4k)

            args_inter = media.hw_encode_args(enc, 1920, 1080, crf=14, intermediate=True)
            self.assertIn(enc, args_inter)
            self.assertNotIn("-maxrate", args_inter)

        media.set_hw("off")
        self.assertIsNone(media.hw_encoder())
        args = media.deliver(1920, 1080, crf=20)
        self.assertEqual(args[args.index("-c:v") + 1], "libx264")
        self.assertIn("14M", args)

        with self.assertRaises(SystemExit):
            media.set_hw("invalid")

    def test_run_falls_back_to_libx264_on_hw_failure(self):
        seen_cmds = []

        class FakeProc:
            def __init__(self, code, err=""):
                self.returncode = code
                self.stderr = err
                self.stdout = ""

        def fake_subproc(cmd, capture_output=True, text=True):
            seen_cmds.append(list(cmd))
            if "h264_nvenc" in cmd:
                return FakeProc(1, "nvenc device missing")
            return FakeProc(0, "")

        hw_cmd = [
            "ffmpeg", "-y", "-i", "in.mp4",
            "-c:v", "h264_nvenc", "-preset", "p4", "-cq", "20", "-pix_fmt", "yuv420p",
            "out.mp4",
        ]
        with mock.patch("alvenus.media.subprocess.run", side_effect=fake_subproc):
            res = media.run(hw_cmd)
        self.assertEqual(res.returncode, 0)
        self.assertEqual(len(seen_cmds), 2)
        self.assertIn("h264_nvenc", seen_cmds[0])
        self.assertIn("libx264", seen_cmds[1])
        self.assertNotIn("-cq", seen_cmds[1])
        self.assertIn("h264_nvenc", media._HW_UNAVAILABLE)


class InlineMarkTests(unittest.TestCase):
    def test_endmark_inline_filter_and_finish_montage(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            clip = tdir / "base.mp4"
            _solid_mp4(clip, seconds=0.6, color="#0c0c0c", size="320x180", fps=10.0, audio=True)
            sample = tdir / "sample.png"
            png, flt, note = endmark.inline_filter("[0:v]", 1, sample, 0.6, 320, 180)
            self.assertTrue(png.exists())
            self.assertIn("Made with Venus", note)
            self.assertTrue(any("[vmarked]" in f and "overlay=" in f for f in flt))

            # finish() composites mark inline during the single final encode.
            out_fin = tdir / "finished.mp4"
            real_run = media.run
            calls = []

            def spy_run(args):
                calls.append(list(args))
                return real_run(args)

            with mock.patch.object(finish, "run", side_effect=spy_run):
                finish.finish(clip, out_fin, "320x180", 10.0, {}, mark=True)
            self.assertTrue(out_fin.exists())
            encode_calls = [c for c in calls if c and c[0] == "ffmpeg" and "-c:v" in c]
            self.assertEqual(len(encode_calls), 1)
            self.assertTrue(any("overlay=" in str(tok) for tok in encode_calls[0]))

            # montage.render() composites mark inline when mark=True.
            song = tdir / "song.wav"
            _silent_wav(song, seconds=1.2)
            mclip = tdir / "mclip.mp4"
            _solid_mp4(mclip, seconds=1.0, color="#223344", size="320x180", fps=10.0)
            shot = montage.Shot(clip=mclip, start=0.0, length=0.5, why="beat", speed=1.0)
            out_mon = tdir / "mon.mp4"
            mon_calls = []

            def spy_mon(args):
                mon_calls.append(list(args))
                return real_run(args)

            with mock.patch.object(montage, "run", side_effect=spy_mon):
                montage.render([shot], song, out_mon, "320x180", fps=10.0, mark=True)
            self.assertTrue(out_mon.exists())
            mon_encodes = [c for c in mon_calls if c and c[0] == "ffmpeg" and "-c:v" in c]
            self.assertEqual(len(mon_encodes), 2)
            self.assertTrue(any("overlay=" in str(tok) for tok in mon_encodes[-1]))


class SinglePassAndParallelBuildTests(unittest.TestCase):
    def test_single_pass_apply_modifiers(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            clip = tdir / "scene.mp4"
            pin_file = tdir / "pin.mp4"
            grow_file = tdir / "grow.mp4"
            _solid_mp4(clip, seconds=0.6, color="#334455", size="320x180", fps=10.0)
            _solid_mp4(pin_file, seconds=0.6, color="#884422", size="320x180", fps=10.0)
            _solid_mp4(grow_file, seconds=0.6, color="#228844", size="320x180", fps=10.0)

            sc = {
                "type": "clip",
                "file": str(clip),
                "frame": "ink",
                "pin": {"file": str(pin_file), "corner": "tr"},
                "grow": {"at": 0.2, "to": str(grow_file)},
                "_grow_to": (grow_file, 0.0),
                "stamp": {"text": "NOTE", "at": 0.1},
            }

            with mock.patch("alvenus.motion.frames_of", wraps=motion.frames_of) as spy_frames:
                story._apply_modifiers(clip, sc, 0.6, 320, 180, 10.0, 0)
            self.assertEqual(spy_frames.call_count, 1)

    def test_parallel_story_build_dedup_and_shared_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cache_dir = tdir / "shared-cache"
            out1 = tdir / "out1.mp4"
            out2 = tdir / "out2.mp4"

            def make_sb():
                return {
                    "size": "320x180",
                    "fps": 10.0,
                    "camera": False,
                    "transition": "cut",
                    "_cache_dir": str(cache_dir),
                    "scenes": [
                        {"type": "text", "text": "Same", "seconds": 0.5, "bg": "#111111"},
                        {"type": "text", "text": "Same Other Words", "seconds": 0.5, "bg": "#111111"},
                        {"type": "text", "text": "Two", "seconds": 0.5, "bg": "#222222"},
                    ],
                }

            orig_build = story._scene_video
            with mock.patch.dict(os.environ, {"VENUS_CACHE_MB": "128"}):
                with mock.patch("alvenus.story._scene_video", wraps=orig_build) as spy_scene:
                    story.build(make_sb(), out1, "320x180", fps=10.0)
                # First two scenes share key (only words differ); 3rd differs -> 2 renders.
                self.assertEqual(spy_scene.call_count, 2)
                self.assertTrue(out1.exists())

                # Second build hits shared LRU cache -> zero _scene_video calls.
                with mock.patch("alvenus.story._scene_video", wraps=orig_build) as spy_scene_2:
                    story.build(make_sb(), out2, "320x180", fps=10.0)
                self.assertEqual(spy_scene_2.call_count, 0)
                self.assertTrue(out2.exists())


class SelfcheckSpeedTests(unittest.TestCase):
    def test_dilate_and_batched_contrast(self):
        mask = np.zeros((15, 15), dtype=bool)
        mask[7, 7] = True
        dil = selfcheck._dilate(mask, 2)
        self.assertEqual(dil.shape, (15, 15))
        self.assertTrue(dil[5, 5])
        self.assertTrue(dil[9, 9])
        self.assertFalse(dil[4, 4])

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            vid = tdir / "clip.mp4"
            _solid_mp4(vid, seconds=1.0, color="#000000", size="320x180", fps=10.0)
            ass = tdir / "subs.ass"
            ass.write_text(
                "[Script Info]\nScriptType: v4.00+\nPlayResX: 320\nPlayResY: 180\n\n"
                "[V4+ Styles]\n"
                "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
                "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
                "Alignment, MarginL, MarginR, MarginV, Encoding\n"
                "Style: Default,Sans,42,&H00101010,&H00101010,&H00101010,&H00000000,1,0,0,0,100,100,0,0,1,0,0,5,10,10,10,1\n\n"
                "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                "Dialogue: 0,0:00:00.00,0:00:01.00,Default,,0,0,0,,DARK TEXT\n",
                encoding="utf-8",
            )
            notes = selfcheck._contrast(vid, ass, [(0.0, 1.0, "text", "DARK TEXT")], 320, 180, 1.0)
            self.assertTrue(any(getattr(n, "kind", "") == "contrast" or "hard to read" in str(n).lower() for n in notes))


if __name__ == "__main__":
    unittest.main()
