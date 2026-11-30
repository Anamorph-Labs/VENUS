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
    "classic": _HERE / "fonts" / "LibreBaskerville-Regular.ttf",
}
MAIN_TYPES = ("heavy", "sans", "serif", "classic")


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


def _font_file(v) -> str | None:
    """A font file from a path, or from the name of a font installed on this computer."""
    if not v:
        return None
    p = Path(str(v)).expanduser()
    if p.exists():
        return str(p)
    try:
        r = subprocess.run(["fc-match", "-f", "%{file}", str(v)], capture_output=True, text=True, timeout=10)  # nosec B603 B607
        got = r.stdout.strip()
        if got and Path(got).exists() and str(v).lower().replace(" ", "")[:5] in Path(got).name.lower().replace("-", ""):
            return got
    except (OSError, subprocess.SubprocessError):
        pass
    return None


def weight(path: str) -> float:
    """How heavy a font is: the share of ink in a set word (about 0.2 regular, 0.35+ black)."""
    from PIL import Image, ImageDraw

    try:
        fnt = _font(path, 120)
    except OSError:
        return 0.0
    im = Image.new("L", (900, 200), 0)
    d = ImageDraw.Draw(im)
    d.text((10, 20), "HAMBURG", font=fnt, fill=255)
    bb = im.getbbox()
    if not bb:
        return 0.0
    a = np.asarray(im.crop(bb)) > 128
    return float(a.mean())


HEAVY = 0.5  # a font at least this heavy (Inter Bold 0.52, Big Shoulders 0.57; regular weights 0.25-0.35) can carry the big bold words


def fonts(kit: dict | None, main: str | None = None, notes: list | None = None) -> dict:
    """Venus's fonts, with the creator's in their place: the kit's heading font for
    the serif words (and for the big bold words when it is heavy enough, or when
    the kit names a "display" font), the body font for the small line, and `main`
    (a font file or installed name) for the words of this thumbnail."""
    f = {k: str(v) for k, v in FONT_FILES.items()}
    notes = notes if notes is not None else []
    kf = (kit or {}).get("fonts") or {}
    head = _font_file(kf.get("heading"))
    if kf.get("heading") and not head:
        notes.append(f"heading font \"{kf['heading']}\" isn't on this computer, so Venus's own is used")
    if head:
        f["serif"] = f["classic"] = head
        hp = Path(head)
        for a, b in (("normal", "italic"), ("Regular", "Italic"), ("-Roman", "-Italic")):
            it = hp.with_name(hp.name.replace(a, b))
            if it != hp and it.exists():
                f["italic"] = str(it)
                break
        else:
            if "Newsreader" not in hp.name:  # no italic of their own: their font upright, set apart by colour
                f["italic"] = head
        if weight(head) >= HEAVY:
            f["heavy"] = f["sans"] = head
        else:
            notes.append(f"the big bold words use Venus's own bold type: the kit's heading font ({hp.stem}) is light "
                         "for them. A \"display\" font in the kit, or --font, sets them in a font of the creator's")
    disp = _font_file(kf.get("display"))
    if disp:
        f["heavy"] = f["sans"] = disp
    body = _font_file(kf.get("body"))
    if body:
        f["small"] = body
    if main:
        mf = _font_file(main)
        if not mf:
            raise SystemExit(f"--font {main}: no such font file, and no installed font by that name")
        for k in MAIN_TYPES:
            f[k] = mf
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
                elif acc and accent_style == "underline":
                    t_ = size * 0.09
                    self.block((wbox[0], wbox[3] + t_ * 0.5, wbox[2], wbox[3] + t_ * 1.5), self.c["accent"])
                elif acc:
                    fill = self.c["accent"]
                    bg = self._behind(wbox)
                    if contrast(rgb(fill), bg) < MIN_CONTRAST:  # the accent colour doesn't read here: put it on a block
                        pad = size * 0.08
                        self.block((wbox[0] - pad, wbox[1] - pad, wbox[2] + pad, wbox[3] + pad), self.c["accent"])
                        fill = self._readable_on(self.c["accent"])
                        self.notes.append(f"'{w}' went on an accent block: the accent colour read at "
                                          f"{contrast(rgb(self.c['accent']), bg):.1f}:1 on what is behind it")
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


def _rows_k(words: list[tuple[str, bool]], k: int) -> list[list[tuple[str, bool]]]:
    """Words in exactly k rows of about the same length (fewer when there are fewer words)."""
    k = max(1, min(k, len(words)))
    total = sum(len(w) for w, _ in words) + len(words) - 1
    rows, cur = [], []
    for i, w in enumerate(words):
        cur.append(w)
        left_words, left_rows = len(words) - i - 1, k - len(rows) - 1
        if left_rows > 0 and (sum(len(x) for x, _ in cur) + len(cur) - 1 >= total / k * 0.8 or left_words == left_rows):
            rows.append(cur)
            cur = []
    if cur:
        rows.append(cur)
    return rows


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


# --- a design is a set of settings ------------------------------------------------------
#
# Every thumbnail is drawn from one design: where the subject stands and how big,
# what is behind it, how the photo is treated, where the words sit and in which
# type. The layouts are starting designs; any setting can be changed, mixed or
# learned from the creator's own reference thumbnails (thumbstyle.py).

DESIGN = {
    "background": (("photo", "frame", "paper", "flat", "dark", "accent"), "paper",
                   "photo: the frame blurred and dimmed; frame: the picture itself, darkened behind the words; "
                   "paper, flat (the kit's background), dark (the kit's text colour) or accent"),
    "texture": (("none", "newsprint", "grain", "grid"), "none", "a faint texture over the background"),
    "subject": (("right", "left", "center", "none"), "right", "where the subject stands"),
    "size": ((0.4, 1.3), 0.95, "how tall the subject is, as a share of the height"),
    "close": ((0.45, 1.0), 1.0, "1 shows the whole subject; less cuts to the head and shoulders"),
    "photo": (("colour", "bw", "warm"), "colour", "how the subject's photo is treated"),
    "edge": (("none", "sticker", "print"), "none", "sticker: a white cut-out edge; print: a bordered photo print"),
    "shape": (("none", "block", "circle"), "none", "an accent shape behind the subject"),
    "words": (("side", "top", "bottom", "band", "center"), "side",
              "where the words sit (side: beside the subject; band: a dark band across the foot)"),
    "type": (("heavy", "sans", "serif", "classic"), "heavy",
             "heavy (tall condensed), sans (wide black), serif (the heading font, italic accent), classic (book serif)"),
    "caps": ((True, False), True, "words in capitals"),
    "accent": (("block", "colour", "underline"), "block", "how *marked* words are set apart"),
    "ink": (("auto", "light", "dark", "accent"), "auto", "the words' colour (auto: whatever reads on what is behind)"),
    "kicker": (("spaced", "rule", "none"), "spaced", "how the small line is set"),
    "rule": ((True, False), False, "a short line under the words"),
    "fill": ((0.4, 1.0), 1.0, "how much of their space the words may fill (less: more air)"),
    "tilt": ((-8.0, 8.0), 0.0, "tilt of a print, in degrees"),
}

PRESETS = {
    "face": {"background": "photo", "subject": "right", "size": 1.0, "close": 0.72, "photo": "colour",
             "words": "side", "type": "heavy", "accent": "block", "ink": "light", "kicker": "spaced"},
    "collage": {"background": "paper", "texture": "newsprint", "subject": "right", "size": 0.96, "photo": "bw",
                "edge": "sticker", "shape": "block", "words": "side", "type": "heavy", "accent": "block",
                "ink": "dark", "kicker": "rule"},
    "poster": {"background": "paper", "subject": "right", "size": 0.9, "photo": "bw", "words": "side",
               "type": "serif", "caps": False, "accent": "colour", "ink": "dark", "kicker": "spaced",
               "rule": True, "fill": 0.55},
}


def fitted(d: dict, fit: dict | None) -> dict:
    """Keep a design inside what the creator allowed: {setting: [allowed values]}; a value
    outside them becomes the first allowed one (a dark style stays as dark as it is)."""
    for k, allowed in (fit or {}).items():
        if allowed and d.get(k) not in allowed:
            d[k] = allowed[0]
    return d


def design(base: dict | None = None, over: dict | None = None) -> dict:
    """A full design: the defaults, then `base`, then `over`, each value checked."""
    d = {k: v[1] for k, v in DESIGN.items()}
    for src in (base or {}), (over or {}):
        for k, v in src.items():
            if k.startswith("_") or k in ("name", "why", "layout"):
                continue
            if k not in DESIGN:
                import difflib

                near = difflib.get_close_matches(k, DESIGN, 1)
                raise SystemExit(f"design setting '{k}' isn't one Venus has" + (f" (did you mean '{near[0]}'?)" if near else "")
                                 + f"; settings: {', '.join(DESIGN)}")
            choices, _, _ = DESIGN[k]
            if isinstance(choices[0], bool):
                v = v if isinstance(v, bool) else str(v).lower() in ("1", "true", "yes", "on")
            elif isinstance(choices[0], float):
                try:
                    v = min(max(float(v), choices[0]), choices[1])
                except (TypeError, ValueError):
                    raise SystemExit(f"design setting {k}={v}: a number from {choices[0]:g} to {choices[1]:g}")
            elif v not in choices:
                raise SystemExit(f"design setting {k}={v}: choose from {', '.join(choices)}")
            d[k] = v
    return d


def parse_design(text: str) -> dict:
    """'background=paper, subject=left' -> {'background': 'paper', 'subject': 'left'}."""
    out = {}
    for part in re.split(r"[,;]", text or ""):
        if part.strip():
            k, _, v = part.partition("=")
            if not v:
                raise SystemExit(f"--design {part.strip()}: write it as setting=value (for example subject=left)")
            out[k.strip()] = v.strip()
    return out


def _hex(c) -> str:
    return "#%02x%02x%02x" % tuple(c)


def _ground(d: dict, img, c: dict, w: int, h: int, words_right: bool):
    """The background, and the colour the words will mostly sit on."""
    from PIL import Image

    bg = d["background"]
    if bg == "photo":
        base = _bg_from_frame(img, w, h)
    elif bg == "frame":
        base = _frame_ground(img, w, h, words_right, d["photo"])
    elif bg == "paper":
        base = paper(w, h, c["background"])
    else:
        base = Image.new("RGB", (w, h), rgb({"flat": c["background"], "dark": c["text"], "accent": c["accent"]}[bg]))
    base = base.convert("RGBA")
    tex = d["texture"]
    dark = _lum(np.asarray(base.convert("RGB")).reshape(-1, 3).mean(axis=0)) < 0.35
    if tex == "newsprint":
        base.alpha_composite(newsprint(w, h, "#FFFFFF" if dark else c["text"]))
    elif tex == "grain":
        rng = np.random.default_rng(7)
        n = (rng.normal(0, 9, (h, w, 1))).astype(np.float32)
        arr = np.clip(np.asarray(base.convert("RGB")).astype(np.float32) + n, 0, 255).astype(np.uint8)
        base = Image.fromarray(arr).convert("RGBA")
    elif tex == "grid":
        from PIL import ImageDraw

        lay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        g = ImageDraw.Draw(lay)
        step = max(24, w // 32)
        col = (255, 255, 255, 26) if dark else rgb(c["text"]) + (22,)
        for x in range(0, w, step):
            g.line([(x, 0), (x, h)], fill=col, width=1)
        for y in range(0, h, step):
            g.line([(0, y), (w, y)], fill=col, width=1)
        base.alpha_composite(lay)
    return base


def _frame_ground(img, w: int, h: int, words_right: bool, photo: str):
    """The picture itself, filling the frame, darkened toward the words' side."""
    from PIL import Image

    src = Image.fromarray(img)
    if photo == "bw":
        src = grey(src)
    elif photo == "warm":
        src = _warm(src)
    s = max(w / src.width, h / src.height)
    src = src.resize((round(src.width * s), round(src.height * s)), Image.LANCZOS)
    x, y = (src.width - w) // 2, (src.height - h) // 2
    arr = np.asarray(src.crop((x, y, x + w, y + h))).astype(np.float32)
    if h > w:  # tall: darker at the top, where the words go
        ramp = np.clip(1 - np.linspace(1, 0, h) * 1.25, 0.28, 1)[:, None]
        arr *= ramp[..., None]
    else:
        xs = np.linspace(0, 1, w)
        ramp = np.clip(0.28 + (xs if not words_right else 1 - xs) * 1.3, 0.28, 1)[None, :]
        arr *= ramp[..., None]
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))


def _warm(im):
    g = np.asarray(grey(im)).astype(np.float32)[..., 0] / 255
    tone = np.stack([g * 1.0 + 0.04, g * 0.9 + 0.03, g * 0.74 + 0.02], -1)
    from PIL import Image

    return Image.fromarray(np.clip(tone * 255, 0, 255).astype(np.uint8))


def _subject(cv: "Canvas", img, mask, d: dict, room: float):
    """Place the subject; return its box (or None)."""
    from PIL import Image

    w, h = cv.size
    side = d["subject"]
    if side == "none" or d["background"] == "frame":
        return None
    vertical = h > w
    scale = max(0.3, d["size"] - 0.2 * room)
    if not vertical and (d["words"] == "top" or (d["words"] == "side" and side == "center")):
        scale = min(scale, 0.62)  # the words have the top: the subject stays below them
    pic = img
    if d["photo"] == "warm":
        pic = np.asarray(_warm(Image.fromarray(img)))
    use_mask = None if d["edge"] == "print" else mask
    sticker = max(6, h // 110) if d["edge"] == "sticker" else 0
    lay, cut = subject_layer(pic, use_mask, round(h * (scale if not vertical else scale * 0.58)),
                             bw=d["photo"] == "bw", sticker=sticker, head=d["close"] if use_mask is not None else 1.0)
    xc = {"right": 0.70 + 0.07 * room, "left": 0.30 - 0.07 * room, "center": 0.5}[side]
    if not cut:
        lay = _cap_width(lay, w * (0.56 if not vertical else 0.86))
        lay = lay.rotate(d["tilt"] or (-2.5 if side != "center" else 0), resample=3, expand=True)
        x = w * xc - lay.width / 2
        x = min(max(x, w * 0.02), w * 0.98 - lay.width)
        y = (h - lay.height) / 2 if not vertical else h - lay.height - h * 0.04
        if d["words"] == "top" or (d["words"] == "side" and side == "center"):
            y = h - lay.height - h * 0.03  # the words have the top
        elif d["words"] in ("bottom", "band"):
            y = h * 0.04
    elif vertical:
        x = w * (0.55 if side != "left" else 0.45) - head_x(lay) * lay.width
        if lay.width < w:
            x = min(max(x, 0), w - lay.width)
        y = h - lay.height
    else:
        # the head lands at xc; a wide subject (a person with a dog) runs off the
        # near edge rather than shrinking to nothing
        x = w * xc - head_x(lay) * lay.width
        if lay.width < w * 0.6:
            x = min(x, w - lay.width * 0.55) if side == "right" else max(x, -lay.width * 0.45)
        y = h - lay.height
    if d["shape"] != "none":
        _shape(cv, d["shape"], (x, y, x + lay.width, y + lay.height), side)
    cv.paste(lay, (x, y))
    return (x, y, x + lay.width, y + lay.height)


def _shape(cv: "Canvas", kind: str, box, side: str):
    from PIL import Image, ImageDraw

    w, h = cv.size
    x0, y0, x1, y1 = box
    if h > w:
        r = (w * 0.12, h * 0.48, w * 0.88, h * 0.95)
    elif side == "right":
        r = (max(w * 0.5, x0 + (x1 - x0) * 0.1), h * 0.10, min(w * 0.9, max(x1 - (x1 - x0) * 0.08, w * 0.86)), h)
    elif side == "left":
        r = (max(w * 0.1, min(x0 + (x1 - x0) * 0.08, w * 0.14)), h * 0.10, min(w * 0.5, x1 - (x1 - x0) * 0.1), h)
    else:
        r = (w * 0.3, h * 0.12, w * 0.7, h)
    if kind == "block":
        cv.block(r, cv.c["accent"])
    else:
        cx, cy = (r[0] + r[2]) / 2, y0 + (y1 - y0) * 0.38
        rad = min(r[2] - r[0], h * 0.8) * 0.5
        lay = Image.new("RGBA", cv.size, (0, 0, 0, 0))
        ImageDraw.Draw(lay).ellipse((cx - rad, cy - rad, cx + rad, cy + rad), fill=rgb(cv.c["accent"]) + (255,))
        cv.img.alpha_composite(lay)


def _words_box(cv: "Canvas", d: dict, sb, words_right: bool):
    w, h = cv.size
    where = d["words"]
    if h > w and where == "side":
        where = "top"
    if where == "side" and d["subject"] == "center" and d["background"] != "frame":
        where = "top"
    if where == "side":
        if words_right:  # the mirror of the left-hand words
            left = min(w * 0.54, max(sb[2] - (sb[2] - sb[0]) * 0.12, w * 0.38)) if sb else w * 0.5
            box = (left, h * 0.10, w * 0.945, h * 0.80)
        else:
            right = max(w * 0.46, min(sb[0] + (sb[2] - sb[0]) * 0.12, w * 0.62)) if sb else w * 0.5
            box = (w * 0.055, h * 0.10, right, h * 0.84)
    elif where == "top":
        box = (w * 0.07, h * 0.06, w * 0.93, h * (0.42 if h > w else 0.36))
    elif where == "bottom":
        box = (w * 0.06, h * (0.66 if h > w else 0.60), w * (0.94 if h > w else 0.78), h * 0.93)
    elif where == "band":
        box = (w * 0.05, h * 0.855, w * (0.76 if w > h else 0.95), h * 0.975)
    else:
        box = (w * 0.08, h * 0.22, w * 0.92, h * 0.78)
    f = d["fill"]
    if f < 1.0 and where != "band":  # more air: the words keep to the middle of their space
        x0, y0, x1, y1 = box
        nh = (y1 - y0) * f
        y0 = y0 + ((y1 - y0) - nh) * (0.5 if where != "top" else 0.25)
        box = (x0, y0, x0 + (x1 - x0) * max(f, 0.8), y0 + nh)
    return box, where


def compose(img, mask, words, c, f, small="", d: dict | None = None, room: float = 0, **_) -> "Canvas":
    """Draw one thumbnail from a design (see DESIGN)."""
    d = d or design()
    w, h = SIZE
    words_right = d["subject"] == "left"
    if d["background"] == "frame" and mask is not None:  # the picture is the ground: words go where the subject isn't
        ys, xs = np.nonzero(mask > 0.5)
        words_right = bool(len(xs)) and xs.mean() / mask.shape[1] < 0.5
    cv = Canvas(_ground(d, img, c, w, h, words_right), c, f)
    sb = _subject(cv, img, mask, d, room)
    box, where = _words_box(cv, d, sb, words_right)
    if where == "band":
        cv.block((0, h * 0.83, w, h), c["text"], 235)
    under = (box[0] + 1, box[1] + 1, box[2] - 1, box[3] - 1)
    ground = _hex(cv._behind(under)) if where != "band" else c["text"]
    ink = {"light": "#FFFFFF", "dark": c["text"], "accent": c["accent"]}.get(d["ink"]) or cv._readable_on(ground)
    if d["ink"] in ("light", "dark") and contrast(rgb(ink), rgb(ground)) < MIN_CONTRAST:
        ink = cv._readable_on(ground)  # the asked colour would not read here; Canvas.words notes per word
    if where == "band":
        ink = cv._readable_on(c["text"])
    serif = d["type"] in ("serif", "classic")
    align = "center" if where == "center" or (where in ("top", "bottom") and d["subject"] == "center") else "left"
    if where == "side" and words_right:
        align = "left"
    rows = rows_of(words, 3) if where != "band" else [words]
    if room and where != "band" and len(rows) < 3 and len(words) >= 3:  # the fix pass: one more row, bigger words
        rows = _rows_k(words, len(rows) + 1)
    u = cv.words(rows, d["type"], box,
                 accent_font="italic" if d["type"] == "serif" else None, accent_style=d["accent"], colour=ink,
                 caps=d["caps"], leading=(1.02 if serif else 0.92) + (0.16 if d["accent"] == "underline" else 0), align=align)
    if small:
        ks = max(16, h // (40 if serif else 34))
        ky = max(h * 0.02, box[1] - h * (0.07 if serif else 0.055)) if where not in ("top",) else h * 0.02 + (0 if h > w else h * 0.01)
        if where in ("bottom", "band"):
            ky = h * 0.05
        kx = box[0] if align == "left" else w / 2
        kcol = ink if where != "band" else cv._readable_on(_hex(cv._behind((kx, ky, kx + w * 0.3, ky + ks))))
        if d["kicker"] == "rule" and align == "left":
            cv.block((kx, ky + ks * 0.2, kx + w * 0.08, ky + ks * 0.2 + h * 0.012), kcol)
            cv.small(small, (kx + w * 0.095, ky), ks, colour=kcol)
        elif d["kicker"] != "none":
            cv.small(small, (kx, ky), ks, colour=kcol, spacing=0.32 if serif else 0.18, anchor="la" if align == "left" else "ma")
    if d["rule"] and u and where not in ("band",):
        ry = u[3] + h * 0.045
        rx = u[0] if align == "left" else w / 2 - w * 0.05
        cv.block((rx, ry, rx + w * 0.10, ry + max(2, h // 300)), ink)
    return cv




PRESETS["versus"] = {"background": "paper", "photo": "colour", "type": "sans", "caps": False, "words": "band"}
PRESETS["behind"] = {"background": "paper", "photo": "bw", "type": "heavy", "words": "band"}


def _ink_on(cv: "Canvas", box) -> str:
    return cv._readable_on(_hex(cv._behind(box)))


def layout_versus(img, mask, words, c, f, small="", versus="", d=None, **_):
    d = d or design(PRESETS["versus"])
    w, h = SIZE
    a, _, b = (versus or "").partition("|")
    if d["background"] == "frame":
        d = dict(d, background="photo")  # the numbers need a calm ground
    cv = Canvas(_ground(d, img, c, w, h, False), c, f)
    line = _ink_on(cv, (w * 0.45, 0, w * 0.55, h))
    cv.block((w / 2 - max(2, w // 600), 0, w / 2 + max(2, w // 600), h), line, 60)
    pic = np.asarray(_warm(Image_from(img))) if d["photo"] == "warm" else img
    lay, cut = subject_layer(pic, mask, round(h * 0.72), bw=d["photo"] == "bw")
    lay = _cap_width(lay, w * 0.46)
    cv.paste(lay, ((w - lay.width) / 2, h - lay.height))
    tk = d["type"] if d["type"] != "serif" else "serif"
    cv.words([[(a.strip(), False)]], tk, (w * 0.04, h * 0.06, w * 0.44, h * 0.30), caps=False,
             colour=_ink_on(cv, (w * 0.04, h * 0.06, w * 0.44, h * 0.30)))
    cv.words([[(b.strip(), True)]], tk, (w * 0.56, h * 0.06, w * 0.96, h * 0.30), align="right", accent_style="colour", caps=False)
    if words:  # a band across the foot, over everything, like a lower banner
        cv.block((0, h * 0.83, w, h), c["text"], 235)
        cv.words([words], "heavy" if d["type"] in ("heavy", "sans") else d["type"], (w * 0.05, h * 0.855, w * 0.76, h * 0.975),
                 colour=cv._readable_on(c["text"]), caps=d["caps"] or d["type"] == "heavy")
    return cv


def Image_from(img):
    from PIL import Image

    return Image.fromarray(img)


def layout_behind(img, mask, words, c, f, small="", behind="", d=None, **_):
    d = d or design(PRESETS["behind"])
    w, h = SIZE
    if d["background"] == "frame":
        d = dict(d, background="photo")
    cv = Canvas(_ground(d, img, c, w, h, False), c, f)
    big = behind or (words[0][0] if words else "")
    cv.words([[(big, False)]], d["type"], (w * 0.03, h * 0.04, w * 0.97, h * 0.80), align="center", colour=c["accent"],
             role="behind", caps=d["caps"])
    pic = np.asarray(_warm(Image_from(img))) if d["photo"] == "warm" else img
    lay, cut = subject_layer(pic, mask, round(h * (0.74 if w > h else 0.62)), bw=d["photo"] == "bw")
    lay = _cap_width(lay, w * 0.62)
    # stand a little right of centre, so the big word keeps its first characters whole
    x = min(w - lay.width * 0.85, w * 0.60 - head_x(lay) * lay.width)
    cv.paste(lay, (max(0.0, x), h - lay.height))
    rest = [x for x in words if x[0] != big]
    if rest:  # a band across the foot, over everything, like a lower banner
        cv.block((0, h * 0.83, w, h), c["text"], 235)
        cv.words([rest], d["type"], (w * 0.05, h * 0.855, w * 0.76, h * 0.975), colour=cv._readable_on(c["text"]),
                 caps=d["caps"], accent_font="italic" if d["type"] == "serif" else None)
    return cv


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
         at: float | None = None, cut: str = "auto", style: str | None = None, kind: str | None = None,
         design_over: dict | None = None, font: str | None = None, brief_why: list[str] | None = None,
         fit: dict | None = None, say=print) -> dict:
    """Three thumbnail options. Which designs: --layout names, else --style (ready or
    learned), else the ready styles that suit the kind of video, ordered by what the
    creator picked before. --design settings apply on top of every option."""
    global SIZE
    from PIL import Image

    from . import thumbstyle

    if aspect not in SIZES:
        raise SystemExit(f"--aspect {aspect}: choose from {', '.join(SIZES)}")
    if versus and "|" not in versus:
        raise SystemExit('--versus needs two sides: "$2 billion|$0.00"')
    if kind and kind not in thumbstyle.BY_KIND:
        raise SystemExit(f"--kind {kind}: choose from {', '.join(thumbstyle.BY_KIND)}")
    design(None, design_over)  # check the settings before any work
    SIZE = SIZES[aspect]
    fnotes: list[str] = []
    c, f = colours(kit, accent), fonts(kit, font, fnotes)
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
    if layout and layout != "auto":
        recipe = {"face": "compose", "collage": "compose", "poster": "compose", "versus": "versus", "behind": "behind"}
        opts = [{"label": n, "recipe": recipe[n], "design": PRESETS[n], "why": ""}
                for n in choose_layouts(layout, mask is not None, versus, behind)]
    else:
        from . import taste

        opts = thumbstyle.options(style, kind, mask is not None, versus, behind, taste_score=taste.score)
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    results = []
    for i, o in enumerate(opts):
        tag = "ABC"[i]
        d = fitted(design(o["design"], design_over), fit)
        cc = dict(c)
        if o.get("colours") and not kit and not accent:  # a learned style's colours, only when there is no brand kit
            cc.update({k: v for k, v in o["colours"].items() if v})

        def draw(room=0):
            if o["recipe"] == "versus":
                return layout_versus(img, mask, ws, cc, f, small=small, versus=versus, d=d)
            if o["recipe"] == "behind":
                return layout_behind(img, mask, ws, cc, f, small=small, behind=behind, d=d)
            return compose(img, mask, ws, cc, f, small=small, d=d, room=room)

        cv = draw()
        probs, notes = check(cv, words, title, share)
        if o["recipe"] == "behind" and mask is None:
            notes.append("no-cutout: no subject could be lifted from this picture, so nothing stands in front of the "
                         "big word; another layout or a clearer picture of the subject will read better")
        if o["recipe"] == "versus" and not versus:
            notes.append("no-versus: this design needs two sides (--versus \"$2 billion|$0.00\"), only from the creator")
        fixed = []
        if probs and o["recipe"] == "compose" and SIZE[0] > SIZE[1]:
            # fix: give the words more of the frame (the subject moves over)
            cv2 = draw(room=1)
            p2, _ = check(cv2, words, title, share)
            if len(p2) < len(probs):
                cv, fixed, probs = cv2, probs, p2
        p = out.with_name(f"{out.stem}-{tag}{out.suffix or '.jpg'}")
        cv.img.convert("RGB").save(p, quality=92)
        results.append({"option": tag, "layout": o["label"], "file": str(p), "problems": probs,
                        "notes": notes + cv.notes, "fixed": fixed, "why": o.get("why", ""),
                        "design": {k: v for k, v in d.items()}})
    if not any(r["design"].get("type") in ("heavy", "sans") for r in results):  # no big bold words drawn
        fnotes = [n for n in fnotes if "big bold words" not in n]
    sheet = write_sheet(results, out.with_name(f"{out.stem}.sheet.jpg"))
    md = write_notes(results, out.with_name(f"{out.stem}.thumb.md"), picked, mask is not None, words, title, c, fnotes,
                     brief_why)
    say(f"made {len(results)} thumbnail{'' if len(results) == 1 else 's'} from {picked}")
    for n in fnotes:
        say(f"  fonts: {n}")
    for r in results:
        flag = "; ".join(r["problems"] + r["notes"]) or "reads at feed size"
        say(f"  {r['option']}  {r['layout']:18} {r['file']}  ({flag})")
    say(f"show the creator {sheet} (each at full size and at feed size); notes in {md}")
    say("when they pick one: alvenus taste pick thumbnail:STYLE (so the next thumbnails start from their taste)")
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


def write_notes(results, path: Path, picked: str, cut: bool, words: str, title: str, c: dict, fnotes=(),
                brief_why=None) -> Path:
    lines = ["# Thumbnails", "", f"- Picture: {picked}.",
             f"- Subject: {'lifted off its background (cut-out model, a measurement: check the edges)' if cut else 'not lifted (no clear subject or no model): shown as a print'}.",
             f"- Words: \"{words}\" ({word_count(words)} words)" + (f"; title: \"{title}\"" if title else "") + ".",
             f"- Colours: background {c['background']}, text {c['text']}, accent {c['accent']}."]
    lines += [f"- Fonts: {n}." for n in fnotes] + [""]
    if brief_why:
        lines += ["## From the brief", "What the creator answered, and what Venus set from it (every option keeps these):"]
        lines += [f"- {w}" for w in brief_why] + [""]
    for r in results:
        lines.append(f"## {r['option']}: {r['layout']}")
        lines.append(f"File: {r['file']}")
        if r.get("why"):
            lines.append(f"Why this design: {r['why']}.")
        if r.get("design"):
            lines.append("Settings (change any with --design): " + ", ".join(f"{k}={v}" for k, v in r["design"].items()))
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
