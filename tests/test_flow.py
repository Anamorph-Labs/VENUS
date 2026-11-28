import unittest

from alvenus import flow
from alvenus.storycheck import check


def pics(n, **extra):
    return [dict({"type": "image", "file": f"p{i}.png", "seconds": 2.0}, **extra) for i in range(n)]


class Flow(unittest.TestCase):
    def test_one_camera_carries_across_the_cuts(self):
        scenes = pics(3)
        notes = flow.plan(scenes, {"flow": True}, 160, 90, measure=lambda sc, a: (0.5, 0.5))
        self.assertTrue(notes)
        moves = [sc["_move"] for sc in scenes]
        rates = [(m[1] - m[0]) / 2.0 for m in moves]
        self.assertAlmostEqual(rates[0], rates[1], places=3)  # the same speed in every shot
        self.assertGreater(rates[0], 0)
        self.assertTrue(all(m[4] > m[2] for m in moves))  # the same drift direction, shot after shot

    def test_turns_and_opt_outs(self):
        scenes = pics(2) + [{"type": "image", "file": "x.png", "seconds": 2, "move": "left"}]
        flow.plan(scenes, {"flow": True}, 160, 90, measure=lambda sc, a: (0.5, 0.5))
        self.assertLess(scenes[2]["_move"][4], scenes[2]["_move"][2])  # turned to the left there
        own = pics(2, push=0.1)
        flow.plan(own, {"flow": True}, 160, 90, measure=lambda sc, a: (0.5, 0.5))
        self.assertNotIn("_move", own[0])  # a scene's own push wins
        off = pics(2)
        self.assertEqual(flow.plan(off, {}, 160, 90), [])  # off unless asked, or a story/travel brief
        self.assertTrue(flow.on({"brief": {"kind": "story"}}))

    def test_next_subject_lands_where_the_eye_was(self):
        spots = iter([(0.7, 0.5), (0.3, 0.5)])
        scenes = pics(2)
        flow.plan(scenes, {"flow": True}, 160, 90, measure=lambda sc, a: next(spots))
        z, cx = scenes[1]["_move"][0], scenes[1]["_move"][2]
        self.assertLess(cx, 0.5)  # framed toward its subject on the left, to carry the eye

    def test_check_warns_on_slideshow_and_no_thread(self):
        sb = {"brief": {"kind": "story"}, "scenes": pics(6)}
        codes = {f.code: f.level for f in check(sb, learn=False)}
        self.assertEqual(codes.get("slideshow"), "weak")
        self.assertEqual(codes.get("no-thread"), "note")
        mostly_footage = pics(2) + [{"type": "clip", "file": f"c{i}.mp4", "seconds": 2} for i in range(4)]
        self.assertNotIn("slideshow", {f.code for f in check({"brief": {"kind": "story"}, "scenes": mostly_footage}, learn=False)})
        people = [dict(sc, cast=[f"person {i}"]) for i, sc in enumerate(pics(5))]
        found = [f for f in check({"brief": {"kind": "story"}, "scenes": people}, learn=False) if f.code == "no-thread"]
        self.assertTrue(found and found[0].level == "weak")
        linked = [dict(sc, link="the same moment") for sc in people]
        self.assertEqual(flow.unlinked(linked), [])
        shared = [dict(sc, cast=["mother", f"person {i}"]) for i, sc in enumerate(pics(5))]
        self.assertEqual(flow.unlinked(shared), [])  # several people are fine when one carries through


if __name__ == "__main__":
    unittest.main()
