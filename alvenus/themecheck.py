"""Screen captures that match the video's look.

A dark website dropped into a light video (or a bright one into a dark video)
jumps out as a different film. Before recording another site or app, switch
it (or the browser, or the computer) to the mode that suits the video: light
for a light video, dark for a dark one.

This measures, it does not read the screen: each screen scene's picture is
sampled and its brightness compared with the rest of the video. The video's
own side is the storyboard's `"theme"` ("light" or "dark") when given, else
light when it is built of light pages (or a light brand background), else the
brightness of its other pictures. A screen within `GAP` of the video passes."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np

GAP = 0.38  # brightness 0 to 1: how far a screen may sit from the rest before it reads as another film
SIZE = 96


def brightness(file: str, at: float = 0.0) -> float | None:
    """Mean brightness (0 to 1) of one small frame of a picture or clip, or None if it can't be read."""
    p = Path(file)
    if not p.exists():
        return None
    args = ["ffmpeg", "-nostdin", "-v", "error"]
    if p.suffix.lower() not in (".png", ".jpg", ".jpeg", ".webp", ".bmp"):
        args += ["-ss", f"{max(0.0, at):.2f}"]
    args += ["-i", str(p), "-frames:v", "1", "-vf", f"scale={SIZE}:{SIZE}:flags=area,format=gray", "-f", "rawvideo", "-"]
    try:
        raw = subprocess.run(args, capture_output=True, timeout=60).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    if len(raw) < SIZE * SIZE:
        return None
    return float(np.frombuffer(raw[: SIZE * SIZE], np.uint8).mean() / 255)


def _is_screen(sc: dict, howto: bool) -> bool:
    if sc.get("screen") is not None:
        return bool(sc["screen"])
    return howto and sc.get("type") == "clip"


def _sample_at(sc: dict) -> float:
    return float(sc.get("from") or 0) + min(1.5, float(sc.get("seconds") or 3) / 2)


def video_side(sb: dict, measured: list[float]) -> float | None:
    """The video's own brightness: 0.85 for a light video, 0.15 for a dark one, or the measured middle."""
    theme = str(sb.get("theme") or "").lower()
    if theme in ("light", "dark"):
        return 0.85 if theme == "light" else 0.15
    from .page import is_page

    scenes = sb.get("scenes") or []
    if scenes and sum(1 for sc in scenes if is_page(sc)) >= len(scenes) / 2:
        return 0.85  # ivory pages
    if measured:
        return float(np.median(measured))
    return None


def clashes(sb: dict) -> list[tuple[int, float, float]]:
    """[(scene number, the screen's brightness, the video's)] for screens on the other side of the video's look."""
    kind = (sb.get("brief") or {}).get("kind") or sb.get("kind")
    howto = kind == "how-to" or bool(sb.get("how_to"))
    scenes = sb.get("scenes") or []
    screens, others = [], []
    for i, sc in enumerate(scenes, 1):
        f = sc.get("file")
        if not f or str(f).startswith(("icon:", "scene:")):
            continue
        b = brightness(str(f), _sample_at(sc))
        if b is None:
            continue
        (screens if _is_screen(sc, howto) else others).append((i, b))
    if not screens:
        return []
    side = video_side(sb, [b for _, b in others])
    if side is None:
        return []
    return [(i, b, side) for i, b in screens if abs(b - side) > GAP]


def advice(b: float, side: float) -> str:
    want = "light" if side > b else "dark"
    return (f"switch the site or app (or the browser) to its {want} mode and capture it again, so it sits in the video's "
            f"{want} look")
