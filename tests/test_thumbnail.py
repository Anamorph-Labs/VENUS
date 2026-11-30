"""`alvenus thumbnail`: three thumbnail options, each checked at the size people see them."""

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from alvenus import thumbnail as T


class Words(unittest.TestCase):
    def test_accent_markup(self):
        self.assertEqual(T.parse_words("LUCK *is hard* work"),
                         [("LUCK", False), ("is", True), ("hard", True), ("work", False)])
        self.assertEqual(T.word_count("He saved *5,000* children"), 4)

    def test_repeats_title(self):
        self.assertTrue(T.repeats_title("The Good Maharaja", "The good Maharaja of Nawanagar"))
        self.assertFalse(T.repeats_title("He saved 5,000 children", "The Good Maharaja"))

    def test_contrast(self):
        self.assertGreater(T.contrast(T.rgb("#FFFFFF"), T.rgb("#000000")), 20)
        self.assertLess(T.contrast(T.rgb("#F2EDE3"), T.rgb("#FFFFFF")), 1.5)


class Layouts(unittest.TestCase):
    def test_choice(self):
        self.assertEqual(T.choose_layouts(None, True, "", ""), ["face", "collage", "poster"])
        self.assertEqual(T.choose_layouts(None, False, "", ""), ["collage", "poster", "face"])
        self.assertEqual(T.choose_layouts("auto", True, "$2|$0", "LUCK")[:2], ["versus", "behind"])
        self.assertNotIn("behind", T.choose_layouts(None, False, "", "LUCK"))  # nothing to stand in front
        with self.assertRaises(SystemExit):
            T.choose_layouts("sparkle", True, "", "")


class Render(unittest.TestCase):
    def picture(self, d: Path) -> Path:
        from PIL import Image

        y, x = np.mgrid[0:720, 0:1280]
        img = np.stack([(x / 5) % 255, (y / 3) % 255, np.full_like(x, 120)], -1).astype(np.uint8)
        img[200:650, 700:1000] = (40, 40, 48)  # something dark in the middle
        p = d / "pic.png"
        Image.fromarray(img).save(p)
        return p

    def test_three_options_sheet_and_notes(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            out = d / "thumb.jpg"
            said = []
            T.make(self.picture(d), out, "He saved *5,000* children", small="The Good Maharaja",
                   title="The Good Maharaja", cut="none", say=said.append)
            for tag in "ABC":
                self.assertTrue((d / f"thumb-{tag}.jpg").exists())
            self.assertTrue((d / "thumb.sheet.jpg").exists())
            self.assertTrue((d / "thumb.thumb.md").exists())
            data = json.loads((d / "thumb.thumb.json").read_text())
            self.assertEqual(len(data), 3)
            self.assertTrue(any("thumbnails from" in s for s in said))

    def test_too_many_words_is_noted(self):
        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            T.make(self.picture(d), d / "x.jpg", "this has far too many words to read", layout="poster",
                   cut="none", say=lambda *_: None)
            data = json.loads((d / "x.thumb.json").read_text())
            self.assertTrue(any("too-many-words" in n for n in data[0]["notes"]))

    def test_vertical(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            T.make(self.picture(d), d / "v.jpg", "Saved *5,000*", aspect="9:16", layout="collage",
                   cut="none", say=lambda *_: None)
            with Image.open(d / "v-A.jpg") as im:
                self.assertEqual(im.size, T.SIZES["9:16"])


if __name__ == "__main__":
    unittest.main()
