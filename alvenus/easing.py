"""Motion physics: spring presets, cubic-bezier curves, keyframe tracks, sub-pixel compositing and shutter blur."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Callable, Iterable, Sequence

import numpy as np
from PIL import Image

_BEZIER_RE = re.compile(
    r"^\s*cubic[-_]bezier\s*\(\s*"
    r"([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)\s*,\s*"
    r"([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)\s*,\s*"
    r"([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)\s*,\s*"
    r"([-+]?\d*\.?\d+(?:[eE][-+]?\d+)?)\s*\)\s*$",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Spring:
    """Physical damped harmonic oscillator parameters."""

    stiffness: float = 220.0
    damping: float = 20.0
    mass: float = 1.0
    velocity: float = 0.0
    duration: float | None = None

    @property
    def omega0(self) -> float:
        return math.sqrt(max(1e-6, self.stiffness) / max(1e-6, self.mass))

    @property
    def zeta(self) -> float:
        return max(0.0, self.damping) / (2.0 * math.sqrt(max(1e-6, self.stiffness) * max(1e-6, self.mass)))

    def settle_time(self) -> float:
        if self.duration is not None and self.duration > 0:
            return float(self.duration)
        w0 = self.omega0
        z = self.zeta
        decay = max(0.08, z * w0)
        # Reach within ~0.2% of target, clamped to sensible UI/editorial motion range.
        return max(0.25, min(2.5, 6.2 / decay))


SPRING_PRESETS: dict[str, Spring] = {
    "spring": Spring(stiffness=220.0, damping=20.0, mass=1.0),
    "snappy": Spring(stiffness=380.0, damping=28.0, mass=1.0),
    "bouncy": Spring(stiffness=260.0, damping=12.0, mass=1.0),
    "gentle": Spring(stiffness=140.0, damping=24.0, mass=1.0),
    "heavy": Spring(stiffness=200.0, damping=26.0, mass=1.8),
}


def spring_at(t: float, spec: Spring | str = "spring") -> float:
    """Evaluate closed-form damped spring position x(t) moving from 0 -> 1 at physical time t >= 0."""
    if t <= 0.0:
        return 0.0
    sp = SPRING_PRESETS[spec] if isinstance(spec, str) else spec
    w0 = sp.omega0
    z = sp.zeta
    v0 = float(sp.velocity)
    if abs(z - 1.0) < 1e-6:
        b = v0 - w0
        return 1.0 + math.exp(-w0 * t) * (-1.0 + b * t)
    if z < 1.0:
        wd = w0 * math.sqrt(max(1e-9, 1.0 - z * z))
        b = (v0 - z * w0) / wd
        return 1.0 + math.exp(-z * w0 * t) * (-math.cos(wd * t) + b * math.sin(wd * t))
    gamma = w0 * math.sqrt(z * z - 1.0)
    r1 = -z * w0 + gamma
    r2 = -z * w0 - gamma
    c1 = (v0 + r2) / (2.0 * gamma)
    c2 = -1.0 - c1
    return 1.0 + c1 * math.exp(r1 * t) + c2 * math.exp(r2 * t)


def spring_ease(spec: Spring | str = "spring") -> Callable[[float], float]:
    """Return a normalized easing function u in [0, 1] backed by a Spring."""
    sp = SPRING_PRESETS[spec] if isinstance(spec, str) else spec
    dur = sp.settle_time()
    end_val = spring_at(dur, sp)
    tail = 1.0 - end_val

    def _fn(u: float) -> float:
        if u <= 0.0:
            return 0.0
        if u >= 1.0:
            return 1.0
        return spring_at(u * dur, sp) + tail * (u * u * u)

    return _fn


def _bezier_sample(p1: float, p2: float, s: float) -> float:
    inv = 1.0 - s
    return 3.0 * inv * inv * s * p1 + 3.0 * inv * s * s * p2 + s * s * s


def _bezier_deriv(p1: float, p2: float, s: float) -> float:
    inv = 1.0 - s
    return 3.0 * inv * inv * p1 + 6.0 * inv * s * (p2 - p1) + 3.0 * s * s * (1.0 - p2)


def cubic_bezier(x1: float, y1: float, x2: float, y2: float) -> Callable[[float], float]:
    """Return a cubic-bezier easing function matching CSS cubic-bezier(x1, y1, x2, y2)."""
    cx1 = max(0.0, min(1.0, float(x1)))
    cx2 = max(0.0, min(1.0, float(x2)))
    cy1 = float(y1)
    cy2 = float(y2)

    def _fn(t: float) -> float:
        if t <= 0.0:
            return 0.0
        if t >= 1.0:
            return 1.0
        s = t
        for _ in range(8):
            err = _bezier_sample(cx1, cx2, s) - t
            if abs(err) < 1e-6:
                return _bezier_sample(cy1, cy2, s)
            d = _bezier_deriv(cx1, cx2, s)
            if abs(d) < 1e-6:
                break
            s = max(0.0, min(1.0, s - err / d))
        lo, hi = 0.0, 1.0
        s = t
        for _ in range(20):
            x = _bezier_sample(cx1, cx2, s)
            if abs(x - t) < 1e-6:
                break
            if x < t:
                lo = s
            else:
                hi = s
            s = 0.5 * (lo + hi)
        return _bezier_sample(cy1, cy2, s)

    return _fn


def _linear(t: float) -> float:
    return max(0.0, min(1.0, t))


def _clamp(t: float) -> float:
    return 0.0 if t <= 0.0 else 1.0 if t >= 1.0 else t


def _in_quad(t: float) -> float:
    t = _clamp(t)
    return t * t


def _out_quad(t: float) -> float:
    t = _clamp(t)
    return 1.0 - (1.0 - t) ** 2


def _in_out_quad(t: float) -> float:
    t = _clamp(t)
    return 2.0 * t * t if t < 0.5 else 1.0 - ((-2.0 * t + 2.0) ** 2) / 2.0


def _in_cubic(t: float) -> float:
    t = _clamp(t)
    return t * t * t


def _out_cubic(t: float) -> float:
    t = _clamp(t)
    return 1.0 - (1.0 - t) ** 3


def _in_out_cubic(t: float) -> float:
    t = _clamp(t)
    return 4.0 * t * t * t if t < 0.5 else 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0


def _in_quart(t: float) -> float:
    t = _clamp(t)
    return t ** 4


def _out_quart(t: float) -> float:
    t = _clamp(t)
    return 1.0 - (1.0 - t) ** 4


def _in_out_quart(t: float) -> float:
    t = _clamp(t)
    return 8.0 * (t ** 4) if t < 0.5 else 1.0 - ((-2.0 * t + 2.0) ** 4) / 2.0


def _in_sine(t: float) -> float:
    t = _clamp(t)
    return 1.0 - math.cos((t * math.pi) / 2.0)


def _out_sine(t: float) -> float:
    t = _clamp(t)
    return math.sin((t * math.pi) / 2.0)


def _in_out_sine(t: float) -> float:
    t = _clamp(t)
    return -(math.cos(math.pi * t) - 1.0) / 2.0


def _in_expo(t: float) -> float:
    t = _clamp(t)
    return 0.0 if t == 0.0 else 2.0 ** (10.0 * t - 10.0)


def _out_expo(t: float) -> float:
    t = _clamp(t)
    return 1.0 if t == 1.0 else 1.0 - (2.0 ** (-10.0 * t))


def _in_out_expo(t: float) -> float:
    t = _clamp(t)
    if t == 0.0:
        return 0.0
    if t == 1.0:
        return 1.0
    if t < 0.5:
        return (2.0 ** (20.0 * t - 10.0)) / 2.0
    return (2.0 - (2.0 ** (-20.0 * t + 10.0))) / 2.0


def _back_out(t: float) -> float:
    t = _clamp(t)
    c1 = 1.70158
    c3 = c1 + 1.0
    return 1.0 + c3 * ((t - 1.0) ** 3) + c1 * ((t - 1.0) ** 2)


def _back_in(t: float) -> float:
    t = _clamp(t)
    c1 = 1.70158
    c3 = c1 + 1.0
    return c3 * (t ** 3) - c1 * (t * t)


def _back_in_out(t: float) -> float:
    t = _clamp(t)
    c1 = 1.70158
    c2 = c1 * 1.525
    if t < 0.5:
        return (((2.0 * t) ** 2) * ((c2 + 1.0) * 2.0 * t - c2)) / 2.0
    return (((2.0 * t - 2.0) ** 2) * ((c2 + 1.0) * (t * 2.0 - 2.0) + c2) + 2.0) / 2.0


EASINGS: dict[str, Callable[[float], float]] = {
    "linear": _linear,
    "ease": cubic_bezier(0.25, 0.1, 0.25, 1.0),
    "ease_in": cubic_bezier(0.42, 0.0, 1.0, 1.0),
    "ease_out": cubic_bezier(0.0, 0.0, 0.58, 1.0),
    "ease_in_out": cubic_bezier(0.42, 0.0, 0.58, 1.0),
    "in_quad": _in_quad,
    "out_quad": _out_quad,
    "in_out_quad": _in_out_quad,
    "in_cubic": _in_cubic,
    "out_cubic": _out_cubic,
    "in_out_cubic": _in_out_cubic,
    "in_quart": _in_quart,
    "out_quart": _out_quart,
    "in_out_quart": _in_out_quart,
    "in_sine": _in_sine,
    "out_sine": _out_sine,
    "in_out_sine": _in_out_sine,
    "in_expo": _in_expo,
    "out_expo": _out_expo,
    "in_out_expo": _in_out_expo,
    "back_in": _back_in,
    "back_out": _back_out,
    "back_in_out": _back_in_out,
    **{name: spring_ease(name) for name in SPRING_PRESETS},
}

EASING_NAMES: tuple[str, ...] = tuple(EASINGS.keys())


def _normalize_name(spec: str) -> str:
    return spec.strip().lower().replace("-", "_").replace(" ", "_")


def get_easing(spec: str | Sequence[float] | dict | Callable[[float], float] | None = None) -> Callable[[float], float]:
    """Resolve an easing name, cubic-bezier string/tuple, Spring/dict, or callable into u -> float."""
    if spec is None:
        return EASINGS["ease_out"]
    if callable(spec):
        return spec
    if isinstance(spec, Spring):
        return spring_ease(spec)
    if isinstance(spec, dict):
        if "bezier" in spec and isinstance(spec["bezier"], (list, tuple)) and len(spec["bezier"]) == 4:
            return cubic_bezier(*[float(v) for v in spec["bezier"]])
        sp = Spring(
            stiffness=float(spec.get("stiffness", 220.0)),
            damping=float(spec.get("damping", 20.0)),
            mass=float(spec.get("mass", 1.0)),
            velocity=float(spec.get("velocity", 0.0)),
            duration=float(spec["duration"]) if spec.get("duration") is not None else None,
        )
        return spring_ease(sp)
    if isinstance(spec, (list, tuple)):
        if len(spec) == 4:
            return cubic_bezier(float(spec[0]), float(spec[1]), float(spec[2]), float(spec[3]))
        raise ValueError(f"easing sequence must have 4 cubic-bezier numbers, got {len(spec)}")
    if isinstance(spec, str):
        m = _BEZIER_RE.match(spec)
        if m:
            return cubic_bezier(float(m.group(1)), float(m.group(2)), float(m.group(3)), float(m.group(4)))
        key = _normalize_name(spec)
        if key in EASINGS:
            return EASINGS[key]
        # Accept shorthand aliases like "ease_out_cubic" -> "out_cubic".
        if key.startswith("ease_") and key[5:] in EASINGS:
            return EASINGS[key[5:]]
        raise ValueError(f"unknown easing {spec!r}; choose from {', '.join(EASING_NAMES)} or cubic-bezier(x1,y1,x2,y2)")
    raise ValueError(f"unsupported easing spec: {spec!r}")


def is_valid_easing(spec) -> bool:
    try:
        get_easing(spec)
        return True
    except ValueError:
        return False


def ease(spec, t: float) -> float:
    return get_easing(spec)(float(t))


def _ffmpeg_piecewise(fn: Callable[[float], float], p_expr: str, steps: int = 16) -> str:
    """Build a compact piecewise-linear FFmpeg expression for any monotonic/spring curve."""
    pts = [fn(i / steps) for i in range(steps + 1)]
    expr = f"{pts[-1]:.5f}"
    for i in range(steps - 1, -1, -1):
        t0 = i / steps
        y0 = pts[i]
        slope = (pts[i + 1] - y0) * steps
        seg = f"({y0:.5f}+({slope:.5f})*(({p_expr})-{t0:.5f}))"
        if i == 0:
            expr = f"if(lt({p_expr},{1.0 / steps:.5f}),{seg},{expr})"
        else:
            expr = f"if(lt({p_expr},{(i + 1) / steps:.5f}),{seg},{expr})"
    return f"if(lte({p_expr},0),0,if(gte({p_expr},1),1,{expr}))"


def ffmpeg_ease(spec, p_expr: str = "min(on/1,1)") -> str:
    """Return an FFmpeg filter expression approximating or matching `spec` for normalized progress `p_expr`."""
    p = f"clip({p_expr},0,1)"
    if isinstance(spec, str):
        key = _normalize_name(spec)
        if key == "linear":
            return f"({p})"
        if key in ("in_quad",):
            return f"pow({p},2)"
        if key in ("out_quad",):
            return f"(1-pow(1-({p}),2))"
        if key in ("in_out_quad",):
            return f"if(lt({p},0.5),2*pow({p},2),1-pow(-2*({p})+2,2)/2)"
        if key in ("in_cubic", "ease_in_cubic"):
            return f"pow({p},3)"
        if key in ("out_cubic", "ease_out_cubic", "ease_out"):
            return f"(1-pow(1-({p}),3))"
        if key in ("in_out_cubic", "ease_in_out_cubic", "ease_in_out", "ease"):
            return f"if(lt({p},0.5),4*pow({p},3),1-pow(-2*({p})+2,3)/2)"
        if key == "in_expo":
            return f"if(lte({p},0),0,pow(2,10*({p})-10))"
        if key == "out_expo":
            return f"if(gte({p},1),1,1-pow(2,-10*({p})))"
        if key == "in_out_expo":
            return f"if(lte({p},0),0,if(gte({p},1),1,if(lt({p},0.5),pow(2,20*({p})-10)/2,(2-pow(2,-20*({p})+10))/2)))"
        if key in SPRING_PRESETS:
            sp = SPRING_PRESETS[key]
            w0 = sp.omega0
            z = sp.zeta
            dur = sp.settle_time()
            end_val = spring_at(dur, sp)
            tail = 1.0 - end_val
            if z < 1.0:
                wd = w0 * math.sqrt(max(1e-9, 1.0 - z * z))
                decay = z * w0
                b = -decay / wd
                t_ex = f"(({p})*{dur:.5f})"
                return (
                    f"(1+exp(-{decay:.5f}*{t_ex})*(-cos({wd:.5f}*{t_ex})"
                    f"+({b:.5f})*sin({wd:.5f}*{t_ex}))+({tail:.5f})*pow({p},3))"
                )
    fn = get_easing(spec)
    return _ffmpeg_piecewise(fn, p)


@dataclass(frozen=True)
class Keyframe:
    t: float
    value: float | tuple[float, ...]
    easing: str | Sequence[float] | dict | Callable[[float], float] = "ease_in_out"


def _lerp(a, b, k: float):
    if isinstance(a, (tuple, list)):
        if not isinstance(b, (tuple, list)) or len(a) != len(b):
            raise ValueError("keyframe tuple lengths do not match")
        return tuple(float(av) + (float(bv) - float(av)) * k for av, bv in zip(a, b))
    return float(a) + (float(b) - float(a)) * k


class Track:
    """Multi-keyframe value track with per-segment easing."""

    def __init__(self, keyframes: Iterable[Keyframe | tuple | dict]):
        parsed: list[Keyframe] = []
        for item in keyframes:
            if isinstance(item, Keyframe):
                val = tuple(float(x) for x in item.value) if isinstance(item.value, (list, tuple)) else float(item.value)
                parsed.append(Keyframe(float(item.t), val, item.easing))
            elif isinstance(item, dict):
                raw_v = item["value"]
                val = tuple(float(x) for x in raw_v) if isinstance(raw_v, (list, tuple)) else float(raw_v)
                parsed.append(Keyframe(float(item["t"]), val, item.get("easing", "ease_in_out")))
            elif isinstance(item, (list, tuple)) and len(item) in (2, 3):
                raw_v = item[1]
                val = tuple(float(x) for x in raw_v) if isinstance(raw_v, (list, tuple)) else float(raw_v)
                ez = item[2] if len(item) == 3 else "ease_in_out"
                parsed.append(Keyframe(float(item[0]), val, ez))
            else:
                raise ValueError(f"invalid keyframe: {item!r}")
        if not parsed:
            raise ValueError("Track requires at least one keyframe")
        parsed.sort(key=lambda kf: kf.t)
        self.keyframes: list[Keyframe] = parsed

    @property
    def duration(self) -> float:
        return self.keyframes[-1].t

    def at(self, t: float):
        kfs = self.keyframes
        if t <= kfs[0].t:
            return kfs[0].value
        if t >= kfs[-1].t:
            return kfs[-1].value
        for i in range(len(kfs) - 1):
            a, b = kfs[i], kfs[i + 1]
            if a.t <= t <= b.t:
                span = b.t - a.t
                if span <= 1e-9:
                    return b.value
                u = (t - a.t) / span
                # Outgoing easing can be configured on destination keyframe or source keyframe.
                ez = b.easing if b.easing != "ease_in_out" or a.easing == "ease_in_out" else a.easing
                return _lerp(a.value, b.value, ease(ez, u))
        return kfs[-1].value


def composite_subpixel(
    bg: Image.Image,
    fg: Image.Image,
    x: float,
    y: float,
    opacity: float = 1.0,
) -> Image.Image:
    """Alpha-composite `fg` onto `bg` at fractional (x, y) coordinates with padded sub-pixel sampling."""
    if opacity <= 0.0:
        return bg
    base = bg if bg.mode == "RGBA" else bg.convert("RGBA")
    src = fg if fg.mode == "RGBA" else fg.convert("RGBA")

    ix = math.floor(x)
    iy = math.floor(y)
    fx = x - ix
    fy = y - iy

    # Skip transform work when aligned cleanly to integer coordinates.
    if abs(fx) > 1e-3 or abs(fy) > 1e-3:
        sw, sh = src.size
        pad = Image.new("RGBA", (sw + 2, sh + 2), (0, 0, 0, 0))
        pad.paste(src, (1, 1))
        arr = np.asarray(pad, dtype=np.float32)
        alpha = arr[..., 3:4] / 255.0
        pre = np.dstack([arr[..., :3] * alpha, arr[..., 3:4]])
        # Shift by (fx, fy) in pre-multiplied space, then un-premultiply to avoid dark edge fringes.
        pre_im = Image.fromarray(np.clip(pre + 0.5, 0, 255).astype(np.uint8), mode="RGBA")
        warped = pre_im.transform(
            (sw + 2, sh + 2),
            Image.Transform.AFFINE,
            (1.0, 0.0, -fx, 0.0, 1.0, -fy),
            resample=Image.Resampling.BILINEAR,
        )
        warr = np.asarray(warped, dtype=np.float32)
        wa = warr[..., 3:4]
        safe_a = np.where(wa > 0.5, wa / 255.0, 1.0)
        rgb = np.where(wa > 0.5, np.clip(warr[..., :3] / safe_a, 0.0, 255.0), 0.0)
        src = Image.fromarray(np.dstack([rgb, wa]).clip(0, 255).astype(np.uint8), mode="RGBA")
        ix -= 1
        iy -= 1

    if opacity < 0.999:
        r, g, b, a = src.split()
        a = a.point(lambda p: round(p * max(0.0, min(1.0, opacity))))
        src = Image.merge("RGBA", (r, g, b, a))

    bw, bh = base.size
    sw, sh = src.size
    if ix + sw <= 0 or iy + sh <= 0 or ix >= bw or iy >= bh:
        return base

    x0 = max(0, ix)
    y0 = max(0, iy)
    x1 = min(bw, ix + sw)
    y1 = min(bh, iy + sh)
    if x1 <= x0 or y1 <= y0:
        return base

    crop_src = src.crop((x0 - ix, y0 - iy, x1 - ix, y1 - iy))
    crop_bg = base.crop((x0, y0, x1, y1))
    blended = Image.alpha_composite(crop_bg, crop_src)
    if bg is base:
        base.paste(blended, (x0, y0))
        return base
    out = base.copy()
    out.paste(blended, (x0, y0))
    return out


def motion_blur_params(spec: dict | None, default_angle: float = 0.0, default_samples: int = 1) -> tuple[float, int]:
    """Read shutter_angle (0..360) and motion_samples (1..16) cleanly."""
    if not isinstance(spec, dict):
        return float(default_angle), max(1, int(default_samples))
    angle = float(spec.get("shutter_angle", default_angle))
    angle = max(0.0, min(360.0, angle))
    if "motion_samples" in spec and spec["motion_samples"] is not None:
        samples = max(1, min(16, int(spec["motion_samples"])))
    elif angle > 0.0:
        samples = 5
    else:
        samples = max(1, int(default_samples))
    if angle <= 0.0:
        return 0.0, 1
    return angle, samples


def motion_blur_frame(
    render_at: Callable[[float], Image.Image],
    t: float,
    fps: float,
    shutter_angle: float = 180.0,
    samples: int = 5,
) -> Image.Image:
    """Average `samples` temporal renders across the shutter interval centered on `t`."""
    angle = max(0.0, min(360.0, float(shutter_angle)))
    n = max(1, int(samples))
    if angle <= 0.0 or n <= 1 or fps <= 0.0:
        return render_at(t)

    window = (angle / 360.0) / float(fps)
    t0 = max(0.0, t - 0.5 * window)
    t1 = t + 0.5 * window
    acc: np.ndarray | None = None
    mode = "RGBA"
    for i in range(n):
        frac = i / (n - 1) if n > 1 else 0.5
        tau = t0 + (t1 - t0) * frac
        im = render_at(tau)
        if i == 0:
            mode = im.mode if im.mode in ("RGB", "RGBA") else "RGBA"
        arr = np.asarray(im if im.mode == mode else im.convert(mode), dtype=np.float32)
        acc = arr if acc is None else (acc + arr)
    assert acc is not None
    out = np.clip(acc / float(n) + 0.5, 0.0, 255.0).astype(np.uint8)
    return Image.fromarray(out, mode=mode)
