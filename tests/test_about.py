"""`alvenus about`: what this Venus can do and can't, read from the code itself."""

import json
import subprocess
import sys
import unittest


def run(*a):
    return subprocess.run([sys.executable, "-m", "alvenus", "about", *a], capture_output=True, text=True, check=True).stdout


class About(unittest.TestCase):
    def test_lists_real_commands_and_limits(self):
        d = json.loads(run("--json"))
        names = {c["name"] for c in d["commands"]}
        self.assertTrue({"cut", "montage", "make", "about", "check"} <= names)
        self.assertFalse(names & {"studio", "ideas"})  # preview commands stay hidden
        self.assertTrue(all(c["does"] for c in d["commands"]))
        self.assertTrue(d["does_not"] and all(x["instead"] for x in d["does_not"]))
        self.assertTrue(any("whose step" in r for r in d["rules_for_your_ai"]))

    def test_commands_it_names_exist(self):
        have = {c["name"] for c in json.loads(run("--json"))["commands"]}
        self.assertTrue({"picture", "sfx", "suggest"} <= have)  # named in its "instead" lines
        self.assertIn("It does not:", run())

    def test_calm_voice_direction_by_default(self):
        d = json.loads(run("--json"))
        self.assertIn("Calm", d["voice_direction"])
        self.assertTrue(any("calm by default" in r for r in d["rules_for_your_ai"]))


if __name__ == "__main__":
    unittest.main()
