"""Editable timeline export, so the cut can be finished in a normal editor.

CMX3600 EDL: the oldest, plainest timeline format. DaVinci Resolve
(File > Import > Timeline), Premiere Pro (File > Import) and Final Cut (via
tools) read it. Clips are named by file so the editor can relink the media.
"""

from __future__ import annotations

from pathlib import Path

from .cut import Clip


def _tc(seconds: float, fps: int) -> str:
    f = int(round(seconds * fps))
    hh, f = divmod(f, 3600 * fps)
    mm, f = divmod(f, 60 * fps)
    ss, ff = divmod(f, fps)
    return f"{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"


def write_edl(path: Path, title: str, sources: list[Path], clips: list[Clip], script: list[str], fps: float) -> None:
    rate = max(1, int(round(fps)))  # EDL counts whole frames (non-drop-frame)
    rows = [f"TITLE: {title}", "FCM: NON-DROP FRAME", ""]
    rec = 3600.0  # timelines conventionally start at 01:00:00:00
    ev = 0
    prev_body = 0.0
    for idx, c in enumerate(clips):
        body = max(1.0 / rate, c.end - c.start)
        name = sources[c.source].name
        reel = f"AX{c.source + 1:<6}"[:8]
        edit_type = "C        "
        if idx > 0 and c.transition and c.transition != "cut" and c.tdur > 0:
            tf = min(max(1, int(round(prev_body * rate // 2))), max(1, int(round(body * rate // 2))), max(1, int(round(c.tdur * rate))))
            if tf > 0:
                rec = max(3600.0, rec - tf / rate)
                edit_type = f"D    {tf:03d} "
        ev += 1
        rows.append(
            f"{ev:03d}  {reel:<8} AA/V  {edit_type}"
            f"{_tc(c.start, rate)} {_tc(c.end, rate)} {_tc(rec, rate)} {_tc(rec + body, rate)}"
        )
        rows.append(f"* FROM CLIP NAME: {name}")
        rows.append(f"* LINE {c.line + 1}: {script[c.line]}")
        if idx > 0 and c.transition and c.transition != "cut" and c.tdur > 0:
            rows.append(f"* TRANSITION IN: {c.transition} {c.tdur:g}s")
        rows.append("")
        rec += body
        if c.hold > 0:
            ev += 1
            freeze_in = max(0.0, c.end - 1.0 / rate)
            rows.append(
                f"{ev:03d}  {reel:<8} V     C        "
                f"{_tc(freeze_in, rate)} {_tc(c.end, rate)} {_tc(rec, rate)} {_tc(rec + c.hold, rate)}"
            )
            rows.append(f"M2   {reel:<8} 000.0        {_tc(freeze_in, rate)}")
            rows.append(f"* FROM CLIP NAME: {name}")
            rows.append(f"* HOLD FREEZE: {c.hold:.2f}s")
            rows.append("")
            rec += c.hold
        prev_body = body
    path.write_text("\n".join(rows), encoding="utf-8")
