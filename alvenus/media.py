"""Thin helpers around FFmpeg, which the user installs and we run as a separate program."""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import numpy as np


def need_ffmpeg() -> None:
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            raise SystemExit(f"{tool} not found. Please install FFmpeg (https://ffmpeg.org/download.html).")


DRAFT = False  # set by draft.enable(): every encode at the quickest settings
HW_MODE = "auto"  # "auto" or "off"
HW_ENCODERS = ("h264_videotoolbox", "h264_nvenc", "h264_qsv", "h264_vaapi")
_HW_LOCK = threading.Lock()
_HW_PROBED = False
_HW_CACHED: str | None = None
_HW_UNAVAILABLE: set[str] = set()


def set_hw(mode: str) -> str:
    global HW_MODE
    val = str(mode or "auto").strip().lower()
    if val not in ("auto", "off"):
        raise SystemExit(f"--hw {mode!r}: choose auto or off")
    HW_MODE = val
    return HW_MODE


def _hw_order() -> tuple[str, ...]:
    if sys.platform == "darwin":
        return ("h264_videotoolbox", "h264_nvenc", "h264_qsv", "h264_vaapi")
    return ("h264_nvenc", "h264_qsv", "h264_vaapi", "h264_videotoolbox")


def _vaapi_device() -> str | None:
    dri = Path("/dev/dri")
    if not dri.exists():
        return None
    renders = sorted(dri.glob("renderD*"))
    return str(renders[0]) if renders else None


def _probe_hw_candidate(enc: str) -> bool:
    if enc == "h264_vaapi":
        dev = _vaapi_device()
        if not dev:
            return False
        cmd = [
            "ffmpeg", "-nostdin", "-v", "error", "-vaapi_device", dev,
            "-f", "lavfi", "-i", "color=c=black:s=128x128:r=1:d=0.05",
            "-vf", "format=nv12,hwupload", "-frames:v", "1", "-c:v", "h264_vaapi", "-f", "null", "-",
        ]
    else:
        cmd = [
            "ffmpeg", "-nostdin", "-v", "error",
            "-f", "lavfi", "-i", "color=c=black:s=128x128:r=1:d=0.05",
            "-frames:v", "1", "-c:v", enc, "-pix_fmt", "yuv420p", "-f", "null", "-",
        ]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=8)
        return proc.returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def detect_hw_encoder(force_refresh: bool = False) -> str | None:
    """Return the fastest working H.264 hardware encoder on this computer, or None."""
    global _HW_PROBED, _HW_CACHED
    with _HW_LOCK:
        if _HW_PROBED and not force_refresh and (_HW_CACHED is None or _HW_CACHED not in _HW_UNAVAILABLE):
            return _HW_CACHED
        _HW_PROBED = True
        _HW_CACHED = None
        if not shutil.which("ffmpeg"):
            return None
        try:
            enc_out = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True, timeout=5).stdout
        except (OSError, subprocess.SubprocessError):
            return None
        for cand in _hw_order():
            if cand in _HW_UNAVAILABLE or cand not in enc_out:
                continue
            if _probe_hw_candidate(cand):
                _HW_CACHED = cand
                return cand
        return None


def hw_encoder() -> str | None:
    if HW_MODE == "off":
        return None
    return detect_hw_encoder()


def _find_hw_in_args(args: list[str]) -> str | None:
    for i, tok in enumerate(args[:-1]):
        if tok in ("-c:v", "-vcodec") and args[i + 1] in HW_ENCODERS:
            return args[i + 1]
    return None


def _fallback_libx264(args: list[str]) -> list[str] | None:
    """Rewrite a failed hardware-encode command into a clean libx264 command."""
    enc = _find_hw_in_args(args)
    if enc is None:
        return None
    skip_pair = {"-vaapi_device", "-init_hw_device", "-filter_hw_device", "-q:v", "-cq", "-rc", "-global_quality", "-qp"}
    out: list[str] = []
    i = 0
    saw_preset = False
    saw_crf = False
    saw_pix = False
    while i < len(args):
        tok = args[i]
        if tok in skip_pair and i + 1 < len(args):
            i += 2
            continue
        if tok in ("-c:v", "-vcodec") and i + 1 < len(args) and args[i + 1] == enc:
            out += ["-c:v", "libx264"]
            i += 2
            continue
        if tok == "-preset" and i + 1 < len(args):
            val = "veryfast" if DRAFT else "medium"
            out += ["-preset", val]
            saw_preset = True
            i += 2
            continue
        if tok == "-crf" and i + 1 < len(args):
            saw_crf = True
        if tok == "-pix_fmt" and i + 1 < len(args):
            out += ["-pix_fmt", "yuv420p"]
            saw_pix = True
            i += 2
            continue
        if tok in ("-vf", "-filter_complex") and i + 1 < len(args):
            flt = args[i + 1].replace(",format=nv12,hwupload", "").replace("format=nv12,hwupload,", "").replace("format=nv12,hwupload", "null")
            out += [tok, flt]
            i += 2
            continue
        out.append(tok)
        i += 1
    # Ensure preset, crf and yuv420p sit before the output path
    inject: list[str] = []
    if not saw_preset:
        inject += ["-preset", "veryfast" if DRAFT else "medium"]
    if not saw_crf:
        inject += ["-crf", "20"]
    if not saw_pix:
        inject += ["-pix_fmt", "yuv420p"]
    if inject and len(out) >= 2:
        idx = out.index("libx264") + 1
        out = out[:idx] + inject + out[idx:]
    return out


def _prepare_vaapi(args: list[str]) -> list[str]:
    if _find_hw_in_args(args) != "h264_vaapi" or "-vaapi_device" in args:
        return args
    dev = _vaapi_device()
    if not dev:
        return args
    out = [args[0], "-vaapi_device", dev, *args[1:]]
    for i in range(len(out) - 1):
        if out[i] == "-vf" and "hwupload" not in out[i + 1]:
            out[i + 1] = out[i + 1] + ",format=nv12,hwupload"
            return out
    return out


def run(args: list[str]) -> subprocess.CompletedProcess:
    if DRAFT and args and args[0] == "ffmpeg":
        from .draft import fast_args

        args = fast_args(args)
    run_args = _prepare_vaapi(args) if args and args[0] == "ffmpeg" else args
    proc = subprocess.run(run_args, capture_output=True, text=True)
    if proc.returncode != 0 and args and args[0] == "ffmpeg":
        used_hw = _find_hw_in_args(args)
        fb = _fallback_libx264(args)
        if fb is not None:
            if used_hw:
                with _HW_LOCK:
                    _HW_UNAVAILABLE.add(used_hw)
            if DRAFT:
                from .draft import fast_args

                fb = fast_args(fb)
            proc = subprocess.run(fb, capture_output=True, text=True)
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-15:])
        raise RuntimeError(f"command failed: {' '.join(args[:6])} ...\n{tail}")
    return proc


def is_4k(w: int, h: int) -> bool:
    """A frame of true 4K size (3840 x 2160, 2160 x 3840, or a square or feed shape of that scale)."""
    return min(w, h) >= 2000


def hw_encode_args(encoder: str, w: int, h: int, crf: int = 20, intermediate: bool = False) -> list[str]:
    """Encoder flags for a hardware H.264 encoder, keeping 1080p/4K bitrate budgets intact."""
    uhd = is_4k(w, h)
    target_crf = max(14, crf - 3) if (uhd and not intermediate) else crf
    maxrate, bufsize = ("45M", "90M") if uhd else ("14M", "28M")
    rate_flags = [] if intermediate else ["-maxrate", maxrate, "-bufsize", bufsize]
    if encoder == "h264_videotoolbox":
        q = 75 if intermediate else (72 if uhd else 65)
        extra = ["-profile:v", "high", "-level:v", "5.1"] if (uhd and not intermediate) else []
        return ["-c:v", encoder, "-q:v", str(q), *rate_flags, *extra, "-pix_fmt", "yuv420p"]
    if encoder == "h264_nvenc":
        preset = "p2" if intermediate else ("p5" if uhd else "p4")
        extra = ["-profile:v", "high", "-level:v", "5.1"] if (uhd and not intermediate) else []
        return ["-c:v", encoder, "-preset", preset, "-rc", "vbr", "-cq", str(target_crf), *rate_flags, *extra, "-pix_fmt", "yuv420p"]
    if encoder == "h264_qsv":
        preset = "veryfast" if intermediate else ("slower" if uhd else "medium")
        return ["-c:v", encoder, "-preset", preset, "-global_quality", str(target_crf), *rate_flags, "-pix_fmt", "nv12"]
    if encoder == "h264_vaapi":
        return ["-c:v", encoder, "-qp", str(target_crf), *rate_flags]
    return deliver(w, h, crf, hw="off")


def deliver(w: int, h: int, crf: int = 20, hw: str | None = None) -> list[str]:
    """H.264 settings for a finished video (hardware encoder when `--hw auto` finds one, else libx264).
    At 1080p: what platforms ask for. At 4K: finer detail with room for four times the pixels."""
    enc = None if hw == "off" else (hw if hw and hw != "auto" else hw_encoder())
    if enc and enc in HW_ENCODERS:
        # Avoid VAAPI on complex filter_complex outputs unless explicitly requested without filter_complex rewriting
        if enc != "h264_vaapi":
            return hw_encode_args(enc, w, h, crf=crf, intermediate=False)
    if is_4k(w, h):
        return ["-c:v", "libx264", "-preset", "slow", "-crf", str(max(14, crf - 3)), "-maxrate", "45M", "-bufsize", "90M",
                "-profile:v", "high", "-level:v", "5.1", "-pix_fmt", "yuv420p"]
    return ["-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-maxrate", "14M", "-bufsize", "28M", "-pix_fmt", "yuv420p"]


def intermediate_encode(w: int = 1920, h: int = 1080, crf: int = 14) -> list[str]:
    """Fast high-quality intermediate encode for individual scenes and clips."""
    enc = hw_encoder()
    if enc and enc in HW_ENCODERS and enc != "h264_vaapi":
        return hw_encode_args(enc, w, h, crf=crf, intermediate=True)
    return ["-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf), "-pix_fmt", "yuv420p"]


def scene_workers(n_tasks: int, w: int = 1920, h: int = 1080) -> int:
    """Choose worker count for parallel scene/clip rendering."""
    n = max(1, int(n_tasks))
    env = os.environ.get("VENUS_WORKERS")
    if env:
        try:
            v = int(env)
            if v >= 1:
                return min(n, v)
        except ValueError:
            pass
    cpus = os.cpu_count() or 2
    cap = max(1, min(4, cpus // 2)) if is_4k(w, h) else (1 if cpus <= 1 else max(2, min(8, cpus - 1)))
    return max(1, min(n, cap))


def load_audio(path: str | Path, sr: int = 16000, start: float | None = None, end: float | None = None) -> np.ndarray:
    """Decode any audio/video file to mono float32 at `sr` Hz (only start..end, if given)."""
    rng = (["-ss", f"{start:.3f}"] if start is not None else []) + (["-to", f"{end:.3f}"] if end is not None else [])
    proc = subprocess.run(
        ["ffmpeg", "-nostdin", "-v", "error", *rng, "-i", str(path), "-vn", "-ac", "1", "-ar", str(sr), "-f", "f32le", "-"],
        capture_output=True,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.decode(errors="replace")[-800:])
    return np.frombuffer(proc.stdout, dtype=np.float32).copy()


def duration(path: str | Path) -> float:
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)]).stdout
    return float(out.strip())


def probe_streams(path: str | Path) -> dict:
    """Probe duration, dimensions, fps, and video/audio presence in one ffprobe call."""
    p = Path(path)
    ext = p.suffix.lower()
    is_img = ext in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff")
    is_aud = ext in (".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg")
    fallback = {
        "duration": 0.0,
        "width": None,
        "height": None,
        "has_video": not is_aud,
        "has_audio": not is_img,
        "sample_rate": 48000,
        "channels": 2,
        "fps": 30.0,
    }
    if not p.exists() or not shutil.which("ffprobe"):
        return fallback
    try:
        out = run([
            "ffprobe", "-v", "error", "-show_entries",
            "stream=codec_type,width,height,r_frame_rate,sample_rate,channels:stream_side_data=rotation:stream_tags=rotate:format=duration",
            "-of", "json", str(p),
        ]).stdout
        data = json.loads(out)
    except Exception:
        return fallback
    streams = data.get("streams") or []
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    a = next((s for s in streams if s.get("codec_type") == "audio"), None)
    try:
        dur = float((data.get("format") or {}).get("duration") or 0.0)
    except (TypeError, ValueError):
        dur = 0.0
    w = h = None
    fps = 30.0
    if v:
        try:
            w, h = int(v["width"]), int(v["height"])
        except (KeyError, TypeError, ValueError):
            w = h = None
        turn = (v.get("tags") or {}).get("rotate")
        for sd in v.get("side_data_list") or []:
            if "rotation" in sd:
                turn = sd["rotation"]
        if w and h and turn is not None and round(abs(float(turn))) % 180 == 90:
            w, h = h, w
        rate_str = str(v.get("r_frame_rate") or "").split(",")[0].split()[0]
        if "/" in rate_str:
            num, den = rate_str.split("/")[:2]
            if float(den or 0):
                fps = float(num) / float(den)
    sr = 48000
    ch = 2
    if a:
        try:
            sr = int(a.get("sample_rate") or 48000)
        except (TypeError, ValueError):
            sr = 48000
        try:
            ch = int(a.get("channels") or 2)
        except (TypeError, ValueError):
            ch = 2
    return {
        "duration": dur,
        "width": w,
        "height": h,
        "has_video": v is not None,
        "has_audio": a is not None,
        "sample_rate": sr,
        "channels": ch,
        "fps": fps,
    }


def has_video(path: str | Path) -> bool:
    out = run(["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", "stream=index", "-of", "csv=p=0", str(path)]).stdout
    return bool(out.strip())


def video_size(path: str | Path) -> tuple[int, int] | None:
    """The picture's size as it is shown: phones store upright video sideways
    with a note to turn it, so a turned picture swaps width and height."""
    import json

    out = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
               "stream=width,height:stream_side_data=rotation:stream_tags=rotate", "-of", "json", str(path)]).stdout
    try:
        st = json.loads(out)["streams"][0]
    except (ValueError, KeyError, IndexError):
        return None
    w, h = int(st["width"]), int(st["height"])
    turn = st.get("tags", {}).get("rotate")
    for sd in st.get("side_data_list", []) or []:
        if "rotation" in sd:
            turn = sd["rotation"]
    if turn is not None and round(abs(float(turn))) % 180 == 90:
        w, h = h, w
    return w, h


def below_frame(paths, w: int, h: int) -> list[str]:
    """The pictures and clips that are smaller than the frame they fill, so they are
    enlarged to fit it (in a 4K video, footage shot in 1080p). Venus can't add detail
    the camera didn't record; this says which files those are."""
    out, seen = [], set()
    for p in paths:
        if not p or str(p) in seen or str(p).startswith(("icon:", "scene:")) or not Path(p).is_file():
            continue
        seen.add(str(p))
        try:
            if Path(p).suffix.lower() in (".png", ".jpg", ".jpeg", ".webp", ".bmp", ".tif", ".tiff"):
                from PIL import Image

                with Image.open(p) as im:
                    sw, sh = im.size
            else:
                sw, sh = video_size(p) or (0, 0)
        except Exception:
            continue
        if sw and sh and max(w / sw, h / sh) > 1.15:
            out.append(f"{Path(p).name} ({sw}x{sh})")
    return out


def frame_rate(path: str | Path, default: float = 30.0) -> float:
    out = run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=r_frame_rate", "-of", "csv=p=0", str(path)]).stdout.strip()
    out = out.split(",")[0].split()[0] if out else out  # some phone files add an empty field
    if not out or "/" not in out:
        return default
    n, d = out.split("/")[:2]
    return float(n) / float(d) if float(d) else default


def speech_regions(
    path: str | Path, noise_db: float = -35.0, min_silence: float = 0.35, start: float | None = None, end: float | None = None
) -> list[tuple[float, float]]:
    """Find stretches of sound between silences using FFmpeg's silencedetect.
    With start/end, only that part of the file is read; times stay absolute."""
    rng = []
    if start is not None:
        rng += ["-ss", f"{start:.3f}"]
    if end is not None:
        rng += ["-to", f"{end:.3f}"]
    total = (end if end is not None else duration(path)) - (start or 0.0)
    err = run(
        ["ffmpeg", "-nostdin", *rng, "-i", str(path), "-vn", "-af", f"silencedetect=noise={noise_db}dB:d={min_silence}", "-f", "null", "-"]
    ).stderr
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", err)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", err)]
    regions: list[tuple[float, float]] = []
    cursor = 0.0
    for i, s in enumerate(starts):
        if s - cursor > 0.05:
            regions.append((cursor, s))
        cursor = ends[i] if i < len(ends) else total
    if total - cursor > 0.05:
        regions.append((cursor, total))
    off = start or 0.0
    return [(a + off, b + off) for a, b in regions]


def first_cut(path: str | Path, start: float, within: float = 0.35) -> float | None:
    """Seconds after `start` where the picture cuts to a new shot, if it does so
    within `within` seconds (a stray frame of the shot before); else None."""
    import numpy as np

    from .motion import _still, frames_of

    if _still(str(path)):
        return None
    try:
        fr = [f.astype(np.float32).mean(axis=2) for f in frames_of(str(path), 64, 36, 30, max(0.0, start), within + 0.2)]
    except (OSError, ValueError, RuntimeError):
        return None
    if len(fr) < 3:
        return None
    jumps = [float(np.abs(b - a).mean()) for a, b in zip(fr, fr[1:])]
    k = int(np.argmax(jumps[: max(1, int(round(within * 30)))]))
    rest = sorted(jumps[:k] + jumps[k + 1:])
    calm = rest[len(rest) // 2] if rest else 0.0
    if jumps[k] > 18 and jumps[k] > 4 * calm + 4:  # one big change among small ones: a cut
        return (k + 1) / 30
    return None
