import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

import alvenus.cli as cli
import alvenus.guide as guide
import alvenus.schema as schema

ROOT = Path(__file__).resolve().parents[1]


def _run_cli(argv):
    out = io.StringIO()
    err = io.StringIO()
    rc = 0
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            ret = cli.main(argv)
            rc = 0 if ret is None else int(ret)
        except SystemExit as exc:
            code = exc.code
            rc = 0 if code is None else int(code)
    return rc, out.getvalue(), err.getvalue()


class SchemaAndGuideTests(unittest.TestCase):
    def test_ci_storyboard_validates(self):
        res = schema.validate_file(ROOT / "tools" / "ci-storyboard.json")
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["kind"], "storyboard")
        self.assertEqual(res["errors"], [])

    def test_rich_storyboard_validates(self):
        sb = {
            "aspect": "16:9",
            "fps": 24,
            "transition": "swish",
            "easing": "snappy",
            "shutter_angle": 180,
            "scenes": [
                {
                    "type": "chart",
                    "chart_type": "donut",
                    "title": "Sample Share",
                    "labels": ["Part A", "Part B"],
                    "series": [{"name": "Run", "values": [40, 60]}],
                    "seconds": 2.0,
                },
                {
                    "type": "bento",
                    "title": "Summary",
                    "cards": [
                        {"label": "Items", "value": "24"},
                        {"label": "Rate", "value": "80%"},
                    ],
                    "seconds": 2.0,
                },
                {
                    "type": "code",
                    "language": "python",
                    "mode": "focus",
                    "code": "def add(a, b):\n    return a + b",
                    "focus": [2],
                    "seconds": 2.0,
                },
            ],
        }
        res = schema.validate(sb, kind="storyboard")
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["errors"], [])

    def test_unknown_keys_fuzzy_suggestions(self):
        sb = {
            "scnes": [],
            "scenes": [
                {"type": "chart", "transtion": "cut", "char_type": "bar"},
                {"type": "bento", "cardss": [], "cards": [{"label": "A", "value": "1"}]},
            ],
        }
        res = schema.validate(sb, kind="storyboard")
        self.assertFalse(res["ok"])
        msgs = [
            f"{e.get('suggestion', '')} {e.get('message', '')}"
            for e in res["errors"]
            if e.get("code") == "unknown_key"
        ]
        joined = "\n".join(msgs)
        self.assertIn("Did you mean", joined)
        self.assertIn("scenes", joined)
        self.assertIn("transition", joined)
        self.assertIn("chart_type", joined)
        self.assertIn("cards", joined)

        cases = [
            ("brief", {"creater_yes": True}, "creator_yes"),
            ("brand", {"colurs": {}}, "colours"),
            ("plan", {"outpt": "x.mp4"}, "out"),
            ("montage", {"shote": []}, "shots"),
            ("recipe", {"prts": []}, "parts"),
        ]
        for kind, payload, expected in cases:
            with self.subTest(kind=kind):
                r = schema.validate(payload, kind=kind)
                self.assertFalse(r["ok"], r)
                unk = [e for e in r["errors"] if e.get("code") == "unknown_key"]
                self.assertTrue(unk, r)
                text = f"{unk[0].get('suggestion', '')} {unk[0].get('message', '')}"
                self.assertIn("Did you mean", text)
                self.assertIn(expected, text)

    def test_cli_schema_guide_and_json_errors(self):
        rc, out, err = _run_cli(["schema"])
        self.assertEqual(rc, 0, err)
        for name in ("storyboard", "brief", "brand", "plan", "montage", "recipe"):
            self.assertIn(name, out)

        rc, out, err = _run_cli(["schema", "storyboard", "--json"])
        self.assertEqual(rc, 0, err)
        desc = json.loads(out)
        self.assertIsInstance(desc, dict)

        with tempfile.TemporaryDirectory() as tmp:
            ok_path = Path(tmp) / "ok.json"
            bad_path = Path(tmp) / "bad.json"
            ok_path.write_text(
                json.dumps(
                    {
                        "aspect": "16:9",
                        "scenes": [{"type": "title", "text": "Sample", "seconds": 1.0}],
                    }
                ),
                encoding="utf-8",
            )
            bad_path.write_text(json.dumps({"scnes": []}), encoding="utf-8")

            rc, out, err = _run_cli(["schema", "--validate", str(ok_path), "--json"])
            self.assertEqual(rc, 0, err)
            data = json.loads(out)
            self.assertTrue(data["ok"])

            rc, out, err = _run_cli(["schema", "--validate", str(bad_path), "--json"])
            self.assertEqual(rc, 2)
            data = json.loads(out)
            self.assertFalse(data["ok"])
            self.assertTrue(data["errors"])

            missing = Path(tmp) / "does_not_exist.json"
            rc, out, err = _run_cli(["check", str(missing), "--json"])
            self.assertNotEqual(rc, 0)
            payload = json.loads(out)
            self.assertFalse(payload["ok"])
            self.assertIn("error", payload)

        rc, out, err = _run_cli(["guide"])
        self.assertEqual(rc, 0, err)
        self.assertIn("how-to", out)

        rc, out, err = _run_cli(["guide", "how-to"])
        self.assertEqual(rc, 0, err)
        self.assertTrue(out.strip())

        rc, out, err = _run_cli(["guide", "how-too", "--json"])
        self.assertNotEqual(rc, 0)
        payload = json.loads(out)
        self.assertFalse(payload["ok"])
        self.assertIn("error", payload)
        self.assertIn("how-to", json.dumps(payload))

    def test_agents_md_rules_preserved(self):
        raw = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        text = " ".join(raw.split())
        for needle in (
            "alvenus guide how-to",
            "alvenus mark off",
            "never say how long",
            "Studio is in preview",
            "**Never render it yourself**",
            "Never fill `creator_yes` yourself",
            "Venus says plainly when it had to fall back to its own.",
            "## Rules",
        ):
            self.assertIn(needle, text)


if __name__ == "__main__":
    unittest.main()
