"""Shared 2x SSAA drawing canvas, thread-safe font cache, layout boxes and blend modes."""

from __future__ import annotations

import contextlib
import contextvars
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Sequence

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from . import media
from .style import FONTS

_RENDER_SCALE: contextvars.ContextVar[int | None] = contextvars.ContextVar("_venus_render_scale", default=None)

_ROLE_FILES: dict[str, tuple[str, ...]] = {
    "heading": ("InterDisplay-Bold.otf", "InterDisplay-ExtraBold.otf", "Inter-ExtraBold.otf", "Inter-SemiBold.otf"),
    "bold": ("InterDisplay-Bold.otf", "Inter-SemiBold.otf"),
    "black": ("InterDisplay-Black.otf", "InterDisplay-ExtraBold.otf"),
    "body": ("Inter-SemiBold.otf", "InterDisplay-Bold.otf"),
    "serif": ("LibreBaskerville-Regular.ttf", "InstrumentSerif-Italic.ttf"),
    "italic": ("InstrumentSerif-Italic.ttf", "LibreBaskerville-Regular.ttf"),
    "mono": ("DMMono-Regular.ttf", "Inter-SemiBold.otf"),
    "display": ("BigShoulders-Bold.ttf", "InterDisplay-Black.otf"),
    "hand": ("NothingYouCouldDo-Regular.ttf", "InstrumentSerif-Italic.ttf"),
}

BLEND_MODES: tuple[str, ...] = ("normal", "multiply", "screen", "overlay", "add", "lighten", "darken")


def ssaa_scale() -> int:
    """Active supersampling scale: 1 inside render_scale(1) or draft builds, else 2."""
    forced = _RENDER_SCALE.get()
    if forced is not None:
        return max(1, int(forced))
    return 1 if media.DRAFT else 2


@contextlib.contextmanager
def render_scale(scale: int):
    """Temporarily override SSAA scale (e.g. render_scale(1) for stills)."""
    tok = _RENDER_SCALE.set(max(1, int(scale)))
    try:
        yield
    finally:
        _RENDER_SCALE.reset(tok)


class FontCache:
    """Thread-safe FreeType font cache keyed by font path/role and pixel size."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._fonts: dict[tuple[str, int], ImageFont.FreeTypeFont | ImageFont.ImageFont] = {}

    def get(self, role: str = "body", size: int = 24, custom_fonts: dict | None = None):
        px = max(6, int(round(size)))
        custom_path = None
        if isinstance(custom_fonts, dict):
            cand = custom_fonts.get(role) or (custom_fonts.get("body") if role == "mono" else None)
            if cand and Path(cand).exists():
                custom_path = str(Path(cand))
        key_id = custom_path or f"role:{role}"
        key = (key_id, px)
        with self._lock:
            cached = self._fonts.get(key)
            if cached is not None:
                return cached
            candidates: list[Path] = []
            if custom_path:
                candidates.append(Path(custom_path))
            for fn in _ROLE_FILES.get(role, _ROLE_FILES["body"]):
                candidates.append(FONTS / fn)
            loaded = None
            for path in candidates:
                if path.exists():
                    try:
                        loaded = ImageFont.truetype(str(path), px)
                        break
                    except OSError:
                        continue
            if loaded is None:
                loaded = ImageFont.load_default()
            self._fonts[key] = loaded
            return loaded

    def clear(self) -> None:
        with self._lock:
            self._fonts.clear()


_DEFAULT_FONTS = FontCache()


def get_font(role: str = "body", size: int = 24, custom_fonts: dict | None = None):
    return _DEFAULT_FONTS.get(role=role, size=size, custom_fonts=custom_fonts)


def parse_hex(colour, default: tuple[int, int, int] = (255, 255, 255)) -> tuple[int, int, int]:
    if isinstance(colour, (tuple, list)) and len(colour) >= 3:
        return (int(colour[0]), int(colour[1]), int(colour[2]))
    if not colour or not isinstance(colour, str):
        return default
    h = colour.strip().lstrip("#")
    if len(h) == 3:
        h = "".join(ch * 2 for ch in h)
    if len(h) >= 6:
        try:
            return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))
        except ValueError:
            return default
    return default


def rgba(colour, alpha: int = 255, default: tuple[int, int, int] = (255, 255, 255)) -> tuple[int, int, int, int]:
    r, g, b = parse_hex(colour, default)
    return (r, g, b, max(0, min(255, int(alpha))))


def mix_color(a, b, t: float) -> tuple[int, int, int]:
    ca, cb = parse_hex(a), parse_hex(b)
    k = max(0.0, min(1.0, float(t)))
    return tuple(round(ca[i] + (cb[i] - ca[i]) * k) for i in range(3))  # type: ignore[return-value]


def luma(rgb: tuple[int, int, int]) -> float:
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


def contrast_fg(bg_rgb: tuple[int, int, int]) -> tuple[int, int, int]:
    return (24, 24, 28) if luma(bg_rgb) > 135 else (244, 241, 234)


@dataclass(frozen=True)
class Box:
    """Rectangle region with responsive layout split/grid helpers."""

    x: float
    y: float
    w: float
    h: float

    @property
    def right(self) -> float:
        return self.x + self.w

    @property
    def bottom(self) -> float:
        return self.y + self.h

    @property
    def center(self) -> tuple[float, float]:
        return (self.x + self.w * 0.5, self.y + self.h * 0.5)

    @property
    def rect(self) -> tuple[int, int, int, int]:
        return (round(self.x), round(self.y), round(self.x + self.w), round(self.y + self.h))

    def inset(self, dx: float, dy: float | None = None) -> "Box":
        iy = dx if dy is None else dy
        return Box(self.x + dx, self.y + iy, max(1.0, self.w - 2.0 * dx), max(1.0, self.h - 2.0 * iy))

    def split_h(self, weights: Sequence[float], gap: float = 0.0) -> list["Box"]:
        ws = [max(1e-6, float(v)) for v in weights]
        if not ws:
            return []
        avail = max(1.0, self.w - gap * (len(ws) - 1))
        total = sum(ws)
        out: list[Box] = []
        cx = self.x
        for v in ws:
            bw = avail * (v / total)
            out.append(Box(cx, self.y, bw, self.h))
            cx += bw + gap
        return out

    def split_v(self, weights: Sequence[float], gap: float = 0.0) -> list["Box"]:
        ws = [max(1e-6, float(v)) for v in weights]
        if not ws:
            return []
        avail = max(1.0, self.h - gap * (len(ws) - 1))
        total = sum(ws)
        out: list[Box] = []
        cy = self.y
        for v in ws:
            bh = avail * (v / total)
            out.append(Box(self.x, cy, self.w, bh))
            cy += bh + gap
        return out

    def grid(self, cols: int, rows: int, gap: float = 0.0, gap_y: float | None = None) -> list["Box"]:
        c = max(1, int(cols))
        r = max(1, int(rows))
        gy = gap if gap_y is None else gap_y
        row_boxes = self.split_v([1.0] * r, gap=gy)
        cells: list[Box] = []
        for rb in row_boxes:
            cells.extend(rb.split_h([1.0] * c, gap=gap))
        return cells


def blend_arrays(base: np.ndarray, top: np.ndarray, mode: str = "normal", opacity: float = 1.0) -> np.ndarray:
    """Vectorized NumPy image blending in BLEND_MODES."""
    op = max(0.0, min(1.0, float(opacity)))
    if op <= 0.0:
        return base
    b = base[..., :3].astype(np.float32) / 255.0
    t = top[..., :3].astype(np.float32) / 255.0
    if top.shape[-1] == 4:
        alpha = (top[..., 3:4].astype(np.float32) / 255.0) * op
    else:
        alpha = np.full(b.shape[:2] + (1,), op, dtype=np.float32)

    m = (mode or "normal").strip().lower()
    if m == "multiply":
        blended = b * t
    elif m == "screen":
        blended = 1.0 - (1.0 - b) * (1.0 - t)
    elif m == "overlay":
        blended = np.where(b < 0.5, 2.0 * b * t, 1.0 - 2.0 * (1.0 - b) * (1.0 - t))
    elif m == "add":
        blended = np.clip(b + t, 0.0, 1.0)
    elif m == "lighten":
        blended = np.maximum(b, t)
    elif m == "darken":
        blended = np.minimum(b, t)
    elif m == "normal":
        blended = t
    else:
        raise ValueError(f"unknown blend mode {mode!r}; choose from {', '.join(BLEND_MODES)}")

    out_rgb = np.clip((b * (1.0 - alpha) + blended * alpha) * 255.0 + 0.5, 0.0, 255.0).astype(np.uint8)
    if base.shape[-1] == 4:
        return np.dstack([out_rgb, base[..., 3:4]])
    return out_rgb


class Canvas:
    """2x SSAA-aware Pillow canvas that scales geometry automatically and downsamples cleanly."""

    def __init__(self, w: int, h: int, bg=(18, 20, 26), scale: int | None = None, fonts: dict | None = None):
        self.w = max(2, int(w))
        self.h = max(2, int(h))
        self.s = max(1, int(scale if scale is not None else ssaa_scale()))
        self.fonts = fonts
        fill = rgba(bg, 255) if bg is not None else (0, 0, 0, 0)
        self.img = Image.new("RGBA", (self.w * self.s, self.h * self.s), fill)
        self.draw = ImageDraw.Draw(self.img, "RGBA")

    def font(self, role: str, size: float):
        return get_font(role, round(size * self.s), self.fonts)

    def pt(self, x: float, y: float) -> tuple[float, float]:
        return (x * self.s, y * self.s)

    def rect_coords(self, box: Box | Sequence[float]) -> list[float]:
        if isinstance(box, Box):
            x0, y0, x1, y1 = box.x, box.y, box.right, box.bottom
        else:
            x0, y0, x1, y1 = box
        return [x0 * self.s, y0 * self.s, x1 * self.s, y1 * self.s]

    def rounded_rect(self, box: Box | Sequence[float], radius: float, fill=None, outline=None, width: float = 0.0) -> None:
        self.draw.rounded_rectangle(
            self.rect_coords(box),
            radius=max(0, round(radius * self.s)),
            fill=fill,
            outline=outline,
            width=max(0, round(width * self.s)) if width else 0,
        )

    def rect(self, box: Box | Sequence[float], fill=None, outline=None, width: float = 0.0) -> None:
        self.draw.rectangle(
            self.rect_coords(box),
            fill=fill,
            outline=outline,
            width=max(0, round(width * self.s)) if width else 0,
        )

    def line(self, pts: Sequence[tuple[float, float]], fill, width: float = 2.0) -> None:
        s = self.s
        self.draw.line([(x * s, y * s) for x, y in pts], fill=fill, width=max(1, round(width * s)), joint="curve")

    def polygon(self, pts: Sequence[tuple[float, float]], fill=None, outline=None) -> None:
        s = self.s
        self.draw.polygon([(x * s, y * s) for x, y in pts], fill=fill, outline=outline)

    def ellipse(self, box: Box | Sequence[float], fill=None, outline=None, width: float = 0.0) -> None:
        self.draw.ellipse(
            self.rect_coords(box),
            fill=fill,
            outline=outline,
            width=max(0, round(width * self.s)) if width else 0,
        )

    def arc(self, box: Box | Sequence[float], start: float, end: float, fill, width: float = 4.0) -> None:
        self.draw.arc(self.rect_coords(box), start=start, end=end, fill=fill, width=max(1, round(width * self.s)))

    def pieslice(self, box: Box | Sequence[float], start: float, end: float, fill=None, outline=None) -> None:
        self.draw.pieslice(self.rect_coords(box), start=start, end=end, fill=fill, outline=outline)

    def text_size(self, text: str, role: str, size: float) -> tuple[float, float]:
        f = self.font(role, size)
        b = self.draw.textbbox((0, 0), str(text), font=f)
        return ((b[2] - b[0]) / self.s, (b[3] - b[1]) / self.s)

    def text(self, xy: tuple[float, float], text: str, role: str, size: float, fill, anchor: str = "la") -> None:
        f = self.font(role, size)
        self.draw.text((xy[0] * self.s, xy[1] * self.s), str(text), font=f, fill=fill, anchor=anchor)

    def blend(self, overlay_img: Image.Image, mode: str = "normal", opacity: float = 1.0) -> None:
        ov = overlay_img
        if ov.size != self.img.size:
            ov = ov.resize(self.img.size, Image.Resampling.BILINEAR)
        arr = blend_arrays(np.asarray(self.img), np.asarray(ov.convert("RGBA")), mode=mode, opacity=opacity)
        self.img = Image.fromarray(arr, mode="RGBA")
        self.draw = ImageDraw.Draw(self.img, "RGBA")

    def finish(self, mode: str = "RGB") -> Image.Image:
        out = self.img
        if self.s > 1:
            out = out.resize((self.w, self.h), Image.Resampling.LANCZOS)
        return out if mode == "RGBA" else out.convert(mode)
