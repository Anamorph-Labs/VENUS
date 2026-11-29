"""Fixed labels (a step's "Another way", its result, a card's pill) never sit
on readable text: they go where the picture is calm over their whole time on
screen, or get a soft band behind them when there is nowhere calm."""

import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from alvenus import graphics, page
from alvenus.placement import overlay_spot

W, H = 320, 180


def _text_frame(rows):
    """A light frame with lines of fake text in the given (y0, y1) bands."""
    im = Image.new("RGB", (W, H), (240, 236, 228))
    d = ImageDraw.Draw(im)
    for y0, y1 in rows:
        for y in range(y0, y1, 6):
            for x in range(0, W, 9):
                d.text((x, y), "a", fill=(20, 20, 20))
    return np.asarray(im)


class OverlaySpots(unittest.TestCase):
    def setUp(self):
        self.spots = [("top-left", 16, 9, ), ("top-right", 200, 9), ("bottom-left", 16, 150), ("bottom-right", 200, 150)]

    def test_moves_off_text_and_checks_every_moment(self):
        top_text = np.stack([_text_frame([(0, 40)])] * 4)
        name, x, y, _, band = overlay_spot(top_text, 0.25, 0, 1, W, H, 100, 20, self.spots)
        self.assertTrue(name.startswith("bottom"))
        self.assertIsNone(band)
        # calm at first, then the page scrolls text up under the bottom: the bottom is not calm
        scroll = np.stack([_text_frame([(0, 40)]), _text_frame([(0, 40)]), _text_frame([(0, 40), (140, 180)])])
        name, *_ = overlay_spot(scroll, 0.25, 0, 0.75, W, H, 100, 20, self.spots)
        self.assertNotEqual(name, "bottom-left")
        self.assertNotEqual(name, "bottom-right")

    def test_a_band_when_nowhere_is_calm_and_never_on_top_of_another_label(self):
        full = np.stack([_text_frame([(0, H)])] * 2)
        name, x, y, worst, band = overlay_spot(full, 0.25, 0, 0.5, W, H, 100, 20, self.spots)
        self.assertIsNotNone(band)
        self.assertIsNone(overlay_spot(full, 0.25, 0, 0.5, W, H, 100, 20, self.spots, band_ok=False)[4])
        calm = np.stack([_text_frame([])] * 2)
        name, *_ = overlay_spot(calm, 0.25, 0, 0.5, W, H, 100, 20, self.spots, avoid=[(16, 9, 116, 29)])
        self.assertNotEqual(name, "top-left")
        rows = graphics.tag_events("Another way", 0, 2, 1920, 1080, "#2B4A78", spot=(1500, 900), band="&H00202020&")
        self.assertIn("\\blur", rows[0])
        self.assertIn("1500", rows[1])
        self.assertIn("\\pos(", graphics.result_events("Installed", 0, 3, 1920, 1080, "#2B4A78", spot=(40, 40))[0])

    def test_card_pill_takes_a_calm_corner(self):
        d = Path(tempfile.mkdtemp())
        f = d / "s.png"
        Image.fromarray(_text_frame([(int(H * 0.6), H)])).save(f)  # text along the bottom of the card's picture
        corner = page._pill_corner({"file": str(f)}, 2.0, 0.25, 0.12, 0.05, 0.5)
        self.assertIn(corner, ("tr", "tl"))
        Image.fromarray(_text_frame([(0, H)])).save(f)
        self.assertEqual(page._pill_corner({"file": str(f)}, 2.0, 0.25, 0.12, 0.05, 0.5), "below")
