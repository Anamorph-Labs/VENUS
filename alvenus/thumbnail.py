"""Thumbnails a person would click, designed like an editor would.

`alvenus thumbnail` takes the video (or a picture), finds its strongest frame
of the subject, lifts the subject off its background and lays out three
different thumbnails in the creator's brand, each checked at the size people
actually see it (a phone feed, a search result):

  face     one big face, cut out, beside one to four huge words, one of them
           on an accent block
  collage  editorial collage: paper, the subject as a black-and-white cut-out
           with a white sticker edge, an accent block, heavy words
  poster   a quiet poster: a serif headline with one italic accent word, a
           black-and-white portrait, a small spaced kicker, lots of air
  versus   two numbers against each other, the subject between them
  behind   one giant word or number behind the subject, the subject in front

What the layouts do comes from studying thumbnails people save and the
advice that keeps coming back: one clear subject, four words or fewer, words
readable on a phone, a thumbnail and title that add to each other instead of
repeating, and a question the video answers honestly.

The checks are measurements (type size at feed size, contrast behind the
words, how much of the frame the subject fills, the corner the video's length
covers). They don't judge taste: the creator picks, and YouTube's own test
(up to three thumbnails) shows which one people watch."""

from __future__ import annotations

import json
import re
import subprocess  # nosec B404
from pathlib import Path

import numpy as np

LAYOUTS = ("face", "collage", "poster", "versus", "behind")
FEED = 168  # the smallest place a 16:9 thumbnail shows (search results, up next), in pixels across
MIN_CAP = 7.5  # capital letters at least this tall at feed size, in pixels, to read at a glance
MIN_CONTRAST = 3.0  # large type against what is behind it (WCAG for large text)
MAX_WORDS = 4
SIZES = {"16:9": (1920, 1080), "9:16": (1080, 1920), "4:5": (1080, 1350), "1:1": (1080, 1080)}
DEFAULT = {"background": "#F2EDE3", "text": "#17171B", "accent": "#2B4A78"}

_HERE = Path(__file__).parent
FONT_FILES = {
    "heavy": _HERE / "fonts" / "BigShoulders-Bold.ttf",
    "sans": _HERE / "fonts" / "InterDisplay-Black.otf",
    "serif": _HERE / "studio_fonts" / "Newsreader-normal.woff2",
    "italic": _HERE / "studio_fonts" / "Newsreader-italic.woff2",
    "small": _HERE / "fonts" / "Inter-SemiBold.otf",
}


# --- words ----------------------------------------------------------------------

def parse_words(text: str) -> list[tuple[str, bool]]:
    """'LUCK *is hard work*' -> [('LUCK', False), ('is', True), ('hard', True), ('work', True)]."""
    out, acc = [], False
    for tok in re.findall(r"\*|[^\s*]+", text or ""):
        if tok == "*":
            acc = not acc
        else:
            out.append((tok, acc))
    return out


def word_count(text: str) -> int:
    return len(parse_words(text))


def _tokens(s: str) -> set[str]:
    stop = {"the", "a", "an", "of", "to", "and", "in", "on", "is", "it", "for", "with", "how", "why", "what", "you", "your"}
    return {w for w in re.findall(r"[a-z0-9$%]+", (s or "").lower()) if w not in stop}


def repeats_title(words: str, title: str) -> bool:
    a, b = _tokens(words), _tokens(title)
    return bool(a) and len(a & b) / len(a) >= 0.6


# --- colour -----------------------------------------------------------------------

def rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _lum(c) -> float:
    v = []
    for x in c[:3]:
        x = x / 255
        v.append(x / 12.92 if x <= 0.03928 else ((x + 0.055) / 1.055) ** 2.4)
    return 0.2126 * v[0] + 0.7152 * v[1] + 0.0722 * v[2]


def contrast(a, b) -> float:
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def colours(kit: dict | None, accent: str | None = None) -> dict:
    c = dict(DEFAULT)
    if kit:
        from .brand import role

        for r in ("background", "text", "accent"):
            v = role(kit, r)
            if v:
                c[r] = v
    if accent:
        c["accent"] = accent
    return c


def fonts(kit: dict | None) -> dict:
    f = {k: str(v) for k, v in FONT_FILES.items()}
    kf = (kit or {}).get("fonts") or {}
    if kf.get("heading") and Path(kf["heading"]).exists():
        f["serif"] = kf["heading"]
        it = Path(kf["heading"]).with_name(Path(kf["heading"]).name.replace("normal", "italic").replace("Regular", "Italic"))
        if it.exists() and it != Path(kf["heading"]):
            f["italic"] = str(it)
    if kf.get("body") and Path(kf["body"]).exists():
        f["small"] = kf["body"]
    return f


# --- the picture: the strongest frame, the subject lifted out -------------------------

def is_image(p: Path) -> bool:
    return p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".bmp", ".tif", ".tiff")


def frame_at(video: Path, t: float) -> np.ndarray:
    from PIL import Image
    import io

    r = subprocess.run(["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", str(video), "-frames:v", "1",
                        "-f", "image2pipe", "-vcodec", "png", "-"], capture_output=True, check=True)  # nosec B603 B607
    return np.asarray(Image.open(io.BytesIO(r.stdout)).convert("RGB"))


def sharpness(img: np.ndarray) -> float:
    g = img[..., :3].mean(axis=2)
    if g.shape[1] > 480:
        k = g.shape[1] // 480
        g = g[::k, ::k]
    lap = g[1:-1, 1:-1] * 4 - g[:-2, 1:-1] - g[2:, 1:-1] - g[1:-1, :-2] - g[1:-1, 2:]
    return float(lap.var())


def subject_share(img: np.ndarray, use_model: bool) -> float:
    """How much of the frame the person fills (0..1), or -1 when it can't be measured."""
    if not use_model:
        return -1.0
    try:
        from .cutout import person_mask

        return float((person_mask(img) > 0.5).mean())
    except Exception:
        return -1.0


def best_frame(video: Path, n: int = 24, use_model: bool = True, say=print) -> tuple[float, np.ndarray, str]:
    """The strongest frame of the subject: sharp, well exposed, the person
    filling a good part of it. Returns (time, frame, why)."""
    from .media import duration

    d = duration(video)
    times = np.linspace(d * 0.04, d * 0.96, n) if d > 1 else [0.0]
    best = None
    for t in times:
        try:
            f = frame_at(video, float(t))
        except Exception:
            continue
        sh = sharpness(f)
        lum = float(f.mean()) / 255
        expo = 1.0 - min(1.0, abs(lum - 0.45) * 1.6)
        share = subject_share(f, use_model)
        fill = 0.5 if share < 0 else (min(share, 0.45) / 0.45 if share < 0.6 else 0.7)
        score = (np.log1p(sh) / 8) * (0.25 + fill) * (0.4 + expo)
        if best is None or score > best[0]:
            best = (score, float(t), f, sh, share, lum)
    if best is None:
        raise SystemExit(f"{video}: no frame could be read")
    _, t, f, sh, share, lum = best
    why = f"sharpest well-lit frame{'' if share < 0 else f' with the person filling {share:.0%}'} (of {len(times)} looked at)"
    return t, f, why


def lift(img: np.ndarray, kind: str = "auto") -> np.ndarray | None:
    """A soft mask of the subject (0..1), or None when it can't be lifted."""
    if kind == "none":
        return None
    try:
        from .cutout import masks

        m = masks(img[None], "person" if kind == "auto" else kind)[0]
    except Exception:
        return None
    share = float((m > 0.5).mean())
    return m if 0.03 < share < 0.9 else None


# --- drawing ---------------------------------------------------------------------------

def _font(path: str, size: int):
    from PIL import ImageFont

    return ImageFont.truetype(path, max(6, int(size)))


def grey(img):
    from PIL import ImageOps

    g = ImageOps.grayscale(img)
    g = ImageOps.autocontrast(g, cutoff=1)
    return g.convert("RGB")


def subject_layer(img: np.ndarray, mask: np.ndarray | None, height: int, bw: bool = False, sticker: int = 0,
                  shadow: bool = True, head: float = 1.0):
    """The subject as an RGBA layer scaled to `height` (cut to its own outline when
    there is a mask; a print with a white border when there isn't)."""
    from PIL import Image, ImageFilter

    src = Image.fromarray(img)
    if bw:
        src = grey(src)
    if mask is not None:
        a = Image.fromarray((np.clip(mask, 0, 1) * 255).astype(np.uint8))
        k = max(3, (img.shape[0] // 120) | 1)
        a = a.filter(ImageFilter.MinFilter(k)).filter(ImageFilter.MaxFilter(k))  # drop stray specks the model left
        from .cutout import bbox

        bb = bbox(mask) or (0, 0, img.shape[1], img.shape[0])
        pad = round(0.02 * img.shape[1])
        x0, y0 = max(0, bb[0] - pad), max(0, bb[1] - pad)
        x1, y1 = min(img.shape[1], bb[2] + pad), img.shape[0]  # keep the bottom: the subject sits on the frame's edge
        if head < 1.0:  # closer: the top of the subject (the head and shoulders), cut at the frame's bottom
            y1 = min(y1, round(y0 + (bb[3] - y0) * head))
        if bw:  # a light rim of the old background shows on paper: pull the edge in a little
            a = a.filter(ImageFilter.MinFilter(3))
        rgba = src.convert("RGBA")
        rgba.putalpha(a)
        rgba = rgba.crop((x0, y0, x1, y1))
        s = height / rgba.height
        rgba = rgba.resize((max(1, round(rgba.width * s)), height), Image.LANCZOS)
        if sticker:
            al = rgba.getchannel("A").filter(ImageFilter.MaxFilter(sticker * 2 + 1))
            edge = Image.new("RGBA", rgba.size, (255, 255, 255, 0))
            edge.putalpha(al)
            canvas = Image.new("RGBA", (rgba.width + sticker * 2, rgba.height + sticker), (0, 0, 0, 0))
            canvas.alpha_composite(edge, (sticker, sticker))
            canvas.alpha_composite(rgba, (sticker, sticker))
            rgba = canvas
        if shadow:
            sh = Image.new("RGBA", rgba.size, (0, 0, 0, 0))
            sh.putalpha(rgba.getchannel("A").point(lambda v: int(v * 0.35)).filter(ImageFilter.GaussianBlur(height // 60 + 2)))
            out = Image.new("RGBA", (rgba.width + height // 40, rgba.height), (0, 0, 0, 0))
            out.alpha_composite(sh, (height // 40, 0))
            out.alpha_composite(rgba, (0, 0))
            rgba = out
        return rgba, True
    # no mask: a print with a white border
    s = height / src.height
    pic = src.resize((max(1, round(src.width * s * 0.9)), round(height * 0.9)), Image.LANCZOS)
    b = max(6, height // 40)
    card = Image.new("RGBA", (pic.width + 2 * b, pic.height + 2 * b), (250, 248, 242, 255))
    card.paste(pic, (b, b))
    return card, False


def paper(w: int, h: int, tint: str):
    from PIL import Image

    try:
        from .paper import paper_base

        p = paper_base("paper", w, h).convert("RGB")
    except Exception:
        p = Image.new("RGB", (w, h), rgb(tint))
    arr = np.asarray(p).astype(np.float32)
    t = np.array(rgb(tint), np.float32)
    lum = arr.mean(axis=2, keepdims=True) / arr.mean()
    out = np.clip(t * lum, 0, 255).astype(np.uint8)  # the kit's paper colour, with the paper's folds
    return Image.fromarray(out)


def newsprint(w: int, h: int, ink: str, seed: int = 3):
    """Faint columns of grey lines, like newspaper text seen from a distance."""
    from PIL import Image, ImageDraw

    rng = np.random.default_rng(seed)
    lay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(lay)
    col = rgb(ink)
    cw, gap, lh = w // 7, w // 60, max(6, h // 70)
    for c in range(8):
        x = c * (cw + gap) - cw // 3
        y = rng.integers(0, lh * 3)
        while y < h:
            ln = int(cw * rng.uniform(0.55, 1.0))
            d.rectangle([x, y, x + ln, y + max(2, lh // 3)], fill=col + (22,))
            y += lh if rng.random() > 0.08 else lh * 3
    return lay


class Canvas:
    """A thumbnail being drawn, with every text box remembered for the checks."""

    def __init__(self, base, c: dict, f: dict):
        self.img = base.convert("RGBA")
        self.c, self.f = c, f
        self.texts: list[dict] = []
        self.notes: list[str] = []

    @property
    def size(self):
        return self.img.size

    def paste(self, layer, xy):
        self.img.alpha_composite(layer, (int(xy[0]), int(xy[1])))

    def block(self, box, colour, alpha=255):
        from PIL import ImageDraw

        from PIL import Image

        lay = Image.new("RGBA", self.img.size, (0, 0, 0, 0))
        ImageDraw.Draw(lay).rectangle(box, fill=rgb(colour) + (alpha,))
        self.img.alpha_composite(lay)

    def _behind(self, box) -> tuple[int, int, int]:
        x0, y0, x1, y1 = [int(v) for v in box]
        w, h = self.img.size
        region = np.asarray(self.img.convert("RGB"))[max(0, y0):min(h, y1), max(0, x0):min(w, x1)]
        if region.size == 0:
            return (128, 128, 128)
        return tuple(int(v) for v in np.median(region.reshape(-1, 3), axis=0))

    def words(self, rows: list[list[tuple[str, bool]]], font_key: str, box, align="left", accent_font=None,
              accent_style="block", colour=None, max_size=None, leading=0.92, caps=True, role="main"):
        """Set rows of words as large as they fit in box. Accent words go on an
        accent block (or, with accent_style "colour", in the accent colour)."""
        from PIL import ImageDraw

        x0, y0, x1, y1 = box
        bw, bh = x1 - x0, y1 - y0
        rows = [[(w.upper() if caps else w, a) for w, a in r] for r in rows if r]
        if not rows:
            return None
        size = int(max_size or bh)
        while size > 8:
            fs = [self._row_size(r, font_key, accent_font, size) for r in rows]
            tw = max(x for x, _ in fs)
            th = sum(int(size * leading) for _ in rows)
            if tw <= bw and th <= bh:
                break
            size = int(size * 0.94)
        d = ImageDraw.Draw(self.img)
        y = y0 + (bh - sum(int(size * leading) for _ in rows)) / 2 if align == "center" else y0
        ink = colour or self.c["text"]
        placed = []
        for r in rows:
            rw = self._row_size(r, font_key, accent_font, size)[0]
            x = x0 + ((bw - rw) / 2 if align == "center" else (bw - rw if align == "right" else 0))
            for i, (w, acc) in enumerate(r):
                fk = accent_font if (acc and accent_font) else font_key
                fnt = _font(self.f[fk], size)
                l, t, rr, b = d.textbbox((0, 0), w, font=fnt)
                wbox = (x + l, y + t, x + rr, y + b)
                fill = ink
                if acc and accent_style == "block":
                    pad = size * 0.08
                    self.block((wbox[0] - pad, wbox[1] - pad, wbox[2] + pad, wbox[3] + pad), self.c["accent"])
                    fill = self._readable_on(self.c["accent"])
                elif acc:
                    fill = self.c["accent"]
                else:
                    bg = self._behind(wbox)
                    if contrast(rgb(fill), bg) < MIN_CONTRAST:  # the words must read on whatever is behind them
                        other = self._readable_on("#%02x%02x%02x" % bg)
                        if contrast(rgb(other), bg) >= MIN_CONTRAST:
                            self.notes.append(f"'{w}' switched to {'light' if _lum(rgb(other)) > 0.5 else 'dark'} type: "
                                              f"the colour asked for read at {contrast(rgb(fill), bg):.1f}:1 on what is behind it")
                            fill = other
                        else:
                            pad = size * 0.1
                            self.block((wbox[0] - pad, wbox[1] - pad, wbox[2] + pad, wbox[3] + pad), self.c["text"], 225)
                            fill = self._readable_on(self.c["text"])
                            self.notes.append(f"'{w}' got a soft block behind it: nothing else read on that part of the picture")
                d.text((x, y), w, font=fnt, fill=rgb(fill) if isinstance(fill, str) else fill)
                placed.append(wbox)
                x += (rr - l) + size * (0.22 if fk == "heavy" else 0.26)
            y += int(size * leading)
        cap = size * (0.72 if font_key == "heavy" else 0.7)
        if placed:
            u = (min(b[0] for b in placed), min(b[1] for b in placed), max(b[2] for b in placed), max(b[3] for b in placed))
            self.texts.append({"role": role, "cap_px": cap, "box": u, "size": size})
            return u
        return None

    def _row_size(self, r, font_key, accent_font, size):
        from PIL import ImageDraw

        d = ImageDraw.Draw(self.img)
        x = 0
        for w, acc in r:
            fk = accent_font if (acc and accent_font) else font_key
            l, t, rr, b = d.textbbox((0, 0), w, font=_font(self.f[fk], size))
            x += (rr - l) + size * (0.22 if fk == "heavy" else 0.26)
        return x - size * 0.22, size

    def _readable_on(self, bg_hex: str) -> str:
        bg = rgb(bg_hex)
        cands = [self.c["background"], "#FFFFFF", self.c["text"], "#111111"]
        return max(cands, key=lambda c: contrast(rgb(c), bg))

    def small(self, text: str, xy, size: int, colour=None, spacing=0.18, anchor="la"):
        from PIL import ImageDraw

        if not text:
            return
        d = ImageDraw.Draw(self.img)
        fnt = _font(self.f["small"], size)
        x, y = xy
        t = text.upper()
        tot = sum(d.textlength(ch, font=fnt) + size * spacing for ch in t)
        if anchor == "ra":
            x -= tot
        elif anchor == "ma":
            x -= tot / 2
        x0 = x
        for ch in t:
            d.text((x, y), ch, font=fnt, fill=rgb(colour or self.c["text"]))
            x += d.textlength(ch, font=fnt) + size * spacing
        self.texts.append({"role": "small", "cap_px": size * 0.7, "box": (x0, y, x, y + size), "size": size})


def rows_of(words: list[tuple[str, bool]], max_rows: int = 3) -> list[list[tuple[str, bool]]]:
    """Break words into balanced rows (no row of one short joining word)."""
    n = len(words)
    if n <= 2:
        return [words] if n == 1 or sum(len(w) for w, _ in words) < 9 else [[w] for w in words]
    k = min(max_rows, 2 if n <= 4 else 3)
    total = sum(len(w) for w, _ in words) + n - 1
    rows, cur, target = [], [], total / k
    for w in words:
        cur.append(w)
        if len(rows) < k - 1 and sum(len(x) for x, _ in cur) + len(cur) - 1 >= target * 0.85:
            rows.append(cur)
            cur = []
    if cur:
        rows.append(cur)
    return rows


# --- the five layouts ---------------------------------------------------------------------

def _bg_from_frame(img: np.ndarray, w: int, h: int, dim: float = 0.42, blur: int = 18):
    from PIL import Image, ImageFilter, ImageEnhance

    src = Image.fromarray(img)
    s = max(w / src.width, h / src.height)
    src = src.resize((round(src.width * s), round(src.height * s)), Image.LANCZOS)
    x, y = (src.width - w) // 2, (src.height - h) // 2
    src = src.crop((x, y, x + w, y + h)).filter(ImageFilter.GaussianBlur(blur))
    src = ImageEnhance.Brightness(src).enhance(dim)
    src = ImageEnhance.Color(src).enhance(0.6)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    v = 1 - 0.55 * (((xx - w / 2) / w) ** 2 + ((yy - h / 2) / h) ** 2) * 2.2
    arr = (np.asarray(src).astype(np.float32) * np.clip(v, 0.35, 1)[..., None]).astype(np.uint8)
    return Image.fromarray(arr)


def _cap_width(lay, max_w: float):
    from PIL import Image

    if lay.width <= max_w:
        return lay
    s = max_w / lay.width
    return lay.resize((round(lay.width * s), round(lay.height * s)), Image.LANCZOS)


def head_x(lay) -> float:
    """Where the top of the subject is, across the layer (0..1): the head, most often."""
    a = np.asarray(lay.getchannel("A")) > 128
    rows = np.nonzero(a.any(axis=1))[0]
    if len(rows) == 0:
        return 0.5
    top = a[rows[0]:rows[0] + max(1, (rows[-1] - rows[0]) // 6)]
    xs = np.nonzero(top.any(axis=0))[0]
    return float(xs.mean() / a.shape[1]) if len(xs) else 0.5


def _right_subject(cv: Canvas, img, mask, scale: float, bw: bool, sticker=0, xc=0.70, head=1.0):
    w, h = cv.size
    vertical = h > w
    lay, cut = subject_layer(img, mask, round(h * (scale if not vertical else scale * 0.58)), bw=bw, sticker=sticker, head=head)
    if vertical:  # tall: the subject fills the lower part, its head near the middle; a wide one runs off the sides
        x, y = w * 0.55 - head_x(lay) * lay.width if cut else (w - lay.width) / 2, h - lay.height
        if lay.width < w:
            x = min(max(x, 0), w - lay.width)
    elif cut:
        # the head (the top of the subject) lands at xc; a wide subject (a person
        # with a dog) runs off an edge rather than shrinking to nothing
        hx = head_x(lay)
        x = w * xc - hx * lay.width
        x = min(x, w - lay.width * 0.55) if lay.width < w * 0.6 else x
        y = h - lay.height
    else:
        lay = _cap_width(lay, w * 0.56)
        x = min(w - lay.width * 0.92, max(w * 0.42, w * xc - lay.width / 2))
        y = (h - lay.height) / 2
    if not cut:
        lay = lay.rotate(-2.5, resample=3, expand=True)
    cv.paste(lay, (x, y))
    return (x, y, x + lay.width, y + lay.height), cut


def _word_box(cv: Canvas, subj_box, side="left", top=0.10, bottom=0.84):
    w, h = cv.size
    if h > w:  # tall: words over the top part, subject below
        return (w * 0.07, h * 0.06, w * 0.93, h * 0.42)
    right = min(subj_box[0] + (subj_box[2] - subj_box[0]) * 0.12, w * 0.62)
    return (w * 0.055, h * top, max(w * 0.46, right), h * bottom)


def layout_face(img, mask, words, c, f, small="", room=0, **_):
    w, h = SIZE
    cv = Canvas(_bg_from_frame(img, w, h), c, f)
    sb, cut = _right_subject(cv, img, mask, 1.0 - 0.2 * room, bw=False, xc=0.70 + 0.07 * room, head=0.72)
    box = _word_box(cv, sb)
    cv.words(rows_of(words), "heavy", box, accent_style="block", colour="#FFFFFF")
    if small:
        cv.small(small, (box[0], h * 0.05 if h <= w else h * 0.02), max(18, h // 34), colour="#FFFFFF")
    return cv


def layout_collage(img, mask, words, c, f, small="", room=0, **_):
    w, h = SIZE
    base = paper(w, h, c["background"])
    cv = Canvas(base, c, f)
    cv.img.alpha_composite(newsprint(w, h, c["text"]))
    vertical = h > w
    # an accent block the subject stands on, off-centre like a torn poster
    if vertical:
        cv.block((w * 0.12, h * 0.48, w * 0.88, h * 0.95), c["accent"])
    else:
        cv.block((w * 0.52, h * 0.10, w * 0.86, h * 1.0), c["accent"])
    sb, cut = _right_subject(cv, img, mask, 0.96 - 0.2 * room, bw=True, sticker=max(6, h // 110), xc=0.69 + 0.07 * room)
    box = _word_box(cv, sb, top=0.14, bottom=0.86)
    cv.words(rows_of(words), "heavy", box, accent_style="block")
    cv.block((box[0], h * 0.09 if not vertical else h * 0.045, box[0] + w * 0.08, (h * 0.09 if not vertical else h * 0.045) + h * 0.012),
             c["text"])
    if small:
        cv.small(small, (box[0] + w * 0.095, h * 0.075 if not vertical else h * 0.035), max(18, h // 36))
    return cv


def layout_poster(img, mask, words, c, f, small="", room=0, **_):
    w, h = SIZE
    cv = Canvas(paper(w, h, c["background"]), c, f)
    vertical = h > w
    sb, cut = _right_subject(cv, img, mask, (0.9 if not vertical else 0.95) - 0.2 * room, bw=True, xc=0.74 + 0.06 * room)
    box = (w * 0.07, h * 0.30, min(w * 0.60, sb[0] + w * 0.05), h * 0.80) if not vertical else (w * 0.08, h * 0.12, w * 0.92, h * 0.40)
    u = cv.words(rows_of(words, 3), "serif", box, accent_font="italic", accent_style="colour", caps=False, leading=1.02)
    if small:
        cv.small(small, (box[0], box[1] - h * 0.07), max(16, h // 40), spacing=0.32)
    ry = (u[3] if u else box[3]) + h * 0.045  # a short rule just under the words
    cv.block((box[0], ry, box[0] + w * 0.10, ry + max(2, h // 300)), c["text"])
    return cv


def layout_versus(img, mask, words, c, f, small="", versus="", **_):
    w, h = SIZE
    a, _, b = (versus or "").partition("|")
    cv = Canvas(paper(w, h, c["background"]), c, f)
    cv.block((w / 2 - max(2, w // 600), 0, w / 2 + max(2, w // 600), h), c["text"], 60)
    lay, cut = subject_layer(img, mask, round(h * 0.72), bw=False)
    lay = _cap_width(lay, w * 0.46)
    cv.paste(lay, ((w - lay.width) / 2, h - lay.height))
    cv.words([[(a.strip(), False)]], "sans", (w * 0.04, h * 0.06, w * 0.44, h * 0.30), caps=False)
    cv.words([[(b.strip(), True)]], "sans", (w * 0.56, h * 0.06, w * 0.96, h * 0.30), align="right", accent_style="colour", caps=False)
    if words:  # a band across the foot, over everything, like a lower banner
        cv.block((0, h * 0.83, w, h), c["text"], 235)
        cv.words([words], "heavy", (w * 0.05, h * 0.855, w * 0.76, h * 0.975), colour=c["background"])
    return cv


def layout_behind(img, mask, words, c, f, small="", behind="", **_):
    w, h = SIZE
    cv = Canvas(paper(w, h, c["background"]), c, f)
    big = behind or (words[0][0] if words else "")
    cv.words([[(big, False)]], "heavy", (w * 0.03, h * 0.04, w * 0.97, h * 0.80), align="center", colour=c["accent"], role="behind")
    lay, cut = subject_layer(img, mask, round(h * (0.74 if w > h else 0.62)), bw=True)
    lay = _cap_width(lay, w * 0.62)
    # stand a little right of centre, so the big word keeps its first characters whole
    x = min(w - lay.width * 0.85, w * 0.60 - head_x(lay) * lay.width)
    cv.paste(lay, (max(0.0, x), h - lay.height))
    rest = [x for x in words if x[0] != big]
    if rest:  # a band across the foot, over everything, like a lower banner
        cv.block((0, h * 0.83, w, h), c["text"], 235)
        cv.words([rest], "heavy", (w * 0.05, h * 0.855, w * 0.76, h * 0.975), colour=c["background"])
    return cv


DRAW = {"face": layout_face, "collage": layout_collage, "poster": layout_poster, "versus": layout_versus, "behind": layout_behind}
SIZE = SIZES["16:9"]


# --- the check, at the size people see it ----------------------------------------------------

def check(cv: Canvas, words_text: str, title: str, mask_share: float | None) -> tuple[list[str], list[str]]:
    """(problems, notes): problems are fixed or flagged; notes are advice."""
    w, h = cv.size
    probs, notes = [], []
    for t in cv.texts:
        if t["role"] in ("main", "behind"):
            px = t["cap_px"] * (FEED / w)
            if px < MIN_CAP:
                probs.append(f"small-type: the words are {px:.1f} px tall at feed size ({FEED} px across); "
                             f"{MIN_CAP:g} reads at a glance. Fewer words would let them grow")
    n = word_count(words_text)
    if n > MAX_WORDS:
        notes.append(f"too-many-words: {n} words; {MAX_WORDS} or fewer read in the second people give a thumbnail")
    if title and repeats_title(words_text, title):
        notes.append("repeats-title: the words say what the title says; let them add something the title doesn't")
    if w > h:  # the video's length sits in the bottom-right corner
        cx0, cy0 = w * 0.80, h * 0.84
        for t in cv.texts:
            b = t["box"]
            if b[2] > cx0 and b[3] > cy0 and t["role"] == "main":
                notes.append("corner: words reach the bottom-right corner, where YouTube shows the video's length")
                break
    if mask_share is not None and mask_share < 0.10:
        notes.append(f"small-subject: the subject fills {mask_share:.0%} of the frame; at feed size it may not read")
    return probs, notes


def feed_view(img, w_small: int = FEED):
    from PIL import Image

    s = w_small / img.width
    return img.resize((w_small, max(1, round(img.height * s))), Image.LANCZOS)


# --- the command -----------------------------------------------------------------------------

def choose_layouts(asked: str | None, has_mask: bool, versus: str, behind: str) -> list[str]:
    if asked and asked != "auto":
        got = [x.strip() for x in asked.split(",") if x.strip()]
        bad = [x for x in got if x not in LAYOUTS]
        if bad:
            raise SystemExit(f"--layout {', '.join(bad)}: choose from {', '.join(LAYOUTS)}")
        return got[:3]
    order = []
    if versus:
        order.append("versus")
    if behind and has_mask:
        order.append("behind")
    order += ["face", "collage", "poster"] if has_mask else ["collage", "poster", "face"]
    seen = []
    for x in order:
        if x not in seen:
            seen.append(x)
    return seen[:3]


def make(src: Path, out: Path, words: str, small: str = "", title: str = "", layout: str | None = None,
         versus: str = "", behind: str = "", aspect: str = "16:9", kit: dict | None = None, accent: str | None = None,
         at: float | None = None, cut: str = "auto", say=print) -> dict:
    global SIZE
    from PIL import Image

    if aspect not in SIZES:
        raise SystemExit(f"--aspect {aspect}: choose from {', '.join(SIZES)}")
    if versus and "|" not in versus:
        raise SystemExit('--versus needs two sides: "$2 billion|$0.00"')
    SIZE = SIZES[aspect]
    c, f = colours(kit, accent), fonts(kit)
    src = Path(src)
    if is_image(src):
        img = np.asarray(Image.open(src).convert("RGB"))
        picked = f"the picture {src.name}"
    elif at is not None:
        img = frame_at(src, at)
        picked = f"the frame at {at:g} s (your choice)"
    else:
        t, img, why = best_frame(src, use_model=cut != "none")
        picked = f"the frame at {t:.1f} s: {why}"
    mask = lift(img, cut)
    share = None
    if mask is not None:
        share = float((mask > 0.5).mean())
    ws = parse_words(words)
    lays = choose_layouts(layout, mask is not None, versus, behind)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    results = []
    for i, name in enumerate(lays):
        tag = "ABC"[i]
        cv = DRAW[name](img, mask, ws, c, f, small=small, versus=versus, behind=behind)
        probs, notes = check(cv, words, title, share)
        if name == "behind" and mask is None:
            notes.append("no-cutout: no subject could be lifted from this picture, so nothing stands in front of the "
                         "big word; another layout or a clearer picture of the subject will read better")
        fixed = []
        if probs and name in ("face", "collage", "poster") and SIZE[0] > SIZE[1]:
            # fix: give the words more of the frame (the subject moves over)
            cv2 = DRAW[name](img, mask, ws, c, f, small=small, versus=versus, behind=behind, room=1)
            p2, _ = check(cv2, words, title, share)
            if len(p2) < len(probs):
                cv, fixed, probs = cv2, probs, p2
        p = out.with_name(f"{out.stem}-{tag}{out.suffix or '.jpg'}")
        cv.img.convert("RGB").save(p, quality=92)
        results.append({"option": tag, "layout": name, "file": str(p), "problems": probs, "notes": notes + cv.notes,
                        "fixed": fixed})
    sheet = write_sheet(results, out.with_name(f"{out.stem}.sheet.jpg"))
    md = write_notes(results, out.with_name(f"{out.stem}.thumb.md"), picked, mask is not None, words, title, c)
    say(f"made {len(results)} thumbnail{'' if len(results) == 1 else 's'} from {picked}")
    for r in results:
        flag = "; ".join(r["problems"] + r["notes"]) or "reads at feed size"
        say(f"  {r['option']}  {r['layout']:8} {r['file']}  ({flag})")
    say(f"show the creator {sheet} (each at full size and at feed size); notes in {md}")
    return {"options": results, "sheet": str(sheet), "notes": str(md), "picked": picked, "cut_out": mask is not None}


def write_sheet(results, path: Path) -> Path:
    from PIL import Image, ImageDraw

    ims = [Image.open(r["file"]).convert("RGB") for r in results]
    tw = 640
    th = round(ims[0].height * tw / ims[0].width)
    small = [feed_view(im) for im in ims]
    sh = small[0].height
    W = len(ims) * (tw + 40) + 40
    H = th + sh * 2 + 170
    sheet = Image.new("RGB", (W, H), (236, 232, 224))
    d = ImageDraw.Draw(sheet)
    lab = _font(str(FONT_FILES["small"]), 22)
    for i, (r, im, sm) in enumerate(zip(results, ims, small)):
        x = 40 + i * (tw + 40)
        d.text((x, 18), f"{r['option']}  {r['layout']}", font=lab, fill=(23, 23, 27))
        sheet.paste(im.resize((tw, th), Image.LANCZOS), (x, 56))
        d.text((x, 56 + th + 14), "at feed size (actual pixels):", font=_font(str(FONT_FILES["small"]), 16), fill=(80, 80, 80))
        sheet.paste(sm, (x, 56 + th + 40))
        # the same, doubled, so it can be judged on a big screen
        big = sm.resize((sm.width * 2, sm.height * 2), Image.NEAREST)
        sheet.paste(big, (x + sm.width + 24, 56 + th + 40))
    sheet.save(path, quality=90)
    return path


def write_notes(results, path: Path, picked: str, cut: bool, words: str, title: str, c: dict) -> Path:
    lines = ["# Thumbnails", "", f"- Picture: {picked}.",
             f"- Subject: {'lifted off its background (cut-out model, a measurement: check the edges)' if cut else 'not lifted (no clear subject or no model): shown as a print'}.",
             f"- Words: \"{words}\" ({word_count(words)} words)" + (f"; title: \"{title}\"" if title else "") + ".",
             f"- Colours: background {c['background']}, text {c['text']}, accent {c['accent']}.", ""]
    for r in results:
        lines.append(f"## {r['option']}: {r['layout']}")
        lines.append(f"File: {r['file']}")
        for p in r["fixed"]:
            lines.append(f"- fixed: {p}")
        for p in r["problems"]:
            lines.append(f"- still: {p}")
        for n in r["notes"]:
            lines.append(f"- note: {n}")
        if not (r["fixed"] or r["problems"] or r["notes"]):
            lines.append("- reads at feed size: type tall enough, words clear of the length corner")
        lines.append("")
    lines += ["Measured: type size at feed size, contrast behind each word, word count, how much of the frame the "
              "subject fills, the length corner. Not measured: whether it makes someone curious; that is the "
              "creator's call, and YouTube's Test & compare (up to three thumbnails) shows which one people watch."]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    path.with_suffix(".json").write_text(json.dumps(results, indent=1), encoding="utf-8")
    return path
