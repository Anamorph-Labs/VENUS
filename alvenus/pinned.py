"""Panels pinned onto a surface in a shot: a screen, a card or a keyboard laid onto a table or a wall
in perspective, lit by the light already falling there, so it looks printed on it.

A scene's "pin" is one panel or a list of them:

    "pin": {"file": "search.png", "x": 0.5, "y": 0.55, "w": 0.7, "tilt": 35, "turn": -4}
    "pin": {"file": "keys.mp4", "corners": [[0.2, 0.5], [0.8, 0.5], [0.9, 0.8], [0.1, 0.8]]}

`corners` (top-left, top-right, bottom-right, bottom-left, 0 to 1 across and down the frame) places
it exactly; otherwise `x`, `y` (its centre), `w` (its width), `tilt` (degrees it leans back, 0 is
facing the camera, about 30 to 60 for a table seen from above at a slant) and `turn` (degrees it
turns on the surface). The camera is assumed still: the panel does not follow a moving shot.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

from .motion import Writer, _still, frames_of

VERSION = 1  # raise when the drawing here changes, so cached scenes are drawn again
SS = 2  # the panel's edges are drawn at twice the size, then brought down, so they stay clean


def specs(sc: dict) -> list[dict]:
    p = sc.get("pin")
    out = p if isinstance(p, list) else [p] if p else []
    return [s if isinstance(s, dict) else {"file": s} for s in out]


def has_pin(sc: dict) -> bool:
    return bool(specs(sc))


def _aspect(f: str) -> float:
    if _still(f):
        with Image.open(f) as im:
            return im.width / max(1, im.height)
    from .media import video_size

    size = video_size(f)  # (shown size: a phone clip turned upright counts as upright)
    return size[0] / size[1] if size and size[1] else 16 / 9


def corners(spec: dict, w: int, h: int, aspect: float) -> list[tuple[float, float]]:
    """Where the panel's four corners land in the frame, in pixels (top-left, top-right, bottom-right, bottom-left)."""
    if spec.get("corners"):
        return [(float(x) * w, float(y) * h) for x, y in spec["corners"]]
    cx, cy = float(spec.get("x", 0.5)) * w, float(spec.get("y", 0.5)) * h
    pw = float(spec.get("w", 0.6)) * w
    ph = pw / max(0.05, aspect)
    tilt, turn = math.radians(float(spec.get("tilt", 0))), math.radians(float(spec.get("turn", 0)))
    f = 1.4 * max(w, h)  # a normal lens: the far edge is a little narrower than the near one
    out = []
    for x, y in ((-pw / 2, -ph / 2), (pw / 2, -ph / 2), (pw / 2, ph / 2), (-pw / 2, ph / 2)):
        x, y = x * math.cos(turn) - y * math.sin(turn), x * math.sin(turn) + y * math.cos(turn)  # turned on the surface
        y, z = y * math.cos(tilt), -y * math.sin(tilt)  # leaned back: the top goes away from the camera
        s = f / (f + z)
        out.append((cx + x * s, cy + y * s))
    return out


def _coeffs(src: list[tuple[float, float]], dst: list[tuple[float, float]]) -> list[float]:
    """PIL's perspective numbers: for each output pixel (in dst), where to read in the panel (src)."""
    a, b = [], []
    for (x, y), (u, v) in zip(dst, src):
        a.append([x, y, 1, 0, 0, 0, -u * x, -u * y])
        a.append([0, 0, 0, x, y, 1, -v * x, -v * y])
        b += [u, v]
    return list(np.linalg.solve(np.array(a, float), np.array(b, float)))


def _rounded(img: Image.Image, r: int) -> Image.Image:
    if r <= 0:
        return img.convert("RGBA")
    m = Image.new("L", img.size, 0)
    ImageDraw.Draw(m).rounded_rectangle((0, 0, img.width - 1, img.height - 1), r, fill=255)
    out = img.convert("RGBA")
    out.putalpha(m)
    return out


def _warp(panel: Image.Image, quad: list[tuple[float, float]], w: int, h: int) -> np.ndarray:
    """The panel laid onto the frame in perspective: an RGBA array the size of the frame."""
    q = [(x * SS, y * SS) for x, y in quad]
    pw, ph = panel.size
    c = _coeffs([(0, 0), (pw, 0), (pw, ph), (0, ph)], q)
    big = panel.transform((w * SS, h * SS), Image.PERSPECTIVE, c, Image.BICUBIC)
    return np.asarray(big.resize((w, h), Image.LANCZOS), np.float32)


def _light(frame: np.ndarray) -> np.ndarray:
    """The light falling on the surface (shade of a plant, a window's patch of sun), around 1."""
    y = frame.astype(np.float32) @ np.array([0.299, 0.587, 0.114], np.float32)
    h, w = y.shape
    small = Image.fromarray(np.clip(y, 0, 255).astype(np.uint8)).resize((max(8, w // 8), max(8, h // 8)), Image.BILINEAR)
    local = np.asarray(small.filter(ImageFilter.GaussianBlur(1.5)).resize((w, h), Image.BILINEAR), np.float32)
    wide = np.asarray(small.filter(ImageFilter.GaussianBlur(max(4, w // 64))).resize((w, h), Image.BILINEAR), np.float32)
    return np.clip((local + 8) / (wide + 8), 0.6, 1.15)


def _ease(q: float) -> float:
    q = min(1.0, max(0.0, q))
    return q * q * (3 - 2 * q)


class _Panel:
    def __init__(self, spec: dict, w: int, h: int, fps: float, d: float):
        self.spec, self.w, self.h = spec, w, h
        self.file = str(spec["file"])
        self.aspect = _aspect(self.file)
        self.quad = corners(spec, w, h, self.aspect)
        xs, ys = [p[0] for p in self.quad], [p[1] for p in self.quad]
        span = max(max(xs) - min(xs), max(ys) - min(ys), 16)
        self.pw = int(min(2400, max(64, span * SS * 1.1)))  # the panel's own size: enough detail for where it lands
        self.ph = int(max(16, self.pw / max(0.05, self.aspect)))
        self.r = int(float(spec.get("radius", 0.025)) * self.pw)
        self.glass = float(spec.get("glass", 0.12))  # how much of the surface shows through
        self.lit = float(spec.get("lit", 0.6))  # how much the surface's light falls on it
        self.at = float(spec.get("at", 0.3))
        self.out = float(spec["out"]) if spec.get("out") is not None else None
        self.appear = spec.get("appear", "glow")
        self.still = _still(self.file)
        self.frames = None if self.still else frames_of(self.file, self.pw, self.ph, fps, float(spec.get("from", 0)), d)
        self.cached = None
        self.shadow = self._shadow() if spec.get("shadow", True) else None

    def _shadow(self) -> np.ndarray:
        m = Image.new("L", (self.w, self.h), 0)
        off = 0.012 * self.h
        ImageDraw.Draw(m).polygon([(x + off * 0.4, y + off) for x, y in self.quad], fill=255)
        m = m.filter(ImageFilter.GaussianBlur(0.012 * max(self.w, self.h)))
        return np.asarray(m, np.float32)[..., None] / 255 * 0.35

    def layer(self, t: float) -> np.ndarray | None:
        """The warped panel for this moment (RGBA, frame-sized), or None before it is there."""
        if self.frames is not None:
            pic = next(self.frames, None)
            if pic is not None:
                self.last = pic
            pic = getattr(self, "last", None)
            if pic is None:
                return None
            return _warp(_rounded(Image.fromarray(pic), self.r), self.quad, self.w, self.h)
        if self.cached is None:
            with Image.open(self.file) as im:
                pic = im.convert("RGBA").resize((self.pw, self.ph), Image.LANCZOS)
            a = pic.getchannel("A")
            pic = _rounded(pic.convert("RGB"), self.r)
            pic.putalpha(Image.fromarray(np.minimum(np.asarray(pic.getchannel("A")), np.asarray(a))))
            self.cached = _warp(pic, self.quad, self.w, self.h)
        return self.cached

    def amount(self, t: float) -> float:
        if self.appear == "none":
            k = 1.0 if t >= self.at else 0.0
        else:
            k = _ease((t - self.at) / 0.5)
        if self.out is not None:
            k *= 1 - _ease((t - self.out) / 0.4)
        return k


def lay(frame: np.ndarray, panel: _Panel, t: float) -> np.ndarray:
    k = panel.amount(t)
    layer = panel.layer(t) if (k > 0 or panel.frames is not None) else None
    if layer is None or k <= 0:
        return frame
    f = frame.astype(np.float32)
    if panel.shadow is not None:
        f *= 1 - panel.shadow * k
    rgb, al = layer[..., :3], layer[..., 3:4] / 255 * k
    if panel.lit > 0:  # the light already on the surface falls on the panel too
        rgb = rgb * (1 + (_light(frame)[..., None] - 1) * panel.lit)
    rgb = rgb * (1 - panel.glass) + f * panel.glass  # a little of the surface shows through
    if panel.appear == "glow":  # it lights up as it arrives
        rgb = rgb + 70 * max(0.0, 1 - abs((t - panel.at) / 0.5 - 0.6) * 2.5)
    return np.clip(f * (1 - al) + rgb * al, 0, 255).astype(np.uint8)


class PinModifier:
    """Single-pass frame-by-frame pinned panel overlay."""

    def __init__(self, sc: dict, d: float, w: int, h: int, fps: float):
        self.panels = [_Panel(s, w, h, fps, d) for s in specs(sc)]

    def step(self, frame: np.ndarray, t: float) -> np.ndarray:
        for p in self.panels:
            frame = lay(frame, p, t)
        return frame

    def close(self) -> None:
        for p in self.panels:
            if p.frames is not None:
                p.frames.close()


def apply(out: Path, sc: dict, d: float, w: int, h: int, fps: float) -> None:
    """Lay the scene's pinned panels onto its finished picture."""
    mod = PinModifier(sc, d, w, h, fps)
    raw = out.with_name(out.stem + ".bare.mp4")
    out.replace(raw)
    wr = Writer(out, w, h, fps)
    try:
        for i, frame in enumerate(frames_of(str(raw), w, h, fps, 0.0, d)):
            wr.put(mod.step(frame, i / fps))
    finally:
        wr.close()
        raw.unlink(missing_ok=True)
        mod.close()


def times(sc: dict) -> list[float]:
    return [float(s.get("at", 0.3)) for s in specs(sc)]


def problems(sc: dict, i: int) -> list[str]:
    out = []
    for s in specs(sc):
        where = f"scene {i + 1}: pin"
        if not s.get("file"):
            out.append(f"{where} needs \"file\" (the panel: a picture or a clip)")
            continue
        c = s.get("corners")
        if c is not None and not (isinstance(c, list) and len(c) == 4 and all(isinstance(p, (list, tuple)) and len(p) == 2 for p in c)):
            out.append(f"{where} corners are four [x, y] pairs: top-left, top-right, bottom-right, bottom-left (0 to 1)")
        if not -80 <= float(s.get("tilt", 0)) <= 80:
            out.append(f"{where} tilt is between -80 and 80 degrees")
    if specs(sc) and sc.get("type") not in ("clip", "image"):
        out.append(f"scene {i + 1}: pin works on a clip or image scene (the shot it is laid onto)")
    return out
