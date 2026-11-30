"""No animation move twice in one video: the story check flags a scene that
repeats a move another scene already made, and names moves still unused."""

import unittest

from alvenus.storycheck import check, moves_of, spare_moves


def _codes(sb):
    return [f for f in check(sb, learn=False) if f.code == "repeat-move"]


class RepeatMove(unittest.TestCase):
    def test_moves_are_read_from_what_was_chosen(self):
        self.assertEqual(moves_of({"type": "image", "file": "a.jpg"}), [])  # the gentle default drift is not a move
        self.assertEqual(moves_of({"push": 0.08}), ["push-in"])
        self.assertEqual(moves_of({"push": -0.05, "move": "left"}), ["pull-out", "pan left"])
        self.assertEqual(moves_of({"transition": "tear", "alive": ["depth"]}), ["reveal: tear", "depth (3D drift)"])
        self.assertEqual(moves_of({"animation": "Map tilt"}), ["map tilt"])
        self.assertEqual(moves_of({"transition": "cut", "push": 0}), [])

    def test_a_repeat_is_weak_and_names_unused_moves(self):
        sb = {"scenes": [{"type": "image", "file": "a.jpg", "push": 0.08}, {"type": "image", "file": "b.jpg", "move": "left"},
                         {"type": "image", "file": "c.jpg", "move": "in"}]}
        f = _codes(sb)
        self.assertEqual(len(f), 1)
        self.assertEqual((f[0].scene, f[0].level), (3, "weak"))
        self.assertIn("scene 1", f[0].what)
        self.assertNotIn("pan left", f[0].fix)  # scene 2 already uses it
        self.assertIn("pull-out", f[0].fix)
        sb["scenes"][2]["move_ok"] = True  # a deliberate callback
        self.assertEqual(_codes(sb), [])

    def test_named_moves_and_reveals_count(self):
        sb = {"scenes": [{"type": "map", "image": "m.png", "pins": [], "animation": "map tilt"},
                         {"type": "image", "file": "b.jpg", "transition": "tiles"},
                         {"type": "map", "image": "n.png", "pins": [], "animation": "map tilt"},
                         {"type": "image", "file": "d.jpg", "transition": "tiles"}]}
        self.assertEqual([f.scene for f in _codes(sb)], [3, 4])
        self.assertTrue(all("tiles" not in m for m in spare_moves(sb["scenes"])))
