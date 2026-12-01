"""Thin helpers around FFmpeg, which the user installs and we run as a separate program."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

import numpy as np


def need_ffmpeg() -> None:
    for tool in ("ffmpeg", "ffprobe"):
        if not shutil.which(tool):
            raise SystemExit(f"{tool} not found. Please install FFmpeg (https://ffmpeg.org/download.html).")


DRAFT = False  # set by draft.enable(): every encode at the quickest settings


def run(args: list[str]) -> subprocess.CompletedProcess:
    if DRAFT and args and args[0] == "ffmpeg":
        from .draft import fast_args

        args = fast_args(args)
    proc = subprocess.run(args, capture_output=True, text=True)
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-15:])
        raise RuntimeError(f"command failed: {' '.join(args[:6])} ...\n{tail}")
    return proc


def is_4k(w: int, h: int) -> bool:
    """A frame of true 4K size (3840 x 2160, 2160 x 3840, or a square or feed shape of that scale)."""
    return min(w, h) >= 2000


def deliver(w: int, h: int, crf: int = 20) -> list[str]:
    """x264 settings for a finished video. At 1080p: what the platforms ask for, no more.
    At 4K: a slower, finer encode with room for four times the detail (a 1080p
    bitrate would smear it back into mush); still within what YouTube asks for 4K."""
    if is_4k(w, h):
        return ["-c:v", "libx264", "-preset", "slow", "-crf", str(max(14, crf - 3)), "-maxrate", "45M", "-bufsize", "90M",
                "-profile:v", "high", "-level:v", "5.1", "-pix_fmt", "yuv420p"]
    return ["-c:v", "libx264", "-preset", "medium", "-crf", str(crf), "-maxrate", "14M", "-bufsize", "28M", "-pix_fmt", "yuv420p"]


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
