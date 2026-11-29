"""Batch 3 of lessons from real edits: how-tos explain what they name, end each
step on its result, show an AI chat as a chat and re-check the real route;
screen captures match the video's look; stills of changed scenes before any
render; a boost uses only the sound already there; short caption cards stay
until their last word has landed."""

import sys
import json
import subprocess
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from alvenus import approval, chatui, storycheck, style, themecheck
from alvenus.finish import lift_chain
from alvenus.graphics import result_events
from alvenus.wordtime import Word


def codes(sb):
    return [f.code for f in storycheck.check(sb, learn=False)]


def howto(scenes, **more):
    return {"kind": "how-to", "aspect": "16:9", "scenes": scenes, **more}


class HowToChecks(unittest.TestCase):
    def test_named_thing_must_be_explained(self):
        sb = howto([{"type": "text", "text": "You need Homebrew.", "seconds": 3}])
        self.assertIn("named-unexplained", codes(sb))
        sb["scenes"][0]["text"] = "You need Homebrew, a free app you get from brew.sh."
        self.assertNotIn("named-unexplained", codes(sb))

    def test_step_ends_on_its_result(self):
        step = {"type": "text", "text": "Click Install.", "seconds": 3, "beat": "step"}
        self.assertIn("no-result", codes(howto([step])))
        step["result"] = "Installed"
        self.assertNotIn("no-result", codes(howto([step])))
        step["seconds"] = 1.0
        self.assertIn("result-short", codes(howto([step])))

    def test_plain_card_for_a_chat_is_flagged(self):
        sb = howto([{"type": "text", "text": "Or ask your AI to do it.", "seconds": 3, "alternative": "Another way"}])
        self.assertIn("chat-plain", codes(sb))

    def test_live_route_needs_a_recent_check(self):
        sb = howto([{"type": "text", "text": "Go to the download page.", "seconds": 3}])
        self.assertIn("route-unchecked", codes(sb))
        import time
        sb["route_checked"] = time.strftime("%Y-%m-%d")
        self.assertNotIn("route-unchecked", codes(sb))

    def test_not_a_howto_stays_quiet(self):
        sb = {"aspect": "16:9", "scenes": [{"type": "text", "text": "You need Homebrew.", "seconds": 3}]}
        self.assertFalse({"named-unexplained", "route-unchecked"} & set(codes(sb)))


class ResultBeat(unittest.TestCase):
    def test_tick_and_word_hold_to_the_end(self):
        ev = result_events("Downloaded", 2.0, 5.0, 1920, 1080, "#1F3A6E")
        self.assertTrue(ev)
        self.assertTrue(any("Downloaded" in e for e in ev))
        self.assertTrue(all(",0:00:05.00," in e for e in ev), ev)

    def test_no_room_no_result(self):
        self.assertEqual(result_events("Done", 2.0, 2.3, 1920, 1080, "#1F3A6E"), [])


class ChatStandIn(unittest.TestCase):
    spec = {"ask": "How do I install it?", "reply": "Paste one line into the terminal and press Enter."}

    def test_it_plays_in_order(self):
        tl = chatui.timeline(self.spec["ask"], self.spec["reply"], 6.0)
        self.assertLess(tl["type"], tl["send"])
        self.assertLess(tl["send"], tl["dots"])
        self.assertLess(tl["dots"], tl["reply"])
        words = len(self.spec["reply"].split())
        self.assertLessEqual(tl["reply"] + tl["per_word"] * words, 6.0)  # all the reply is there before the end

    def test_frames_change_and_need_both_parts(self):
        a = np.asarray(chatui.frame(self.spec, 0.2, 6.0, 640, 360), np.int16)
        b = np.asarray(chatui.frame(self.spec, 5.5, 6.0, 640, 360), np.int16)
        self.assertGreater(np.abs(a - b).mean(), 1.0)
        self.assertEqual(len(chatui.parts_missing({"ask": "Hi"})), 1)
        self.assertEqual(chatui.parts_missing(self.spec), [])


class ScreenTheme(unittest.TestCase):
    def test_dark_screen_in_a_light_video(self):
        with tempfile.TemporaryDirectory() as d:
            dark, light = Path(d) / "dark.png", Path(d) / "light.png"
            Image.new("RGB", (64, 64), (18, 18, 20)).save(dark)
            Image.new("RGB", (64, 64), (240, 236, 228)).save(light)
            sb = {"theme": "light", "scenes": [{"type": "image", "file": str(dark), "screen": True},
                                               {"type": "image", "file": str(light)}]}
            got = themecheck.clashes(sb)
            self.assertEqual([i for i, _, _ in got], [1])
            self.assertIn("light mode", themecheck.advice(got[0][1], got[0][2]))
            sb["scenes"][0]["file"] = str(light)
            self.assertEqual(themecheck.clashes(sb), [])


class StillsBeforeRender(unittest.TestCase):
    def test_changed_scenes_need_seeing(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "sb.json"
            sb = {"aspect": "16:9", "scenes": [{"type": "text", "text": "One", "seconds": 2},
                                               {"type": "text", "text": "Two", "seconds": 2}]}
            p.write_text(json.dumps(sb), encoding="utf-8")
            self.assertEqual(approval.unseen(p), [1, 2])  # nothing approved yet: every scene is new
            approval.mark_seen(p, [1, 2])
            self.assertEqual(approval.unseen(p), [])
            approval.approve(p, "test")
            sb["scenes"][1]["text"] = "Two, changed"
            p.write_text(json.dumps(sb), encoding="utf-8")
            self.assertEqual(approval.changed_scenes(p), [2])
            self.assertEqual(approval.unseen(p), [2])
            approval.mark_seen(p, [2])
            self.assertEqual(approval.unseen(p), [])

    def test_approve_refuses_unseen_changes(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "sb.json"
            p.write_text(json.dumps({"aspect": "16:9", "scenes": [{"type": "text", "text": "One", "seconds": 2}]}))
            r = subprocess.run([sys.executable, "-m", "alvenus", "approve", str(p), "--by", "test", "--anyway", "a test"],
                               capture_output=True, text=True)
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("stills", r.stdout + r.stderr)
            r = subprocess.run([sys.executable, "-m", "alvenus", "approve", str(p), "--by", "test", "--anyway", "a test", "--no-stills", "a test"],
                               capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)


class SoundLift(unittest.TestCase):
    def test_only_the_sound_already_there(self):
        chain, note = lift_chain(True)
        self.assertIn("bass=", chain)
        self.assertIn("no new sounds", note)
        for word in ("amovie", "sine", "anoisesrc", "amix"):  # nothing new comes in
            self.assertNotIn(word, chain)
        self.assertEqual(lift_chain(None), ("", ""))
        self.assertEqual(lift_chain({"level": 0}), ("", ""))
        self.assertIn("volume=9.0dB", lift_chain({"level": 40})[0])  # kept within reason

    def test_filters_run(self):
        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "x.wav"
            chain, _ = lift_chain({"level": 2, "low": 3, "space": 0.4, "width": 0.4})
            subprocess.run(["ffmpeg", "-nostdin", "-v", "error", "-y", "-f", "lavfi", "-i", "sine=220:d=0.5",
                            "-af", f"aformat=channel_layouts=stereo{chain},alimiter=limit=0.89:level=false", str(out)], check=True)
            self.assertTrue(out.exists())


class CardsSettle(unittest.TestCase):
    def test_quick_card_joins_its_neighbour(self):
        ws = [Word("Go", 0.0, 0.2, 0), Word("now.", 0.2, 0.4, 0), Word("Then", 0.5, 0.7, 0), Word("wait.", 0.7, 0.9, 0)]
        got = style.settle([ws[:2], ws[2:]])
        self.assertEqual(len(got), 1)

    def test_next_card_waits_when_it_cannot_join(self):
        a = [Word("One", 0.0, 0.2, 0), Word("two.", 0.2, 0.4, 0)]
        b = [Word("Three", 0.45, 0.6, 1), Word("four", 0.6, 0.8, 1), Word("five", 1.4, 1.6, 1)]
        got = style.settle([a, b])
        self.assertEqual(len(got), 2)
        ready = a[-1].start + style.LAND + style.SETTLE
        self.assertGreaterEqual(got[1][0].start, ready - 1e-6)
        self.assertLess(got[1][0].start, got[1][1].start)  # still one after another
        self.assertEqual(got[1][2].start, 1.4)  # words already late enough keep their time
        self.assertGreaterEqual(style.card_end(got[0], got[1][0].start, 0.2), ready - 1e-6)

    def test_every_card_holds_its_last_word(self):
        ws = [Word(t, 0.3 * k, 0.3 * k + 0.25, 0 if k < 4 else 1) for k, t in enumerate(
            "One two three. Four five six seven, eight nine.".split())]
        groups = style.chunks(ws, False)
        for g, nxt in zip(groups, groups[1:]):
            self.assertGreaterEqual(nxt[0].start - g[-1].start, style.LAND + style.SETTLE - 1e-6)


if __name__ == "__main__":
    unittest.main()
