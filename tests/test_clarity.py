"""Venus draws a line: nothing is laid out until the ask is clear (references
read, the understanding played back, the creator's yes to it)."""

import json
import os
import tempfile
import time
import unittest
from pathlib import Path

from alvenus.brief import clarity, new, problems

FILLED = dict(audience="phone users", point="Cold slows the battery.", kind="explainer", seconds=30, aspect="9:16",
              mood="curious")
PLAY = "A 30 second 9:16 explainer, curious, opening on the dead phone in the snow."


class Clarity(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def codes(self, b):
        return [x.split(":")[0] for x in clarity(b, self.tmp)]

    def test_a_new_brief_is_not_clear(self):
        self.assertEqual(self.codes(new("an idea")), ["references", "playback", "creator_yes"])

    def test_clear_with_no_references(self):
        b = new("x")
        b.update(FILLED, references="none", playback=PLAY, creator_yes="yes, go")
        self.assertEqual(problems(b, self.tmp), [])

    def test_a_short_playback_is_not_enough(self):
        b = new("x")
        b.update(FILLED, references="none", playback="ok sounds good", creator_yes="yes")
        self.assertEqual(self.codes(b), ["playback"])

    def test_references_must_be_read_first(self):
        ref = self.tmp / "ref.mp4"
        ref.write_bytes(b"x")
        b = new("x")
        b.update(FILLED, references=[{"file": "ref.mp4", "take": "its rhythm and its opening"}], playback=PLAY, creator_yes="yes")
        self.assertTrue(any("not read yet" in x for x in clarity(b, self.tmp)))
        (self.tmp / "ref.read.json").write_text(json.dumps({"file": str(ref)}))
        self.assertEqual(clarity(b, self.tmp), [])
        later = time.time() + 5
        os.utime(ref, (later, later))  # the reference changed after it was read
        self.assertTrue(any("read it again" in x for x in clarity(b, self.tmp)))

    def test_a_reference_says_what_is_taken_and_exists(self):
        b = new("x")
        b.update(FILLED, references=[{"file": "missing.mp4"}], playback=PLAY, creator_yes="yes")
        self.assertTrue(any("can't find" in x for x in clarity(b, self.tmp)))
        (self.tmp / "a.mp4").write_bytes(b"x")
        (self.tmp / "a.read.json").write_text("{}")
        b["references"] = ["a.mp4"]
        self.assertTrue(any("what you take" in x for x in clarity(b, self.tmp)))


if __name__ == "__main__":
    unittest.main()
