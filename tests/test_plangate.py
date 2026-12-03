"""No cut and no music edit before its plan is approved (the same line `make` holds for storyboards)."""

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from alvenus import approval, plangate


def venus(*args, cwd):
    return subprocess.run([sys.executable, "-m", "alvenus", *args], cwd=cwd, capture_output=True, text=True)


class Plans(unittest.TestCase):
    def test_knows_a_plan_from_a_storyboard(self):
        self.assertEqual(plangate.kind({"shots": [], "music": "s.mp3"}), "montage")
        self.assertEqual(plangate.kind({"takes": ["a.mp4"], "picks": {}, "script": "s.txt"}), "cut")
        self.assertIsNone(plangate.kind({"scenes": [{"type": "title"}]}))

    def test_only_the_approved_plan_passes(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "reel.montage.json"
            plan = {"_how_to_use": "...", "look": "warm", "shots": [{"clip": "a.mp4", "start": 1.5, "length": 0.5}]}
            self.assertEqual(plangate.approved(p, plan), (False, "not approved yet"))
            p.write_text(json.dumps(plan), encoding="utf-8")
            approval.approve(p, "Asha")
            self.assertTrue(plangate.approved(p, plan)[0])
            self.assertTrue(plangate.approved(p, {**plan, "_how_to_use": "other help text"})[0])
            ok, why = plangate.approved(p, {**plan, "look": "mono"})
            self.assertFalse(ok)
            self.assertIn("changed since Asha approved it", why)

    def test_what_the_last_cut_used_is_not_a_choice(self):
        plan = {"takes": ["a.mp4"], "picks": {}, "script": "s.txt", "chosen_now": {"1": 2}}
        self.assertEqual(approval.fingerprint(plan), approval.fingerprint({**plan, "chosen_now": {"1": 5}}))
        self.assertNotEqual(approval.fingerprint(plan), approval.fingerprint({**plan, "picks": {"1": 5}}))


@unittest.skipUnless(shutil.which("ffmpeg"), "needs FFmpeg")
class MusicEdit(unittest.TestCase):
    def test_montage_stops_at_the_plan_until_the_yes(self):
        with tempfile.TemporaryDirectory() as d:
            for i in (1, 2, 3):
                subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s=320x180:r=30:d=4,hue=h={i * 90}",
                                "-pix_fmt", "yuv420p", f"{d}/c{i}.mp4"], check=True)
            subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=f=220:d=4,apulsator=hz=2", f"{d}/song.wav"], check=True)
            make = ("montage", "--clips", d, "--music", "song.wav", "--out", "reel.mp4", "--aspect", "16:9", "--draft")
            r = venus(*make, cwd=d)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertIn("no video yet", r.stdout)
            self.assertFalse((Path(d) / "reel.mp4").exists())
            self.assertTrue((Path(d) / "reel.montage.json").exists())
            self.assertTrue((Path(d) / "reel.plan.jpg").exists())

            r = venus("approve", "reel.montage.json", "--by", "Asha", cwd=d)
            self.assertIn("alvenus montage --plan", r.stdout)
            r = venus("montage", "--plan", "reel.montage.json", "--draft", cwd=d)
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue((Path(d) / "reel.mp4").exists())

            (Path(d) / "reel.mp4").unlink()
            r = venus("montage", "--plan", "reel.montage.json", "--look", "mono", "--draft", cwd=d)  # a change typed on top
            self.assertIn("changed since Asha approved it", r.stdout)
            self.assertFalse((Path(d) / "reel.mp4").exists())


if __name__ == "__main__":
    unittest.main()
