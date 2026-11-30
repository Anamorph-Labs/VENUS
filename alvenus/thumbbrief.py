"""The thumbnail brief: what a designer asks before drawing anything.

A thumbnail is designed for one video, one viewer and one feeling. Venus does
not guess them. The creator's own AI asks, a few questions at a time, writes
the answers here, says its understanding back in a line or two and copies the
creator's yes. Only then does `alvenus thumbnail --brief` draw, and it designs
from the answers: where it is posted sets the shape, the feeling and the
creator's taste choose the designs, their dislikes are kept out, and the notes
say which answer led to which choice.

What Venus checks here is that each question was answered (and that files,
colours and learned styles exist). Whether the answers are right is the
conversation between the creator and their AI."""

from __future__ import annotations

import json
import re
from pathlib import Path

# where it is posted -> the thumbnail's shape
WHERE = {"youtube": "16:9", "shorts": "9:16", "reels": "9:16", "tiktok": "9:16", "instagram": "4:5",
         "instagram-feed": "4:5", "square": "1:1", "website": "16:9", "other": "16:9"}
CHOICES = {
    "light_or_dark": ("light", "dark", "either"),
    "type": ("serif", "classic", "heavy", "sans", "either"),
    "photo": ("colour", "bw", "warm", "either"),
    "busy_or_calm": ("calm", "busy", "either"),
}

QUESTIONS: dict[str, str] = {
    "video": "the video (or a picture) the thumbnail is for: a path on the creator's computer",
    "about": "what the video is about, in one or two sentences, in the creator's words",
    "title": "the video's title as it will be posted, or \"none yet\"",
    "where": f"where it will be posted: {', '.join(WHERE)} (sets the shape)",
    "viewer": "who it should make click, in a few words (\"people who make short films\")",
    "feeling": "two or three words for how it should feel at a glance (\"calm, curious\", \"bold, urgent\")",
    "words": "the exact words on the thumbnail (four or fewer read best); *mark* the one word for the accent",
    "words_from": "where those words come from: the video says them, the creator wrote them, or the title",
    "small": "an optional small line (a channel name, a kicker), or \"\"",
    "picture": "which picture: {\"at\": SECONDS, \"why\": ...} for a moment in the video, {\"file\": PATH, \"why\": ...} "
               "for a picture, or {\"find\": true, \"why\": ...} to let Venus find the strongest frame of the subject",
    "design": "the creator's design taste: colours (\"brand kit\" or background/text/accent as #RRGGBB, turned from "
              "their own words), light_or_dark, type, photo, busy_or_calm (each may be \"either\"), and avoid: a list "
              "of what they don't want",
    "references": "thumbnails the creator likes: a list of {\"file\": PATH, \"take\": what you take from it}, each "
                  "looked at first (learn them with: alvenus thumbnail --learn REFS --as NAME, then \"style\": NAME); "
                  "or \"none\"",
    "playback": "your understanding said back to the creator in one or two sentences, with the concrete choices "
                "(\"a 16:9 YouTube thumbnail, calm and light, the horse at 33 s, 'Tell it like a story' in serif, "
                "no capitals\")",
    "creator_yes": "the creator's own words agreeing to that playback, copied as they wrote them; nothing is drawn before it",
}
# ask in this order, a few at a time, so the creator is never handed a form
ROUNDS = [
    ("the video", ["about", "title", "where", "viewer"]),
    ("the message", ["feeling", "words", "words_from", "small"]),
    ("the picture", ["picture"]),
    ("their taste", ["design"]),
    ("what they admire", ["references"]),
    ("agree", ["playback", "creator_yes"]),
]

# words in the creator's "feeling" -> what they ask of a design
FEEL = {
    "calm": {"calm": 1, "serif": 1}, "quiet": {"calm": 1, "serif": 1}, "elegant": {"calm": 1, "serif": 1},
    "premium": {"calm": 1, "serif": 1}, "minimal": {"calm": 2}, "simple": {"calm": 1}, "thoughtful": {"serif": 1, "calm": 1},
    "reflective": {"serif": 1, "calm": 1}, "gentle": {"calm": 1, "light": 1}, "soft": {"calm": 1, "light": 1},
    "poetic": {"serif": 1, "calm": 1}, "literary": {"serif": 2}, "intimate": {"calm": 1, "serif": 1},
    "bold": {"busy": 1, "heavy": 1}, "loud": {"busy": 1, "heavy": 1}, "energetic": {"busy": 1, "heavy": 1},
    "punchy": {"busy": 1, "heavy": 1}, "urgent": {"heavy": 1, "busy": 1}, "exciting": {"busy": 1, "heavy": 1},
    "fun": {"busy": 1, "sans": 1, "light": 1}, "playful": {"busy": 1, "sans": 1, "light": 1},
    "dark": {"dark": 2}, "mysterious": {"dark": 1, "calm": 1}, "dramatic": {"dark": 1, "heavy": 1},
    "moody": {"dark": 1}, "cinematic": {"dark": 1, "frame": 1}, "serious": {"dark": 1, "serif": 1},
    "tense": {"dark": 1, "heavy": 1}, "light": {"light": 2}, "bright": {"light": 1}, "fresh": {"light": 1, "sans": 1},
    "clean": {"light": 1, "calm": 1, "sans": 1}, "airy": {"light": 1, "calm": 1}, "warm": {"warm": 1},
    "nostalgic": {"warm": 1, "print": 1}, "vintage": {"warm": 1, "print": 1}, "old": {"warm": 1, "print": 1},
    "historic": {"bw": 1, "print": 1}, "timeless": {"bw": 1, "serif": 1}, "honest": {"calm": 1},
    "curious": {"serif": 1}, "surprising": {"heavy": 1}, "friendly": {"light": 1, "sans": 1},
    "techy": {"sans": 1, "light": 1}, "modern": {"sans": 1}, "editorial": {"serif": 1, "print": 1},
}
# what the creator says to avoid -> settings that keep it out
AVOID = {
    "capitals": {"caps": False}, "caps": {"caps": False}, "all caps": {"caps": False}, "uppercase": {"caps": False},
    "texture": {"texture": "none"}, "newsprint": {"texture": "none"}, "grain": {"texture": "none"}, "grid": {"texture": "none"},
    "cut-out": {"edge": "none"}, "cutout": {"edge": "none"}, "sticker": {"edge": "none"}, "white edge": {"edge": "none"},
    "shapes": {"shape": "none"}, "circle": {"shape": "none"}, "block": {"shape": "none", "accent": "colour"},
    "blocks": {"shape": "none", "accent": "colour"}, "underline": {"accent": "colour"},
    "tilt": {"tilt": 0.0}, "tilted": {"tilt": 0.0}, "busy": {"texture": "none", "shape": "none"},
    "clutter": {"texture": "none", "shape": "none"}, "colour photo": {"photo": "bw"}, "black and white": {"photo": "colour"},
    "dark": {"background": "paper"}, "blur": {"background": "paper"},
}


def new(video: str = "") -> dict:
    b = {"venus_thumbnail_brief": 1, "video": video}
    for k in QUESTIONS:
        if k != "video":
            b[k] = ""
    b["picture"] = {}
    b["design"] = {"colours": "", "light_or_dark": "", "type": "", "photo": "", "busy_or_calm": "", "avoid": []}
    b["_how_to_fill"] = dict(QUESTIONS)
    b["_ask_in_rounds"] = [f"{n}: {', '.join(ks)}" for n, ks in ROUNDS]
    b["_next"] = ("Talk it through with the creator, a few questions at a time, in the rounds above; look at every "
                  "reference they give; say your understanding back to them; copy their yes. Then: "
                  "alvenus thumbnail --brief THIS_FILE (checks it and shows the plan), and with --out to draw.")
    return b


def read(path: Path) -> dict:
    try:
        b = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise SystemExit(f"can't read the thumbnail brief {path}: {e}")
    if not isinstance(b, dict) or "venus_thumbnail_brief" not in b:
        raise SystemExit(f"{path} is not a thumbnail brief; start one with: alvenus thumbnail --new-brief {path}")
    return b


def _empty(v) -> bool:
    return v in (None, "", [], {}) or (isinstance(v, str) and not v.strip())


def _path(v, where: Path | None) -> Path:
    p = Path(str(v)).expanduser()
    if not p.is_absolute() and where is not None and not p.exists():
        p = Path(where) / p
    return p


def problems(b: dict, where: Path | None = None, kit: dict | None = None) -> list[str]:
    """What is still unanswered or unusable, in plain words. Empty means Venus may draw."""
    out = []
    for k in ("video", "about", "title", "where", "viewer", "feeling", "words", "words_from"):
        if _empty(b.get(k)):
            out.append(f"{k}: still empty ({QUESTIONS[k]})")
    if not _empty(b.get("video")) and not _path(b["video"], where).exists():
        out.append(f"video: can't find {b['video']}")
    w = str(b.get("where") or "").strip().lower()
    if w and w not in WHERE:
        out.append(f"where {b['where']!r}: choose one of {', '.join(WHERE)}")
    pic = b.get("picture")
    if _empty(pic) or not isinstance(pic, dict):
        out.append(f"picture: still empty ({QUESTIONS['picture']})")
    else:
        if not any(k in pic for k in ("at", "file", "find")):
            out.append("picture: say which one: \"at\" (seconds), \"file\" (a picture) or \"find\": true")
        if "at" in pic:
            try:
                float(pic["at"])
            except (TypeError, ValueError):
                out.append(f"picture.at {pic['at']!r}: a number of seconds")
        if "file" in pic and not _path(pic["file"], where).exists():
            out.append(f"picture.file: can't find {pic['file']}")
        if len(str(pic.get("why") or "").split()) < 3:
            out.append("picture.why: say in a few words why this picture (what it shows, why it pulls)")
    d = b.get("design")
    if not isinstance(d, dict):
        out.append(f"design: still empty ({QUESTIONS['design']})")
        d = {}
    col = d.get("colours")
    if _empty(col):
        out.append("design.colours: ask which colours: \"brand kit\", or turn their words into "
                   "{\"background\": \"#RRGGBB\", \"text\": \"#RRGGBB\", \"accent\": \"#RRGGBB\"} and show them")
    elif isinstance(col, str):
        if col.strip().lower() not in ("brand kit", "brand", "kit") and col.strip().lower() != "any":
            out.append("design.colours: \"brand kit\", \"any\", or background/text/accent as #RRGGBB "
                       "(turn the creator's words into colours and show them)")
        elif col.strip().lower() != "any" and not kit:
            out.append("design.colours: \"brand kit\", but no kit is saved; save it with alvenus brand set, "
                       "or give background/text/accent as #RRGGBB")
    elif isinstance(col, dict):
        for r in ("background", "text", "accent"):
            if not re.fullmatch(r"#[0-9A-Fa-f]{6}", str(col.get(r) or "")):
                out.append(f"design.colours.{r}: a colour as #RRGGBB")
    else:
        out.append("design.colours: \"brand kit\" or {background, text, accent}")
    for k, ch in CHOICES.items():
        v = str(d.get(k) or "").strip().lower()
        if not v:
            out.append(f"design.{k}: ask the creator ({' / '.join(ch)}; \"either\" when they don't mind)")
        elif v not in ch:
            out.append(f"design.{k} {d.get(k)!r}: choose one of {', '.join(ch)}")
    if not isinstance(d.get("avoid", None), list):
        out.append("design.avoid: a list of what the creator doesn't want ([] when nothing)")
    refs = b.get("references")
    if _empty(refs):
        out.append("references: still empty. Ask for thumbnails they like (pictures on their computer); "
                   "\"none\" when they have none")
    elif isinstance(refs, str) and refs.strip().lower() == "none":
        pass
    elif not isinstance(refs, list):
        out.append("references: a list of {\"file\": PATH, \"take\": ...}, or \"none\"")
    else:
        for i, r in enumerate(refs, 1):
            r = {"file": r} if isinstance(r, str) else r
            if not isinstance(r, dict) or not r.get("file"):
                out.append(f"references[{i}]: needs \"file\"")
                continue
            if not _path(r["file"], where).exists():
                out.append(f"references[{i}]: can't find {r['file']}; ask the creator for the file")
            if len(str(r.get("take") or "").split()) < 3:
                out.append(f"references[{i}]: look at it and say what you take from it, in a few words, and tell the creator")
    if not _empty(b.get("style")):
        from . import thumbstyle

        for s in [x.strip() for x in str(b["style"]).split(",") if x.strip()]:
            if s not in thumbstyle.BUILTIN and not thumbstyle.learned(s):
                out.append(f"style {s!r}: no such style; learn it from the references: alvenus thumbnail --learn REFS --as {s}")
    pb = str(b.get("playback") or "").strip()
    if not pb:
        out.append("playback: still empty. Say your understanding back to the creator in one or two sentences, with "
                   "the concrete choices (shape, feel, picture, words, type, colours), and write it here")
    elif len(pb.split()) < 8:
        out.append("playback: too short to check; give the concrete choices (shape, feel, picture, words, type)")
    if _empty(b.get("creator_yes")):
        out.append("creator_yes: still empty. Show the creator your playback and copy their own words agreeing to it; "
                   "if they are unsure, talk it through first. Nothing is drawn before their yes")
    return out


def advice(b: dict) -> list[str]:
    """Notes that never block: things a designer would point out."""
    out = []
    from .thumbnail import word_count

    n = word_count(str(b.get("words") or ""))
    if n > 4:
        out.append(f"words: {n} words; four or fewer read in the second people give a thumbnail. Worth asking the "
                   "creator once whether a shorter line says it; their words stay if they want them")
    t = str(b.get("title") or "").strip().lower()
    w = re.sub(r"[*_=]", "", str(b.get("words") or "")).strip().lower()
    if t and w and t != "none yet" and (w in t or t in w):
        out.append("words: they repeat the title; the thumbnail reads better when it adds what the title doesn't say")
    return out


def _feel(b: dict) -> dict[str, int]:
    want: dict[str, int] = {}
    for word in re.findall(r"[a-z]+", str(b.get("feeling") or "").lower()):
        for k, v in FEEL.get(word, {}).items():
            want[k] = want.get(k, 0) + v
    return want


def _traits(d: dict) -> set[str]:
    t = set()
    bg = d.get("background", "paper")
    t.add("dark" if bg in ("dark", "frame", "photo") else "light")
    if bg == "frame":
        t.add("frame")
    t.add(d.get("type", "heavy"))
    if d.get("type") in ("serif", "classic"):
        t.add("serif")
    t.add(d.get("photo", "colour"))
    if d.get("edge") == "print":
        t.add("print")
    busy = d.get("texture", "none") != "none" or d.get("shape", "none") != "none" or d.get("accent") == "block"
    t.add("busy" if busy else "calm")
    return t


def plan(b: dict) -> dict:
    """From the answers to a design plan: the shape, up to three designs that fit the
    brief, the settings every option keeps, colours, and a reason for each choice."""
    from . import thumbstyle
    from .thumbnail import DESIGN

    why: list[str] = []
    where = str(b.get("where") or "youtube").strip().lower()
    aspect = WHERE.get(where, "16:9")
    why.append(f"shape {aspect}: posted on {where}")
    d = b.get("design") or {}
    over: dict = {}
    lod, typ, pho, boc = (str(d.get(k) or "either").strip().lower() for k in CHOICES)
    fit: dict[str, list] = {}
    if lod == "light":
        fit["background"] = ["flat"] if boc == "calm" else ["paper", "flat"]
        why.append("a light ground: the creator asked for light" + (" (plain, as they want it calm)" if boc == "calm" else ""))
    elif lod == "dark":
        fit["background"] = ["dark", "frame", "photo"]
        why.append("a dark ground (dark paper, or the picture itself darkened): the creator asked for dark")
    if typ != "either":
        over["type"] = typ
        over["caps"] = typ in ("heavy", "sans")
        if typ in ("serif", "classic"):
            over["caps"] = False
            over["accent"] = "colour"
        why.append(f"type: {typ}, the creator's choice" + ("; no capitals and an italic accent word, as a serif "
                                                            "headline is set" if typ in ("serif", "classic") else ""))
    if pho != "either":
        over["photo"] = pho
        why.append(f"photo: {'black and white' if pho == 'bw' else pho}, the creator's choice")
    if boc == "calm":
        over.update({"texture": "none", "shape": "none", "fill": 0.85})
        why.append("calm: no texture or shapes, more air around the words")
    elif boc == "busy":
        why.append("busy: designs with texture, shapes or blocks come first")
    for item in d.get("avoid") or []:
        key = str(item).strip().lower()
        got = AVOID.get(key) or next((v for k, v in AVOID.items() if k in key), None)
        if got:
            over.update(got)
            why.append(f"kept out: {item} (" + ", ".join(f"{k}={v}" for k, v in got.items()) + ")")
        else:
            why.append(f"to check by eye: \"{item}\" (Venus has no setting for it; look at every option for it)")
    over = {k: v for k, v in over.items() if k in DESIGN}

    # which designs: a learned style from their references first, else the ready styles that fit best
    style = str(b.get("style") or "").strip() or None
    want = _feel(b)
    for k, v in (("light", lod == "light"), ("dark", lod == "dark"), (typ, typ != "either"), (pho, pho != "either"),
                 ("calm", boc == "calm"), ("busy", boc == "busy")):
        if v:
            want[k] = want.get(k, 0) + 3  # the creator's own choice weighs more than a feeling word
    if style:
        why.append(f"designs: the style learned from the creator's references ({style})")
        styles = style
    else:
        from .thumbnail import design as full, fitted

        scored = []
        for i, (n, (dz, _w, recipe)) in enumerate(thumbstyle.BUILTIN.items()):
            if recipe != "compose":
                continue
            tr = _traits(dz)  # how the style looks on its own: which ones already fit
            s = sum(v for k, v in want.items() if k in tr)
            eff = fitted(full(dz, over), fit)  # how it will look once the creator's choices are applied
            scored.append((-s, i, n, tuple(eff[k] for k in thumbstyle.KEY)))
        scored.sort()
        pick, seen = [], []
        for _s, _i, n, key in scored:  # three that fit best and still look different from each other
            if key in seen:
                continue
            seen.append(key)
            pick.append(n)
            if len(pick) == 3:
                break
        styles = ",".join(pick)
        hit = ", ".join(f"{k}" for k in sorted(want, key=lambda k: -want[k])) or "nothing in particular"
        why.append(f"designs: {', '.join(pick)}: the ready styles that best fit what was asked ({hit})")
    col = d.get("colours")
    kit = None
    if isinstance(col, dict):
        kit = {"colours": {}, "background": col["background"], "text": col["text"], "accent": col["accent"]}
        why.append(f"colours: the creator's ({col['background']}, {col['text']}, accent {col['accent']})")
    elif str(col or "").strip().lower() in ("brand kit", "brand", "kit"):
        why.append("colours: the creator's brand kit")
    pic = b.get("picture") or {}
    if pic.get("why"):
        why.append(f"picture: {pic['why']}")
    return {"aspect": aspect, "style": styles, "design_over": over, "fit": fit, "kit": kit, "why": why,
            "words": str(b.get("words") or ""), "small": str(b.get("small") or ""),
            "title": "" if str(b.get("title") or "").strip().lower() == "none yet" else str(b.get("title") or ""),
            "at": float(pic["at"]) if "at" in pic else None, "file": pic.get("file")}
