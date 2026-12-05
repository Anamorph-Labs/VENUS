"""2x SSAA code scenes with syntax highlighting, focus/diff/type/reveal modes, chrome and themes."""

from __future__ import annotations

import re
from pathlib import Path

import numpy as np
from PIL import Image

from . import easing, layout, motion

VERSION = 1
MODES: tuple[str, ...] = ("reveal", "type", "focus", "diff")
THEMES: tuple[str, ...] = ("dark", "light", "midnight", "paper")
CHROMES: tuple[str, ...] = ("window", "terminal", "minimal", "none")

_THEME_PALETTES: dict[str, dict[str, tuple[int, int, int]]] = {
    "dark": {
        "outer": (16, 18, 24),
        "card": (25, 28, 36),
        "chrome": (34, 38, 48),
        "border": (54, 60, 74),
        "text": (232, 236, 244),
        "muted": (122, 130, 148),
        "keyword": (198, 120, 221),
        "string": (152, 195, 121),
        "number": (209, 154, 102),
        "comment": (106, 115, 130),
        "func": (97, 175, 239),
        "added": (54, 165, 102),
        "removed": (224, 92, 92),
    },
    "midnight": {
        "outer": (9, 12, 22),
        "card": (15, 20, 36),
        "chrome": (22, 29, 52),
        "border": (44, 58, 92),
        "text": (226, 232, 248),
        "muted": (110, 124, 160),
        "keyword": (147, 180, 255),
        "string": (120, 220, 180),
        "number": (255, 188, 110),
        "comment": (95, 108, 142),
        "func": (112, 214, 255),
        "added": (56, 189, 125),
        "removed": (244, 96, 108),
    },
    "light": {
        "outer": (236, 238, 242),
        "card": (252, 252, 254),
        "chrome": (240, 242, 246),
        "border": (208, 212, 222),
        "text": (32, 36, 44),
        "muted": (132, 138, 152),
        "keyword": (155, 45, 175),
        "string": (45, 135, 65),
        "number": (185, 95, 20),
        "comment": (140, 146, 158),
        "func": (24, 108, 205),
        "added": (34, 145, 82),
        "removed": (205, 58, 65),
    },
    "paper": {
        "outer": (244, 241, 234),
        "card": (251, 249, 244),
        "chrome": (236, 231, 221),
        "border": (212, 205, 192),
        "text": (27, 27, 31),
        "muted": (126, 120, 112),
        "keyword": (142, 42, 92),
        "string": (44, 118, 72),
        "number": (175, 85, 24),
        "comment": (142, 136, 126),
        "func": (36, 86, 156),
        "added": (36, 132, 76),
        "removed": (196, 54, 54),
    },
}

_KEYWORDS: dict[str, set[str]] = {
    "python": {
        "def", "class", "return", "if", "elif", "else", "for", "while", "in", "not", "and", "or",
        "import", "from", "as", "with", "try", "except", "finally", "raise", "pass", "break",
        "continue", "lambda", "yield", "async", "await", "True", "False", "None", "is",
    },
    "js": {
        "function", "const", "let", "var", "return", "if", "else", "for", "while", "of", "in",
        "import", "export", "from", "default", "class", "new", "async", "await", "try", "catch",
        "true", "false", "null", "undefined", "type", "interface", "throw",
    },
    "go": {
        "func", "package", "import", "return", "if", "else", "for", "range", "type", "struct",
        "interface", "var", "const", "defer", "go", "select", "case", "switch", "true", "false", "nil",
    },
    "rust": {
        "fn", "let", "mut", "pub", "use", "mod", "struct", "enum", "impl", "trait", "for", "in",
        "if", "else", "match", "return", "async", "await", "true", "false", "Some", "None",
    },
    "sql": {
        "SELECT", "FROM", "WHERE", "JOIN", "LEFT", "INNER", "ON", "GROUP", "BY", "ORDER", "LIMIT",
        "INSERT", "INTO", "VALUES", "UPDATE", "SET", "DELETE", "AS", "AND", "OR", "NOT", "NULL",
        "select", "from", "where", "join", "on", "group", "by", "order", "limit", "as", "and", "or",
    },
    "bash": {
        "if", "then", "else", "fi", "for", "do", "done", "case", "esac", "in", "echo", "export",
        "local", "return", "exit", "true", "false",
    },
}
_KEYWORDS["javascript"] = _KEYWORDS["js"]
_KEYWORDS["typescript"] = _KEYWORDS["js"]
_KEYWORDS["ts"] = _KEYWORDS["js"]
_KEYWORDS["sh"] = _KEYWORDS["bash"]

_TOK_RE = re.compile(
    r"(?P<comment>#.*|//.*|--\s.*)"
    r"|(?P<string>\"(?:\\.|[^\"\\])*\"|'(?:\\.|[^'\\])*'|`(?:\\.|[^`\\])*`)"
    r"|(?P<number>\b\d+(?:\.\d+)?\b)"
    r"|(?P<call>\b[A-Za-z_]\w*(?=\s*\())"
    r"|(?P<word>\b[A-Za-z_]\w*\b)"
    r"|(?P<other>[^\w\s]+|\s+)"
)


def _infer_lang(sc: dict) -> str:
    raw = str(sc.get("language") or sc.get("lang") or "").strip().lower()
    if raw:
        return raw
    fn = str(sc.get("filename") or sc.get("title") or "").lower()
    for ext, lang in ((".py", "python"), (".ts", "ts"), (".js", "js"), (".go", "go"),
                      (".rs", "rust"), (".sql", "sql"), (".sh", "bash"), (".json", "json")):
        if fn.endswith(ext):
            return lang
    return "python"


def _lines_of(sc: dict) -> list[str]:
    raw = sc.get("code")
    if isinstance(raw, list):
        return [str(x) for x in raw]
    return str(raw or "").splitlines()


def _tokenize_line(line: str, lang: str, pal: dict[str, tuple[int, int, int]]) -> list[tuple[str, tuple[int, int, int]]]:
    kws = _KEYWORDS.get(lang, _KEYWORDS["python"])
    spans: list[tuple[str, tuple[int, int, int]]] = []
    for m in _TOK_RE.finditer(line):
        kind = m.lastgroup
        tok = m.group()
        if kind == "comment":
            col = pal["comment"]
        elif kind == "string":
            col = pal["string"]
        elif kind == "number":
            col = pal["number"]
        elif kind == "call":
            col = pal["keyword"] if tok in kws else pal["func"]
        elif kind == "word":
            col = pal["keyword"] if tok in kws else pal["text"]
        else:
            col = pal["text"]
        spans.append((tok, col))
    return spans or [(line, pal["text"])]


def _expand_line_set(spec) -> set[int]:
    out: set[int] = set()
    if not spec:
        return out
    items = spec if isinstance(spec, (list, tuple)) else [spec]
    for it in items:
        if isinstance(it, int):
            out.add(it)
        elif isinstance(it, (list, tuple)) and len(it) == 2:
            a, b = int(it[0]), int(it[1])
            out.update(range(min(a, b), max(a, b) + 1))
        elif isinstance(it, str) and "-" in it:
            p0, _, p1 = it.partition("-")
            if p0.strip().isdigit() and p1.strip().isdigit():
                out.update(range(int(p0), int(p1) + 1))
        elif isinstance(it, str) and it.strip().isdigit():
            out.add(int(it.strip()))
    return out


def code_frame(
    sc: dict,
    t: float,
    d: float,
    w: int,
    h: int,
    accent: str = "#FFD23F",
    fonts: dict | None = None,
    scale: int | None = None,
) -> Image.Image:
    lines = _lines_of(sc)
    if not lines:
        raise ValueError("code scene requires non-empty 'code'")
    mode = str(sc.get("mode") or "reveal").strip().lower()
    if mode not in MODES:
        raise ValueError(f"unknown code mode {mode!r}; choose from {', '.join(MODES)}")
    theme = str(sc.get("theme") or "dark").strip().lower()
    if theme not in THEMES:
        raise ValueError(f"unknown code theme {theme!r}; choose from {', '.join(THEMES)}")
    chrome = str(sc.get("chrome") or "window").strip().lower()
    if chrome not in CHROMES:
        raise ValueError(f"unknown code chrome {chrome!r}; choose from {', '.join(CHROMES)}")

    pal = _THEME_PALETTES[theme]
    acc_rgb = layout.parse_hex(accent, (255, 210, 63))
    lang = _infer_lang(sc)
    show_nums = bool(sc.get("line_numbers", True))
    ez = sc.get("easing") or sc.get("_easing") or "snappy"

    c = layout.Canvas(w, h, bg=pal["outer"], scale=scale, fonts=fonts)
    m = min(w, h)
    pad_x = w * 0.08
    pad_y = h * 0.09
    win = layout.Box(pad_x, pad_y, w - 2 * pad_x, h - 2 * pad_y)

    if chrome != "none":
        rad = max(10.0, m * 0.018)
        c.rounded_rect(win, rad, fill=pal["card"] + (255,), outline=pal["border"] + (230,), width=1.5)
    body = win.inset(m * 0.025)

    # Header bar for chrome ("window", "terminal", "minimal")
    header_h = 0.0
    title = str(sc.get("filename") or sc.get("title") or (f"{lang}" if chrome == "minimal" else ""))
    if chrome in ("window", "terminal"):
        header_h = max(32.0, m * 0.055)
        bar = layout.Box(win.x, win.y, win.w, header_h)
        c.rounded_rect(bar, max(10.0, m * 0.018), fill=pal["chrome"] + (255,))
        c.rect((bar.x, bar.y + header_h * 0.5, bar.right, bar.bottom), fill=pal["chrome"] + (255,))
        c.line([(bar.x, bar.bottom), (bar.right, bar.bottom)], fill=pal["border"] + (180,), width=1.0)
        if chrome == "window":
            dot_r = max(4.5, header_h * 0.14)
            for di, dc in enumerate(((255, 95, 86), (255, 189, 46), (39, 201, 63))):
                dx = bar.x + m * 0.026 + di * dot_r * 3.1
                dy = bar.y + header_h * 0.5
                c.ellipse((dx - dot_r, dy - dot_r, dx + dot_r, dy + dot_r), fill=dc + (255,))
        else:
            c.text((bar.x + m * 0.025, bar.y + header_h * 0.5), "$_", "mono", max(12.0, header_h * 0.42), acc_rgb + (255,), anchor="lm")
        if title:
            c.text((bar.center[0], bar.y + header_h * 0.5), title, "mono", max(11.0, header_h * 0.36), pal["muted"] + (255,), anchor="mm")
        body = layout.Box(win.x + m * 0.03, bar.bottom + m * 0.025, win.w - m * 0.06, win.bottom - bar.bottom - m * 0.05)
    elif chrome == "minimal" and title:
        header_h = max(24.0, m * 0.04)
        c.text((body.x, body.y), title, "mono", max(11.0, header_h * 0.55), pal["muted"] + (235,), anchor="la")
        body = layout.Box(body.x, body.y + header_h, body.w, body.h - header_h)

    # Determine timed step focus + caption if `steps` are provided
    steps = [st for st in (sc.get("steps") or []) if isinstance(st, dict)]
    active_focus = _expand_line_set(sc.get("focus") or sc.get("highlight"))
    step_caption = str(sc.get("caption") or "")
    if steps:
        chosen = steps[0]
        for idx, st in enumerate(steps):
            at = float(st["at"]) if "at" in st else (d * idx / max(1, len(steps)))
            if t >= at - 1e-6:
                chosen = st
        if chosen.get("focus") or chosen.get("highlight"):
            active_focus = _expand_line_set(chosen.get("focus") or chosen.get("highlight"))
        if chosen.get("caption") or chosen.get("note"):
            step_caption = str(chosen.get("caption") or chosen.get("note"))

    if step_caption:
        cap_h = max(28.0, m * 0.055)
        cap_y = body.bottom - cap_h
        c.rounded_rect((body.x, cap_y, body.right, body.bottom), cap_h * 0.28, fill=acc_rgb + (32,), outline=acc_rgb + (180,), width=1.2)
        c.text((body.x + m * 0.02, cap_y + cap_h * 0.5), step_caption, "body", max(11.0, m * 0.024), pal["text"] + (255,), anchor="lm")
        body = layout.Box(body.x, body.y, body.w, max(40.0, body.h - cap_h - m * 0.015))

    n_lines = len(lines)
    max_line_len = max((len(ln) for ln in lines), default=1)
    by_h = (body.h * 0.92) / max(1, n_lines) / 1.48
    by_w = (body.w * 0.86) / max(12, max_line_len * 0.62)
    font_sz = max(11.0, min(m * 0.036, by_h, by_w))
    line_h = font_sz * 1.48
    total_code_h = n_lines * line_h
    top_y = body.y + max(0.0, (body.h - total_code_h) * 0.45)

    gutter_w = (c.text_size(str(n_lines), "mono", font_sz)[0] + m * 0.025) if show_nums else 0.0
    code_x = body.x + gutter_w

    added_set = _expand_line_set(sc.get("added"))
    removed_set = _expand_line_set(sc.get("removed"))
    anim_d = max(0.3, min(d * 0.7, 1.4))
    prog = max(0.0, min(1.0, t / anim_d))
    eased = easing.ease(ez, prog)

    total_chars = sum(max(1, len(ln)) for ln in lines)
    chars_budget = int(round(total_chars * min(1.0, prog)))

    consumed = 0
    for idx, ln in enumerate(lines, 1):
        ly = top_y + (idx - 1) * line_h
        is_add = idx in added_set or (mode == "diff" and ln.startswith("+") and not ln.startswith("+++"))
        is_rem = idx in removed_set or (mode == "diff" and ln.startswith("-") and not ln.startswith("---"))

        if mode == "reveal":
            l_delay = 0.04 * (idx - 1)
            lu = max(0.0, min(1.0, (t - l_delay) / max(0.2, anim_d * 0.55)))
            alpha_f = min(1.0, easing.ease(ez, lu))
        else:
            alpha_f = 1.0

        if mode == "type":
            avail = max(0, chars_budget - consumed)
            consumed += max(1, len(ln))
            vis_ln = ln[:avail]
            if avail == 0 and idx > 1:
                continue
        else:
            vis_ln = ln

        if mode == "focus" and active_focus and idx not in active_focus:
            alpha_f *= 0.32
        elif active_focus and idx in active_focus:
            c.rounded_rect(
                (body.x - m * 0.008, ly - line_h * 0.08, body.right + m * 0.008, ly + line_h * 0.88),
                4.0,
                fill=acc_rgb + (34,),
            )
            c.rect((body.x - m * 0.008, ly - line_h * 0.08, body.x - m * 0.008 + 3.5, ly + line_h * 0.88), fill=acc_rgb + (240,))

        if mode == "diff" or is_add or is_rem:
            if is_add:
                c.rect((body.x - m * 0.006, ly - line_h * 0.06, body.right + m * 0.006, ly + line_h * 0.86), fill=pal["added"] + (45,))
            elif is_rem:
                c.rect((body.x - m * 0.006, ly - line_h * 0.06, body.right + m * 0.006, ly + line_h * 0.86), fill=pal["removed"] + (45,))

        a255 = max(0, min(255, int(round(255 * alpha_f))))
        if a255 <= 2:
            continue
        if show_nums:
            num_col = pal["added"] if is_add else (pal["removed"] if is_rem else pal["muted"])
            c.text((code_x - m * 0.018, ly), str(idx), "mono", font_sz * 0.85, num_col + (a255,), anchor="ra")

        tokens = _tokenize_line(vis_ln, lang, pal)
        cx = code_x
        for tok, col in tokens:
            t_col = pal["added"] if (is_add and tok.startswith("+")) else (pal["removed"] if (is_rem and tok.startswith("-")) else col)
            c.text((cx, ly), tok, "mono", font_sz, t_col + (a255,), anchor="la")
            tw, _ = c.text_size(tok, "mono", font_sz)
            cx += tw

        # Typing cursor on the active typed line
        if mode == "type" and 0 < len(vis_ln) <= len(ln) and consumed >= chars_budget and int(t * 2.5) % 2 == 0:
            c.rect((cx + 2.0, ly + font_sz * 0.08, cx + max(2.5, font_sz * 0.14), ly + font_sz * 1.05), fill=acc_rgb + (235,))

    return c.finish()


def scene_video(sc: dict, d: float, w: int, h: int, fps: float, out: Path, accent: str = "#FFD23F") -> None:
    ang, samples = easing.motion_blur_params(
        sc,
        float(sc.get("shutter_angle", sc.get("_shutter_angle", 0.0))),
        int(sc.get("motion_samples", sc.get("_motion_samples", 1))),
    )
    sc_scale = layout.ssaa_scale()
    fonts = sc.get("_fonts")
    wr = motion.Writer(out, w, h, fps)
    try:
        for i in range(max(1, round(d * fps))):
            t = i / fps
            if ang > 0.0 and samples > 1:
                im = easing.motion_blur_frame(
                    lambda tau: code_frame(sc, max(0.0, tau), d, w, h, accent=accent, fonts=fonts, scale=sc_scale),
                    t, fps, shutter_angle=ang, samples=samples,
                )
            else:
                im = code_frame(sc, t, d, w, h, accent=accent, fonts=fonts, scale=sc_scale)
            wr.put(np.asarray(im.convert("RGB"), dtype=np.uint8))
    finally:
        wr.close()
