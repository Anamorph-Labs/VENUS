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
        self.assertEqual(T.choose_layouts(None, True, "", ""), ["face", "collage", "poster"])  # --layout names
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


class Designs(unittest.TestCase):
    def test_settings_mix_and_refuse(self):
        d = T.design(T.PRESETS["face"], {"subject": "left", "size": "5"})
        self.assertEqual((d["background"], d["subject"], d["size"]), ("photo", "left", 1.3))  # kept in range
        self.assertEqual(T.parse_design("subject=left, caps=false"), {"subject": "left", "caps": "false"})
        self.assertFalse(T.design(None, {"caps": "false"})["caps"])
        with self.assertRaises(SystemExit):
            T.design(None, {"subjet": "left"})
        with self.assertRaises(SystemExit):
            T.design(None, {"background": "lava"})

    def test_options_by_kind_and_taste(self):
        from alvenus import thumbstyle as S

        self.assertEqual([o["label"] for o in S.options(None, "documentary", True, "", "")], S.BY_KIND["documentary"])
        liked = S.options(None, None, True, "", "", taste_score=lambda n: 3 if n == "thumbnail:archive" else 0)
        self.assertEqual(liked[0]["label"], "archive")
        self.assertEqual(len({o["label"] for o in liked}), 3)
        with self.assertRaises(SystemExit):
            S.options("no-such-style", None, True, "", "")

    def test_every_ready_style_draws(self):
        from alvenus import thumbstyle as S

        with tempfile.TemporaryDirectory() as t:
            d = Path(t)
            pic = Render().picture(d)
            names = [n for n in S.BUILTIN if n != "big-number"]
            for aspect in ("16:9", "9:16"):
                for k in range(0, len(names), 3):
                    T.make(pic, d / f"s{k}.jpg", "Saved *5,000* lives", style=",".join(names[k:k + 3]), behind="5,000",
                           aspect=aspect, cut="none", say=lambda *_: None)
            T.make(pic, d / "v.jpg", "Two prices", style="big-number", versus="$2|$0", cut="none", say=lambda *_: None)
            self.assertTrue((d / "v-A.jpg").exists())


class Fonts(unittest.TestCase):
    def test_light_heading_keeps_venus_bold(self):
        notes = []
        f = T.fonts({"fonts": {"heading": str(T.FONT_FILES["serif"])}}, notes=notes)
        self.assertEqual(f["heavy"], str(T.FONT_FILES["heavy"]))
        self.assertTrue(any("light" in n for n in notes))

    def test_heavy_heading_and_font_flag(self):
        bold = str(T.FONT_FILES["sans"])
        self.assertEqual(T.fonts({"fonts": {"heading": bold}})["heavy"], bold)
        mono = str(Path(T.FONT_FILES["sans"]).with_name("DMMono-Regular.ttf"))
        f = T.fonts(None, main=mono)
        self.assertTrue(all(f[k] == mono for k in T.MAIN_TYPES))
        with self.assertRaises(SystemExit):
            T.fonts(None, main="/no/such/font.ttf")


class Learn(unittest.TestCase):
    def test_learns_and_explains(self):
        import os
        from unittest import mock

        from PIL import Image, ImageDraw

        from alvenus import thumbstyle as S

        with tempfile.TemporaryDirectory() as t, mock.patch.dict(os.environ, {"VENUS_HOME": t}):
            refs = Path(t) / "refs"
            refs.mkdir()
            for k in range(3):
                im = Image.new("RGB", (1280, 720), (240, 236, 228))
                g = ImageDraw.Draw(im)
                for r in range(3):  # "words": sharp dark bars at the top left
                    g.rectangle([60, 60 + r * 90, 560 - k * 30, 120 + r * 90], fill=(20, 20, 24))
                im.save(refs / f"r{k}.png")
            style, path, rep = S.learn([refs], "mine", cut="none", see=False, say=lambda *_: None)
            self.assertTrue(path.exists())
            self.assertEqual(style["variants"][0]["design"]["background"], "flat")
            self.assertIn("Not measured: the kind of type", rep)
            self.assertIn("mine", S.names())
            opts = S.options("mine", None, False, "", "")
            self.assertTrue(opts and opts[0]["recipe"] == "compose")
            S.sheet(style, Path(t) / "sheet.jpg")
            with self.assertRaises(SystemExit):
                S.learn([refs], "bad name!", cut="none", see=False, say=lambda *_: None)


class Brief(unittest.TestCase):
    """Venus designs a thumbnail from the creator's answers, never from a guess."""

    KIT = {"colours": {}, "background": "#F6F2EA", "text": "#22201D", "accent": "#2B4A78"}

    def filled(self, d: Path, **design) -> dict:
        from PIL import Image

        from alvenus import thumbbrief as B

        pic = d / "pic.png"
        Image.new("RGB", (320, 180), (200, 190, 170)).save(pic)
        b = B.new(str(pic))
        b.update({"about": "a film about a tool that tells videos as stories", "title": "none yet", "where": "youtube",
                  "viewer": "people who make short videos", "feeling": "calm, elegant",
                  "words": "Tell it like a *story*", "words_from": "the video says it", "small": "",
                  "picture": {"file": str(pic), "why": "the strongest single image in the film"},
                  "references": "none",
                  "playback": "A 16:9 YouTube thumbnail, calm and light, serif words, no capitals.",
                  "creator_yes": "yes, go"})
        b["design"] = dict({"colours": "brand kit", "light_or_dark": "light", "type": "serif", "photo": "bw",
                            "busy_or_calm": "calm", "avoid": ["capitals"]}, **design)
        return b

    def test_empty_brief_is_not_clear(self):
        from alvenus import thumbbrief as B

        probs = B.problems(B.new(""), None, self.KIT)
        for k in ("about", "where", "feeling", "words", "picture", "design.type", "references", "playback", "creator_yes"):
            self.assertTrue(any(p.startswith(k) for p in probs), k)

    def test_filled_brief_is_clear(self):
        from alvenus import thumbbrief as B

        with tempfile.TemporaryDirectory() as t:
            b = self.filled(Path(t))
            self.assertEqual(B.problems(b, Path(t), self.KIT), [])
            self.assertTrue(any("brand kit" in p and "no kit" in p for p in B.problems(b, Path(t), None)))
            b["creator_yes"] = ""
            self.assertTrue(any(p.startswith("creator_yes") for p in B.problems(b, Path(t), self.KIT)))

    def test_answers_steer_the_design(self):
        from alvenus import thumbbrief as B

        with tempfile.TemporaryDirectory() as t:
            calm = B.plan(self.filled(Path(t)))
            self.assertEqual(calm["aspect"], "16:9")
            self.assertEqual(calm["fit"]["background"], ["flat"])
            self.assertFalse(calm["design_over"]["caps"])
            self.assertIn("quiet-poster", calm["style"].split(","))
            bold = B.plan(dict(self.filled(Path(t), light_or_dark="dark", type="heavy", photo="colour",
                                           busy_or_calm="busy", avoid=["sparkles"]), feeling="bold, dramatic",
                               where="shorts"))
            self.assertEqual(bold["aspect"], "9:16")
            self.assertIn("dark", bold["fit"]["background"])
            self.assertIn("bold-face", bold["style"].split(","))
            self.assertNotEqual(calm["style"], bold["style"])
            self.assertTrue(any("to check by eye" in w and "sparkles" in w for w in bold["why"]))
            # three designs that still look different once the creator's choices are applied
            self.assertEqual(len(set(bold["style"].split(","))), 3)

    def test_draws_nothing_without_a_brief(self):
        from alvenus.cli import main

        with tempfile.TemporaryDirectory() as t, self.assertRaises(SystemExit) as e:
            main(["thumbnail", str(Path(t) / "v.mp4"), "--words", "x", "--out", str(Path(t) / "t.jpg")])
        self.assertIn("brief", str(e.exception.code))
