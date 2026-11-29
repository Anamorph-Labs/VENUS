"""A stand-in AI chat that looks like a real one.

When a how-to needs to show "ask your AI" and there is no recording of the
creator's own assistant, a plain card with words on it does not read as a chat.
A scene with `"chat": {"ask": "...", "reply": "..."}` draws one the viewer
recognises at once: a window with a title bar, the conversation area, a message
box at the bottom with a send button, the question typed into the box and sent
(it rises into a bubble on the right), three dots pulsing while the reply is
coming, and the reply appearing word by word on the left.

It is drawn by Venus in the video's own colours (light by default; `"dark":
true` for a dark window) and never imitates a real product's look or name: the
title is `"app"` (default "Your AI"). Use the creator's own screen recording
instead whenever they have one."""

from __future__ import annotations

import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .style import FONTS

LIGHT = {"page": (238, 234, 226), "win": (252, 250, 246), "bar": (240, 236, 229), "line": (222, 216, 206),
         "ink": (32, 30, 34), "soft": (124, 118, 110), "user": (31, 58, 110), "user_ink": (250, 248, 244),
         "reply": (244, 240, 233)}
DARK = {"page": (22, 22, 24), "win": (34, 34, 38), "bar": (44, 44, 48), "line": (60, 60, 66),
        "ink": (236, 233, 226), "soft": (150, 146, 140), "user": (68, 100, 170), "user_ink": (250, 248, 244),
        "reply": (48, 48, 54)}


def is_chat(sc: dict) -> bool:
    return isinstance(sc.get("chat"), dict) and bool(sc["chat"].get("ask"))


def _font(size: float, bold: bool = False):
    for name in (("Inter-SemiBold.otf", "Inter-ExtraBold.otf") if bold else ("Inter-Regular.otf", "Inter-SemiBold.otf")):
        p = FONTS / name
        if p.exists():
            return ImageFont.truetype(str(p), max(8, round(size)))
    return ImageFont.load_default()


def _wrap(draw, text: str, font, width: float) -> list[str]:
    lines, cur = [], ""
    for word in text.split():
        t = f"{cur} {word}".strip()
        if cur and draw.textlength(t, font=font) > width:
            lines.append(cur)
            cur = word
        else:
            cur = t
    if cur:
        lines.append(cur)
    return lines or [""]


def timeline(ask: str, reply: str, d: float) -> dict:
    """When each thing happens (seconds into the scene): typing, send, dots, reply words."""
    n_ask, n_rep = len(ask), max(1, len(reply.split()))
    typing = min(max(0.6, n_ask * 0.035), d * 0.35)
    t_type = 0.35
    t_send = t_type + typing + 0.2
    t_dots = t_send + 0.35
    think = 0.9
    t_reply = t_dots + think
    left = max(0.4, d - t_reply - 0.9)  # the reply finishes with time to read it
    per = min(0.12, left / n_rep)
    return {"type": t_type, "typing": typing, "send": t_send, "dots": t_dots, "reply": t_reply, "per_word": per}


def frame(spec: dict, t: float, d: float, w: int, h: int) -> Image.Image:
    c = DARK if spec.get("dark") else LIGHT
    ask, reply = str(spec.get("ask", "")), str(spec.get("reply", ""))
    tl = timeline(ask, reply, d)
    img = Image.new("RGB", (w, h), c["page"])
    dr = ImageDraw.Draw(img)
    m = min(w, h)
    ww, wh = (w * 0.86, h * 0.72) if h > w else (w * 0.62, h * 0.78)
    x0, y0 = (w - ww) / 2, (h - wh) / 2 + h * 0.035  # a little low, clear of a corner label
    x1, y1 = x0 + ww, y0 + wh
    r = m * 0.022
    sh = m * 0.012
    dr.rounded_rectangle((x0 + sh * 0.3, y0 + sh, x1 + sh * 0.3, y1 + sh), r, fill=tuple(max(0, v - 18) for v in c["page"]))
    dr.rounded_rectangle((x0, y0, x1, y1), r, fill=c["win"], outline=c["line"], width=max(1, round(m * 0.0016)))
    # title bar: three dots and the app's name
    bh = m * 0.06
    dr.rounded_rectangle((x0, y0, x1, y0 + bh), r, fill=c["bar"])
    dr.rectangle((x0, y0 + bh - r, x1, y0 + bh), fill=c["bar"])
    dr.line((x0, y0 + bh, x1, y0 + bh), fill=c["line"], width=max(1, round(m * 0.0016)))
    for k, col in enumerate(((236, 106, 94), (244, 191, 79), (97, 197, 84))):
        cx, cy, rr = x0 + bh * (0.5 + 0.38 * k), y0 + bh / 2, bh * 0.11
        dr.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), fill=col)
    tf = _font(bh * 0.34, True)
    name = str(spec.get("app") or "Your AI")
    dr.text(((x0 + x1) / 2, y0 + bh / 2), name, font=tf, fill=c["soft"], anchor="mm")
    # message box with a send button
    pad = ww * 0.05
    fs = m * 0.036
    f = _font(fs)
    boxh = fs * 2.6
    bx0, by0, bx1, by1 = x0 + pad, y1 - pad * 0.7 - boxh, x1 - pad, y1 - pad * 0.7
    dr.rounded_rectangle((bx0, by0, bx1, by1), boxh / 2, fill=c["win"], outline=c["line"], width=max(1, round(m * 0.002)))
    sr = boxh * 0.36
    scx, scy = bx1 - boxh / 2, (by0 + by1) / 2
    sending = tl["send"] <= t < tl["send"] + 0.25
    typed_all = t >= tl["type"] + tl["typing"]
    dr.ellipse((scx - sr, scy - sr, scx + sr, scy + sr), fill=c["user"] if (typed_all and t < tl["send"] + 0.25) or sending else c["line"])
    a = sr * 0.5
    dr.polygon(((scx, scy - a), (scx + a * 0.8, scy + a * 0.1), (scx - a * 0.8, scy + a * 0.1)), fill=c["user_ink"])
    dr.line((scx, scy - a * 0.2, scx, scy + a), fill=c["user_ink"], width=max(1, round(sr * 0.22)))
    inner = bx1 - bx0 - boxh * 1.4
    if t < tl["send"]:
        q = (t - tl["type"]) / max(0.01, tl["typing"])
        shown = ask[: max(0, min(len(ask), round(len(ask) * q)))]
        if shown:
            line = shown
            while dr.textlength(line, font=f) > inner and len(line) > 1:
                line = line[1:]
            dr.text((bx0 + boxh * 0.45, (by0 + by1) / 2), line, font=f, fill=c["ink"], anchor="lm")
            if int(t * 2.4) % 2 == 0:  # the text cursor
                cx = bx0 + boxh * 0.45 + dr.textlength(line, font=f) + fs * 0.08
                dr.line((cx, (by0 + by1) / 2 - fs * 0.6, cx, (by0 + by1) / 2 + fs * 0.6), fill=c["ink"], width=max(1, round(fs * 0.08)))
        else:
            dr.text((bx0 + boxh * 0.45, (by0 + by1) / 2), "Message", font=f, fill=c["soft"], anchor="lm")
    else:
        dr.text((bx0 + boxh * 0.45, (by0 + by1) / 2), "Message", font=f, fill=c["soft"], anchor="lm")
    # the conversation
    top = y0 + bh + pad * 0.6
    maxw = ww * 0.68
    lead = fs * 1.35
    bp = fs * 0.7
    y = top
    if t >= tl["send"]:
        rise = min(1.0, (t - tl["send"]) / 0.3)
        lines = _wrap(dr, ask, f, maxw - 2 * bp)
        bw = max(dr.textlength(x, font=f) for x in lines) + 2 * bp
        bhh = lead * len(lines) + 2 * bp - (lead - fs)
        off = (1 - rise) * (by0 - y) * 0.4
        ux1 = x1 - pad
        dr.rounded_rectangle((ux1 - bw, y + off, ux1, y + off + bhh), fs * 0.9, fill=c["user"])
        for k, ln in enumerate(lines):
            dr.text((ux1 - bw + bp, y + off + bp + lead * k), ln, font=f, fill=c["user_ink"], anchor="la")
        y += bhh + fs * 1.1
    if tl["dots"] <= t < tl["reply"]:
        rx = x0 + pad
        dr.rounded_rectangle((rx, y, rx + fs * 3.6, y + fs * 2.0), fs * 0.9, fill=c["reply"])
        for k in range(3):
            ph = (t - tl["dots"]) * 6 - k * 0.9
            up = max(0.0, np.sin(ph)) * fs * 0.22
            cx, cy, rr = rx + fs * (0.95 + 0.85 * k), y + fs - up, fs * 0.2
            dr.ellipse((cx - rr, cy - rr, cx + rr, cy + rr), fill=c["soft"])
    elif t >= tl["reply"]:
        words = reply.split()
        n = min(len(words), int((t - tl["reply"]) / tl["per_word"]) + 1)
        lines = _wrap(dr, " ".join(words[:n]), f, maxw - 2 * bp)
        full = _wrap(dr, reply, f, maxw - 2 * bp)
        bw = max(dr.textlength(x, font=f) for x in full) + 2 * bp
        bhh = lead * len(lines) + 2 * bp - (lead - fs)
        rx = x0 + pad
        dr.rounded_rectangle((rx, y, rx + bw, y + bhh), fs * 0.9, fill=c["reply"])
        for k, ln in enumerate(lines):
            dr.text((rx + bp, y + bp + lead * k), ln, font=f, fill=c["ink"], anchor="la")
    return img


def chat_scene(sc: dict, d: float, w: int, h: int, fps: float, out: Path) -> None:
    spec = sc["chat"]
    enc = subprocess.Popen(["ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}",
                            "-r", f"{fps:g}", "-i", "-", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "16",
                            "-pix_fmt", "yuv420p", str(out)], stdin=subprocess.PIPE)
    try:
        for k in range(max(1, round(d * fps))):
            enc.stdin.write(frame(spec, k / fps, d, w, h).tobytes())
    finally:
        enc.stdin.close()
        enc.wait()
    if enc.returncode:
        raise RuntimeError(f"could not draw the chat scene ({out.name})")


def parts_missing(spec: dict) -> list[str]:
    """What a chat stand-in still needs to read as a chat."""
    miss = []
    if not str(spec.get("ask", "")).strip():
        miss.append("the question typed into the box (\"ask\")")
    if not str(spec.get("reply", "")).strip():
        miss.append("the reply (\"reply\")")
    return miss
