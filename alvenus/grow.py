"""A picture inside the shot grows into the next shot: the camera pushes into a photo on a screen,
a card or a pinned panel, the next shot appears in its place, and by the cut it fills the frame.
Used only where a scene asks for it:

    "grow": {"box": [0.30, 0.25, 0.40, 0.30]}           a part of the frame (x, y, w, h, 0 to 1)
    "grow": {"pin": 0, "box": [0.05, 0.20, 0.90, 0.45]}  a part of the scene's first pinned panel
                                                         (0 to 1 of the panel, so it follows its angle)

`at` (seconds into the scene, default 1.2 s before its end) is when the push starts. The next
scene is what grows out of it: it should open on the same picture the box shows, and the cut to it
is plain. Look at the frame to place the box on the photo.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

from .motion import Writer, frames_of
from .pinned import _coeffs, _ease, _warp, corners, specs

VERSION = 2


def has_grow(sc: dict) -> bool:
    return isinstance(sc.get("grow"), dict)


def _map(c: list[float], u: float, v: float) -> tuple[float, float]:
    a, b, cc, d, e, f, g, h = c
    k = g * u + h * v + 1
    return (a * u + b * v + cc) / k, (d * u + e * v + f) / k


def quad(sc: dict, w: int, h: int) -> tuple[list[tuple[float, float]], float]:
    """Where the growing picture sits in the frame, in pixels (top-left, top-right, bottom-right,
    bottom-left), and its own shape (width over height, as if seen straight on)."""
    g = sc["grow"]
    x, y, bw, bh = (float(v) for v in g.get("box") or [0.3, 0.3, 0.4, 0.4])
    pins = specs(sc)
    if g.get("pin") is not None and pins:
        from .pinned import _aspect

        p = pins[int(g["pin"])]
        pa = _aspect(str(p["file"]))
        q = corners(p, w, h, pa)
        c = _coeffs(q, [(0, 0), (1, 0), (1, 1), (0, 1)])  # the panel's own 0..1 to the frame
        return [_map(c, u, v) for u, v in ((x, y), (x + bw, y), (x + bw, y + bh), (x, y + bh))], pa * bw / max(bh, 1e-3)
    return ([(x * w, y * h), ((x + bw) * w, y * h), ((x + bw) * w, (y + bh) * h), (x * w, (y + bh) * h)],
            bw * w / max(bh * h, 1e-3))


def _target(q: list[tuple[float, float]], shape: float, w: int, h: int) -> list[tuple[float, float]]:
    """The frame-shaped middle of the box, in the frame: where the camera ends, square on to it."""
    fa = w / h
    fw, fh = (fa / shape, 1.0) if shape > fa else (1.0, shape / fa)
    u0, v0 = (1 - fw) / 2, (1 - fh) / 2
    c = _coeffs(q, [(0, 0), (1, 0), (1, 1), (0, 1)])  # the box's own 0..1 to the frame
    return [_map(c, u, v) for u, v in ((u0, v0), (u0 + fw, v0), (u0 + fw, v0 + fh), (u0, v0 + fh))]


def _look(frame: np.ndarray, cur: list[tuple[float, float]], w: int, h: int) -> np.ndarray:
    """What the camera sees when its four corners rest on `cur`: it pushes in and turns square to the panel."""
    c = _coeffs(cur, [(0, 0), (w, 0), (w, h), (0, h)])
    return np.asarray(Image.fromarray(frame).transform((w, h), Image.PERSPECTIVE, c, Image.BICUBIC))


def apply(out: Path, sc: dict, d: float, w: int, h: int, fps: float) -> None:
    g = sc["grow"]
    at = float(g.get("at", max(0.2, d - 1.2)))
    over = max(0.3, d - at)
    q, shape = quad(sc, w, h)
    end = _target(q, shape, w, h)
    full = [(0.0, 0.0), (float(w), 0.0), (float(w), float(h)), (0.0, float(h))]
    bw = w if shape >= w / h else round(h * shape)  # the next shot, shaped like the box it shows in
    bh = max(2, round(bw / shape))
    nxt = sc.get("_grow_to")
    raw = out.with_name(out.stem + ".before-grow.mp4")
    out.replace(raw)
    wr = Writer(out, w, h, fps)
    src = frames_of(nxt[0], bw, bh, fps, float(nxt[1]), over + 0.2) if nxt else None
    try:
        for i, frame in enumerate(frames_of(str(raw), w, h, fps, 0.0, d)):
            t = i / fps
            if t < at:
                wr.put(frame)
                continue
            k = _ease((t - at) / over)
            f = frame
            if src is not None:
                nf = next(src)
                a = min(1.0, (t - at) / min(0.35, over / 2))  # the next shot shows through the photo first
                lay = _warp(Image.fromarray(nf).convert("RGBA"), q, w, h)
                al = lay[..., 3:4] / 255 * a
                f = (frame.astype(np.float32) * (1 - al) + lay[..., :3] * al).astype(np.uint8)
            cur = [(fx + (ex - fx) * k, fy + (ey - fy) * k) for (fx, fy), (ex, ey) in zip(full, end)]
            wr.put(_look(f, cur, w, h))  # by the end, exactly the next shot's own frame
    finally:
        wr.close()
        raw.unlink(missing_ok=True)
        if src is not None:
            src.close()


def link(scenes: list[dict]) -> list[str]:
    """Each growing scene learns what grows out of it (the next scene's picture), and the cut is plain."""
    notes = []
    for i, sc in enumerate(scenes):
        if not has_grow(sc) or i + 1 >= len(scenes):
            continue
        nx = scenes[i + 1]
        if nx.get("file"):
            sc["_grow_to"] = [nx["file"], float(nx.get("from", 0))]
            nx["transition"] = "cut"
            notes.append(f"scene {i + 1}: its picture grows into scene {i + 2}")
    return notes


def problems(sc: dict, i: int, last: bool) -> list[str]:
    g = sc.get("grow")
    if g is None:
        return []
    where = f"scene {i + 1}: grow"
    if not isinstance(g, dict):
        return [f"{where} is {{\"box\": [x, y, w, h]}} (0 to 1), with \"pin\" to place it on a pinned panel"]
    out = []
    b = g.get("box")
    if b is not None and not (isinstance(b, list) and len(b) == 4 and all(isinstance(v, (int, float)) for v in b)):
        out.append(f"{where} box is [x, y, w, h], 0 to 1")
    if g.get("pin") is not None and not specs(sc):
        out.append(f"{where} names a pinned panel, but the scene has no \"pin\"")
    if last:
        out.append(f"{where} needs a scene after it to grow into")
    return out
