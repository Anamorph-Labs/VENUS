import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

from alvenus import cache, charts, codecard, layout, media, stills, story, storycheck


class LayoutCanvasTests(unittest.TestCase):
    def test_canvas_ssaa_box_fonts_and_blend_modes(self):
        with layout.render_scale(2):
            self.assertEqual(layout.ssaa_scale(), 2)
            c = layout.Canvas(160, 90, bg=(20, 24, 32))
            self.assertEqual(c.img.size, (320, 180))
            out = c.finish()
            self.assertEqual(out.size, (160, 90))
        with layout.render_scale(1):
            self.assertEqual(layout.ssaa_scale(), 1)
            c1 = layout.Canvas(160, 90, bg=(20, 24, 32))
            self.assertEqual(c1.img.size, (160, 90))

        box = layout.Box(0, 0, 100, 100)
        parts = box.split_h([1, 3], gap=20)
        self.assertEqual(len(parts), 2)
        self.assertAlmostEqual(parts[0].w, 20.0)
        self.assertAlmostEqual(parts[1].w, 60.0)
        cells = box.grid(2, 2, gap=10)
        self.assertEqual(len(cells), 4)
        self.assertAlmostEqual(cells[0].w, 45.0)

        f = layout.get_font("mono", 18)
        self.assertIsNotNone(f)

        base = np.full((8, 8, 4), [100, 120, 140, 255], dtype=np.uint8)
        top = np.full((8, 8, 4), [200, 80, 60, 255], dtype=np.uint8)
        for m in layout.BLEND_MODES:
            bl = layout.blend_arrays(base, top, mode=m, opacity=0.5)
            self.assertEqual(bl.shape, (8, 8, 4))
        with self.assertRaises(ValueError):
            layout.blend_arrays(base, top, mode="unknown")


class ChartsAndBentoTests(unittest.TestCase):
    def test_all_seven_chart_kinds_and_series_normalization(self):
        for kind in charts.CHART_KINDS:
            sc = {
                "type": "chart",
                "chart_type": kind,
                "title": f"{kind.title()} Sample",
                "labels": ["Q1", "Q2", "Q3"],
                "series": [
                    {"name": "Alpha", "values": [12, 28, 42]},
                    {"name": "Beta", "values": [8, 19, 31]},
                ],
                "unit": "%",
            }
            im = charts.chart_frame(sc, t=0.8, d=1.5, w=320, h=180, scale=1)
            self.assertEqual(im.size, (320, 180))

        # Legacy bars format normalizes cleanly too.
        norm = charts.normalize_chart_data({"type": "chart", "bars": [["A", 10], ["B", 25]]})
        self.assertEqual(norm["kind"], "bar")
        self.assertEqual(norm["labels"], ["A", "B"])
        self.assertEqual(norm["series"][0]["values"], [10.0, 25.0])

        with self.assertRaises(ValueError):
            charts.normalize_chart_data({"type": "chart", "labels": ["A", "B"], "series": [{"name": "X", "values": [1]}]})

    def test_bento_frame_render_with_span_and_sparkline(self):
        sc = {
            "type": "bento",
            "title": "Sample KPI Overview",
            "columns": 2,
            "cards": [
                {"label": "Metric A", "value": "$12,400", "delta": "+14%", "highlight": True, "span": 2, "sparkline": [3, 5, 4, 8, 12]},
                {"label": "Metric B", "value": "98.5%", "note": "Period total"},
                {"label": "Metric C", "value": "42", "delta": "-2%"},
            ],
        }
        im_early = charts.bento_frame(sc, t=0.2, d=1.5, w=320, h=180, scale=1)
        im_late = charts.bento_frame(sc, t=1.2, d=1.5, w=320, h=180, scale=1)
        self.assertEqual(im_early.size, (320, 180))
        self.assertEqual(im_late.size, (320, 180))
        self.assertFalse(np.array_equal(np.asarray(im_early), np.asarray(im_late)))


class CodeCardTests(unittest.TestCase):
    def test_code_modes_themes_chromes_and_steps(self):
        snippet = "def add(a, b):\n    # sum two numbers\n    return a + b"
        for mode in codecard.MODES:
            for theme, chrome in zip(codecard.THEMES, codecard.CHROMES):
                sc = {
                    "type": "code",
                    "code": "+ return a + b\n- return a" if mode == "diff" else snippet,
                    "language": "python",
                    "mode": mode,
                    "theme": theme,
                    "chrome": chrome,
                    "title": "math_util.py",
                    "focus": [1, 3],
                    "steps": [{"at": 0.0, "focus": [1], "caption": "Signature"}, {"at": 0.5, "focus": [3], "caption": "Result"}],
                }
                im = codecard.code_frame(sc, t=0.6, d=1.2, w=320, h=180, scale=1)
                self.assertEqual(im.size, (320, 180))


class StillsAndStorycheckIntegrationTests(unittest.TestCase):
    def test_storycheck_accepts_series_bento_and_code(self):
        sb = {
            "aspect": "16:9",
            "scenes": [
                {"type": "stat", "value": "3x", "label": "faster metric", "seconds": 2.5},
                {"type": "chart", "chart_type": "donut", "title": "Share", "labels": ["One", "Two"], "series": [{"name": "Run", "values": [40, 60]}], "seconds": 3.5},
                {"type": "bento", "title": "Summary", "cards": [{"label": "Items", "value": "18"}, {"label": "Rate", "value": "95%"}], "seconds": 3.5},
                {"type": "code", "language": "python", "mode": "focus", "code": "x = 1\nprint(x)", "focus": [2], "seconds": 3.5},
            ],
        }
        findings = storycheck.check(sb, learn=False)
        self.assertFalse(any(f.code == "empty" for f in findings))
        self.assertEqual(storycheck.empty({"type": "bento"}), "no cards yet")
        self.assertEqual(storycheck.empty({"type": "code"}), "no code yet")
        self.assertIsNotNone(storycheck.empty({"type": "chart"}))

    def test_stills_render_at_1x_without_polluting_cache_and_final_uses_2x(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            cache_dir = tdir / "cache"
            stills_dir = tdir / "stills"
            out_final = tdir / "final.mp4"

            sb = {
                "aspect": "16:9",
                "fps": 10.0,
                "transition": "cut",
                "camera": False,
                "_cache_dir": str(cache_dir),
                "scenes": [
                    {"type": "chart", "chart_type": "donut", "title": "Split", "labels": ["Alpha", "Beta"], "series": [{"name": "Share", "values": [35, 65]}], "seconds": 0.6},
                    {"type": "bento", "title": "Stats", "cards": [{"label": "A", "value": "12"}, {"label": "B", "value": "24"}], "seconds": 0.6},
                    {"type": "code", "code": "def f(x):\n    return x * 2", "mode": "reveal", "seconds": 0.6},
                ],
            }

            seen_scales = []
            orig_chart_frame = charts.chart_frame

            def spy_chart(*args, **kwargs):
                seen_scales.append(layout.ssaa_scale())
                return orig_chart_frame(*args, **kwargs)

            old_draft = media.DRAFT
            media.DRAFT = False
            try:
                with mock.patch.dict(os.environ, {"VENUS_CACHE_MB": "128"}):
                    with mock.patch("alvenus.charts.chart_frame", side_effect=spy_chart):
                        files = stills.make(dict(sb), "320x180", stills_dir, lambda d, v, sz: story.build(d, v, sz, fps=10.0), moving=False)
                    self.assertTrue((stills_dir / "stills.jpg").exists())
                    self.assertGreater(len(files), 0)
                    # Stills ran cleanly at 1x SSAA and wrote 0 entries to shared scene cache.
                    self.assertTrue(all(s == 1 for s in seen_scales))
                    sc_cache = cache.SceneCache(root=cache_dir, max_mb=128)
                    self.assertEqual(sc_cache.stats()["files"], 0)

                    # Final non-draft build runs at 2x SSAA and renders MP4 cleanly.
                    seen_scales.clear()
                    with mock.patch("alvenus.charts.chart_frame", side_effect=spy_chart):
                        story.build(dict(sb), out_final, "320x180", fps=10.0)
                    self.assertTrue(out_final.exists())
                    self.assertGreater(media.duration(out_final), 1.5)
                    self.assertTrue(all(s == 2 for s in seen_scales))
                    self.assertEqual(sc_cache.stats()["files"], 3)
            finally:
                media.DRAFT = old_draft


if __name__ == "__main__":
    unittest.main()
