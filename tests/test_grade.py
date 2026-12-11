import contextlib
import hashlib
import io
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

import alvenus.cli as cli
import alvenus.grade as grade
import alvenus.schema as schema


def _run_cli(argv: list[str]) -> tuple[int, str, str]:
    out = io.StringIO()
    err = io.StringIO()
    rc = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            ret = cli.main(argv)
            rc = 0 if ret is None else int(ret)
        except SystemExit as exc:
            code = exc.code
            if isinstance(code, int):
                rc = code
            elif code is None:
                rc = 0
            else:
                print(code, file=err)
                rc = 1
    return rc, out.getvalue(), err.getvalue()


def _make_prores_sample(dst: Path) -> None:
    """Create a 3-part 10-bit ProRes 422 HQ .mov (dark, mid + yellow, bright) with PCM 24-bit audio and timecode."""
    # Compose 3 horizontal scenes encoded in yuv422p10le via ProRes 422 HQ:
    # t=[0..0.5): dark (#0b0b0b)
    # t=[0.5..1.0): mid gray (#484848) with bright yellow box (#e6c820) + deep black stripe
    # t=[1.0..1.5): bright (#e2e2e2)
    vf = (
        "color=c=0x0b0b0b:s=320x180:r=24000/1001:d=0.5[d];"
        "color=c=0x484848:s=320x180:r=24000/1001:d=0.5,"
        "drawbox=x=12:y=12:w=48:h=48:color=0x040404:t=fill,"
        "drawbox=x=100:y=60:w=120:h=60:color=0xe6c820:t=fill[m];"
        "color=c=0xdcdcdc:s=320x180:r=24000/1001:d=0.5[b];"
        "[d][m][b]concat=n=3:v=1:a=0,setparams=color_primaries=bt709:color_trc=bt709:colorspace=bt709:range=tv"
    )
    subprocess.run(
        [
            "ffmpeg", "-nostdin", "-y", "-v", "error",
            "-f", "lavfi", "-i", vf,
            "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=48000:duration=1.5",
            "-c:v", "prores_ks", "-profile:v", "hq", "-quant_mat", "hq", "-vendor", "apl0",
            "-pix_fmt", "yuv422p10le",
            "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-color_range", "tv",
            "-timecode", "01:02:03:04",
            "-c:a", "pcm_s24le", "-ac", "2", "-ar", "48000",
            "-shortest", str(dst),
        ],
        check=True,
    )


def _pcm_sha256(path: Path) -> str:
    raw = subprocess.check_output(
        ["ffmpeg", "-nostdin", "-v", "error", "-i", str(path), "-vn", "-c:a", "pcm_s24le", "-f", "s24le", "-"]
    )
    return hashlib.sha256(raw).hexdigest()


class GradeTests(unittest.TestCase):
    def test_prores_hq_10bit_measure_approve_render_and_preserve(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            src = tdir / "clip.mov"
            out = tdir / "clip - exposure.mov"
            _make_prores_sample(src)

            # 1. Measure only
            rc, m_out, m_err = _run_cli(["grade", str(src), "--measure-only"])
            self.assertEqual(rc, 0, m_err)
            self.assertIn("brightness", m_out)
            self.assertIn("yuv422p10le", m_out)
            self.assertFalse(out.exists())

            # 2. First grade run generates stills & plan and stops for approval
            rc, g_out, g_err = _run_cli([
                "grade", str(src),
                "--exposure", "0.25",
                "--midtones", "1.08",
                "--blacks", "-0.02",
                "--gain", "0.90",
                "--saturation", "1.05",
                "--at", "0.20,0.75,1.25",
                "--out", str(out),
            ])
            self.assertEqual(rc, 0, g_err)
            self.assertFalse(out.exists(), "must not render before approval")
            plan_path, stills_path = grade.plan_paths(out)
            self.assertTrue(plan_path.exists())
            self.assertTrue(stills_path.exists())
            self.assertIn("no video yet", g_out)
            self.assertIn("alvenus approve", g_out)
            with Image.open(stills_path) as im:
                self.assertGreater(im.width, 600)
                self.assertGreater(im.height, 400)

            # Plan passes strict schema validation
            v = schema.validate_file(plan_path)
            self.assertTrue(v["ok"], v)
            self.assertEqual(v["kind"], "grade")

            # Re-running without approval still refuses to render
            rc, g2_out, _ = _run_cli(["grade", "--plan", str(plan_path)])
            self.assertEqual(rc, 0)
            self.assertFalse(out.exists())
            self.assertIn("not approved yet", g2_out)

            # 3. Approve plan
            rc, a_out, a_err = _run_cli(["approve", str(plan_path), "--by", "Reviewer"])
            self.assertEqual(rc, 0, a_err)
            self.assertIn("alvenus grade --plan", a_out)

            # 4. Approved run renders output cleanly and prints comparison
            rc, r_out, r_err = _run_cli(["grade", "--plan", str(plan_path)])
            self.assertEqual(rc, 0, r_err)
            self.assertTrue(out.exists(), "approved grade must produce output")
            self.assertIn("Original vs New:", r_out)
            self.assertIn("prores", r_out)
            self.assertIn("yuv422p10le", r_out)
            self.assertIn("01:02:03:04", r_out)
            low_out = r_out.lower()
            for banned in ("estimated", "eta", "remaining", "takes about", "about 1"):
                self.assertNotIn(banned, low_out)

            # 5. Strict format, metadata, timecode & untouched audio checks
            s_info = grade.probe_source(src)
            o_info = grade.probe_source(out)
            self.assertEqual(o_info["codec_name"], "prores")
            self.assertEqual(o_info["profile"], "HQ")
            self.assertEqual(o_info["codec_tag_string"], "apch")
            self.assertEqual(o_info["pix_fmt"], "yuv422p10le")
            self.assertEqual(o_info["bit_depth"], 10)
            self.assertEqual((o_info["width"], o_info["height"]), (s_info["width"], s_info["height"]))
            self.assertEqual(o_info["r_frame_rate"], "24000/1001")
            self.assertEqual(o_info["color_space"], "bt709")
            self.assertEqual(o_info["color_primaries"], "bt709")
            self.assertEqual(o_info["color_transfer"], "bt709")
            self.assertEqual(o_info["timecode"], "01:02:03:04")
            self.assertEqual(len(o_info["audio"]), 1)
            self.assertEqual(o_info["audio"][0]["codec_name"], "pcm_s24le")
            self.assertEqual(o_info["audio"][0]["sample_rate"], 48000)
            self.assertEqual(o_info["audio"][0]["channels"], 2)
            self.assertEqual(_pcm_sha256(src), _pcm_sha256(out))

            # 6. Check graded picture tone behavior (mid lifted, blacks anchored, highlights unclipped, yellow preserved)
            src_mid = grade._grab_frame(src, 0.75, "format=rgb24")
            out_mid = grade._grab_frame(out, 0.75, "format=rgb24")
            # Deep black box at (24, 24) remains deep black
            self.assertLess(float(out_mid[20:40, 20:40].mean()), 22.0)
            # Mid gray patch at (15, 280) is lifted noticeably
            self.assertGreater(float(out_mid[10:40, 260:300].mean()), float(src_mid[10:40, 260:300].mean()) + 6.0)
            # Yellow box at (80, 150) retains strong yellow chroma without washing R/G to equal B
            yb = out_mid[75:105, 130:180].astype(np.float32)
            self.assertGreater(float(yb[:, :, 0].mean() - yb[:, :, 2].mean()), 120.0)
            self.assertGreater(float(yb[:, :, 1].mean() - yb[:, :, 2].mean()), 100.0)
            # Bright segment has no harsh 100% white clipping
            out_bright = grade._grab_frame(out, 1.25, "format=rgb24")
            self.assertLess(float(np.max(out_bright)), 254.0)

            # 7. Editing a setting invalidates approval and blocks render until re-approved
            out_mtime_before = out.stat().st_mtime_ns
            rc, ch_out, ch_err = _run_cli(["grade", "--plan", str(plan_path), "--exposure", "0.55"])
            self.assertEqual(rc, 0, ch_err)
            self.assertIn("changed since", ch_out)
            self.assertEqual(out.stat().st_mtime_ns, out_mtime_before)

    def test_refuses_incompatible_container_or_unsupported_format(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            src = tdir / "clip.mov"
            _make_prores_sample(src)
            info = grade.probe_source(src)

            # Container mismatch (.mp4 cannot keep ProRes/PCM)
            with self.assertRaises(SystemExit) as ctx:
                grade.resolve_encoder(info, tdir / "bad.mp4")
            self.assertIn("refuses to silently fall back", str(ctx.exception.code))

            # Unsupported 10-bit pixel format on mocked encoder
            with mock.patch.object(grade, "_encoder_pix_fmts", return_value={"yuv420p"}):
                with self.assertRaises(SystemExit) as ctx2:
                    grade.resolve_encoder(info, tdir / "out.mov")
                self.assertIn("yuv422p10le", str(ctx2.exception.code))

            # Unsupported raw codec
            fake = {**info, "codec_name": "prores_raw", "profile": "0", "pix_fmt": "bayer_rggb16le"}
            with self.assertRaises(SystemExit) as ctx3:
                grade.resolve_encoder(fake, tdir / "out.mov")
            self.assertIn("prores_raw", str(ctx3.exception.code))
            self.assertIn("refuses to silently fall back", str(ctx3.exception.code))

    def test_schema_and_guide_support_grade(self):
        res = schema.validate({"kind": "grade", "input": "a.mov", "out": "b.mov", "exposre": 0.2})
        self.assertFalse(res["ok"])
        self.assertEqual(res["kind"], "grade")
        self.assertIn("exposure", res["errors"][0].get("suggestion", ""))

        rc, out, err = _run_cli(["guide", "grade"])
        self.assertEqual(rc, 0, err)
        self.assertIn("alvenus grade", out)
        self.assertIn("yuv422p10le", out)


if __name__ == "__main__":
    unittest.main()
