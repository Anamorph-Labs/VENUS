"""One camera through the film: shots that carry into each other instead of a slideshow.

A slideshow is a string of pictures that each start from rest, each with its own little move.
A film keeps one camera going: the move that ends one shot goes on in the next at the same
speed and in the same direction, and the next shot's subject lands where the eye already is
(the editor's "eye trace"). Here, every run of picture scenes (clip or image) shares one camera:

- one speed of push (in or out) and one direction of drift, carried across every cut of the run;
- each next shot framed so its subject sits where the last shot's subject left the eye;
- a scene's "move" ("in", "out", "left", "right", "up", "down", "still") turns the camera there,
  from that scene on: a deliberate change, not a reset at every cut.

Storyboard "flow": true turns it on (on by default for a story or travel brief); false keeps each
scene's own "push". A scene with its own "push" keeps it. The subject is measured (where the
picture stands out most), not recognised: when it guesses wrong, set the scene's "look_at"
([x, y], 0 to 1 of the picture).
"""

from __future__ import annotations

SPEED = 0.035  # zoom per second: slow enough to feel like a camera, not an effect
DRIFT = 0.025  # drift per second, as a part of the frame's width
START = 1.08  # each shot starts this far in, so there is room to frame its subject
MOVES = ("in", "out", "left", "right", "up", "down", "still")


def on(sb: dict) -> bool:
    if "flow" in sb:
        return bool(sb["flow"])
    return ((sb.get("brief") or {}).get("kind") or "") in ("story", "travel")


def flowable(sc: dict) -> bool:
    """A picture scene drawn as a plain shot (no page, drop, card, scan or living still of its own)."""
    if sc.get("type") not in ("clip", "image") or not sc.get("file") or "push" in sc or sc.get("screen"):
        return False
    return not any(sc.get(k) for k in ("page", "drop", "card", "scan_lift", "alive", "_design", "pin", "split"))


def _subject(sc: dict, aspect: float) -> tuple[float, float]:
    if isinstance(sc.get("look_at"), (list, tuple)) and len(sc["look_at"]) == 2:
        return float(sc["look_at"][0]), float(sc["look_at"][1])
    try:
        from .matchcut import look

        lk = look(sc["file"], float(sc.get("from", 0)), aspect)
        return lk.cx, lk.cy
    except (OSError, ValueError):
        return 0.5, 0.5


def _clamp(c: float, z: float) -> float:
    half = 0.5 / z
    return min(1 - half, max(half, c))


def _vector(move: str) -> tuple[float, float, float]:
    """(zoom per second, drift x, drift y) for a direction."""
    return {"in": (SPEED, DRIFT * 0.4, 0.0), "out": (-SPEED, DRIFT * 0.4, 0.0), "left": (SPEED * 0.4, -DRIFT, 0.0),
            "right": (SPEED * 0.4, DRIFT, 0.0), "up": (SPEED * 0.4, 0.0, -DRIFT), "down": (SPEED * 0.4, 0.0, DRIFT),
            "still": (0.0, 0.0, 0.0)}[move]


def plan(scenes: list[dict], sb: dict, w: int, h: int, measure=_subject) -> list[str]:
    """Give each picture scene in a run its share of one camera ("_move"). Returns notes for the build."""
    if not on(sb):
        return []
    aspect = w / h
    notes, run, move = [], 0, "in"
    eye = (0.5, 0.5)  # where the last shot left the viewer's eye, 0..1 of the frame
    for i, sc in enumerate(scenes):
        if sc.get("move") in MOVES:
            move = sc["move"]
        if not flowable(sc):
            run, eye = 0, (0.5, 0.5)
            continue
        d = float(sc.get("_seg") or sc.get("_len") or sc.get("seconds") or 3)
        dz, vx, vy = _vector(move)
        z0 = START if dz >= 0 else START + abs(dz) * d
        z1 = max(1.0, z0 + dz * d)
        sx, sy = measure(sc, aspect)
        # frame it so the subject lands where the eye already is (out = (s - c) * z + 0.5)
        # (across fully, but only partly up and down: a picture's top and bottom often hold what matters)
        cx0 = _clamp(0.5 + 0.7 * (sx - (eye[0] - 0.5) / z0 - 0.5), z0)
        cy0 = _clamp(0.5 + 0.3 * (sy - (eye[1] - 0.5) / z0 - 0.5), z0)
        cx1 = _clamp(cx0 + vx * d / z1, z1)
        cy1 = _clamp(cy0 + vy * d / z1, z1)
        sc["_move"] = [round(z0, 4), round(z1, 4), round(cx0, 4), round(cy0, 4), round(cx1, 4), round(cy1, 4)]
        eye = (min(0.85, max(0.15, (sx - cx1) * z1 + 0.5)), min(0.85, max(0.15, (sy - cy1) * z1 + 0.5)))
        run += 1
        if run == 2:
            notes.append(f"scenes from {i}: one camera carries across the cuts ({move}), each next subject where the eye was")
    return notes


def ffmpeg_move(d: float, fps: float, mv: list[float], easing: str | None = None) -> str:
    """The camera for one shot: a window into the picture that zooms and slides smoothly."""
    z0, z1, cx0, cy0, cx1, cy1 = mv
    n = max(1, round(d * fps))
    q = f"min(on/{n},1)"
    if easing:
        from .easing import ffmpeg_ease

        q = ffmpeg_ease(easing, q)
    z = f"({z0:.4f}+{z1 - z0:.4f}*{q})"
    cx = f"({cx0:.4f}+{cx1 - cx0:.4f}*{q})"
    cy = f"({cy0:.4f}+{cy1 - cy0:.4f}*{q})"
    xs, ys = (f"W*{cx}-W/2/{z}", f"W*{cx}+W/2/{z}"), (f"H*{cy}-H/2/{z}", f"H*{cy}+H/2/{z}")
    pts = [(xs[0], ys[0]), (xs[1], ys[0]), (xs[0], ys[1]), (xs[1], ys[1])]
    return ",perspective=" + ":".join(f"x{i}='{a}':y{i}='{b}'" for i, (a, b) in enumerate(pts)) + ":interpolation=cubic:eval=frame"


def slideshow(scenes: list[dict]) -> tuple[int, int]:
    """How many picture scenes there are, and how many of them are still pictures rather than footage."""
    pics = [sc for sc in scenes if sc.get("type") in ("clip", "image") and sc.get("file")]
    stills = [sc for sc in pics if sc.get("type") == "image" and not sc.get("scan_lift")  # (a still brought alive is still a still)
              and not str(sc.get("file", "")).lower().endswith((".mp4", ".mov", ".m4v", ".webm"))]
    return len(pics), len(stills)


def unlinked(scenes: list[dict]) -> list[int]:
    """Scene numbers (1-based) where the picture moves to other people or things with nothing to
    follow across the cut: no one in common (by "cast"), and no "link" given (the same moment, an
    object passed along, a matched movement or framing)."""
    out, prev = [], None
    for i, sc in enumerate(scenes, 1):
        if sc.get("type") not in ("clip", "image") or not sc.get("cast"):
            continue
        cast = {str(c).split("(")[0].strip().lower() for c in sc["cast"]}
        if prev is not None and not (cast & prev) and not sc.get("link"):
            out.append(i)
        prev = cast
    return out

