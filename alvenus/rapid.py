"""RAPID: the frozen-subject edit.

Each pose of the subject is cut out and held still, while the picture behind
it changes every frame or two: other clips flip past, shown through a window
that grows or shrinks over the pose (a strip, a slash, a band, a rectangle, a
circle, stacked boxes, or the whole background). Between poses the next
subject's outline steps in, white, then half see-through, then the picture,
a little bigger each time, landing on the same spot (face on face). Some
poses come in through triangle shards, stacked boxes or white boxes stepping
down instead. One plain moving shot gives the eye a rest in the middle, and
two calm shots end it.

Everything is a setting in the plan (.montage.json), shot by shot:

    "fx": ["rapid"], "fxo": {"window": "slash", "open": "grow", "every": 1,
                             "clips": [["b.mp4", 3.2], ["c.jpg", 0]], ...}
    "into": "outline"      how the shot comes in: outline, outline-edge,
                           shards, boxes, steps, or cut
    "turn": 90             a wide clip turned to fill a tall frame

It flashes a great deal: a flashing-lights warning goes with it when posted."""

from __future__ import annotations

import json
import math
import subprocess
from pathlib import Path

import numpy as np

WINDOWS = ("full", "strip", "slash", "sweep", "band", "rect", "circle", "boxes")
OPENS = ("grow", "shrink", "slide", "hold")
INTO = ("outline", "outline-edge", "shards", "diamond", "boxes", "steps", "cut")
IMAGES = {".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"}

HELP = """rapid*      the subject frozen in place while other clips flip behind it, a new one
              every frame or two, through a window over the pose. Settings:
              clips=FOLDER (or a list of [file, second] in the plan), every=1..3 frames,
              loop=N (repeat a cycle of N clips), window=full|strip|slash|sweep|band|rect|circle|boxes,
              open=grow|shrink|slide|hold, angle= (strip 0, slash/sweep 62, band 90, rect 0),
              rotate= (degrees rotated while opening), size= (band width, 0..1),
              anchor=subject|head|center|x,y (where the window opens or closes),
              start= and end= (when the window opens, 0..1 of the shot),
              base=own|black|live (what is around the window), bg=colour|mono,
              bg_crop=x,y,w,h (0..1 crop on flipping backgrounds, e.g. 0,0,0.88,0.88),
              blur=0..1 (light motion blur on the flipping background),
              darken=0..1 (the subject turns to a silhouette), grow= (push-in, 0.06),
              live=1 (moving video subject cut out frame by frame instead of frozen),
              at=0..1 (which moment is frozen)"""


# --- windows ----------------------------------------------------------------------

def ease(p: float) -> float:
    """Slow in, quick through the middle, settling at the end."""
    p = min(1.0, max(0.0, p))
    return p * p * (3 - 2 * p)


def amount(open_: str, p: float, lo: float = 0.0) -> float:
    """How open the window is, 0..1, at progress p of the opening."""
    if open_ == "grow":
        return lo + (1 - lo) * ease(p)
    if open_ == "shrink":
        return 1 - (1 - lo) * ease(p)
    if open_ == "slide":
        return ease(p)
    return 1.0


_GRIDS: dict = {}


def _grid(w: int, h: int) -> tuple[np.ndarray, np.ndarray]:
    if (w, h) not in _GRIDS:
        _GRIDS.clear()
        _GRIDS[(w, h)] = (np.arange(h, dtype=np.float32)[:, None] + np.zeros((1, w), np.float32),
                          np.zeros((h, 1), np.float32) + np.arange(w, dtype=np.float32)[None, :])
    return _GRIDS[(w, h)]


def window(kind: str, a: float, w: int, h: int, anchor: tuple[float, float] = (0.5, 0.5),
           angle: float | None = None, size: float | None = None, slide: bool = False) -> np.ndarray:
    """The window as a soft mask (H x W, 0..1); a is how open it is (0..1)."""
    if kind not in WINDOWS:
        raise SystemExit(f"window {kind!r}: choose one of {', '.join(WINDOWS)}")
    if kind == "full":
        return np.ones((h, w), np.float32)
    a = min(1.0, max(0.0, float(a)))
    if a <= 1e-4 and not (kind == "band" and slide):
        return np.zeros((h, w), np.float32)
    ax, ay = anchor[0] * w, anchor[1] * h
    yy, xx = _grid(w, h)
    X, Y = xx - ax, yy - ay
    corners = np.array([[-ax, -ay], [w - ax, -ay], [-ax, h - ay], [w - ax, h - ay]], np.float32)
    if kind in ("strip", "slash", "sweep", "band"):
        ang = math.radians(angle if angle is not None else {"strip": 0.0, "slash": 62.0, "sweep": 62.0, "band": 90.0}[kind])
        proj = -math.sin(ang) * X + math.cos(ang) * Y  # signed distance from the line through the anchor
        cproj = -math.sin(ang) * corners[:, 0] + math.cos(ang) * corners[:, 1]
        s_lo, s_hi = float(cproj.min()), float(cproj.max())
        far = float(np.abs(cproj).max()) + 1
        if kind == "sweep":
            if a >= 0.999:
                return np.ones((h, w), np.float32)
            span = max(1.0, s_hi - s_lo)
            center = s_lo + span * (0.05 + 0.45 * math.sin(a * math.pi * 0.5))
            half = max(1.0, span * (0.015 + 0.52 * (a ** 1.6)))
            return np.clip(half - np.abs(proj - center) + 0.5, 0, 1).astype(np.float32)
        if kind == "band":
            half = (size if size is not None else 0.2) * min(w, h) / 2
            if slide:
                start_c, end_c = s_lo + half * 0.5, s_hi - half * 0.5
                center = start_c + (end_c - start_c) * a
                return np.clip(half - np.abs(proj - center) + 0.5, 0, 1).astype(np.float32)
            half = half * max(a, 0.02)
            return np.clip(half - np.abs(proj) + 0.5, 0, 1).astype(np.float32)
        half = max(1.0, a * far)
        return np.clip(half - np.abs(proj) + 0.5, 0, 1).astype(np.float32)
    if kind == "rect":
        ang = math.radians(angle if angle is not None else 0.0)
        Xr = math.cos(ang) * X + math.sin(ang) * Y
        Yr = -math.sin(ang) * X + math.cos(ang) * Y
        cx = math.cos(ang) * corners[:, 0] + math.sin(ang) * corners[:, 1]
        cy = -math.sin(ang) * corners[:, 0] + math.cos(ang) * corners[:, 1]
        hw = a * (float(np.abs(cx).max()) + 1.0)
        hh = a * (float(np.abs(cy).max()) + 1.0)
        return (np.clip(hw - np.abs(Xr) + 0.5, 0, 1) * np.clip(hh - np.abs(Yr) + 0.5, 0, 1)).astype(np.float32)
    if kind == "circle":
        far = float(np.hypot(corners[:, 0], corners[:, 1]).max()) + 1.0
        r = a * far
        return np.clip(r - np.sqrt(X * X + Y * Y) + 0.5, 0, 1).astype(np.float32)
    # boxes: stacked rectangles that arrive one after another, centred on the anchor's column
    m = np.zeros((h, w), np.float32)
    rows = 4
    bh = h * 0.13
    for i in range(rows):
        if a < i / rows:
            break
        cy = ay + (i - (rows - 1) / 2) * bh * 1.25
        bw = w * (0.62, 0.86, 0.7, 0.5)[i] / 2
        m = np.maximum(m, np.clip(bw - np.abs(X) + 0.5, 0, 1) * np.clip(bh / 2 - np.abs(yy - cy) + 0.5, 0, 1))
    return m


# --- reading other clips -----------------------------------------------------------

def _turn_vf(turn: int) -> str:
    return {90: "transpose=1,", -90: "transpose=2,", 270: "transpose=2,", 180: "hflip,vflip,"}.get(int(turn or 0), "")


def _crop_vf(crop) -> str:
    """Normalized [x, y, w, h] (or 'x,y,w,h' / dict) to an FFmpeg crop filter."""
    if not crop:
        return ""
    if isinstance(crop, dict):
        x, y, cw, ch = float(crop.get("x", 0)), float(crop.get("y", 0)), float(crop.get("w", 1)), float(crop.get("h", 1))
    elif isinstance(crop, (list, tuple)) and len(crop) >= 4:
        x, y, cw, ch = (float(v) for v in crop[:4])
    elif isinstance(crop, str):
        parts = [float(p.strip()) for p in crop.split(",") if p.strip()]
        if len(parts) < 4:
            raise SystemExit(f"bg_crop {crop!r}: use x,y,w,h (0..1)")
        x, y, cw, ch = parts[:4]
    else:
        raise SystemExit(f"bg_crop {crop!r}: use [x, y, w, h] (0..1)")
    return f"crop=iw*{cw:.4f}:ih*{ch:.4f}:iw*{x:.4f}:ih*{y:.4f},"


_BITS: dict = {}  # frames already read, so a picture used in many poses is read once


def read_bit(path: str, start: float, count: int, size: tuple[int, int], fps: float,
             turn: int = 0, grade: str = "", crop: str = "") -> np.ndarray:
    """`count` frames of a clip from `start` seconds (a picture: the picture), at the output size."""
    key = (str(path), round(start, 3), count, tuple(size), round(fps, 3), int(turn or 0), grade, crop)
    if key not in _BITS:
        if len(_BITS) > 120:
            _BITS.clear()
        _BITS[key] = _read_bit(path, start, count, size, fps, turn, grade, crop)
    return _BITS[key]


def _read_bit(path: str, start: float, count: int, size: tuple[int, int], fps: float,
              turn: int = 0, grade: str = "", crop: str = "") -> np.ndarray:
    from .montage import resolve_clip

    w, h = size
    path = resolve_clip(path, (w, h))
    still = Path(path).suffix.lower() in IMAGES
    pre = ["-loop", "1", "-framerate", f"{fps:g}"] if still else ["-ss", f"{max(0.0, start):.3f}"]
    vf = (f"{crop}{_turn_vf(turn)}fps={fps:g},scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1"
          + (f",{grade}" if grade else ""))
    raw = subprocess.run(["ffmpeg", "-nostdin", "-v", "error", *pre, "-i", str(path), "-an", "-vf", vf,
                          "-frames:v", str(count), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
    n = len(raw) // (w * h * 3)
    if n == 0:
        return np.zeros((count, h, w, 3), np.uint8)
    got = np.frombuffer(raw[: n * w * h * 3], np.uint8).reshape(n, h, w, 3)
    if n < count:
        got = np.concatenate([got, np.repeat(got[-1:], count - n, 0)])
    return got


def clip_list(spec, seed: int = 0) -> list[list]:
    """Clips for the background: a folder, a comma list of files, or a list of [file, second]."""
    if isinstance(spec, str):
        s = spec.strip()
        if s.startswith("["):
            spec = json.loads(s)
        else:
            from .montage import find_clips
            from .media import duration

            files = find_clips([x for x in s.split(",") if x.strip()])
            rng = np.random.default_rng(seed)
            out = []
            for f in files:
                if f.suffix.lower() in IMAGES:
                    out.append([str(f), 0.0])
                else:
                    d = duration(f)
                    out.append([str(f), round(float(rng.uniform(0.1, 0.8)) * max(0.0, d - 0.5), 2)])
            rng.shuffle(out)
            return out
    return [[str(c[0]), float(c[1]) if len(c) > 1 else 0.0] for c in (spec or [])]


# --- the effect --------------------------------------------------------------------

def solid(m: np.ndarray) -> np.ndarray:
    """A cut-out made firm: shrink 1 px inward to shed background fringe, then lightly feather."""
    from PIL import Image, ImageFilter

    from .fx import blur

    m = np.clip((m.astype(np.float32) - 0.45) / 0.30, 0, 1)
    eroded = Image.fromarray((m * 255).astype(np.uint8)).filter(ImageFilter.MinFilter(3))
    m = np.asarray(eroded, np.float32) / 255.0
    return np.clip(blur(m, 0.9), 0, 1)


def defringe(frame: np.ndarray, m: np.ndarray) -> np.ndarray:
    """Pull clean interior foreground colour onto semi-transparent edge pixels to kill edge halos."""
    from .fx import blur

    f = frame.astype(np.float32)
    interior = (m > 0.85).astype(np.float32)
    if interior.max() <= 0:
        return f
    edge = np.clip((0.95 - m) / 0.60, 0, 1) * (m > 0.02)
    if edge.max() <= 0:
        return f
    num = blur(f * interior[..., None], 2.5)
    den = blur(interior, 2.5)[..., None]
    clean = np.where(den > 1e-4, num / np.maximum(den, 1e-4), f)
    e3 = edge[..., None]
    return np.clip(f * (1.0 - e3) + clean * e3, 0, 255)


def smooth_masks(raw_masks: np.ndarray) -> np.ndarray:
    """Repair sudden per-frame matte dropouts and smooth flicker across neighbouring frames."""
    raw = raw_masks.astype(np.float32)
    n = len(raw)
    if n <= 1:
        return raw
    cur = raw.copy()
    for k in range(n):
        if k == 0 and n >= 3:
            support = np.minimum(raw[1], raw[2])
        elif k == n - 1 and n >= 3:
            support = np.minimum(raw[-2], raw[-3])
        elif 0 < k < n - 1:
            left = np.max(raw[max(0, k - 2):k], axis=0)
            right = np.max(raw[k + 1:min(n, k + 3)], axis=0)
            support = np.minimum(left, right)
        else:
            continue
        cur[k] = np.where(raw[k] < support - 0.12, np.maximum(raw[k], support), raw[k])
    out = cur.copy()
    for k in range(n):
        prev_m = cur[max(0, k - 1)]
        next_m = cur[min(n - 1, k + 1)]
        blended = 0.2 * prev_m + 0.6 * cur[k] + 0.2 * next_m
        out[k] = np.where(cur[k] > 0.85, np.maximum(blended, cur[k]), blended)
    return np.clip(out, 0, 1)


def _zoom(f: np.ndarray, z: float) -> np.ndarray:
    if z <= 1.0005:
        return f
    from PIL import Image

    h, w = f.shape[:2]
    cw, ch = w / z, h / z
    x0, y0 = (w - cw) / 2, (h - ch) / 2
    return np.asarray(Image.fromarray(f).resize((w, h), Image.BILINEAR, box=(x0, y0, x0 + cw, y0 + ch)))


def subject_anchor(m: np.ndarray, where: str = "subject") -> tuple[float, float]:
    from .cutout import bbox

    h, w = m.shape
    b = bbox(m)
    if not b:
        return 0.5, 0.45
    x0, y0, x1, y1 = b
    if where == "head":
        return (x0 + x1) / 2 / w, (y0 + 0.16 * (y1 - y0)) / h
    return (x0 + x1) / 2 / w, (y0 + y1) / 2 / h


def _parse_anchor(spec, m: np.ndarray, kind_w: str) -> tuple[float, float]:
    """Resolve `anchor`: subject, head, center, or explicit [x, y] / 'x,y'."""
    if spec is None:
        return subject_anchor(m, "head" if kind_w == "circle" else "subject")
    if isinstance(spec, (list, tuple)) and len(spec) >= 2:
        return float(spec[0]), float(spec[1])
    s = str(spec).strip().lower()
    if s in ("center", "centre"):
        return 0.5, 0.5
    if s in ("head", "subject"):
        return subject_anchor(m, s)
    if "," in s:
        x_s, _, y_s = s.partition(",")
        return float(x_s), float(y_s)
    raise SystemExit(f"anchor {spec!r}: use subject, head, center, or x,y")


def motion_blur(frame: np.ndarray, strength: float) -> np.ndarray:
    """Light horizontal motion blur for fast-flipping RAPID backgrounds."""
    if strength <= 0:
        return frame
    h, w = frame.shape[:2]
    r = max(1, round(min(2.0, float(strength)) * max(w, h) * 0.012))
    k = 2 * r + 1
    f = frame.astype(np.float32)
    padded = np.pad(f, ((0, 0), (r, r), (0, 0)), mode="edge")
    cs = np.concatenate([np.zeros((h, 1, f.shape[2]), np.float32), np.cumsum(padded, axis=1, dtype=np.float32)], axis=1)
    return (cs[:, k:, :] - cs[:, :-k, :]) / k


def _as_bool(v) -> bool:
    if isinstance(v, bool):
        return v
    if isinstance(v, (int, float)):
        return bool(v)
    return str(v).strip().lower() in ("1", "true", "yes", "on")


def run(s) -> None:
    """The `rapid` effect, on one shot (see fx.py's Shot)."""
    from .cutout import is_plain, masks

    n = s.n
    w, h = s.size
    i = int(round(float(s.opt("at", 0.0)) * (n - 1)))
    pose = s.original[i]
    live = _as_bool(s.opt("live", False))
    kind = str(s.opt("cutout", "auto"))
    if live:
        cut_kind = ("plain" if is_plain(s.original[0]) else "person") if kind == "auto" else kind
        raw_masks = smooth_masks(masks(s.original, cut_kind))
        m = solid(raw_masks[0])
    else:
        raw_masks = None
        m = solid(masks(pose[None], kind)[0])
    s._mask_pose = m
    kind_w = str(s.opt("window", "full"))
    open_ = str(s.opt("open", "grow" if kind_w in ("strip", "slash", "sweep", "circle", "boxes") else "hold"))
    if open_ not in OPENS:
        raise SystemExit(f"open {open_!r}: choose one of {', '.join(OPENS)}")
    ang = s.opts.get("rapid.angle", s.opts.get("angle"))
    rotate = float(s.opt("rotate", 0.0))
    size = s.opts.get("rapid.size", s.opts.get("size"))
    anchor = _parse_anchor(s.opts.get("rapid.anchor", s.opts.get("anchor")), m, kind_w)
    t0, t1 = float(s.opt("start", 0.0)), float(s.opt("end", 0.75))
    every = max(1, min(6, int(s.opt("every", 2))))
    loop = max(0, int(s.opt("loop", 0)))
    darken = float(s.opt("darken", 0.0))
    grow = float(s.opt("grow", 0.06))
    base_ = str(s.opt("base", "own"))
    mono = str(s.opt("bg", "colour")) == "mono"
    blur_s = float(s.opt("blur", 0.0))
    bg_crop = _crop_vf(s.opts.get("rapid.bg_crop", s.opts.get("bg_crop")))
    turn = int(float(s.opt("turn", 0)))
    grade = str(s.opts.get("_grade", ""))
    clips = clip_list(s.opts.get("rapid.clips", s.opts.get("clips")), s.seed)
    flips = -(-n // every)
    want = []
    for f in range(flips):
        if not clips:
            break
        j = f % loop if loop else f
        c = clips[j % len(clips)]
        want.append((c[0], round(c[1] + (j // len(clips)) * 0.8, 3)))  # never the same moment twice, unless looping
    if want:
        from concurrent.futures import ThreadPoolExecutor
        import os

        todo = list(dict.fromkeys(want))
        with ThreadPoolExecutor(max(1, min(6, (os.cpu_count() or 2)))) as pool:
            got = dict(zip(todo, pool.map(lambda k: read_bit(k[0], k[1], every, (w, h), s.fps, turn, grade, bg_crop), todo)))
        bgs = [got[k] for k in want]
    else:
        bgs = [s.original[min(n - 1, f * every):min(n, f * every + every)] for f in range(flips)]

    def _raw_bg(k: int) -> np.ndarray:
        b = bgs[min(len(bgs) - 1, k // every)]
        f = b[min(len(b) - 1, k % every)].astype(np.float32)
        if mono:
            g = f[..., 0] * 0.299 + f[..., 1] * 0.587 + f[..., 2] * 0.114
            f = np.repeat(g[..., None], 3, -1)
        return f

    def bg_at(k: int) -> np.ndarray:  # one frame at a time: a whole shot in floats would not fit in memory at 1080p
        f = _raw_bg(k)
        if blur_s > 0:
            if k >= every and k % every == 0:
                f = 0.85 * f + 0.15 * _raw_bg(k - every)
            f = motion_blur(f, blur_s)
        return f

    pose_f = defringe(pose, m) if not live else pose.astype(np.float32)
    m3 = m[..., None]
    out = np.empty_like(s.frames)
    base_ang = float(ang) if ang is not None else {"strip": 0.0, "slash": 62.0, "sweep": 62.0, "band": 90.0}.get(kind_w, 0.0)
    for k in range(n):
        p = k / max(1, n - 1)
        q = (p - t0) / max(1e-3, t1 - t0)
        a = amount(open_, q, 0.0)
        if q < 0 and open_ in ("grow", "slide"):
            a = 0.0
        ang_k = (base_ang + rotate * ease(q)) if rotate else (None if ang is None else float(ang))
        win = window(kind_w, a, w, h, anchor, ang_k, None if size is None else float(size), slide=(open_ == "slide"))
        if kind_w == "band" and open_ == "hold":
            win = window(kind_w, 1.0, w, h, anchor, ang_k, None if size is None else float(size))
        if base_ == "black":
            base = np.zeros_like(pose_f)
        elif base_ == "live" or live:
            base = s.original[k].astype(np.float32)
        else:
            base = pose_f
        src_f = s.original[k].astype(np.float32) if live else pose_f
        mk = solid(raw_masks[k]) if live else m
        mk3 = mk[..., None] if live else m3
        w3 = win[..., None]
        fr = base * (1 - w3) + bg_at(k) * w3
        subj_base = defringe(src_f, mk) if live else src_f
        subj = subj_base * (1 - darken * ease(p * 1.4)) if darken else subj_base
        fr = fr * (1 - mk3) + subj * mk3
        out[k] = _zoom(np.clip(fr, 0, 255).astype(np.uint8), 1 + grow * ease(p))
    s.frames = out


# --- how a shot comes in -------------------------------------------------------------

def _scaled(m: np.ndarray, sc: float, dx: float = 0.0) -> np.ndarray:
    """The mask made `sc` times as big about its own centre, moved dx of the width."""
    from PIL import Image

    from .cutout import bbox

    h, w = m.shape
    b = bbox(m) or (0, 0, w, h)
    cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    im = Image.fromarray((np.clip(m, 0, 1) * 255).astype(np.uint8))
    # the output pixel (x, y) reads the mask at (cx + (x - cx)/sc - dx*w, ...)
    a = 1 / sc
    im = im.transform((w, h), Image.AFFINE, (a, 0, cx - a * cx - dx * w * a, 0, a, cy - a * cy), Image.BILINEAR)
    return np.asarray(im, np.float32) / 255


def into_span(kind: str, steps: int = 0, hold: int = 0, frames_n: int = 0) -> int:
    """How many frames `into` takes for `kind`, with optional step/hold/frame overrides."""
    if kind in ("", "cut", None):
        return 0
    if kind.startswith("outline"):
        st = max(1, int(steps)) if steps else 3
        hd = max(1, int(hold)) if hold else 2
        return st * hd
    if frames_n and int(frames_n) > 0:
        return max(1, int(frames_n))
    return {"shards": 12, "diamond": 10, "boxes": 10, "steps": 9}.get(kind, 0)


def into(kind: str, prev: np.ndarray, frames: np.ndarray, mask: np.ndarray | None, seed: int = 0, *,
         steps: int = 0, hold: int = 0, frames_n: int = 0, lead: bool = False) -> np.ndarray:
    """Transition frames for `kind`.
    When `lead=False` (default): redoes the first frames of `frames` over `prev` (3D frame or 4D clip).
    When `lead=True`: returns the `span` lead-in frames over the live `prev` frames so `frames[0]` lands
    full on the shot boundary."""
    if kind in ("", "cut", None):
        return frames[:0] if lead else frames
    if kind not in INTO:
        raise SystemExit(f"into {kind!r}: choose one of {', '.join(INTO)}")
    n, h, w, _ = frames.shape
    prev_live = prev.ndim == 4
    def prev_at(k: int) -> np.ndarray:
        if prev_live:
            return prev[min(k, len(prev) - 1)].astype(np.float32)
        return prev.astype(np.float32)
    def targ_at(k: int) -> np.ndarray:
        return frames[0].astype(np.float32) if lead else frames[min(k, n - 1)].astype(np.float32)
    white = np.full((h, w, 3), 246.0, np.float32)
    rng = np.random.default_rng(seed)
    span_want = into_span(kind, steps=steps, hold=hold, frames_n=frames_n)
    max_span = len(prev) if (lead and prev_live) else (max(1, n - 1) if not lead else span_want)
    span = min(max_span, span_want)
    out = np.empty((span, h, w, 3), np.uint8) if lead else frames.copy()
    if span <= 0:
        return out
    if kind.startswith("outline"):
        if mask is None:
            if lead:
                for k in range(span):
                    out[k] = np.clip(prev_at(k), 0, 255).astype(np.uint8)
            return out
        st = max(1, int(steps)) if steps else 3
        hd = max(1, int(hold)) if hold else 2
        if st == 3:
            scales = [0.82, 0.92, 1.0]
        elif st == 1:
            scales = [1.0]
        else:
            lo = max(0.60, 1.0 - 0.10 * (st - 1))
            scales = [float(x) for x in np.linspace(lo, 1.0, st)]
        # White mix per hold frame: frame 0 solid white; subsequent frames step down into the picture.
        if hd == 1:
            mixes = [1.0]
        elif hd == 2:
            mixes = [1.0, 0.55]
        elif hd == 3:
            mixes = [1.0, 0.55, 0.25]
        else:
            mixes = [1.0] + [float(x) for x in np.linspace(0.55, 0.0, hd - 1)]
        edge = kind == "outline-edge"
        k = 0
        for si, sc in enumerate(scales):
            dx = (0.55 * (1 - si / max(1, len(scales) - 1))) if edge else 0.0
            ms = _scaled(mask, sc, dx)[..., None]
            for wm in mixes:
                if k >= span:
                    return out
                P = prev_at(k)
                if wm >= 0.999:
                    inside = white
                elif wm <= 0.001:
                    inside = targ_at(k)
                else:
                    inside = wm * white + (1.0 - wm) * targ_at(k)
                out[k] = np.clip(P * (1 - ms) + inside * ms, 0, 255).astype(np.uint8)
                k += 1
        return out
    if kind == "shards":
        from PIL import Image, ImageDraw

        cols, rows = 4, 7
        pts = [[(x / cols * w + (rng.uniform(-0.3, 0.3) * w / cols if 0 < x < cols else 0),
                 y / rows * h + (rng.uniform(-0.3, 0.3) * h / rows if 0 < y < rows else 0)) for x in range(cols + 1)]
               for y in range(rows + 1)]
        tris = []
        for y in range(rows):
            for x in range(cols):
                a, b, c, d = pts[y][x], pts[y][x + 1], pts[y + 1][x], pts[y + 1][x + 1]
                tris += [(a, b, d), (a, d, c)] if rng.random() < 0.5 else [(a, b, c), (b, d, c)]
        order = rng.permutation(len(tris))
        for k in range(span):
            im = Image.new("L", (w, h), 0)
            dr = ImageDraw.Draw(im)
            for t in order[: int(len(tris) * (k + 1) / (span + 1))]:
                dr.polygon(tris[t], fill=255)
            mm = np.asarray(im, np.float32)[..., None] / 255
            out[k] = np.clip(prev_at(k) * (1 - mm) + targ_at(k) * mm, 0, 255).astype(np.uint8)
        return out
    if kind == "diamond":
        yy, xx = _grid(w, h)
        dist = np.abs(xx - w / 2) + np.abs(yy - h / 2)
        far = w / 2 + h / 2 + 1.0
        for k in range(span):
            r = ease((k + 1) / (span + 1)) * far
            mm = np.clip(r - dist + 0.5, 0, 1).astype(np.float32)[..., None]
            out[k] = np.clip(prev_at(k) * (1 - mm) + targ_at(k) * mm, 0, 255).astype(np.uint8)
        return out
    if kind == "boxes":
        for k in range(span):
            a = min(1.0, (k + 1) / max(1, min(4, span)))
            mm = window("boxes", a, w, h, (0.5, 0.5))[..., None]
            under = prev_at(k) if k < max(1, span - 4) else np.zeros((h, w, 3), np.float32)
            out[k] = np.clip(under * (1 - mm) + targ_at(k) * mm, 0, 255).astype(np.uint8)
        return out
    # steps: white boxes step down the frame; each turns half see-through, then into the new shot
    rows = 4
    yy = np.arange(h, dtype=np.float32)[:, None]
    xx = np.arange(w, dtype=np.float32)[None, :]
    box_w = np.clip(w * 0.42 - np.abs(xx - w / 2) + 0.5, 0, 1)
    def box(i):
        y0, y1 = h * (0.1 + 0.2 * i), h * (0.1 + 0.2 * i + 0.18)
        return (box_w * np.clip(np.minimum(yy - y0, y1 - yy) + 0.5, 0, 1))[..., None]
    stride = max(1, round(span / (rows + 0.5)))
    for k in range(span):
        fr = prev_at(k).copy()
        for i in range(rows):
            age = k - stride * i
            if age < 0:
                break
            bm = box(i)
            new = targ_at(k)
            inside = white if age == 0 else (0.5 * white + 0.5 * new) if age == 1 else new
            fr = fr * (1 - bm) + inside * bm
        out[k] = np.clip(fr, 0, 255).astype(np.uint8)
    return out


# --- planning a RAPID edit ------------------------------------------------------------

DECK = [  # the windows in turn, as the reel goes on: every shape early, then round again
    {"window": "strip", "open": "grow", "every": 2, "bg": "mono", "darken": 0.85, "end": 0.5},
    {"window": "slash", "open": "grow", "every": 2, "end": 0.9},
    {"window": "full", "open": "hold", "every": 1},
    {"window": "rect", "open": "shrink", "every": 1, "start": 0.4, "end": 1.0},
    {"window": "circle", "open": "shrink", "every": 1, "start": 0.3, "end": 1.0},
    {"window": "band", "open": "hold", "every": 1, "size": 0.22},
    {"window": "full", "open": "hold", "every": 1, "loop": 9},
    {"window": "slash", "open": "grow", "every": 1, "end": 0.9},
]


def _subject_size(clip: str, at: float) -> tuple[float, tuple[float, float], str]:
    """How well a clip makes a pose: (score, the subject's head as 0..1 of the picture, which cut-out).
    A person counts most; one clear object next; a crowd or a whole scene not at all."""
    from .creative import first_frame
    from .cutout import bbox, object_mask, person_mask

    f = first_frame(clip, 0.0 if Path(clip).suffix.lower() in IMAGES else at + 0.05, 192)
    if f is None:
        return 0.0, (0.5, 0.5), "auto"
    rows = np.where(np.abs(f.astype(int) - 128).sum(axis=(1, 2)) > 0)[0]
    cols = np.where(np.abs(f.astype(int) - 128).sum(axis=(0, 2)) > 0)[0]
    if len(rows) and len(cols):
        f = np.ascontiguousarray(f[rows.min():rows.max() + 1, cols.min():cols.max() + 1])
    try:
        pm, om = person_mask(f), object_mask(f)
    except (SystemExit, Exception):  # no model on this computer: no poses
        return 0.0, (0.5, 0.5), "auto"
    ps, os_ = float((pm > 0.5).mean()), float((om > 0.5).mean())
    both = float(((pm > 0.5) & (om > 0.5)).mean()) / max(1e-6, max(ps, os_))
    if 0.06 < ps < 0.7 and both > 0.5:  # the person model and the object model agree on one figure
        m, kind, score = pm, "person", 1.0 + ps
    elif 0.06 < os_ < 0.6:
        m, kind, score = om, "object", os_
    else:
        return 0.0, (0.5, 0.5), "auto"
    b = bbox(m)
    if not b:
        return 0.0, (0.5, 0.5), "auto"
    hh, ww = m.shape
    return score, ((b[0] + b[2]) / 2 / ww, (b[1] + 0.16 * (b[3] - b[1])) / hh), kind


def to_frame(pt: tuple[float, float], src: tuple[int, int], aspect: float, turn: int = 0) -> tuple[float, float]:
    """A point in the source picture (0..1) as it lands in the output frame, which is cut from
    the middle of the (turned) picture to the output's shape."""
    x, y = pt
    sw, sh = src if src and src[0] and src[1] else (1, 1)
    if int(turn or 0) in (90, -90, 270):
        sw, sh = sh, sw
        x, y = (1 - y, x) if int(turn) == 90 else (y, 1 - x)
    if sw / sh > aspect:
        cw = sh * aspect
        return (x * sw - (sw - cw) / 2) / cw, y
    ch = sw / aspect
    return x, (y * sh - (sh - ch) / 2) / ch


def plan(infos: list, beats: list[float], total: float, seed: int = 0, turn: int = 0,
         heroes: list[str] | None = None, aspect: float = 9 / 16) -> list:
    """A RAPID edit: poses of 4 to 8 beats with clips flipping behind, one plain breather,
    two calm shots at the end. Clips with a clear subject become the poses; every clip
    also feeds the flipping backgrounds."""
    from .montage import Shot

    rng = np.random.default_rng(seed)
    beat = float(np.median(np.diff(beats))) if len(beats) > 2 else 0.5
    clips = [(str(ci.path), ci) for ci in infos]
    looked, cuts = [], {}
    for path, ci in clips:
        at = 0.0 if Path(path).suffix.lower() in IMAGES else max(0.0, ci.seconds * 0.3)
        share, head, cut = _subject_size(path, at)
        head = to_frame(head, tuple(ci.size), aspect, turn)
        if heroes is not None:
            share = share if Path(path).name in heroes or path in heroes else 0.0
        cuts[path] = cut
        looked.append((share, path, at, head, ci))
    poses = [x for x in sorted(looked, key=lambda x: -x[0]) if x[0] > 0][:12]
    if len(poses) < 2:
        raise SystemExit("RAPID needs at least two clips with a clear subject to cut out (a person or one object); "
                         "none of these clips has one Venus can lift")
    people = [x for x in poses if x[0] >= 1.0]
    order = people if len(people) >= 3 else poses[:]
    rest = [x for x in poses if x not in order]
    rng.shuffle(order)
    if len(rest) >= 2:
        calm = rest[:2]
    else:
        calm = order[-2:] if len(order) > 4 else []
        order = [p for p in order if p not in calm] or order
    bank = []
    for share, path, at, head, ci in looked:
        if Path(path).suffix.lower() in IMAGES:
            bank.append([path, 0.0])
        else:
            for t in np.linspace(0.1, 0.85, 6):
                bank.append([path, round(float(t) * max(0.0, ci.seconds - 0.4), 2)])
    rng.shuffle(bank)
    shots: list = []
    t = 0.0
    calm_len = 2 * beat * (0.75 if beat < 0.6 else 0.6)
    body_end = total - 2 * calm_len
    lengths = [8] + [4] * 64
    deck_i, used = 0, 0
    first = True
    while t < body_end - beat * 1.5 and used < 200:
        pose = order[used % len(order)]
        share, path, at, head, ci = pose
        n_beats = lengths[min(used, len(lengths) - 1)]
        length = min(n_beats * beat, body_end - t)
        mid = used == max(2, len(order) // 2 + 1)
        if mid:  # the breather: one plain moving shot, no tricks
            shots.append(Shot(clip=path, start=round(at, 3), length=round(length, 3), why="the breather: one plain shot, so the eye can rest",
                              into="shards", turn=turn, push=0.06))
        else:
            o = dict(DECK[deck_i % len(DECK)])
            deck_i += 1
            take = bank[(used * 17) % max(1, len(bank)):] + bank[: (used * 17) % max(1, len(bank))]
            o["clips"] = [c for c in take if c[0] != path][: max(8, round(length * 24 / o.get("every", 1)))]
            if cuts.get(path, "auto") != "auto":
                o["cutout"] = cuts[path]
            into = "cut" if first else ("outline-edge" if used % 4 == 3 else "outline")
            shots.append(Shot(clip=path, start=round(at, 3), length=round(length, 3), fx=["rapid"], fxo=o, into=into, turn=turn,
                              why=f"pose {used + 1}: the subject held still, clips flipping behind through a {o['window']} "
                                  f"({o.get('open', 'hold')})"))
        first = False
        t += length
        used += 1
    if calm:
        for k, (share, path, at, head, ci) in enumerate(calm):
            shots.append(Shot(clip=path, start=round(at, 3), length=round(calm_len, 3), push=0.04, turn=turn,
                              into="boxes" if k == 0 else "steps", why="the calm ending"))
    _line_up(shots, looked)
    return shots


def _line_up(shots: list, looked: list) -> None:
    """Each pose lands where the one before it was: its subject's head moved onto the last one's."""
    heads = {p: h for _, p, _, h, _ in looked}
    prev = None
    for sh in shots:
        h = heads.get(sh.clip)
        if not sh.fx or h is None:
            prev = None if not sh.fx else prev
            continue
        if prev is not None:
            dx, dy = h[0] - prev[0], h[1] - prev[1]
            z = 1.0 + min(0.35, 2 * max(abs(dx), abs(dy)))
            x0 = min(max(h[0] * z - prev[0], 0.0), z - 1)
            y0 = min(max(h[1] * z - prev[1], 0.0), z - 1)
            if z > 1.02 or x0 > 0.01 or y0 > 0.01:
                sh.frame = [round(z, 3), round(x0, 4), round(y0, 4)]
                sh.why += "; lined up face on face with the pose before"
                h = ((h[0] * z - x0), (h[1] * z - y0))
        prev = h


def into_file(kind: str, prev_file: Path, file: Path, fps: float, seed: int = 0, cutout: str = "auto", *,
              steps: int = 0, hold: int = 0, frames_n: int = 0, lead: bool = False) -> None:
    """Apply `into` transition between `prev_file` and `file`.
    When `lead=True`, leads in over the live tail frames of `prev_file` so `file` lands full on the cut."""
    from .fxrender import read_frames, write_frames

    prev, _ = read_frames(prev_file, fps=fps)
    frames, _ = read_frames(file, fps=fps)
    mask = None
    if kind.startswith("outline"):
        from .cutout import masks

        mask = solid(masks(frames[:1], cutout)[0])
    if lead:
        span = min(len(prev) - 1, into_span(kind, steps=steps, hold=hold, frames_n=frames_n))
        if span > 0:
            tail = into(kind, prev[-span:], frames, mask, seed, steps=steps, hold=hold, frames_n=frames_n, lead=True)
            out_prev = prev.copy()
            out_prev[-len(tail):] = tail
            write_frames(out_prev, fps, prev_file)
        return
    write_frames(into(kind, prev[-1], frames, mask, seed, steps=steps, hold=hold, frames_n=frames_n, lead=False), fps, file)


def preview_shot(sh, size: tuple[int, int], look: str = "natural", fps: float = 8.0) -> list[np.ndarray]:
    """Render 3 composited stills (early, mid, end) of one shot for pre-approval review."""
    from . import fx as fxmod
    from . import montage as mt
    from .learnstyle import matched
    from .media import video_size
    from .style import LOOKS

    w, h = size
    clip_path = mt.resolve_clip(sh.clip, (w, h))
    still = Path(clip_path).suffix.lower() in IMAGES
    need = sh.source_length() + 0.2
    src_size = video_size(clip_path) or (w, h)
    src = ["-loop", "1", "-framerate", f"{fps:g}", "-t", f"{need:.3f}", "-i", str(clip_path)] if still else \
          ["-ss", f"{max(0.0, float(sh.start)):.3f}", "-t", f"{need:.3f}", "-i", str(clip_path)]
    vf = mt._shot_filter(sh, src_size, w, h, fps, look, None)
    raw = subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", *src, "-an", "-vf", vf,
                          "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], capture_output=True).stdout
    n = len(raw) // (w * h * 3)
    if n == 0:
        blank = np.full((h, w, 3), 34, np.uint8)
        return [blank, blank, blank]
    frames = np.frombuffer(raw[: n * w * h * 3], np.uint8).reshape(n, h, w, 3).copy()
    if sh.fx:
        opts = dict(sh.fxo or {})
        if "rapid" in sh.fx:
            opts = {**opts, "turn": sh.turn, "_grade": matched(look, clip_path) or LOOKS.get(look) or ""}
        frames = fxmod.apply(frames, fps, sh.fx, opts, seed=0)
    m = len(frames)
    i0 = min(m - 1, 1 if m >= 4 else 0)
    return [frames[i0], frames[min(m - 1, m // 2)], frames[m - 1]]


def plan_sheet(shots: list, out: Path, aspect: str = "16:9", look: str = "natural") -> bool:
    """One ivory contact sheet of composited RAPID stills (early, mid, end per shot) before render."""
    from PIL import Image, ImageDraw, ImageFont

    if not shots:
        return False
    sizes = {"16:9": (320, 180), "9:16": (180, 320), "1:1": (240, 240), "4:5": (224, 280)}
    tw, th = sizes.get(aspect, (320, 180))
    ivory, ink, blue = (246, 242, 234), (34, 32, 29), (43, 74, 120)
    try:
        f_title = ImageFont.truetype(str(Path(__file__).with_name("fonts") / "Inter-ExtraBold.otf"), 20)
        f_sub = ImageFont.truetype(str(Path(__file__).with_name("fonts") / "Inter-SemiBold.otf"), 14)
        f_tag = ImageFont.truetype(str(Path(__file__).with_name("fonts") / "DMMono-Regular.ttf"), 12)
    except OSError:
        f_title = f_sub = f_tag = ImageFont.load_default()
    pad, gap, head_h, label_h = 20, 10, 42, 34
    cols = 3
    page = Image.new("RGB", (pad * 2 + cols * tw + (cols - 1) * gap,
                             pad * 2 + head_h + len(shots) * (th + label_h + 14)), ivory)
    d = ImageDraw.Draw(page)
    d.text((pad, pad), f"RAPID plan stills ({len(shots)} shots, {sum(float(s.length) for s in shots):.2f} s)", font=f_title, fill=ink)
    t = 0.0
    y = pad + head_h
    tags = ("early", "mid", "end")
    for k, sh in enumerate(shots):
        o = sh.fxo or {}
        fx_info = (f"window={o.get('window', 'full')} open={o.get('open', 'hold')}"
                   + (" live" if _as_bool(o.get("live", False)) else "")
                   + (f" rot={o['rotate']}" if o.get("rotate") else "")
                   + (f" blur={o['blur']}" if o.get("blur") else "")
                   if "rapid" in (sh.fx or []) else (",".join(sh.fx) if sh.fx else "plain"))
        into_info = f"into={sh.into}" if getattr(sh, "into", "") else ""
        if into_info:
            if getattr(sh, "into_lead", False):
                into_info += "(lead)"
            if getattr(sh, "into_steps", 0) or getattr(sh, "into_hold", 0):
                into_info += f" {getattr(sh, 'into_steps', 0) or 3}x{getattr(sh, 'into_hold', 0) or 2}f"
            elif getattr(sh, "into_frames", 0):
                into_info += f" {getattr(sh, 'into_frames', 0)}f"
        head = f"{k + 1}  {Path(str(sh.clip)).stem[:20]}  @{t:.2f}s ({float(sh.length):.2f}s)  [{fx_info}]  {into_info}".strip()
        d.text((pad, y), head, font=f_sub, fill=blue)
        y += label_h - 6
        stills = preview_shot(sh, (tw, th), look=look)
        for c, (fr, tg) in enumerate(zip(stills, tags)):
            x = pad + c * (tw + gap)
            page.paste(Image.fromarray(fr), (x, y))
            d.rectangle([x, y, x + tw - 1, y + th - 1], outline=ink, width=1)
            d.rectangle([x + 6, y + 6, x + 52, y + 24], fill=ink)
            d.text((x + 10, y + 8), tg, font=f_tag, fill=ivory)
        y += th + 20
        t += float(sh.length)
    page.save(out, quality=90)
    return True
