"""Direct, format-preserving colour grading on an existing video file (`alvenus grade`).

Measures brightness first, renders dark/mid/bright before/after stills for
creator approval, and grades in 16-bit RGB while preserving the source codec,
profile, bit depth, pixel format, colour metadata, frame rate, resolution,
timecode and untouched audio stream. Never silently falls back to H.264/AAC.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageDraw, ImageFont

FONT_BOLD = Path(__file__).with_name("fonts") / "Inter-Bold.otf"
FONT_SEMI = Path(__file__).with_name("fonts") / "Inter-SemiBold.otf"

DEFAULTS: dict[str, float] = {
    "exposure": 0.0,
    "gamma": 1.0,
    "lift": 0.0,
    "highlights": 1.0,
    "saturation": 1.0,
}

BOUNDS: dict[str, tuple[float, float]] = {
    "exposure": (-4.0, 4.0),
    "gamma": (0.2, 4.0),
    "lift": (-0.5, 0.5),
    "highlights": (0.2, 2.5),
    "saturation": (0.0, 3.0),
}

_PRORES_PROFILES: dict[str, tuple[str, str]] = {
    "proxy": ("proxy", "apco"),
    "apco": ("proxy", "apco"),
    "lt": ("lt", "apcs"),
    "apcs": ("lt", "apcs"),
    "standard": ("standard", "apcn"),
    "apcn": ("standard", "apcn"),
    "hq": ("hq", "apch"),
    "apch": ("hq", "apch"),
    "4444": ("4444", "ap4h"),
    "ap4h": ("4444", "ap4h"),
    "4444 xq": ("4444xq", "ap4x"),
    "4444xq": ("4444xq", "ap4x"),
    "ap4x": ("4444xq", "ap4x"),
}

_DNXHR_PROFILES: dict[str, str] = {
    "dnxhr lb": "dnxhr_lb",
    "dnxhr sq": "dnxhr_sq",
    "dnxhr hq": "dnxhr_hq",
    "dnxhr hqx": "dnxhr_hqx",
    "dnxhr 444": "dnxhr_444",
    "dnxhd": "dnxhd",
}

_H264_PROFILES: dict[str, str] = {
    "baseline": "baseline",
    "constrained baseline": "baseline",
    "main": "main",
    "high": "high",
    "high 10": "high10",
    "high 4:2:2": "high422",
    "high 4:4:4 predictive": "high444",
}

_HEVC_PROFILES: dict[str, str] = {
    "main": "main",
    "main 10": "main10",
    "main still picture": "mainstillpicture",
}

_KNOWN_MATRICES = {"bt709", "bt470bg", "smpte170m", "smpte240m", "bt2020nc", "bt2020c", "fcc"}
_LUMA_WEIGHTS: dict[str, tuple[float, float, float]] = {
    "bt709": (0.2126, 0.7152, 0.0722),
    "bt2020nc": (0.2627, 0.6780, 0.0593),
    "bt2020c": (0.2627, 0.6780, 0.0593),
    "bt470bg": (0.2990, 0.5870, 0.1140),
    "smpte170m": (0.2990, 0.5870, 0.1140),
    "smpte240m": (0.2120, 0.7010, 0.0870),
    "fcc": (0.3000, 0.5900, 0.1100),
}

_ENC_CACHE: dict[str, set[str]] = {}
_AVAILABLE_ENCODERS: str | None = None


def _font(size: int, bold: bool = False):
    path = FONT_BOLD if bold else FONT_SEMI
    try:
        return ImageFont.truetype(str(path), size)
    except OSError:
        return ImageFont.load_default()


def _bit_depth_from_pix_fmt(pix_fmt: str | None, raw_bits: Any = None) -> int:
    if raw_bits is not None:
        try:
            v = int(raw_bits)
            if v > 0:
                return v
        except (TypeError, ValueError):
            pass
    pf = str(pix_fmt or "").lower()
    m = re.search(r"(\d+)(?:le|be)?$", pf)
    if m:
        val = int(m.group(1))
        if val in (9, 10, 12, 14, 16):
            return val
    for bits in ("16", "14", "12", "10", "9"):
        if f"p{bits}" in pf or f"rgb{int(bits) * 3}" in pf or f"rgba{int(bits) * 4}" in pf:
            return int(bits)
    if "48" in pf or "64" in pf:
        return 16
    return 8


def _safe_int(v: Any) -> int | None:
    if v in (None, "", "N/A"):
        return None
    try:
        val = int(v)
        return val if val > 0 else None
    except (TypeError, ValueError):
        return None


def _fps_float(rate: str | None) -> float:
    raw = str(rate or "").split(",")[0].split()[0].strip()
    if not raw:
        return 0.0
    if "/" in raw:
        n, d = raw.split("/", 1)
        try:
            dn = float(d)
            return float(n) / dn if dn else 0.0
        except ValueError:
            return 0.0
    try:
        return float(raw)
    except ValueError:
        return 0.0


def _pick_tag(v: str | None) -> str | None:
    if not v:
        return None
    s = str(v).strip()
    if not s or s.lower() == "unknown":
        return None
    return s


def normalize_settings(raw: dict[str, Any] | None = None) -> dict[str, float]:
    """Validate and return normalized float grading parameters."""
    raw = raw or {}
    out: dict[str, float] = {}
    for key, default in DEFAULTS.items():
        val = raw.get(key)
        fval = float(default if val is None else val)
        lo, hi = BOUNDS[key]
        if not math.isfinite(fval) or fval < lo or fval > hi:
            raise SystemExit(f"grade --{key} must be between {lo:g} and {hi:g} (got {fval:g})")
        out[key] = round(fval, 6)
    return out


def probe_source(path: str | Path) -> dict[str, Any]:
    """Probe full video, colour metadata, timecode, and audio streams via ffprobe."""
    p = Path(path)
    if not p.is_file():
        raise SystemExit(f"grade: input file not found: {p}")
    if not shutil.which("ffprobe"):
        raise SystemExit("ffprobe not found. Please install FFmpeg.")
    proc = subprocess.run(
        ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(p)],
        capture_output=True,
        text=True,
    )
    if proc.returncode != 0:
        raise SystemExit(f"grade: could not read {p}: {proc.stderr.strip()}")
    try:
        data = json.loads(proc.stdout)
    except ValueError as exc:
        raise SystemExit(f"grade: could not parse ffprobe output for {p}: {exc}")

    streams = data.get("streams") or []
    fmt = data.get("format") or {}
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    if v is None:
        raise SystemExit(f"grade: {p} contains no video stream")

    tmcd_stream = next(
        (s for s in streams if s.get("codec_type") == "data" and str(s.get("codec_tag_string") or "").lower() == "tmcd"),
        None,
    )
    timecode = (
        (v.get("tags") or {}).get("timecode")
        or ((tmcd_stream or {}).get("tags") or {}).get("timecode")
        or (fmt.get("tags") or {}).get("timecode")
    )

    try:
        dur = float(fmt.get("duration") or v.get("duration") or 0.0)
    except (TypeError, ValueError):
        dur = 0.0

    r_rate = str(v.get("r_frame_rate") or "").split(",")[0].strip()
    a_rate = str(v.get("avg_frame_rate") or "").split(",")[0].strip()

    audio_streams: list[dict[str, Any]] = []
    for s in streams:
        if s.get("codec_type") != "audio":
            continue
        audio_streams.append({
            "index": int(s.get("index") or 0),
            "codec_name": str(s.get("codec_name") or ""),
            "profile": _pick_tag(s.get("profile")),
            "sample_rate": _safe_int(s.get("sample_rate")) or 0,
            "channels": _safe_int(s.get("channels")) or 0,
            "channel_layout": _pick_tag(s.get("channel_layout")),
            "bits_per_raw_sample": _safe_int(s.get("bits_per_raw_sample")) or _safe_int(s.get("bits_per_sample")),
            "bit_rate": _safe_int(s.get("bit_rate")),
        })

    pix_fmt = str(v.get("pix_fmt") or "")
    bit_depth = _bit_depth_from_pix_fmt(pix_fmt, v.get("bits_per_raw_sample"))

    return {
        "path": str(p.resolve()),
        "name": p.name,
        "container_ext": p.suffix.lower(),
        "format_name": str(fmt.get("format_name") or ""),
        "duration": dur,
        "file_size": _safe_int(fmt.get("size")) or p.stat().st_size,
        "format_bit_rate": _safe_int(fmt.get("bit_rate")),
        "codec_name": str(v.get("codec_name") or "").lower(),
        "codec_long_name": str(v.get("codec_long_name") or ""),
        "profile": _pick_tag(v.get("profile")),
        "codec_tag_string": _pick_tag(v.get("codec_tag_string")),
        "pix_fmt": pix_fmt,
        "bit_depth": bit_depth,
        "width": int(v.get("width") or 0),
        "height": int(v.get("height") or 0),
        "sar": str(v.get("sample_aspect_ratio") or "1:1"),
        "r_frame_rate": r_rate,
        "avg_frame_rate": a_rate,
        "fps": _fps_float(r_rate or a_rate),
        "color_range": _pick_tag(v.get("color_range")),
        "color_space": _pick_tag(v.get("color_space")),
        "color_transfer": _pick_tag(v.get("color_transfer")),
        "color_primaries": _pick_tag(v.get("color_primaries")),
        "video_bit_rate": _safe_int(v.get("bit_rate")),
        "timecode": str(timecode).strip() if timecode else None,
        "audio": audio_streams,
    }


def _ffmpeg_encoders_text() -> str:
    global _AVAILABLE_ENCODERS
    if _AVAILABLE_ENCODERS is None:
        proc = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True)
        _AVAILABLE_ENCODERS = proc.stdout if proc.returncode == 0 else ""
    return _AVAILABLE_ENCODERS


def _encoder_pix_fmts(encoder: str) -> set[str]:
    if encoder in _ENC_CACHE:
        return _ENC_CACHE[encoder]
    if f" {encoder} " not in _ffmpeg_encoders_text():
        _ENC_CACHE[encoder] = set()
        return set()
    proc = subprocess.run(["ffmpeg", "-hide_banner", "-h", f"encoder={encoder}"], capture_output=True, text=True)
    fmts: set[str] = set()
    for line in proc.stdout.splitlines():
        if "Supported pixel formats:" in line:
            part = line.split("Supported pixel formats:", 1)[1]
            fmts.update(part.strip().split())
            break
    _ENC_CACHE[encoder] = fmts
    return fmts


def resolve_encoder(info: dict[str, Any], out_path: Path | None = None) -> dict[str, Any]:
    """Match the source codec, profile and pixel format strictly, or refuse cleanly."""
    codec = str(info.get("codec_name") or "").lower()
    profile = str(info.get("profile") or "")
    tag = str(info.get("codec_tag_string") or "").lower()
    pix_fmt = str(info.get("pix_fmt") or "")
    audio = info.get("audio") or []
    src_ext = str(info.get("container_ext") or "").lower()
    dst_ext = out_path.suffix.lower() if out_path is not None else src_ext

    def _refuse(reason: str) -> dict[str, Any]:
        raise SystemExit(
            f"grade refused: {reason} "
            f"(source is {codec or 'unknown'} / profile={profile or '-'} / pix_fmt={pix_fmt or '-'} {info.get('bit_depth', '?')}-bit). "
            "Venus refuses to silently fall back to H.264/AAC or alter your source format."
        )

    if not pix_fmt or not codec:
        _refuse("source video codec or pixel format could not be identified")

    if dst_ext == ".mp4":
        if codec in ("prores", "dnxhd", "cfhd", "ffv1"):
            _refuse(f".mp4 cannot preserve {codec} masters; use {src_ext or '.mov'} to match the source")
        if any(str(a.get("codec_name") or "").startswith("pcm") for a in audio):
            _refuse(".mp4 cannot stream-copy uncompressed PCM audio untouched; use .mov to match the source")

    if src_ext in (".mov", ".mxf", ".mkv", ".avi") and dst_ext and dst_ext != src_ext:
        if codec in ("prores", "dnxhd", "cfhd") and dst_ext not in (".mov", ".mxf", ".mkv"):
            _refuse(f"output extension {dst_ext} cannot preserve {codec} with original streams/timecode; use {src_ext}")

    if codec == "prores":
        key = profile.strip().lower() or tag
        mapped = _PRORES_PROFILES.get(key) or _PRORES_PROFILES.get(tag)
        if not mapped:
            _refuse(f"ProRes profile {profile or tag or 'unknown'!r} cannot be matched cleanly")
        prof_arg, expected_tag = mapped
        supported = _encoder_pix_fmts("prores_ks")
        if pix_fmt not in supported:
            _refuse(f"installed prores_ks encoder does not support pixel format {pix_fmt!r}")
        vargs = [
            "-c:v", "prores_ks",
            "-profile:v", prof_arg,
            "-quant_mat", prof_arg,
            "-vendor", "apl0",
            "-pix_fmt", pix_fmt,
        ]
        if "a" in pix_fmt:
            vargs += ["-alpha_bits", "16"]
        return {"encoder": "prores_ks", "profile": prof_arg, "tag": expected_tag, "pix_fmt": pix_fmt, "video_args": vargs}

    if codec == "dnxhd":
        key = profile.strip().lower()
        dnx_prof = _DNXHR_PROFILES.get(key)
        supported = _encoder_pix_fmts("dnxhd")
        if not dnx_prof or pix_fmt not in supported:
            _refuse(f"installed dnxhd encoder cannot match profile {profile!r} and pixel format {pix_fmt!r}")
        vargs = ["-c:v", "dnxhd", "-profile:v", dnx_prof, "-pix_fmt", pix_fmt]
        if dnx_prof == "dnxhd" and info.get("video_bit_rate"):
            vargs += ["-b:v", str(info["video_bit_rate"])]
        return {"encoder": "dnxhd", "profile": dnx_prof, "pix_fmt": pix_fmt, "video_args": vargs}

    if codec == "cfhd":
        supported = _encoder_pix_fmts("cfhd")
        if pix_fmt not in supported:
            _refuse(f"installed CineForm (cfhd) encoder does not support pixel format {pix_fmt!r}")
        return {
            "encoder": "cfhd",
            "profile": profile or "film3+",
            "pix_fmt": pix_fmt,
            "video_args": ["-c:v", "cfhd", "-quality", "film3+", "-pix_fmt", pix_fmt],
        }

    if codec == "ffv1":
        supported = _encoder_pix_fmts("ffv1")
        if pix_fmt not in supported:
            _refuse(f"installed FFV1 encoder does not support pixel format {pix_fmt!r}")
        return {
            "encoder": "ffv1",
            "profile": profile or "ffv1",
            "pix_fmt": pix_fmt,
            "video_args": ["-c:v", "ffv1", "-pix_fmt", pix_fmt],
        }

    if codec == "h264":
        supported = _encoder_pix_fmts("libx264")
        if pix_fmt not in supported:
            _refuse(f"installed libx264 encoder does not support pixel format {pix_fmt!r}")
        vargs = ["-c:v", "libx264", "-preset", "medium", "-crf", "16"]
        p_mapped = _H264_PROFILES.get(profile.strip().lower())
        if p_mapped:
            vargs += ["-profile:v", p_mapped]
        vargs += ["-pix_fmt", pix_fmt]
        return {"encoder": "libx264", "profile": p_mapped or profile or "high", "pix_fmt": pix_fmt, "video_args": vargs}

    if codec == "hevc":
        supported = _encoder_pix_fmts("libx265")
        if pix_fmt not in supported:
            _refuse(f"installed libx265 encoder does not support pixel format {pix_fmt!r}")
        vargs = ["-c:v", "libx265", "-preset", "medium", "-crf", "16"]
        p_mapped = _HEVC_PROFILES.get(profile.strip().lower())
        if p_mapped:
            vargs += ["-profile:v", p_mapped]
        if tag == "hvc1" and dst_ext in (".mov", ".mp4"):
            vargs += ["-tag:v", "hvc1"]
        vargs += ["-pix_fmt", pix_fmt]
        return {"encoder": "libx265", "profile": p_mapped or profile or "main", "pix_fmt": pix_fmt, "video_args": vargs}

    if codec == "vp9":
        supported = _encoder_pix_fmts("libvpx-vp9")
        if pix_fmt not in supported:
            _refuse(f"installed libvpx-vp9 encoder does not support pixel format {pix_fmt!r}")
        return {
            "encoder": "libvpx-vp9",
            "profile": profile or "0",
            "pix_fmt": pix_fmt,
            "video_args": ["-c:v", "libvpx-vp9", "-crf", "18", "-b:v", "0", "-pix_fmt", pix_fmt],
        }

    if codec == "av1":
        for enc in ("libsvtav1", "libaom-av1"):
            supported = _encoder_pix_fmts(enc)
            if pix_fmt in supported:
                extra = ["-preset", "6", "-crf", "22"] if enc == "libsvtav1" else ["-cpu-used", "4", "-crf", "22", "-b:v", "0"]
                return {"encoder": enc, "profile": profile or "main", "pix_fmt": pix_fmt, "video_args": ["-c:v", enc, *extra, "-pix_fmt", pix_fmt]}
        _refuse(f"no installed AV1 encoder supports pixel format {pix_fmt!r}")

    _refuse(f"format-preserving encoding for codec {codec!r} is not supported")
    return {}


def _scale_matrix(info: dict[str, Any]) -> str:
    cs = str(info.get("color_space") or "").lower()
    if cs in _KNOWN_MATRICES:
        return cs
    h = int(info.get("height") or 0)
    return "bt709" if h >= 720 or h == 0 else "bt470bg"


def _scale_range(info: dict[str, Any]) -> str:
    cr = str(info.get("color_range") or "").lower()
    return "pc" if cr in ("pc", "jpeg", "full") else "tv"


def _is_rgb_pix_fmt(pix_fmt: str) -> bool:
    return pix_fmt.startswith(("rgb", "bgr", "gbr", "rgba", "bgra", "argb", "abgr", "xyz"))


def _lut_expr(settings: dict[str, float]) -> str:
    s = normalize_settings(settings)
    exp_mul = 2.0 ** (s["exposure"] / 2.2)
    hi = s["highlights"]
    lift = s["lift"]
    inv_g = 1.0 / s["gamma"]

    u = f"((val/maxval)*{exp_mul:.6f})"
    if hi < 1.0:
        k = (1.0 / hi) - 1.0
        u_hi = f"({u}/(1.0+{k:.6f}*{u}))"
    elif hi > 1.0:
        u_hi = f"({u}*{hi:.6f})"
    else:
        u_hi = u
    w = f"clip({u_hi},0,1)"
    if lift != 0.0:
        v = f"clip({w}+({lift:.6f})*pow(1-{w},2),0,1)"
    else:
        v = w
    if abs(inv_g - 1.0) > 1e-6:
        y = f"pow({v},{inv_g:.6f})"
    else:
        y = v
    return f"clip({y}*maxval,0,maxval)"


def _sat_filter(sat: float, matrix: str) -> str:
    wr, wg, wb = _LUMA_WEIGHTS.get(matrix, _LUMA_WEIGHTS["bt709"])
    inv = 1.0 - sat
    rr = wr * inv + sat
    rg = wg * inv
    rb = wb * inv
    gr = wr * inv
    gg = wg * inv + sat
    gb = wb * inv
    br = wr * inv
    bg = wg * inv
    bb = wb * inv + sat
    return (
        f"colorchannelmixer=rr={rr:.6f}:rg={rg:.6f}:rb={rb:.6f}:"
        f"gr={gr:.6f}:gg={gg:.6f}:gb={gb:.6f}:"
        f"br={br:.6f}:bg={bg:.6f}:bb={bb:.6f}"
    )


def _is_identity(settings: dict[str, float]) -> bool:
    s = normalize_settings(settings)
    return (
        abs(s["exposure"]) < 1e-6
        and abs(s["gamma"] - 1.0) < 1e-6
        and abs(s["lift"]) < 1e-6
        and abs(s["highlights"] - 1.0) < 1e-6
        and abs(s["saturation"] - 1.0) < 1e-6
    )


_TRC_MAP = {
    "bt2020_10bit": "bt2020-10",
    "bt2020_12bit": "bt2020-12",
    "iec61966_2_1": "iec61966-2-1",
    "iec61966_2_4": "iec61966-2-4",
}


def _setparams_filter(info: dict[str, Any]) -> str | None:
    """Build a setparams filter to preserve frame-level colour properties across FFmpeg filters."""
    params: list[str] = []
    if info.get("color_primaries"):
        params.append(f"color_primaries={info['color_primaries']}")
    if info.get("color_transfer"):
        trc = str(info["color_transfer"])
        params.append(f"color_trc={_TRC_MAP.get(trc, trc)}")
    if info.get("color_space"):
        params.append(f"colorspace={info['color_space']}")
    if info.get("color_range"):
        params.append(f"range={info['color_range']}")
    return f"setparams={':'.join(params)}" if params else None


def build_vf(info: dict[str, Any], settings: dict[str, float], for_preview: bool = False) -> str:
    """Build the 16-bit RGB grading filter graph ending in exact source pix_fmt (or rgb24 preview)."""
    s = normalize_settings(settings)
    src_pf = str(info.get("pix_fmt") or "yuv422p10le")
    has_alpha = "a" in src_pf and not src_pf.startswith("gray")
    work_fmt = "gbrap16le" if (has_alpha and not for_preview) else "gbrp16le"
    matrix = _scale_matrix(info)
    rng = _scale_range(info)
    is_rgb = _is_rgb_pix_fmt(src_pf)
    sp = None if for_preview else _setparams_filter(info)

    if _is_identity(s):
        if for_preview:
            if is_rgb:
                return "format=rgb24"
            return f"scale=in_color_matrix={matrix}:in_range={rng}:flags=accurate_rnd+full_chroma_int,format=rgb24"
        return f"format={src_pf},{sp}" if sp else f"format={src_pf}"

    steps: list[str] = []
    if is_rgb:
        steps.append(f"format={work_fmt}")
    else:
        steps.append(f"scale=in_color_matrix={matrix}:in_range={rng}:flags=accurate_rnd+full_chroma_int,format={work_fmt}")

    need_tonal = (
        abs(s["exposure"]) >= 1e-6
        or abs(s["gamma"] - 1.0) >= 1e-6
        or abs(s["lift"]) >= 1e-6
        or abs(s["highlights"] - 1.0) >= 1e-6
    )
    if need_tonal:
        expr = _lut_expr(s)
        steps.append(f"lutrgb=r='{expr}':g='{expr}':b='{expr}'")

    if abs(s["saturation"] - 1.0) >= 1e-6:
        steps.append(_sat_filter(s["saturation"], matrix))

    if for_preview:
        steps.append("format=rgb24")
    elif is_rgb:
        steps.append(f"format={src_pf}")
    else:
        steps.append(f"scale=out_color_matrix={matrix}:out_range={rng}:flags=accurate_rnd+full_chroma_int,format={src_pf}")
    if sp:
        steps.append(sp)
    return ",".join(steps)


def _luma_stats(rgb: np.ndarray, matrix: str = "bt709") -> dict[str, float]:
    wr, wg, wb = _LUMA_WEIGHTS.get(matrix, _LUMA_WEIGHTS["bt709"])
    arr = rgb.astype(np.float32) / 255.0
    luma = (wr * arr[:, :, 0] + wg * arr[:, :, 1] + wb * arr[:, :, 2]) * 100.0
    return {
        "mean": round(float(np.mean(luma)), 2),
        "median": round(float(np.median(luma)), 2),
        "p5": round(float(np.percentile(luma, 5)), 2),
        "p95": round(float(np.percentile(luma, 95)), 2),
        "p99": round(float(np.percentile(luma, 99)), 2),
        "black_pct": round(float(np.mean(luma < 2.0) * 100.0), 2),
        "clip_pct": round(float(np.mean(luma > 98.0) * 100.0), 2),
    }


def _grab_frame(path: Path, timestamp: float, vf: str, scale_w: int | None = None) -> np.ndarray:
    filt = f"{vf},scale={scale_w}:-2:flags=lanczos" if scale_w else vf
    if scale_w and "format=rgb24" in vf:
        filt = f"{vf},scale={scale_w}:-2:flags=lanczos,format=rgb24"
    cmd = [
        "ffmpeg", "-nostdin", "-v", "error",
        "-ss", f"{max(0.0, float(timestamp)):.3f}",
        "-i", str(path),
        "-frames:v", "1",
        "-vf", filt,
        "-f", "image2pipe", "-vcodec", "png", "-",
    ]
    proc = subprocess.run(cmd, capture_output=True)
    if proc.returncode != 0 or not proc.stdout:
        # Fallback if seek landed past the last frame near EOF
        cmd_fb = [
            "ffmpeg", "-nostdin", "-v", "error",
            "-i", str(path),
            "-frames:v", "1",
            "-vf", filt,
            "-f", "image2pipe", "-vcodec", "png", "-",
        ]
        proc = subprocess.run(cmd_fb, capture_output=True)
        if proc.returncode != 0 or not proc.stdout:
            raise RuntimeError(f"could not decode frame at {timestamp:.2f}s: {proc.stderr.decode(errors='replace')[-400:]}")
    import io

    with Image.open(io.BytesIO(proc.stdout)) as im:
        return np.asarray(im.convert("RGB"), dtype=np.uint8)


def measure_brightness(
    path: str | Path,
    info: dict[str, Any] | None = None,
    samples: int = 24,
    custom_timestamps: tuple[float, float, float] | None = None,
) -> dict[str, Any]:
    """Measure luminance distribution across the video and select dark, mid and bright scenes."""
    p = Path(path)
    info = info or probe_source(p)
    dur = max(0.0, float(info.get("duration") or 0.0))
    matrix = _scale_matrix(info)
    base_vf = build_vf(info, DEFAULTS, for_preview=True)

    if dur < 0.25:
        ts_list = [0.0]
    else:
        n = max(3, min(int(samples), 36))
        start, end = dur * 0.04, dur * 0.96
        ts_list = [round(start + (end - start) * i / (n - 1), 3) for i in range(n)]

    frame_stats: list[dict[str, Any]] = []
    for t in ts_list:
        arr = _grab_frame(p, t, base_vf, scale_w=320)
        st = _luma_stats(arr, matrix)
        st["timestamp"] = round(float(t), 3)
        frame_stats.append(st)

    overall = {
        "frames_sampled": len(frame_stats),
        "mean": round(float(np.mean([f["mean"] for f in frame_stats])), 2),
        "median": round(float(np.median([f["median"] for f in frame_stats])), 2),
        "p5": round(float(np.percentile([f["p5"] for f in frame_stats], 25)), 2),
        "p95": round(float(np.percentile([f["p95"] for f in frame_stats], 75)), 2),
        "p99": round(float(np.max([f["p99"] for f in frame_stats])), 2),
        "black_pct": round(float(np.mean([f["black_pct"] for f in frame_stats])), 2),
        "clip_pct": round(float(np.mean([f["clip_pct"] for f in frame_stats])), 2),
    }

    if custom_timestamps is not None:
        dark_t, mid_t, bright_t = (round(max(0.0, min(dur or 1e9, float(x))), 3) for x in custom_timestamps)
    else:
        candidates = [f for f in frame_stats if f["mean"] > 1.5 and f["p95"] > 4.0]
        if len(candidates) < 3:
            candidates = frame_stats
        ordered = sorted(candidates, key=lambda f: (f["mean"], f["p95"], f["timestamp"]))
        if len(ordered) >= 3:
            di = max(0, min(len(ordered) - 3, int(round(0.10 * (len(ordered) - 1)))))
            bi = max(di + 2, min(len(ordered) - 1, int(round(0.90 * (len(ordered) - 1)))))
            mi = (di + bi) // 2
            dark_t = float(ordered[di]["timestamp"])
            mid_t = float(ordered[mi]["timestamp"])
            bright_t = float(ordered[bi]["timestamp"])
        else:
            dark_t = float(ordered[0]["timestamp"])
            mid_t = float(ordered[len(ordered) // 2]["timestamp"])
            bright_t = float(ordered[-1]["timestamp"])

    return {
        "overall": overall,
        "timestamps": {"dark": dark_t, "mid": mid_t, "bright": bright_t},
        "samples": frame_stats,
    }


def make_stills_sheet(
    path: str | Path,
    info: dict[str, Any],
    settings: dict[str, float],
    timestamps: dict[str, float],
    out_jpg: str | Path,
    panel_w: int = 640,
) -> dict[str, Any]:
    """Render before/after stills for dark, mid and bright scenes and save contact sheet."""
    p = Path(path)
    out_p = Path(out_jpg)
    out_p.parent.mkdir(parents=True, exist_ok=True)
    s = normalize_settings(settings)
    matrix = _scale_matrix(info)
    vf_before = build_vf(info, DEFAULTS, for_preview=True)
    vf_after = build_vf(info, s, for_preview=True)

    rows: list[tuple[str, float, Image.Image, Image.Image, dict[str, float], dict[str, float]]] = []
    stills_stats: dict[str, Any] = {}
    for role in ("dark", "mid", "bright"):
        t = float(timestamps[role])
        arr_b = _grab_frame(p, t, vf_before, scale_w=panel_w)
        arr_a = _grab_frame(p, t, vf_after, scale_w=panel_w)
        sb = _luma_stats(arr_b, matrix)
        sa = _luma_stats(arr_a, matrix)
        rows.append((role, t, Image.fromarray(arr_b), Image.fromarray(arr_a), sb, sa))
        stills_stats[role] = {"timestamp": round(t, 3), "before": sb, "after": sa}

    pw, ph = rows[0][2].size
    pad = 16
    header_h = 68
    bar_h = 44
    canvas_w = pad * 3 + pw * 2
    canvas_h = header_h + len(rows) * (ph + bar_h + pad) + pad
    sheet = Image.new("RGB", (canvas_w, canvas_h), (18, 19, 22))
    draw = ImageDraw.Draw(sheet)
    f_title = _font(22, bold=True)
    f_sub = _font(14, bold=False)
    f_lbl = _font(15, bold=True)
    f_stat = _font(13, bold=False)

    draw.text((pad, 12), f"Grade review: {info['name']}", fill=(244, 241, 234), font=f_title)
    spec_line = (
        f"exposure {s['exposure']:+.2f} EV   gamma {s['gamma']:.2f}   lift {s['lift']:+.2f}   "
        f"highlights {s['highlights']:.2f}   saturation {s['saturation']:.2f}"
    )
    draw.text((pad, 42), spec_line, fill=(180, 176, 168), font=f_sub)

    for idx, (role, t, im_b, im_a, sb, sa) in enumerate(rows):
        y = header_h + idx * (ph + bar_h + pad)
        xb = pad
        xa = pad * 2 + pw
        sheet.paste(im_b, (xb, y))
        sheet.paste(im_a, (xa, y))
        draw.rectangle([xb, y + ph, xb + pw, y + ph + bar_h], fill=(28, 30, 35))
        draw.rectangle([xa, y + ph, xa + pw, y + ph + bar_h], fill=(28, 30, 35))
        draw.text((xb + 10, y + ph + 5), f"{role.upper()} BEFORE @ {t:.2f}s", fill=(244, 241, 234), font=f_lbl)
        draw.text(
            (xb + 10, y + ph + 23),
            f"mean {sb['mean']:.1f}%   p5 {sb['p5']:.1f}%   p95 {sb['p95']:.1f}%   clip {sb['clip_pct']:.1f}%",
            fill=(170, 168, 162),
            font=f_stat,
        )
        draw.text((xa + 10, y + ph + 5), f"{role.upper()} AFTER @ {t:.2f}s", fill=(255, 210, 63), font=f_lbl)
        draw.text(
            (xa + 10, y + ph + 23),
            f"mean {sa['mean']:.1f}%   p5 {sa['p5']:.1f}%   p95 {sa['p95']:.1f}%   clip {sa['clip_pct']:.1f}%",
            fill=(220, 218, 210),
            font=f_stat,
        )

    sheet.save(out_p, quality=92)
    return {"sheet": str(out_p), "scenes": stills_stats}


def _clean_source_summary(info: dict[str, Any]) -> dict[str, Any]:
    return {
        "codec_name": info["codec_name"],
        "profile": info["profile"],
        "codec_tag_string": info["codec_tag_string"],
        "pix_fmt": info["pix_fmt"],
        "bit_depth": info["bit_depth"],
        "width": info["width"],
        "height": info["height"],
        "r_frame_rate": info["r_frame_rate"],
        "fps": round(float(info["fps"]), 4),
        "color_range": info["color_range"],
        "color_space": info["color_space"],
        "color_transfer": info["color_transfer"],
        "color_primaries": info["color_primaries"],
        "timecode": info["timecode"],
        "video_bit_rate": info["video_bit_rate"],
        "audio": info["audio"],
    }


def plan_paths(out_path: Path) -> tuple[Path, Path]:
    return (
        out_path.with_name(out_path.stem + ".grade.json"),
        out_path.with_name(out_path.stem + ".grade.jpg"),
    )


def build_plan(
    src_path: Path,
    out_path: Path,
    info: dict[str, Any],
    settings: dict[str, float],
    measured: dict[str, Any],
    stills_path: Path,
) -> dict[str, Any]:
    s = normalize_settings(settings)
    return {
        "kind": "grade",
        "input": str(src_path.resolve()),
        "out": str(out_path.resolve()),
        **s,
        "timestamps": measured["timestamps"],
        "source": _clean_source_summary(info),
        "measured": measured["overall"],
        "stills": str(stills_path),
    }


def render_grade(plan: dict[str, Any]) -> dict[str, Any]:
    """Execute full-quality format-preserving grade with untouched audio stream copy."""
    src_path = Path(plan["input"])
    out_path = Path(plan["out"])
    if src_path.resolve() == out_path.resolve():
        raise SystemExit("grade refused: --out must be a new file, never overwriting the source file in place")

    info = probe_source(src_path)
    enc = resolve_encoder(info, out_path)
    settings = normalize_settings(plan)
    vf = build_vf(info, settings, for_preview=False)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = out_path.with_name(f".{out_path.stem}.venus_tmp{out_path.suffix}")
    if tmp_path.exists():
        tmp_path.unlink()

    cmd: list[str] = [
        "ffmpeg", "-nostdin", "-y", "-v", "error",
        "-i", str(src_path),
        "-map", "0:v:0",
        "-map", "0:a?",
        "-vf", vf,
        "-fps_mode", "passthrough",
        *enc["video_args"],
    ]
    if info.get("color_space"):
        cmd += ["-colorspace", str(info["color_space"])]
    if info.get("color_primaries"):
        cmd += ["-color_primaries", str(info["color_primaries"])]
    if info.get("color_transfer"):
        cmd += ["-color_trc", str(info["color_transfer"])]
    if info.get("color_range"):
        cmd += ["-color_range", str(info["color_range"])]
    if info.get("timecode"):
        cmd += ["-timecode", str(info["timecode"])]
    cmd += ["-map_metadata", "0", "-c:a", "copy", str(tmp_path)]

    try:
        proc = subprocess.run(cmd, capture_output=True, text=True)
        if proc.returncode != 0:
            raise RuntimeError(proc.stderr.strip()[-800:] or f"ffmpeg exited with status {proc.returncode}")
        out_info = probe_source(tmp_path)
        _verify_preserved(info, out_info)
        os.replace(tmp_path, out_path)
    except Exception:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        raise

    final_info = probe_source(out_path)
    return {
        "source": _clean_source_summary(info),
        "output": _clean_source_summary(final_info),
        "out": str(out_path),
        "encoder": enc["encoder"],
    }


def _verify_preserved(src: dict[str, Any], out: dict[str, Any]) -> None:
    mismatches: list[str] = []
    for field in ("codec_name", "pix_fmt", "bit_depth", "width", "height"):
        if src.get(field) != out.get(field):
            mismatches.append(f"{field}: source={src.get(field)} vs output={out.get(field)}")
    if src.get("profile") and out.get("profile") and src["profile"].lower() != out["profile"].lower():
        mismatches.append(f"profile: source={src['profile']} vs output={out['profile']}")
    if src.get("r_frame_rate") and out.get("r_frame_rate") and src["r_frame_rate"] != out["r_frame_rate"]:
        mismatches.append(f"fps: source={src['r_frame_rate']} vs output={out['r_frame_rate']}")
    if len(src.get("audio") or []) != len(out.get("audio") or []):
        mismatches.append(f"audio stream count: source={len(src.get('audio') or [])} vs output={len(out.get('audio') or [])}")
    else:
        for i, (sa, oa) in enumerate(zip(src.get("audio") or [], out.get("audio") or [])):
            for af in ("codec_name", "sample_rate", "channels"):
                if sa.get(af) != oa.get(af):
                    mismatches.append(f"audio[{i}].{af}: source={sa.get(af)} vs output={oa.get(af)}")
    if mismatches:
        raise RuntimeError("format preservation check failed: " + "; ".join(mismatches))


def _fmt_bitrate(bps: int | None) -> str:
    if not bps:
        return "-"
    if bps >= 1_000_000:
        return f"{bps / 1_000_000:.2f} Mb/s"
    return f"{bps / 1_000:.0f} kb/s"


def _fmt_audio(streams: list[dict[str, Any]]) -> str:
    if not streams:
        return "none"
    parts = []
    for s in streams:
        bits = f" {s['bits_per_raw_sample']}-bit" if s.get("bits_per_raw_sample") else ""
        br = f" @ {_fmt_bitrate(s.get('bit_rate'))}" if s.get("bit_rate") else ""
        parts.append(f"{s['codec_name']}{bits} {s['sample_rate']} Hz {s['channels']}ch{br}")
    return "; ".join(parts)


def format_comparison(src: dict[str, Any], out: dict[str, Any]) -> str:
    """Format Original vs New stream & metadata verification table."""
    src_colour = "/".join(x for x in (src.get("color_primaries"), src.get("color_transfer"), src.get("color_space"), src.get("color_range")) if x) or "-"
    out_colour = "/".join(x for x in (out.get("color_primaries"), out.get("color_transfer"), out.get("color_space"), out.get("color_range")) if x) or "-"
    rows = [
        ("Codec / Profile", f"{src['codec_name']} ({src.get('profile') or '-'})", f"{out['codec_name']} ({out.get('profile') or '-'})"),
        ("Pixel fmt / Bit", f"{src['pix_fmt']} ({src['bit_depth']}-bit)", f"{out['pix_fmt']} ({out['bit_depth']}-bit)"),
        ("Resolution", f"{src['width']}x{src['height']}", f"{out['width']}x{out['height']}"),
        ("Frame rate", f"{src['r_frame_rate']} ({src['fps']:.3f})", f"{out['r_frame_rate']} ({out['fps']:.3f})"),
        ("Colour", src_colour, out_colour),
        ("Timecode", src.get("timecode") or "-", out.get("timecode") or "-"),
        ("Video bitrate", _fmt_bitrate(src.get("video_bit_rate")), _fmt_bitrate(out.get("video_bit_rate"))),
        ("Audio (copied)", _fmt_audio(src.get("audio") or []), _fmt_audio(out.get("audio") or [])),
    ]
    lines = ["Original vs New:", f"  {'Property':17} {'Original':36} {'New'}"]
    for label, a, b in rows:
        lines.append(f"  {label:17} {a:36} {b}")
    return "\n".join(lines)
