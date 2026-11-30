"""Thumbnail styles: ready ones, and ones learned from the creator's references.

A style is a thumbnail design (thumbnail.DESIGN): where the subject stands, what
is behind it, how the photo is treated, where the words sit and in which type.

Ready styles come from studying thumbnails people save and the advice that
keeps coming back (one clear subject, few words, readable on a phone). They are
patterns, never copies of anyone's thumbnail.

A learned style comes from the creator's own references: `alvenus thumbnail
--learn refs/ --as NAME` measures each one (where the subject stands and how
big, the photo's colour, the background, where the words sit and their colour,
the palette) and keeps up to three designs that recur. What is measured is
said apart from what is guessed (the kind of type, which a picture model
guesses), and nothing from the references is copied into a thumbnail.
"""
# Measured from the pictures: subject side, size and closeness, black and white or colour, a white
# cut-out edge, the background, where sharp detail (words) sits, the words' colour, the palette.

from __future__ import annotations

import json
import os
from collections import Counter
from pathlib import Path

import numpy as np

from . import thumbnail as T

# name: (design, why, recipe). recipe "compose" is the general design; versus and
# behind are drawn by their own recipes (two numbers; a giant word behind).
BUILTIN = {
    "bold-face": (T.PRESETS["face"], "one big face beside huge condensed words, one on an accent block: the most "
                  "repeated pattern in thumbnails people save", "compose"),
    "editorial-collage": (T.PRESETS["collage"], "a black and white cut-out with a white edge on paper and newsprint, an "
                          "accent block, heavy words: documentary and essay channels", "compose"),
    "quiet-poster": (T.PRESETS["poster"], "a calm serif headline, one italic accent word, a black and white subject and "
                     "lots of air: magazine covers and thoughtful essays", "compose"),
    "cinematic": ({"background": "frame", "photo": "colour", "words": "side", "type": "classic", "caps": True,
                   "accent": "colour", "ink": "light", "kicker": "spaced"},
                  "the picture itself, full frame and darkened behind spaced classic capitals: film, travel and "
                  "documentary", "compose"),
    "newspaper": ({"background": "paper", "texture": "newsprint", "subject": "center", "size": 0.56, "photo": "bw",
                   "edge": "print", "tilt": -3, "words": "top", "type": "heavy", "accent": "underline", "ink": "dark",
                   "kicker": "rule"},
                  "a tilted black and white print on newsprint under a heavy headline: history, investigations, "
                  "the news", "compose"),
    "archive": ({"background": "paper", "subject": "right", "size": 0.7, "photo": "warm", "edge": "print", "tilt": 2.5,
                 "words": "side", "type": "classic", "caps": False, "accent": "colour", "ink": "dark", "rule": True,
                 "fill": 0.85},
                "an old warm-toned print on paper beside book-serif words: history and life stories", "compose"),
    "spotlight": ({"background": "dark", "texture": "grain", "subject": "right", "size": 0.96, "close": 0.8,
                   "photo": "colour", "shape": "circle", "words": "side", "type": "heavy", "accent": "block",
                   "ink": "light"},
                  "the subject in colour against a dark ground with one accent circle behind them: music, "
                  "personalities, energy", "compose"),
    "clean-grid": ({"background": "flat", "texture": "grid", "subject": "right", "size": 0.86, "close": 0.85,
                    "photo": "colour", "edge": "sticker", "words": "side", "type": "sans", "caps": False,
                    "accent": "underline", "ink": "dark"},
                   "a colour cut-out on a light grid with wide black words, one underlined: tech, how-tos, tools",
                   "compose"),
    "big-number": (T.PRESETS["versus"], "two numbers against each other, the subject between them: money, before "
                   "and after, tests (needs --versus)", "versus"),
    "giant-word": (T.PRESETS["behind"], "one giant word or number behind the subject: one idea, one hit (needs a "
                   "subject that lifts off its background)", "behind"),
}

# What to offer first when the creator gave no references, by the kind of video.
# Each list is three different looks, so the creator can choose by seeing.
BY_KIND = {
    "documentary": ["cinematic", "quiet-poster", "editorial-collage"],
    "history": ["archive", "editorial-collage", "cinematic"],
    "story": ["editorial-collage", "cinematic", "archive"],
    "essay": ["quiet-poster", "editorial-collage", "newspaper"],
    "news": ["newspaper", "bold-face", "editorial-collage"],
    "explainer": ["bold-face", "editorial-collage", "clean-grid"],
    "how-to": ["clean-grid", "bold-face", "spotlight"],
    "tech": ["clean-grid", "bold-face", "spotlight"],
    "travel": ["cinematic", "bold-face", "quiet-poster"],
    "vlog": ["bold-face", "cinematic", "spotlight"],
    "music": ["spotlight", "cinematic", "bold-face"],
}
DEFAULT_ORDER = ["bold-face", "editorial-collage", "quiet-poster"]
KEY = ("background", "subject", "photo", "words", "edge", "shape", "type")  # what makes two designs look different


def home() -> Path:
    return Path(os.environ.get("VENUS_HOME") or Path.home() / ".venus") / "thumbstyles"


def learned(name: str) -> dict | None:
    p = Path(name)
    if p.suffix == ".json" and p.exists():
        return json.loads(p.read_text(encoding="utf-8"))
    q = home() / f"{name}.json"
    return json.loads(q.read_text(encoding="utf-8")) if q.exists() else None


def names() -> list[str]:
    own = sorted(p.stem for p in home().glob("*.json")) if home().is_dir() else []
    return list(BUILTIN) + own


def options(style: str | None, kind: str | None, has_mask: bool, versus: str, behind: str, taste_score=None) -> list[dict]:
    """Up to three options: {"label", "recipe", "design", "why", "colours"?}."""
    out: list[dict] = []
    if style:
        for s in [x.strip() for x in style.split(",") if x.strip()]:
            if s in BUILTIN:
                d, why, recipe = BUILTIN[s]
                out.append({"label": s, "recipe": recipe, "design": d, "why": why})
                continue
            got = learned(s)
            if not got:
                raise SystemExit(f"--style {s}: no such thumbnail style. Ready ones: {', '.join(BUILTIN)}"
                                 + (f"; learned: {', '.join(names()[len(BUILTIN):])}" if len(names()) > len(BUILTIN) else "")
                                 + ". Learn one with: alvenus thumbnail --learn refs/ --as NAME")
            for k, v in enumerate(got.get("variants") or []):
                out.append({"label": f"{got['name']}" + (f" {k + 1}" if len(got["variants"]) > 1 else ""),
                            "recipe": "compose", "design": v["design"], "why": v.get("why", ""),
                            "colours": got.get("colours")})
        return out[:3]
    order = []
    if versus:
        order.append("big-number")
    if behind and has_mask:
        order.append("giant-word")
    base = list(BY_KIND.get(kind or "", DEFAULT_ORDER))
    if not kind and not has_mask:
        base = ["editorial-collage", "quiet-poster", "bold-face"]
    if taste_score:  # what this creator picked before comes first
        pool = base + [n for n in BUILTIN if n not in base and BUILTIN[n][2] == "compose"]
        liked = sorted([n for n in pool if taste_score(f"thumbnail:{n}") > 0], key=lambda n: -taste_score(f"thumbnail:{n}"))
        base = liked + [n for n in base if n not in liked]
    for n in order + base:
        if n not in [o["label"] for o in out]:
            d, why, recipe = BUILTIN[n]
            out.append({"label": n, "recipe": recipe, "design": d, "why": why})
    return out[:3]


# --- learning a style from reference thumbnails --------------------------------------------

IMAGES = {".jpg", ".jpeg", ".png", ".webp", ".bmp"}
TYPE_WORDS = {
    "heavy": "a headline in tall condensed bold capital letters",
    "sans": "a headline in wide heavy black sans-serif letters",
    "serif": "a headline in elegant thin serif letters",
    "classic": "a headline in classic book serif capital letters",
}


def _load(p: Path, width: int = 640) -> np.ndarray:
    from PIL import Image

    im = Image.open(p).convert("RGB")
    s = width / im.width
    return np.asarray(im.resize((width, max(1, round(im.height * s))), Image.LANCZOS))


def _sat(a: np.ndarray) -> np.ndarray:
    f = a.astype(np.float32) / 255
    mx, mn = f.max(axis=-1), f.min(axis=-1)
    return np.where(mx > 0, (mx - mn) / np.maximum(mx, 1e-6), 0)


def _lum_a(a: np.ndarray) -> np.ndarray:
    f = a.astype(np.float32) / 255
    return f @ np.array([0.2126, 0.7152, 0.0722], np.float32)


def _edges(l: np.ndarray) -> np.ndarray:
    gx = np.abs(np.diff(l, axis=1, prepend=l[:, :1]))
    gy = np.abs(np.diff(l, axis=0, prepend=l[:1]))
    return np.maximum(gx, gy)


def _kmeans(px: np.ndarray, k: int, seed: int = 0, it: int = 12) -> tuple[np.ndarray, np.ndarray]:
    rng = np.random.default_rng(seed)
    px = px.astype(np.float32)
    cen = px[rng.choice(len(px), size=min(k, len(px)), replace=False)]
    for _ in range(it):
        d = ((px[:, None, :] - cen[None]) ** 2).sum(-1)
        lab = d.argmin(1)
        for j in range(len(cen)):
            m = lab == j
            if m.any():
                cen[j] = px[m].mean(0)
    return cen, np.bincount(lab, minlength=len(cen)) / len(px)


def _dilate(m: np.ndarray, r: int) -> np.ndarray:
    from PIL import Image, ImageFilter

    im = Image.fromarray((m * 255).astype(np.uint8)).filter(ImageFilter.MaxFilter(r * 2 + 1))
    return np.asarray(im) > 127


def measure(p: Path, cut: str = "auto") -> dict:
    """What one reference thumbnail does, measured (see the module notes)."""
    a = _load(p)
    h, w = a.shape[:2]
    m = T.lift(a, cut)
    mask = (m > 0.5) if m is not None else np.zeros((h, w), bool)
    share = float(mask.mean())
    has = share >= 0.03
    l, sat, e = _lum_a(a), _sat(a), _edges(_lum_a(a))
    r = {"file": str(p), "shape": f"{w}x{h}", "subject_share": round(share, 3)}
    d: dict = {}
    if has:
        ys, xs = np.nonzero(mask)
        cx = xs.mean() / w
        d["subject"] = "left" if cx < 0.4 else ("right" if cx > 0.6 else "center")
        top, bot = ys.min() / h, ys.max() / h
        d["size"] = round(float(min(1.3, max(0.4, (bot - top) * (1.0 if bot > 0.95 else 1.1)))), 2)
        d["close"] = 0.72 if top < 0.06 and bot > 0.95 else 1.0
        ssat = float(sat[mask].mean())
        hue_warm = float((a[mask][:, 0].astype(int) - a[mask][:, 2].astype(int)).mean())
        d["photo"] = "bw" if ssat < 0.08 else ("warm" if ssat < 0.22 and hue_warm > 18 else "colour")
        ring = _dilate(mask, max(2, w // 120)) & ~mask
        far = _dilate(mask, max(8, w // 30)) & ~_dilate(mask, max(4, w // 60))
        white = (a[ring].min(axis=1) > 222) if ring.any() else np.array([False])
        white_far = (a[far].min(axis=1) > 222) if far.any() else np.array([False])
        if white.mean() > 0.45 and white_far.mean() < 0.3:  # white right at the edge, not beyond it
            d["edge"] = "sticker"
        r["subject_box"] = [round(float(xs.min() / w), 3), round(float(top), 3), round(float(xs.max() / w), 3), round(float(bot), 3)]
    else:
        d["subject"] = "none"
    out = ~_dilate(mask, max(3, w // 60)) if has else np.ones((h, w), bool)
    # the background: away from the subject and from busy (wordy) parts
    calm = out & (e < 0.08)
    bl = l[calm] if calm.any() else l[out]
    bl = bl[np.abs(bl - np.median(bl)) < 0.2] if bl.size else bl  # the ground itself, not the insides of words or shapes
    ed = float((e[out] > 0.12).mean())
    std = float(bl.std())
    mean_l = float(bl.mean())
    bsat = float(sat[calm].mean()) if calm.any() else float(sat[out].mean())
    if mean_l > 0.72 and bsat < 0.18:  # a light, quiet ground: paper (or flat when it has no grain at all)
        d["background"] = "flat" if std < 0.02 else "paper"
    elif not has and ed > 0.08:
        d["background"] = "frame"
    elif ed > 0.10 and std > 0.12:
        d["background"] = "frame"
    elif std > 0.09 and ed < 0.06:
        d["background"] = "photo"
    elif mean_l < 0.25:
        d["background"] = "dark"
    elif bsat > 0.35:
        d["background"] = "accent"
    elif std < 0.02:
        d["background"] = "flat"
    else:
        d["background"] = "paper"
    r["background_numbers"] = {"edge_share": round(ed, 3), "spread": round(std, 3), "light": round(mean_l, 2), "saturation": round(bsat, 2)}
    # the words: sharp, high-contrast detail away from the subject, by thirds
    txt = (e > 0.25) & out
    g = np.zeros((3, 3))
    for i in range(3):
        for j in range(3):
            g[i, j] = txt[i * h // 3:(i + 1) * h // 3, j * w // 3:(j + 1) * w // 3].mean()
    band = l[int(h * 0.83):]
    above = l[int(h * 0.6):int(h * 0.8)]
    if band.std() < 0.12 and abs(float(band.mean()) - float(above.mean())) > 0.25 and txt[int(h * 0.83):].mean() > 0.01:
        d["words"] = "band"
    elif g.sum() > 0.003:
        rows, cols = g.sum(1), g.sum(0)
        if rows[0] > 1.6 * max(rows[1], rows[2]) and (cols.max() < 1.8 * cols.mean()):
            d["words"] = "top"
        elif rows[2] > 1.6 * max(rows[0], rows[1]) and (cols.max() < 1.8 * cols.mean()):
            d["words"] = "bottom"
        elif cols[1] > 1.5 * max(cols[0], cols[2]):
            d["words"] = "center" if d.get("subject") != "center" else "top"
        else:
            d["words"] = "side"
            if d.get("subject") in (None, "none", "center"):
                d["subject"] = "left" if cols[2] > cols[0] else "right"
        r["words_grid"] = [[round(float(v), 3) for v in row] for row in g]
    # the palette, and the words' colour
    px = a[:: max(1, h // 90), :: max(1, w // 160)].reshape(-1, 3)
    cen, share_c = _kmeans(px, 6)
    order = np.argsort(-share_c)
    bg_c = cen[order[0]]
    sats = [(_sat(c[None, None].astype(np.uint8))[0, 0], s, c) for c, s in zip(cen, share_c)]
    acc = [x for x in sats if x[0] > 0.35 and x[1] >= 0.015]
    accent = max(acc, key=lambda x: x[0] * min(x[1], 0.2))[2] if acc else None
    if txt.any():
        ink_px = a[_dilate(txt, 1) & out]
        cen2, s2 = _kmeans(ink_px[:: max(1, len(ink_px) // 4000)], 2, seed=1)
        ink = cen2[int(np.argmin(s2))] if abs(T._lum(cen2[0]) - T._lum(cen2[1])) > 0.25 else cen2[int(np.argmax([T._lum(c) for c in cen2]))]
        lum_ink = T._lum(ink)
        if accent is not None and np.abs(ink - accent).sum() < 90:
            d["ink"] = "accent"
        else:
            d["ink"] = "light" if lum_ink > 0.55 else "dark"
        r["ink"] = T._hex(ink.astype(int))
    if accent is not None and has:
        am = (np.abs(a.astype(np.int32) - accent.astype(np.int32)).sum(-1) < 70)
        near = am & _dilate(mask, max(4, w // 25)) & ~mask
        if am.mean() > 0.06 and near.mean() > 0.02:
            ys, xs = np.nonzero(am)
            fill = am.mean() / max(1e-6, ((xs.max() - xs.min() + 1) * (ys.max() - ys.min() + 1)) / (h * w))
            d["shape"] = "circle" if 0.6 < fill < 0.85 else "block"
    r["colours"] = {"background": T._hex(bg_c.astype(int)), "accent": T._hex(accent.astype(int)) if accent is not None else None,
                    "text": r.get("ink")}
    r["design"] = d
    return r


def guess_type(paths: list[Path]) -> list[tuple[str, float] | None]:
    """The kind of headline type, guessed by a picture model (CLIP), with how sure it is."""
    try:
        from PIL import Image

        from . import footage

        txt = footage.embed_text(list(TYPE_WORDS.values()))
        arr = np.stack([np.asarray(Image.open(p).convert("RGB").resize((224, 224), Image.BICUBIC)) for p in paths])
        emb = footage.embed_frames(arr)
    except Exception:
        return [None] * len(paths)
    out = []
    for e in emb:
        s = txt @ e * 100
        pr = np.exp(s - s.max())
        pr /= pr.sum()
        i = int(np.argmax(pr))
        out.append((list(TYPE_WORDS)[i], round(float(pr[i]), 2)))
    return out


def _mode(vals):
    vals = [v for v in vals if v is not None]
    return Counter(vals).most_common(1)[0][0] if vals else None


def _dist(a: dict, b: dict) -> int:
    return sum(1 for k in KEY if a.get(k) != b.get(k))


def learn(refs: list[Path], name: str, cut: str = "auto", see: bool = True, say=print) -> tuple[dict, Path, str]:
    """Measure every reference and keep up to three designs that recur."""
    files = []
    for r in refs:
        r = Path(r)
        files += sorted(p for p in r.iterdir() if p.suffix.lower() in IMAGES) if r.is_dir() else [r]
    files = [f for f in files if f.suffix.lower() in IMAGES and f.exists() and ".thumbstyle." not in f.name]
    if not files:
        raise SystemExit("--learn: no pictures found (jpg, png or webp thumbnails, or a folder of them)")
    if not name or not all(ch.isalnum() or ch in "-_" for ch in name):
        raise SystemExit("--as NAME: a short name of letters, numbers and dashes")
    say(f"reading {len(files)} reference thumbnail{'s' if len(files) != 1 else ''}")
    rows = [measure(f, cut) for f in files]
    types = guess_type(files) if see else [None] * len(files)
    for r, t in zip(rows, types):  # the kind of type is a picture model's guess, often wrong: shown, never used
        if t:
            r["type_guess"] = {"type": t[0], "sure": t[1], "used": False}
    # group the references whose designs agree, largest groups first
    groups: list[list[dict]] = []
    for r in rows:
        for g in groups:
            if _dist(g[0]["design"], r["design"]) <= 2:
                g.append(r)
                break
        else:
            groups.append([r])
    groups.sort(key=len, reverse=True)
    variants = []
    for g in groups[:3]:
        des: dict = {}
        for k in T.DESIGN:
            vals = [x["design"].get(k) for x in g if k in x["design"]]
            if not vals:
                continue
            des[k] = float(np.median(vals)) if isinstance(vals[0], float) else _mode(vals)
        if des.get("type") in ("serif", "classic"):
            des.setdefault("caps", False if des["type"] == "serif" else True)
        T.design(des)  # every value checked
        variants.append({"design": des, "from": [Path(x["file"]).name for x in g], "share": round(len(g) / len(rows), 2),
                         "why": f"{len(g)} of {len(rows)} references: " + _say(des)})
    cols = {}
    for k in ("background", "text", "accent"):
        v = _mode([r["colours"].get(k) for r in rows])
        if v:
            cols[k] = v
    style = {"name": name, "learned_from": [str(f) for f in files], "variants": variants, "colours": cols,
             "measured": rows}
    home().mkdir(parents=True, exist_ok=True)
    path = home() / f"{name}.json"
    path.write_text(json.dumps(style, indent=1), encoding="utf-8")
    return style, path, report(style)


def _say(d: dict) -> str:
    bits = []
    if d.get("subject") and d["subject"] != "none":
        bits.append(("the subject in the centre" if d['subject'] == "center" else f"the subject on the {d['subject']}") + (", close" if d.get("close", 1) < 1 else "")
                    + (f", {'black and white' if d.get('photo') == 'bw' else d.get('photo', 'colour')}" if d.get("photo") else ""))
    elif d.get("subject") == "none":
        bits.append("no single subject")
    if d.get("edge") == "sticker":
        bits.append("a white cut-out edge")
    if d.get("shape"):
        bits.append(f"an accent {d['shape']} behind")
    bits.append({"photo": "a blurred photo behind", "frame": "the picture itself full frame", "paper": "paper behind",
                 "flat": "a flat colour behind", "dark": "a dark ground", "accent": "an accent-colour ground"}.get(d.get("background"), ""))
    if d.get("words"):
        bits.append(f"words {'at the ' + d['words'] if d['words'] in ('top', 'bottom', 'center') else ('beside the subject' if d['words'] == 'side' else 'on a band across the foot')}"
                    + (f", {d['ink']} type" if d.get("ink") else ""))
    if d.get("type"):
        bits.append(f"{d['type']} type")
    return "; ".join(b for b in bits if b)


def report(style: dict) -> str:
    lines = [f"# Thumbnail style: {style['name']}", "",
             f"Learned from {len(style['measured'])} reference thumbnails. Measured: where the subject stands and how "
             "big, the photo's colour, a white cut-out edge, the background, where sharp detail (the words) sits, the "
             "words' colour and the palette. Not measured: the kind of type. A picture model's guess is shown for each "
             "reference, but not used: look at the references and set it (--design type=heavy|sans|serif|classic). "
             "Nothing from the references is copied into a thumbnail.", ""]
    if style.get("colours"):
        c = style["colours"]
        lines.append("Colours that recur: " + ", ".join(f"{k} {v}" for k, v in c.items())
                     + ". The creator's brand kit still comes first; these are used only without one.")
        lines.append("")
    for k, v in enumerate(style["variants"], 1):
        lines.append(f"## Design {k} ({v['share']:.0%} of the references)")
        lines.append(v["why"])
        lines.append("Settings: " + ", ".join(f"{a}={b}" for a, b in v["design"].items()))
        lines.append("From: " + ", ".join(v["from"]))
        lines.append("")
    lines.append("## Each reference")
    for r in style["measured"]:
        t = r.get("type_guess")
        tg = f"; type might be {t['type']} (a guess, {t['sure']:.0%} sure, not used)" if t else ""
        lines.append(f"- {Path(r['file']).name}: {_say(r['design'])}{tg}")
    lines += ["", "Look at each reference beside these lines: the measurements are good, not perfect. Correct a "
              "setting with --design (for example subject=left) or edit the saved style."]
    return "\n".join(lines) + "\n"


def sheet(style: dict, path: Path) -> Path:
    """Every reference with what was measured drawn on it, so the AI can check it."""
    from PIL import Image, ImageDraw

    rows = style["measured"]
    tw, cols = 360, 4
    cells = []
    for r in rows:
        im = Image.open(r["file"]).convert("RGB")
        im = im.resize((tw, max(1, round(im.height * tw / im.width))), Image.LANCZOS)
        d = ImageDraw.Draw(im)
        if r.get("subject_box"):
            x0, y0, x1, y1 = r["subject_box"]
            d.rectangle([x0 * im.width, y0 * im.height, x1 * im.width, y1 * im.height], outline=(43, 74, 120), width=3)
        cells.append((im, r))
    ch = max(c[0].height for c in cells) + 64
    W = cols * (tw + 16) + 16
    H = ((len(cells) + cols - 1) // cols) * (ch + 16) + 16
    out = Image.new("RGB", (W, H), (236, 232, 224))
    dr = ImageDraw.Draw(out)
    f = T._font(str(T.FONT_FILES["small"]), 13)
    for i, (im, r) in enumerate(cells):
        x, y = 16 + (i % cols) * (tw + 16), 16 + (i // cols) * (ch + 16)
        out.paste(im, (x, y))
        de = r["design"]
        t1 = f"{Path(r['file']).name[:28]}  subject {de.get('subject', '-')} {de.get('photo', '')}"
        t2 = f"bg {de.get('background')}  words {de.get('words', '?')} {de.get('ink', '')}  type {de.get('type', '?')}"
        dr.text((x, y + im.height + 6), t1, font=f, fill=(23, 23, 27))
        dr.text((x, y + im.height + 26), t2, font=f, fill=(70, 70, 70))
    out.save(path, quality=88)
    return path
