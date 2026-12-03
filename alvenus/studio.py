"""Venus (the editor, by Anamorph Labs): a node editor for a video, in the browser, on this computer.

`alvenus studio video.nodes.json` opens a page laid out like a colour or
compositing page in a finishing app: a viewer at the top, the scenes along
the bottom, the selected scene's nodes wired left to right in the middle, and
an inspector on the right with sliders, colours and lists for the node in hand.

Every change is written to the node file at once, so the person's own AI
can work on the same file side by side: what it changes
shows up here within a second, outlined, and what the person describes in a
node's box is kept on the node for that AI to read (`alvenus nodes listen`).
Nothing leaves the computer; no paid service is called.
"""

from __future__ import annotations

import copy
import os
import hashlib
import json
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import nodes as nd
from .approval import approve

MEDIA_KIND = {**{e: "picture" for e in (".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".heic")},
              **{e: "clip" for e in (".mp4", ".mov", ".m4v", ".webm", ".mkv", ".avi")},
              **{e: "audio" for e in (".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".aif", ".aiff")}}
MEDIA_MAX = 8 << 30  # one file brought in from Studio: 8 GB at most
PREVIEW_SIZES = {"16:9": (960, 540), "9:16": (540, 960), "1:1": (720, 720), "4:5": (720, 900)}


LOOK_NAMES = {  # plain names for the style packs, as people see them
    "reels-punchy": "Punchy reel", "cinematic-doc": "Cinematic documentary", "explainer": "Explainer",
    "podcast-clip": "Podcast clip", "calm-story": "Calm story", "editorial": "Editorial", "dreamy": "Dreamy",
    "hype": "Hype", "mono-editorial": "Black-and-white editorial", "vox-paper": "Paper collage",
    "talk-studio": "Talking head, dark studio", "talk-paper": "Talking head, paper", "documentary": "Documentary",
    "archive-doc": "Archive documentary", "sepia-film": "Sepia film", "travel-reel": "Travel reel",
    "creative-edit": "Creative edit", "trailer": "Trailer", "video-essay": "Video essay",
    "interview-wall": "Interview wall", "podcast-gold": "Podcast, gold", "data-explainer": "Data explainer",
    "wide-band": "Wide band (cinema bars)"}


def look_name(k: str) -> str:
    return LOOK_NAMES.get(k) or k.replace("-", " ").capitalize()


def schema() -> dict:
    """The controls the inspector draws for each kind of node."""
    from .backgrounds import KINDS as BGS
    from .archive import FRAMES
    from .cut import TRANSITIONS
    from .paper import DESIGNS, PHOTOS, SHAPES
    from .presets import PRESETS
    from .style import TITLE_STYLES, WORD_FONTS, WORD_WEIGHTS

    num = lambda lo, hi, step, why="", default=None: {"type": "number", "min": lo, "max": hi, "step": step, "why": why, "default": default}
    pick = lambda opts, why="", default=None, labels=None: {"type": "select", "options": list(opts), "why": why, "default": default,
                                                           **({"labels": labels} if labels else {})}
    text = lambda why="", long=False: {"type": "text", "long": long, "why": why}
    flag = lambda why="", default=None: {"type": "bool", "why": why, "default": default}
    colour = lambda why="", accent=False: {"type": "colour", "accent": accent, "why": why}
    trans = [t for t in TRANSITIONS if t != "cut"]
    return {
        "settings": {"style": pick(PRESETS, "a style pack: look, colour, transitions", None, {k: look_name(k) for k in PRESETS}),
                     "design": pick(DESIGNS, "the designed look", None, {"mono": "Black and white", "paper": "Paper collage"}),
                     "aspect": pick(("16:9", "9:16", "1:1", "4:5"), "shape of the video"), "accent": colour("the one accent colour"),
                     "transition": pick(TRANSITIONS, "how scenes change"), "transition_seconds": num(0.1, 1.2, 0.05, "", 0.4),
                     "title_style": pick(TITLE_STYLES), "quote_style": pick(("card", "verse"), "quotes as a card or quietly over the picture"), "label": text("a small name printed on every page, like a channel name"),
                     "end_card": text("the last words on screen"), "background": pick(BGS, "behind scenes without footage"), "captions": flag("", True),
                     "caption_style": pick(("pop", "keyword", "stack"), "pop: each word lights up as it is said; keyword: one big word over a small row; stack: one big bold word, small rows above and below on one edge", "pop"),
                     "caption_words": text("words per caption card, fewest-most (2-6 unless you choose)"),
                     "caption_placement": pick(("auto", "fixed"), "auto: each card sits where the picture leaves room; fixed: always bottom centre", "auto"),
                     "cut_on_beat": flag("", True),
                     "venus_mark": flag("a small \"Made with Venus\" mark in the corner for the last 2 seconds", True)},
        "sound": {"music": {"type": "media", "media": "audio", "why": "a song or music track: Browse, or drop the file here"},
                  "music_lufs": num(-30, -8, 1, "how loud the music is overall (-16 suits phones)", -16),
                  "voiceover": {"type": "media", "media": "audio", "why": "your recorded voice: Browse, or drop the file here"},
                  "music_duck": num(0, 24, 1, "how far the music dips under the voice, in dB", 12),
                  "voice_gap": num(0, 20, 1, "the voice always sits at least this far over the music, measured on every line (0 = off)", 10),
                  "sound_effects": flag("whooshes and pops", True),
                  "sfx_volume": num(-12, 12, 1, "sound effects louder (+) or softer (-), in dB", 0)},
        "scene": {"seconds": num(0.8, 15, 0.1, "how long the scene lasts", 3), "dark": flag("dark paper instead of light for this scene", False),
                  "background": pick(BGS, "behind a scene without footage")},
        "in": {"transition": pick(trans, "how this scene comes in")},
        "picture": {"file": {"type": "media", "media": "picture", "why": "Browse, drop a photo or clip here, or pick one from Media"}, "from": num(0, 600, 0.1, "start of the clip, in seconds", 0),
                    "size": num(0.5, 1.4, 0.01, "how big the photo sits on the page", 1), "angle": num(-12, 12, 0.5, "turn a still photo left (-) or right (+)", 0),
                    "push": num(-0.2, 0.2, 0.01, "a slow zoom in (+) or out (-) while the scene plays", 0), "label": text("a small caption under the photo"),
                    "frame": pick(FRAMES, "clouds or ink round the picture")},
        "look": {"photo": pick(PHOTOS, "how the photo is printed"), "darken": num(0, 0.6, 0.01, "darken the picture", 0)},
        "shape": {"shape": pick(SHAPES, "what sits behind the print"), "shape_colour": colour("the colour of the shape behind the photo", accent=True)},
        "words": {"text": text("words of a title or text scene", True), "caption": text("words beside a picture", True),
                  "caption_big": text("the word set big on this scene's caption card"),
                  "caption_order": pick(("normal", "big-first"), "stack captions: big-first puts the big word on top and the rest flat under it", "normal"),
                  "caption_place": pick(("auto", "top", "middle", "bottom", "top-left", "top-right", "bottom-left", "bottom-right"),
                                        "where this scene's caption card sits; auto: Venus picks from the picture", "auto"),
                  "caption_small": pick(("auto", "above", "below"), "stack captions: where the small words sit, around the big word", "auto"),
                  "caption_small_x": num(-0.5, 0.5, 0.005, "stack captions: move the small words left (-) or right (+), or drag them in the picture", 0),
                  "caption_small_y": num(-0.5, 0.5, 0.005, "stack captions: move the small words up (-) or down (+)", 0),
                  "caption_above_x": num(-0.5, 0.5, 0.005, "stack captions: move only the row above the big word left (-) or right (+), or drag it in the picture", 0),
                  "caption_above_y": num(-0.5, 0.5, 0.005, "stack captions: move only the row above the big word up (-) or down (+)", 0),
                  "caption_below_x": num(-0.5, 0.5, 0.005, "stack captions: move only the row below the big word left (-) or right (+), or drag it in the picture", 0),
                  "caption_below_y": num(-0.5, 0.5, 0.005, "stack captions: move only the row below the big word up (-) or down (+)", 0),
                  "caption_big_x": num(-0.5, 0.5, 0.005, "stack captions: move the big word left (-) or right (+), or drag it in the picture", 0),
                  "caption_big_y": num(-0.5, 0.5, 0.005, "stack captions: move the big word up (-) or down (+)", 0),
                  "subtitle": text("small line under a title"), "who": text("who said it"),
                  "year": text("archive: the year beside the photo"), "tag": text("archive: one word in the red tag"),
                  "detail": text("archive: a short typed line under the tag"), "credit": text("an opening credit, Role|Name"),
                  "big_words": {"type": "list", "why": "the huge words"},
                  "size": num(0.4, 2.5, 0.05, "size of the words", 1), "speed": num(0.05, 1.5, 0.01, "seconds between words", None),
                  "delay": num(0, 5, 0.05, "wait before the first word", 0.25), "align": pick(("left", "centre", "right")),
                  "caps": flag("capitals"),
                  "font": pick(WORD_FONTS, "the type for this scene's words", None,
                               {"sans": "Clean sans", "serif": "Book serif", "serif-italic": "Serif italic", "tall": "Tall and narrow",
                                "typewriter": "Typewriter", "hand": "Handwritten"}),
                  "weight": pick(WORD_WEIGHTS, "how heavy the words are"),
                  "colour": {"type": "colour", "accent": False, "swatches": True, "why": "colour of the words; the big word keeps the accent colour"},
                  "x": num(-0.5, 0.5, 0.005, "move the words left (-) or right (+), or use Move words and drag them in the picture", 0),
                  "y": num(-0.5, 0.5, 0.005, "move the words up (-) or down (+)", 0)},
        "marks": {"callout": {"type": "callout", "why": "a loop and a label pointing at one spot"},
                  "note": text("a handwritten note by the arrow"), "colour": colour("colour of the marks"),
                  "show": flag("show the automatic label or arrow", True)},
        "graphic": {k: {"type": "json", "why": ""} for k in nd.PART_KEYS["graphic"]},
    }



# Where the finished video is going: Venus draws at 1080p; a copy is made to suit
# the place it will be posted. 4K is the 1080p video enlarged with care: YouTube
# streams 4K uploads at a higher quality, so the video looks sharper there.
EXPORTS = {
    "made": {"name": "as made", "scale": 1, "crf": 20},
    "instagram": {"name": "Instagram", "scale": 1, "crf": 18, "cap": 12},
    "youtube": {"name": "YouTube", "scale": 2, "crf": 16},
}
QUALITY = {"small": 24, "standard": 20, "best": 16}


def export_job(export: dict | None) -> dict | None:
    """The extra copy to make after a render (None: the render itself is the file)."""
    e = export or {}
    base = dict(EXPORTS.get(e.get("for") or "made", EXPORTS["made"]))
    if e.get("size") in ("1080", "4k"):
        base["scale"] = 2 if e["size"] == "4k" else 1
    if e.get("quality") in QUALITY:
        base["crf"] = QUALITY[e["quality"]]
    if (e.get("for") or "made") == "made" and base["scale"] == 1 and base["crf"] == 20:
        return None
    bits = [b for b in ((e.get("for") if e.get("for") in ("instagram", "youtube") else ""), "4k" if base["scale"] == 2 else "",
                        {16: "best", 24: "small"}.get(base["crf"], "")) if b]
    base["tag"] = "-".join(bits) or "copy"
    # a ceiling on the bitrate, so a grainy look can't swell the file: what the platforms ask for, and no more
    cap = min(base.get("cap", 99), 30 if base["scale"] == 2 else {16: 20, 20: 14, 24: 6}.get(base["crf"], 14))
    base["rate"] = ["-maxrate", f"{cap}M", "-bufsize", f"{cap * 2}M"]
    return base


def _dims(p: Path) -> tuple[int, int]:
    out = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries", "stream=width,height", "-of", "csv=p=0", str(p)],
                         capture_output=True, text=True, check=True).stdout.strip()  # nosec B603
    w, h = out.split(",")[:2]
    return int(w), int(h)


# The videos opened lately, from any folder, for Recent videos (kept on this computer only).
def _recent_file() -> Path:
    return Path(os.environ.get("VENUS_HOME") or Path.home() / ".venus") / "recent.json"


def recent() -> list[dict]:
    try:
        rows = json.loads(_recent_file().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    out = []
    for r in rows if isinstance(rows, list) else []:
        p = Path(str(r.get("path", "")))
        if p.name.endswith(".nodes.json") and p.exists():
            out.append({"path": str(p), "name": str(r.get("name") or p.name[:-len(".nodes.json")]), "folder": p.parent.name,
                        "at": time.strftime("%d %b, %H:%M", time.localtime(float(r.get("t", 0)) or p.stat().st_mtime))})
    return out[:12]


def remember(path: Path, name: str = "") -> None:
    f = _recent_file()
    try:
        rows = json.loads(f.read_text(encoding="utf-8")) if f.exists() else []
        rows = [r for r in rows if isinstance(r, dict) and r.get("path") != str(path)] if isinstance(rows, list) else []
        rows.insert(0, {"path": str(path), "name": name, "t": time.time()})
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text(json.dumps(rows[:20], indent=1), encoding="utf-8")
    except OSError:
        pass  # a list of recent videos is a nicety; never stop Studio for it


class Studio:
    def __init__(self, path: Path):
        self.path = path.resolve()
        self.lock = threading.RLock()
        self._plays: dict[str, threading.Lock] = {}  # one lock per draft file being built
        self.cache = self.path.parent / ".venus-cache" / "studio"
        self.cache.mkdir(parents=True, exist_ok=True)
        self.history: list[str] = []
        self.future: list[str] = []
        self.version = 0
        self.mtime = 0.0
        self.text = ""
        self.by_ai: dict[str, float] = {}  # node id -> when the AI (or anything outside Studio) changed it
        self.render = {"state": "idle"}
        self.proc = None  # the render running now, so Stop can end it
        self.playing: dict[str, str] = {}
        self.upd: dict = {}  # new-version check and the update in progress
        self.dirs: dict = {}  # the three directions, when asked for
        self.port = 8765
        self._load(first=True)

    # ------------------------------------------------------------ the file
    def _load(self, first: bool = False) -> None:
        text = self.path.read_text(encoding="utf-8")
        if text == self.text:
            self.mtime = self.path.stat().st_mtime
            return
        old = None if first else json.loads(self.text)
        doc = json.loads(text)
        if old is not None:  # changed outside Studio: by the person's AI, or by hand
            before = {n["id"]: nd.node_hash(n) for n in old["nodes"]}
            before_asks = {n["id"]: json.dumps(n.get("ask"), sort_keys=True) for n in old["nodes"]}
            now = time.time()
            for n in doc["nodes"]:
                if before.get(n["id"]) != nd.node_hash(n) or before_asks.get(n["id"]) != json.dumps(n.get("ask"), sort_keys=True):
                    self.by_ai[n["id"]] = now
            self.history.append(self.text)
            self.future.clear()
        self.text, self.doc = text, doc
        self.mtime = self.path.stat().st_mtime
        self.version += 1

    def poll(self) -> None:
        with self.lock:
            try:
                if self.path.stat().st_mtime != self.mtime:
                    self._load()
            except (OSError, ValueError):
                pass  # half-written by someone else; read it next time

    def _save(self, doc: dict) -> None:
        problems = nd.check(doc)
        if not problems:
            from . import story

            try:
                story.load(self.path, nd.to_storyboard(doc))
            except SystemExit as e:
                problems = [x.strip() for x in str(e).splitlines()[1:]] or [str(e)]
        if problems:
            raise ValueError("; ".join(problems))
        self.history.append(self.text)
        self.future.clear()
        nd.write(self.path, doc)
        self.text = self.path.read_text(encoding="utf-8")
        self.doc = json.loads(self.text)
        self.mtime = self.path.stat().st_mtime
        self.version += 1

    def change(self, fn) -> None:
        with self.lock:
            doc = copy.deepcopy(self.doc)
            try:
                fn(doc)
            except SystemExit as e:
                raise ValueError(str(e))
            self._save(doc)

    def undo(self, redo: bool = False) -> None:
        with self.lock:
            src, dst = (self.future, self.history) if redo else (self.history, self.future)
            if not src:
                raise ValueError("nothing to " + ("redo" if redo else "undo"))
            dst.append(self.text)
            text = src.pop()
            self.path.write_text(text, encoding="utf-8")
            self.text, self.doc = text, json.loads(text)
            self.mtime = self.path.stat().st_mtime
            self.version += 1

    # ------------------------------------------------------------- state
    def storyboard(self) -> dict:
        from . import story

        sb = nd.effective(story.load(self.path, nd.to_storyboard(self.doc)))
        return sb

    def state(self) -> dict:
        from .storycheck import empty

        with self.lock:
            doc = self.doc
            sb = nd.effective(nd.to_storyboard(doc))
            last = nd.read_last(self.path)
            changed = [c for c in nd.changes(doc, last) if not c.startswith("-")]
            scenes = []
            for k, sn in enumerate(nd.scenes_of(doc)):
                sc = sb["scenes"][k]
                styled = {}
                for u in sn.get("use") or []:
                    for name, v in ((nd.find(doc, u) or {}).get("params") or {}).items():
                        key = nd._style_key(name)
                        if key:
                            styled[key] = {"value": v, "from": u}
                scenes.append({"id": sn["id"], "n": k + 1, "styled": styled, "type": (sn.get("params") or {}).get("type"),
                               "seconds": float(sc.get("seconds", 3.0)), "use": sn.get("use") or [],
                               "graph": nd.graph(doc, sn["id"]),
                               "key": self._key(sb, k), "label": str(sc.get("caption") or sc.get("text") or sc.get("title")
                                                                      or sc.get("value") or "")[:60],
                               "beat": sc.get("beat"), "unwritten": bool(sc.get("_job")) and bool(empty(sc))})
            now = time.time()
            return {"version": self.version, "file": self.path.name, "doc": doc, "scenes": scenes, "idea": sb.get("_idea"),
                    "aspect": sb.get("aspect", "16:9"), "design": sb.get("design"), "transition": sb.get("transition", "crossfade"),
                    "byAI": [k for k, t in self.by_ai.items() if now - t < 600], "changed": changed,
                    "built": last.get("built"), "canUndo": bool(self.history), "canRedo": bool(self.future),
                    "render": self.render_state(), "asks": [n["id"] for n in nd.asks(doc)], "problems": nd.check(doc),
                    "aiSeen": nd.ai_seen(self.path), "path": str(self.path.resolve()), "palette": self.palette(sb)}

    def palette(self, sb: dict) -> list:
        """The colours offered for words: the brand kit's when there is one, else plain white
        and black, and always the video's accent."""
        from . import brand

        try:
            kit = brand.load(sb.get("brand"), self.path.parent) if sb.get("brand") is not False else None
        except Exception:
            kit = None
        cols = [[k.replace("_", " ").capitalize(), v.upper()] for k, v in (kit or {}).get("colours", {}).items()] \
            or [["White", "#FFFFFF"], ["Black", "#000000"]]
        acc = brand.hex_of(str(sb.get("accent") or "")) if sb.get("accent") else None
        if acc and acc.upper() not in [c[1] for c in cols]:
            cols.append(["Accent", acc.upper()])
        return cols[:10]

    def _key(self, sb: dict, k: int) -> str:
        sc = sb["scenes"][k]
        keep = {kk: sb.get(kk) for kk in ("design", "accent", "aspect", "label", "background", "style")}
        stamp = []
        for f in (sc.get("file"), sc.get("image")):
            p = Path(f) if f else None
            if p and not p.is_absolute():
                p = self.path.parent / p
            if p and p.exists():
                stamp.append((str(p), p.stat().st_mtime_ns))
        blob = json.dumps([sc, keep, k, len(sb["scenes"]), stamp, 4], sort_keys=True, default=str)
        return hashlib.sha256(blob.encode()).hexdigest()[:14]

    # ----------------------------------------------------------- pictures
    def preview(self, sid: str, at: float) -> Path:
        """A true frame of one scene at a point in it (0 to 1)."""
        with self.lock:
            sb = self.storyboard()
            ids = [n["id"] for n in nd.scenes_of(self.doc)]
        if sid not in ids:
            raise ValueError(f"no scene {sid}")
        k = ids.index(sid)
        sc = sb["scenes"][k]
        d = float(sc.get("seconds", 3.0))
        t = round(max(0.05, min(0.98, at)) * d, 2)
        out = self.cache / f"{self._key(sb, k)}-{t:.2f}.jpg"
        if out.exists():
            return out
        w, h = PREVIEW_SIZES.get(sb.get("aspect", "16:9"), (960, 540))
        from .storycheck import empty

        if sc.get("_job") and empty(sc):  # laid out by the recipe, not written yet: show what this beat is for
            placeholder(sc, k + 1, w, h, out)
            return out
        design = sb.get("design")
        if design and sc["type"] in ("title", "text", "clip", "image"):
            from .paper import plain, still

            first = next((x for x in sb["scenes"] if x["type"] == "title" and x.get("text")), None)
            sc = {**sc, "_design": design, "_accent": sb.get("accent", "#D4F01E"), "_k": k, "_total": len(ids)}
            if design == "mono":
                sc["_label"] = sb.get("label") or (plain(first["text"]) if first else "")
                sc["_words"] = plain(sc.get("text") or sc.get("caption") or "")
            still(sc, w, h, d, t, out)
            return out
        clip = self.play(sid)  # other scenes: a quick draft of the scene, and a frame from it
        subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-ss", f"{t:.2f}", "-i", str(clip), "-frames:v", "1",
                        "-vf", f"scale={w}:{h}", "-q:v", "3", str(out)], check=True, capture_output=True)
        return out

    def play(self, sid: str) -> Path:
        """The scene alone as a quick draft video, to watch it move."""
        with self.lock:
            sb = self.storyboard()
            ids = [n["id"] for n in nd.scenes_of(self.doc)]
        k = ids.index(sid)
        out = self.cache / f"play-{self._key(sb, k)}.mp4"
        with self._once(out):
            if not out.exists():
                approve(self.path, "you, in Studio")  # pressing play on a scene is the creator's yes to it
                self._make(sid, out, VENUS_CAPS_OUT=str(out.with_suffix(".caps.ass")))
        return out

    def _make(self, sid: str, out: Path, **env: str) -> None:
        subprocess.run([sys.executable, "-m", "alvenus", "make", str(self.path), "--scene", sid, "--draft", "--out", str(out)],
                       check=True, capture_output=True, cwd=str(self.path.parent), env={**os.environ, **env})

    def lift(self, sid: str) -> dict:
        """The scene's words lifted off the picture, for moving them by hand in the
        viewer: the picture without its words, and each part of the card (the
        small words, the big word, the rest) as a see-through layer, all at the
        moment every word is in. Boxes are shares of the frame."""
        with self.lock:
            sb = self.storyboard()
            ids = [n["id"] for n in nd.scenes_of(self.doc)]
        if sid not in ids:
            raise ValueError(f"no scene {sid}")
        k = ids.index(sid)
        sc, key = sb["scenes"][k], self._key(sb, k)
        meta = self.cache / f"lift-{key}.json"
        if meta.exists():
            return json.loads(meta.read_text(encoding="utf-8"))
        clip = self.play(sid)
        caps = clip.with_suffix(".caps.ass")
        if not caps.exists():  # a draft made before Studio kept the words apart: make it once more
            with self._once(clip):
                self._make(sid, clip, VENUS_CAPS_OUT=str(caps))
        d = float(sc.get("seconds", 3.0))
        rows = [r for r in (caps.read_text(encoding="utf-8").splitlines() if caps.exists() else []) if r.startswith("Dialogue:")]
        if not rows:
            return {"layers": []}
        sec = lambda s: (lambda h, m, x: int(h) * 3600 + int(m) * 60 + float(x))(*s.split(":"))
        times = [(sec(r.split(",")[1]), sec(r.split(",")[2])) for r in rows]
        t = max(0.05, min(max(a for a, _ in times) + 0.45, min(b for _, b in times) - 0.05, d - 0.05))
        head = [r for r in caps.read_text(encoding="utf-8").splitlines() if not r.startswith("Dialogue:")]
        stack = sb.get("caption_style") == "stack" and bool(sc.get("caption"))
        parts: dict[str, list[str]] = {}
        for r in rows:
            f = r[len("Dialogue:"):].split(",")
            layer, style, name = f[0].strip(), f[3], f[4]
            part = (name if name in ("above", "below", "big") else "big" if layer == "3" else "above" if layer == "2" else "rest") \
                if stack and style == "Cap" else "rest" if stack else "all"
            parts.setdefault(part, []).append(r)
        clean = self.cache / f"clean-{key}.mp4"
        with self._once(clean):
            if not clean.exists():
                self._make(sid, clean, VENUS_NO_CAPS="1")
        w, h = PREVIEW_SIZES.get(sb.get("aspect", "16:9"), (960, 540))
        bg = self.cache / f"lift-{key}-bg.jpg"
        subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-ss", f"{t:.2f}", "-i", str(clean), "-frames:v", "1",
                        "-vf", f"scale={w}:{h}", "-q:v", "3", str(bg)], check=True, capture_output=True)
        from . import brand, style as style_

        with self.lock:  # the creator's own fonts, as in the video
            brand.font_setup(sb.get("fonts"))
            fonts = style_.fonts_dir()
            brand.reset_fonts()
        layers = []
        for part, mine in parts.items():
            png = self.cache / f"lift-{key}-{part}.png"
            box, ink = _layer(head + mine, t, w, h, fonts, png)
            if box:
                layers.append({"part": part, "url": f"/api/lift.png?name={png.name}", "box": box, "ink": ink or box})
        out = {"layers": layers, "bg": f"/api/lift.png?name={bg.name}", "at": round(t / d, 3), "size": [w, h]}
        meta.write_text(json.dumps(out), encoding="utf-8")
        return out

    def _once(self, out: Path) -> threading.Lock:
        """One lock per draft file: a frame preview and Play (or two clicks) wait for one build
        instead of building the same draft at once and deleting each other's working files."""
        with self.lock:
            return self._plays.setdefault(out.name, threading.Lock())

    def draft(self) -> Path:
        """The whole video as a quick draft, to play it from start to end with a timeline."""
        with self.lock:
            sb = self.storyboard()
        keys = [self._key(sb, k) for k in range(len(sb["scenes"]))]
        rest = {k: v for k, v in sb.items() if k != "scenes"}
        tag = hashlib.sha256(json.dumps([keys, rest], sort_keys=True, default=str).encode()).hexdigest()[:14]
        out = self.cache / f"all-{tag}.mp4"
        with self._once(out):
            if not out.exists():
                approve(self.path, "you, in Studio")  # playing the whole video is the creator's yes to what is on screen
                subprocess.run([sys.executable, "-m", "alvenus", "make", str(self.path), "--draft", "--no-mark", "--out", str(out)],
                               check=True, capture_output=True, cwd=str(self.path.parent))
        return out

    # ----------------------------------------------------------- media
    def _inside(self, rel: str) -> Path:
        """A path the page asked about, only ever inside this project's folder."""
        root = self.path.parent.resolve()
        p = (root / rel).resolve()
        if p != root and root not in p.parents:
            raise ValueError("that file is outside this project")
        return p

    def media(self) -> list[dict]:
        """Photos, clips and sound in the project folder, and where each is used."""
        root = self.path.parent.resolve()
        with self.lock:
            doc = copy.deepcopy(self.doc)
        used: dict[str, list[str]] = {}
        for n in doc.get("nodes", []):
            for k, v in (n.get("params") or {}).items():
                if k in ("file", "music", "voiceover") and isinstance(v, str) and v:
                    where = {"music": "music", "voiceover": "voice"}.get(k) or n["id"].split(".")[0]
                    try:
                        key = str(self._inside(v).relative_to(root))
                    except ValueError:
                        key = v
                    used.setdefault(key, []).append(where)
        stem = self.path.name.split(".")[0]
        out, seen = [], 0
        for p in sorted(root.rglob("*")):
            rel = p.relative_to(root)
            if any(x.startswith(".") for x in rel.parts) or len(rel.parts) > 4 or not p.is_file():
                continue
            kind = MEDIA_KIND.get(p.suffix.lower())
            if not kind or p.name.startswith(stem + ".") or p.name.startswith(stem + "-v"):  # the video's own renders stay out
                continue
            seen += 1
            if seen > 500:
                break
            out.append({"path": str(rel), "name": p.name, "kind": kind, "size": p.stat().st_size,
                        "used": used.get(str(rel), []), "t": p.stat().st_mtime})
        out.sort(key=lambda m: (not m["used"], -m["t"]))
        return out

    def upload(self, name: str, src, length: int) -> str:
        """A file the creator dropped or picked: copied into the project's media folder. Returns its path in the project."""
        import re

        if length <= 0 or length > MEDIA_MAX:
            raise ValueError("that file is empty or too big to bring in (8 GB at most)")
        stem, dot, ext = Path(name).name.rpartition(".")
        if not dot or "." + ext.lower() not in MEDIA_KIND:
            raise ValueError("Venus takes photos, clips and sound files (for example jpg, png, mp4, mov, mp3, wav)")
        stem = re.sub(r"[^\w\-]+", "-", stem).strip("-")[:60] or "file"
        folder = self.path.parent / "media"
        folder.mkdir(exist_ok=True)
        dest, k = folder / f"{stem}.{ext.lower()}", 2
        if dest.exists() and dest.stat().st_size == length:  # the same file brought in again: keep the one already here
            left = length
            while left > 0:
                chunk = src.read(min(left, 1 << 20))
                if not chunk:
                    break
                left -= len(chunk)
            return str(dest.relative_to(self.path.parent))
        while dest.exists():
            dest, k = folder / f"{stem}-{k}.{ext.lower()}", k + 1
        part = dest.with_name(dest.name + ".part")
        left = length
        with part.open("wb") as fh:
            while left > 0:
                chunk = src.read(min(left, 1 << 20))
                if not chunk:
                    break
                fh.write(chunk)
                left -= len(chunk)
        if left:
            part.unlink(missing_ok=True)
            raise ValueError("the file did not arrive whole; try again")
        part.rename(dest)
        return str(dest.relative_to(self.path.parent))

    def thumb(self, rel: str) -> tuple[Path, str]:
        """A small picture of a media file: the photo itself, or one frame of a clip."""
        p = self._inside(rel)
        kind = MEDIA_KIND.get(p.suffix.lower())
        if not p.is_file() or kind not in ("picture", "clip"):
            raise ValueError("no picture for that file")
        if kind == "picture" and p.suffix.lower() in (".jpg", ".jpeg", ".png", ".webp", ".gif"):
            return p, {".png": "image/png", ".webp": "image/webp", ".gif": "image/gif"}.get(p.suffix.lower(), "image/jpeg")
        tag = hashlib.sha256(f"{p}:{p.stat().st_mtime_ns}".encode()).hexdigest()[:14]
        out = self.cache / f"thumb-{tag}.jpg"
        if not out.exists():
            subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", *(["-ss", "1"] if kind == "clip" else []), "-i", str(p),
                            "-frames:v", "1", "-vf", "scale=320:-2", "-q:v", "4", str(out)], check=True, capture_output=True)
            if not out.exists():  # a clip shorter than a second: its first frame
                subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(p), "-frames:v", "1", "-vf", "scale=320:-2",
                                str(out)], check=True, capture_output=True)
        return out, "image/jpeg"

    def clip_info(self, rel: str) -> dict:
        from .media import duration

        p = self._inside(rel)
        return {"duration": round(duration(p), 3), "kind": MEDIA_KIND.get(p.suffix.lower())}

    def filmstrip(self, rel: str) -> Path:
        """Ten small frames across a clip, side by side, to pick where it starts."""
        from .media import duration

        p = self._inside(rel)
        tag = hashlib.sha256(f"strip:{p}:{p.stat().st_mtime_ns}".encode()).hexdigest()[:14]
        out = self.cache / f"strip-{tag}.jpg"
        if not out.exists():
            d = max(0.5, duration(p))
            subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(p), "-vf",
                            f"fps={10 / d:.5f},scale=120:-2,tile=10x1", "-frames:v", "1", "-q:v", "5", str(out)],
                           check=True, capture_output=True)
        return out

    def wave(self, which: str) -> Path:
        """The music or the voice as a thin waveform, over the length of the whole video."""
        with self.lock:
            sb = self.storyboard()
        f = sb.get({"music": "music", "voice": "voiceover"}[which])
        if not f:
            raise ValueError(f"no {which} yet")
        p = self._inside(f) if not Path(f).is_absolute() else Path(f)
        if not p.exists():
            raise ValueError(f"{which} file not found")
        total = sum(float(x.get("seconds", 3.0)) for x in sb["scenes"]) or 1
        tag = hashlib.sha256(f"wave:{p}:{p.stat().st_mtime_ns}:{total:.2f}".encode()).hexdigest()[:14]
        out = self.cache / f"wave-{tag}.png"
        if not out.exists():
            col = "0x2B4A78" if which == "voice" else "0x5A5F6B"
            subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", *([] if which == "voice" else ["-stream_loop", "-1"]),
                            "-t", f"{total:.2f}", "-i", str(p), "-filter_complex",
                            f"[0:a]aformat=channel_layouts=mono,apad=whole_dur={total:.2f},showwavespic=s=1600x40:colors={col}:scale=sqrt",
                            "-frames:v", "1", str(out)], check=True, capture_output=True)
        return out

    def story_check(self) -> dict:
        """The story check on what is on screen, for the creator to read before Render."""
        from . import storycheck
        from .approval import content

        f = storycheck.check(content(self.path))
        sb = content(self.path)
        return {"weak": [x.line() for x in storycheck.weak(f)], "notes": [x.line() for x in f if x.level == "note"],
                "question": storycheck.question(sb, f), "promise": storycheck.promise(sb),
                "openings": storycheck.openings(sb, f),
                "unwritten": [x.scene for x in f if x.level == "weak" and x.what.startswith("no ") and x.what.endswith(" yet")]}

    def start_render(self, anyway: bool = False, export: dict | None = None) -> None:
        chk = self.story_check()
        if chk["unwritten"]:
            raise ValueError("not written yet: scene " + ", ".join(map(str, chk["unwritten"])) +
                             ". Your AI fills them in; then press Render.")
        if chk["weak"] and not anyway:
            raise ValueError("STORY:" + json.dumps({"weak": chk["weak"], "question": chk["question"],
                                                    "openings": chk["openings"]}))
        with self.lock:
            if self.render.get("state") == "running":
                raise ValueError("a render is already running")
            name = self.path.name[:-len(".nodes.json")] if self.path.name.endswith(".nodes.json") else self.path.stem
            out = self.path.with_name(name + ".mp4")
            self.render = {"state": "running", "started": time.time(), "video": out.name}

        approve(self.path, "you, in Studio")  # pressing Render is the creator's yes to what is on screen
        try:
            from . import storycheck, taste
            from .approval import content

            sb = content(self.path)
            taste.approved(self.path, sb, storycheck.check(sb))  # what still stands is how this creator likes it
        except Exception:  # nosec B110 - learning is a bonus and must never stop a render
            pass

        prog = self.cache / "render-progress.json"
        prog.unlink(missing_ok=True)
        self.render["progress"] = str(prog)

        def go():
            env = dict(os.environ, VENUS_PROGRESS=str(prog))
            group = {"start_new_session": True} if os.name == "posix" else {"creationflags": getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)}
            p = subprocess.Popen([sys.executable, "-m", "alvenus", "make", str(self.path), "--out", str(out)],  # nosec B603
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, cwd=str(self.path.parent), env=env, **group)
            self.proc = p
            text = p.communicate()[0] or ""
            tail = [x for x in text.strip().splitlines() if x.strip()][-6:]
            stopped = self.render.get("stopping")
            files, ok = [out.name], p.returncode == 0 and not stopped
            if ok and (job := export_job(export)):
                try:
                    prog.write_text(json.dumps({"stage": "exporting"}), encoding="utf-8")
                    files.insert(0, self.export(out, job).name)
                except (OSError, subprocess.CalledProcessError) as e:
                    tail.append(f"the {job['name']} copy could not be made ({e})")
            if ok:
                try:
                    self.save_version("Rendered", auto=True)
                except (OSError, ValueError):
                    pass
            self.render = {"state": "stopped" if stopped else "done" if p.returncode == 0 else "failed", "video": files[0], "files": files, "log": tail,
                           "started": self.render["started"], "seconds": round(time.time() - self.render["started"])}
            self.proc = None

        threading.Thread(target=go, daemon=True).start()

    def stop_render(self) -> None:
        """Stop the render in progress (the last finished video, if any, stays as it was)."""
        p = getattr(self, "proc", None)
        if self.render.get("state") != "running" or p is None:
            raise ValueError("no render is running")
        self.render["stopping"] = True
        if os.name == "posix":  # the make and every ffmpeg it started
            import signal
            try:
                os.killpg(p.pid, signal.SIGTERM)
                return
            except OSError:
                pass
        p.terminate()

    def export(self, src: Path, job: dict) -> Path:
        """A copy of the finished video made for where it is going (see export_job)."""
        import shutil

        out = src.with_name(f"{src.stem}-{job['tag']}.mp4")
        part = out.with_name("." + out.name + ".part.mp4")
        w, h = _dims(src)
        k = job["scale"]
        vf = f"scale={round(w * k / 2) * 2}:{round(h * k / 2) * 2}:flags=lanczos" if k != 1 else "null"
        cmd = ["ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(src), "-vf", vf, "-c:v", "libx264", "-preset", "medium",
               "-crf", str(job["crf"]), "-profile:v", "high", "-pix_fmt", "yuv420p", *job.get("rate", []),
               "-c:a", "aac", "-b:a", "256k" if k != 1 else "192k", "-ar", "48000", "-movflags", "+faststart", str(part)]
        subprocess.run(cmd, check=True, capture_output=True)  # nosec B603
        shutil.move(str(part), str(out))
        return out

    # ------------------------------------------------------- saved versions
    def _vdir(self) -> Path:
        stem = self.path.name[:-len(".nodes.json")] if self.path.name.endswith(".nodes.json") else self.path.stem
        return self.path.with_name(stem + ".versions")

    def save_version(self, name: str = "", auto: bool = False) -> dict:
        """Keep the video as it is now, to come back to (a copy of the node file beside it)."""
        name = re.sub(r"\s+", " ", str(name or "")).strip()[:60] or ("Rendered" if auto else "Saved by you")
        with self.lock:
            text = self.text
        d = self._vdir()
        d.mkdir(exist_ok=True)
        old = sorted(d.glob("*.nodes.json"))
        if old and old[-1].read_text(encoding="utf-8") == text:  # nothing changed since the last one: just rename it
            if not auto:
                meta = old[-1].with_suffix("").with_suffix(".txt")
                meta.write_text(name, encoding="utf-8")
            return self._vinfo(old[-1])
        stamp = time.strftime("%Y%m%d-%H%M%S")
        f = d / f"{stamp}.nodes.json"
        n = 1
        while f.exists():
            n += 1
            f = d / f"{stamp}-{n}.nodes.json"
        f.write_text(text, encoding="utf-8")
        f.with_suffix("").with_suffix(".txt").write_text(name, encoding="utf-8")
        autos = [x for x in sorted(d.glob("*.nodes.json")) if self._vinfo(x)["name"] == "Rendered"]
        for x in autos[:-20]:  # keep the last 20 automatic ones; the ones you named stay
            x.unlink(missing_ok=True)
            x.with_suffix("").with_suffix(".txt").unlink(missing_ok=True)
        return self._vinfo(f)

    def _vinfo(self, f: Path) -> dict:
        meta = f.with_suffix("").with_suffix(".txt")
        name = meta.read_text(encoding="utf-8").strip() if meta.exists() else "Saved"
        try:
            doc = json.loads(f.read_text(encoding="utf-8"))
            sb = nd.effective(nd.to_storyboard(doc))
            scenes, secs = len(sb["scenes"]), round(sum(float(x.get("seconds", 3.0)) for x in sb["scenes"]))
        except (OSError, ValueError, KeyError, SystemExit):
            scenes, secs = 0, 0
        return {"id": f.name[:-len(".nodes.json")], "name": name, "scenes": scenes, "seconds": secs,
                "at": time.strftime("%d %b, %H:%M", time.localtime(f.stat().st_mtime))}

    def versions(self) -> list[dict]:
        d = self._vdir()
        return [self._vinfo(f) for f in sorted(d.glob("*.nodes.json"), reverse=True)] if d.is_dir() else []

    def restore_version(self, vid: str) -> None:
        """Go back to a saved version (Undo brings you back to where you were)."""
        if not re.fullmatch(r"[0-9]{8}-[0-9]{6}(-[0-9]+)?", str(vid)):
            raise ValueError("no such version")
        f = self._vdir() / f"{vid}.nodes.json"
        if not f.exists():
            raise ValueError("no such version")
        saved = json.loads(f.read_text(encoding="utf-8"))
        if not (isinstance(saved, dict) and "venus_nodes" in saved):
            raise ValueError("that version can't be read")
        self.change(lambda d: (d.clear(), d.update(copy.deepcopy(saved))))

    def reveal(self, name: str) -> None:
        """Show a finished video in the computer's own file window."""
        p = self._inside(name)
        if not p.exists():
            raise ValueError("that file is not there any more")
        if sys.platform == "darwin":
            cmd = ["open", "-R", str(p)]
        elif os.name == "nt":
            cmd = ["explorer", "/select,", str(p)]
        else:
            cmd = ["xdg-open", str(p.parent)]
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)  # nosec B603

    def render_state(self) -> dict:
        """The render, with where it stands while it runs (scene k of n)."""
        r = {k: v for k, v in self.render.items() if k != "progress"}
        if r.get("state") == "running" and self.render.get("progress"):
            try:
                r.update(json.loads(Path(self.render["progress"]).read_text(encoding="utf-8")))
            except (OSError, ValueError):
                pass
        return r

    def start_directions(self) -> dict:
        """Lay the storyboard out three ways (your look, the opposite energy, tighter) with frames of each."""
        from . import directions as dr

        if self.dirs.get("state") == "running":
            return {"state": "running"}
        self.dirs = {"state": "running", "started": time.time()}

        def go():
            try:
                dirs, md, jpg = dr.write(self.path)
                self.dirs = {"state": "done", "sheet": str(jpg), "list": [
                    {"tag": d["tag"], "name": d["name"], "why": d["why"], "style": d["style"], "seconds": d["seconds"],
                     "scenes": len(d["storyboard"]["scenes"]), "glance": d["glance"]} for d in dirs]}
            except (Exception, SystemExit) as e:  # never leave the page waiting
                self.dirs = {"state": "failed", "why": str(e)[-300:]}
        threading.Thread(target=go, daemon=True).start()
        return {"state": "running"}

    def pick_direction(self, tag: str) -> None:
        stem = self.path.name[:-len(".nodes.json")] if self.path.name.endswith(".nodes.json") else self.path.stem
        f = self.path.with_name(stem + ".directions") / f"{tag.upper()}.json"
        if tag.upper() not in ("A", "B", "C") or not f.exists():
            raise ValueError("make the three directions first")
        v = json.loads(f.read_text(encoding="utf-8"))
        self.change(lambda d: d.update(nodes=nd.to_nodes(v)["nodes"]))  # one step: Undo brings the old one back

    def update_state(self, now: bool = False) -> dict:
        from . import update as up

        u = self.upd
        if u.get("busy"):
            return {"busy": True, "log": list(u.get("log", []))}
        if u.get("done"):  # report how it went once (on success Studio restarts on the new version)
            u["done"] = False
            return {"busy": False, "result": u.get("result"), "check": u.get("check")}
        if now or "check" not in u:
            def go():
                u["check"] = up.check(quiet_cache=not now)
            if now:
                go()
            elif not u.get("checking"):
                u["checking"] = True
                threading.Thread(target=go, daemon=True).start()
        return {"check": u.get("check"), "busy": False}

    def start_update(self) -> dict:
        """Install the new version in the background, then restart Studio on it (the page reloads itself)."""
        from . import update as up

        u = self.upd
        if u.get("busy"):
            return {"busy": True}
        u.update(busy=True, log=[], done=False)

        def go():
            try:
                res = up.install(log=lambda m: u["log"].append(m))
            except SystemExit as e:
                res = {"ok": False, "why": str(e)}
            except Exception as e:  # never leave the page waiting
                res = {"ok": False, "why": f"{type(e).__name__}: {e}"}
            u.update(busy=False, done=True, result=res)
            if res.get("ok"):  # start the new Studio in place of this one, on the same file and port
                time.sleep(1.2)
                restart([str(self.path)])
        threading.Thread(target=go, daemon=True).start()
        return {"busy": True}


def restart(args: list[str]) -> None:
    """Start Studio again in place of this process, on the same port (the page reloads itself)."""
    os.execv(sys.executable, [sys.executable, "-m", "alvenus", "studio", *args, "--port", str(_PORT[0]), "--no-open"])  # nosec B606


_PORT = [8765]


def _layer(ass: list[str], t: float, w: int, h: int, fonts: Path, out: Path):
    """Draw caption rows alone at time t as a see-through picture. libass writes no
    see-through, so the rows are drawn over black and over white, and the
    difference gives how solid each pixel is. Returns (box, ink): the shares of
    the frame the layer covers (soft edge included) and its solid letters."""
    import tempfile

    import numpy as np
    from PIL import Image

    with tempfile.TemporaryDirectory() as d:
        a = Path(d) / "l.ass"
        a.write_text("\n".join(ass) + "\n", encoding="utf-8")
        pics = []
        for c in ("black", "white"):
            p = Path(d) / f"{c}.png"
            esc = lambda x: str(x).replace("\\", "/").replace(":", r"\:").replace("'", r"\'")
            flt = f"subtitles='{esc(a)}':fontsdir='{esc(fonts)}'"
            subprocess.run(["ffmpeg", "-nostdin", "-y", "-v", "error", "-f", "lavfi", "-i", f"color=c={c}:s={w}x{h}:r=25:d={t + 0.2:.2f}",
                            "-vf", flt, "-ss", f"{t:.2f}", "-frames:v", "1", "-pix_fmt", "rgb24", str(p)], check=True, capture_output=True)
            pics.append(np.asarray(Image.open(p).convert("RGB")).astype(np.float32))
    b, wh = pics
    al = np.clip(255 - (wh - b).mean(axis=2), 0, 255)
    rgb = np.clip(b * 255 / np.maximum(al[..., None], 1), 0, 255) * (al[..., None] > 0)
    Image.fromarray(np.dstack([rgb, al]).astype(np.uint8), "RGBA").save(out)

    def share(mask):
        ys, xs = np.nonzero(mask)
        if not len(xs):
            return None
        return [round(xs.min() / w, 4), round(ys.min() / h, 4), round((xs.max() + 1) / w, 4), round((ys.max() + 1) / h, 4)]
    return share(al > 8), share(al > 170)


def placeholder(sc: dict, n: int, w: int, h: int, out: Path) -> None:
    """A beat the AI has not written yet: its name and its job, on ivory, so the creator sees the shape of the video."""
    from PIL import Image, ImageDraw

    from .paper import _font

    img = Image.new("RGB", (w, h), (246, 242, 234))
    d = ImageDraw.Draw(img)
    u = min(w, h)
    m = round(u * 0.08)
    d.rounded_rectangle((m // 2, m // 2, w - m // 2, h - m // 2), radius=round(u * 0.04), outline=(201, 193, 181), width=2)
    small = _font("DMMono-Regular.ttf", round(u * 0.035))
    big = _font("InstrumentSerif-Italic.ttf", round(u * 0.085))
    body = _font("LibreBaskerville-Regular.ttf", round(u * 0.036))
    d.text((m, m), f"SCENE {n} · {str(sc.get('beat') or '').upper()} · {float(sc.get('seconds', 3)):g} s", fill=(43, 74, 120), font=small)
    d.text((m, m + round(u * 0.07)), str(sc.get("beat") or "scene").capitalize(), fill=(34, 32, 29), font=big)
    words, line, y = str(sc.get("_job") or "").split(), "", m + round(u * 0.2)
    for wd in words + [None]:
        trial = (line + " " + wd).strip() if wd else line
        if wd is None or d.textlength(trial, font=body) > w - 2 * m:
            d.text((m, y), line, fill=(94, 88, 80), font=body)
            y += round(u * 0.055)
            line = wd or ""
        else:
            line = trial
    d.text((m, h - m - round(u * 0.04)), "waiting for your AI to write it", fill=(140, 131, 120), font=small)
    img.save(out, quality=90)


def _ours(h) -> bool:
    """Is this request from Studio's own page? Studio listens only on this computer, but any website
    open in the same browser can still send it requests. So: the address asked for must be Studio's own
    (a website's name pointed at this computer is refused), and anything that reads or changes the video
    must come from Studio's page, not from another site."""
    port = h.server.server_address[1]
    own = {f"127.0.0.1:{port}", f"localhost:{port}"}
    if (h.headers.get("Host") or "").strip().lower() not in own:
        return False
    if h.command == "GET" and not urlparse(h.path).path.startswith("/api/"):
        return True  # the page itself and its fonts: opening Studio from a link is fine
    origin = h.headers.get("Origin")
    if origin is not None and urlparse(origin).netloc.lower() not in own:
        return False
    return (h.headers.get("Sec-Fetch-Site") or "same-origin").lower() in ("same-origin", "none")


def _refuse(h) -> None:
    body = b'{"error": "Studio only takes requests from its own page"}'
    h.send_response(403)
    h.send_header("Content-Type", "application/json")
    h.send_header("Content-Length", str(len(body)))
    h.end_headers()
    h.wfile.write(body)


def home_handler(folder: Path):
    """Studio with no file open: the welcome page, with the "Describe your video" box and the videos in this folder."""
    page = (Path(__file__).with_name("studio_home.html")).read_text(encoding="utf-8")

    def projects() -> list[dict]:
        out = []
        for p in sorted(list(folder.glob("*.nodes.json")) + list(folder.glob("*/*.nodes.json")),
                        key=lambda p: p.stat().st_mtime, reverse=True)[:30]:
            out.append({"path": str(p.relative_to(folder)), "name": p.name[:-len(".nodes.json")],
                        "at": time.strftime("%d %b, %H:%M", time.localtime(p.stat().st_mtime))})
        return out

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, code, body: bytes, kind: str):
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj).encode(), "application/json")

        def do_GET(self):
            if not _ours(self):
                return _refuse(self)
            u = urlparse(self.path)
            if u.path == "/":
                return self._send(200, page.encode(), "text/html; charset=utf-8")
            if u.path.startswith("/fonts/"):
                f = Path(__file__).with_name("studio_fonts") / Path(u.path).name
                kind = {".woff2": "font/woff2", ".png": "image/png", ".svg": "image/svg+xml", ".ico": "image/x-icon"}.get(f.suffix)
                if kind and f.exists():
                    return self._send(200, f.read_bytes(), kind)
            if u.path == "/api/home":
                from . import brief as br
                from .presets import PRESETS

                return self._json({"home": True, "folder": str(folder), "projects": projects(), "recent": recent(),
                                   "kinds": [[k, br.NAMES[k], br.RECIPES[k]["about"]] for k in br.KINDS],
                                   "looks": [[k, v.get("about", ""), look_name(k)] for k, v in PRESETS.items() if not v.get("talk")]})
            if u.path == "/api/state":
                return self._json({"home": True})
            self._json({"error": "not found"}, 404)

        def do_POST(self):
            if not _ours(self):
                return _refuse(self)
            u = urlparse(self.path)
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n) or b"{}")
            try:
                if u.path == "/api/idea":
                    from . import ideas

                    e = ideas.create(body.get("text", ""), folder, body.get("kind") or "", body.get("seconds") or None,
                                     body.get("aspect") or "", body.get("look") or "")
                    threading.Timer(0.6, lambda: restart([e["nodes"]])).start()
                    return self._json({"opening": e["nodes"], "id": e["id"]})
                if u.path == "/api/open":
                    known = {p["path"] for p in projects()}
                    elsewhere = {r["path"] for r in recent()}
                    if body.get("path") not in known | elsewhere:
                        raise ValueError("that video is not in this folder")
                    go = body["path"] if body["path"] in elsewhere and body["path"] not in known else str(folder / body["path"])
                    threading.Timer(0.6, lambda: restart([go])).start()
                    return self._json({"opening": body["path"]})
            except (ValueError, OSError) as e:
                return self._json({"error": str(e)}, 400)
            self._json({"error": "unknown"}, 404)

    return H


def handler(st: Studio):
    page = (Path(__file__).with_name("studio.html")).read_text(encoding="utf-8")

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):  # quiet
            pass

        def _send(self, code: int, body: bytes, kind: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code: int = 200) -> None:
            self._send(code, json.dumps(obj, default=str).encode(), "application/json")

        def _file(self, p: Path, kind: str) -> None:
            size = p.stat().st_size
            rng = self.headers.get("Range")
            if rng and kind == "video/mp4":  # browsers seek videos with ranges
                a, _, b = rng.replace("bytes=", "").partition("-")
                a = int(a or 0)
                b = min(int(b) if b else size - 1, size - 1)
                self.send_response(206)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Range", f"bytes {a}-{b}/{size}")
                self.send_header("Accept-Ranges", "bytes")
                self.send_header("Content-Length", str(b - a + 1))
                self.end_headers()
                with p.open("rb") as fh:
                    fh.seek(a)
                    left = b - a + 1
                    while left > 0:
                        chunk = fh.read(min(left, 1 << 20))
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                        left -= len(chunk)
                return
            self._send(200, p.read_bytes(), kind)

        def do_GET(self):
            if not _ours(self):
                return _refuse(self)
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            try:
                from .paper import LAYERS, TOOL_ON, TOOLS

                if u.path == "/":
                    return self._send(200, page.encode(), "text/html; charset=utf-8")
                if u.path.startswith("/fonts/"):  # the interface's own type, served from the package (nothing is fetched)
                    f = Path(__file__).with_name("studio_fonts") / Path(u.path).name
                    kind = {".woff2": "font/woff2", ".png": "image/png", ".svg": "image/svg+xml", ".ico": "image/x-icon"}.get(f.suffix)  # type, logo and tab icon
                    if kind and f.exists():
                        return self._send(200, f.read_bytes(), kind)
                if u.path == "/api/update":  # is a new Venus ready? (checked quietly, a few times a day)
                    return self._json(st.update_state(q.get("now") == "1"))
                if u.path == "/api/directions":
                    return self._json(st.dirs or {"state": "none"})
                if u.path == "/api/directions.jpg" and st.dirs.get("sheet") and Path(st.dirs["sheet"]).exists():
                    return self._file(Path(st.dirs["sheet"]), "image/jpeg")
                if u.path == "/api/state":
                    st.poll()
                    return self._json(st.state())
                if u.path == "/api/schema":
                    return self._json({"schema": schema(), "stages": [[a, b, list(c)] for a, b, c in nd.STAGES],
                                       "bypass": list(nd.BYPASS), "what": nd.WHAT, "file": st.path.name,
                                       "partKeys": {k: list(v) for k, v in nd.PART_KEYS.items()},
                                       "tools": {k: {p: list(r) for p, r in v.items()} for k, v in TOOLS.items()},
                                       "toolOn": {k: list(v) for k, v in TOOL_ON.items()}, "layers": list(LAYERS)})
                if u.path == "/api/preview":
                    return self._file(st.preview(q["scene"], float(q.get("at", 0.6))), "image/jpeg")
                if u.path == "/api/lift":
                    return self._json(st.lift(q["scene"]))
                if u.path == "/api/lift.png":
                    name = q.get("name", "")
                    if not re.fullmatch(r"lift-[0-9a-f]{14}-(bg\.jpg|(above|below|big|rest|all)\.png)", name) or not (st.cache / name).exists():
                        raise ValueError("no such picture")
                    return self._file(st.cache / name, "image/jpeg" if name.endswith(".jpg") else "image/png")
                if u.path == "/api/play":
                    return self._file(st.play(q["scene"]), "video/mp4")
                if u.path == "/api/draft":
                    return self._file(st.draft(), "video/mp4")
                if u.path == "/api/clipinfo":
                    return self._json(st.clip_info(q["file"]))
                if u.path == "/api/filmstrip":
                    return self._file(st.filmstrip(q["file"]), "image/jpeg")
                if u.path == "/api/wave":
                    return self._file(st.wave(q.get("which", "music")), "image/png")
                if u.path == "/api/media":
                    return self._json({"media": st.media()})
                if u.path == "/api/versions":
                    return self._json({"versions": st.versions()})
                if u.path == "/api/recent":
                    return self._json({"recent": [r for r in recent() if Path(r["path"]) != st.path]})
                if u.path == "/api/thumb":
                    f, kind = st.thumb(q["file"])
                    return self._file(f, kind)
                if u.path == "/api/video":
                    v = st.path.with_name(st.render.get("video") or "")
                    if st.render.get("video") and v.exists():
                        return self._file(v, "video/mp4")
                    return self._json({"error": "no video yet"}, 404)
            except (ValueError, KeyError, subprocess.CalledProcessError) as e:
                msg = e.stderr.decode(errors="replace")[-400:] if isinstance(e, subprocess.CalledProcessError) and e.stderr else str(e)
                return self._json({"error": msg}, 400)
            self._json({"error": "not found"}, 404)

        def do_POST(self):
            if not _ours(self):
                return _refuse(self)
            u = urlparse(self.path)
            n = int(self.headers.get("Content-Length") or 0)
            if u.path == "/api/upload":  # a dropped or picked file arrives as the raw body, its name in a header
                from urllib.parse import unquote

                try:
                    return self._json({"path": st.upload(unquote(self.headers.get("X-Name") or "file"), self.rfile, n)})
                except ValueError as e:
                    return self._json({"error": str(e)}, 400)
            body = json.loads(self.rfile.read(n) or b"{}")
            try:
                op = u.path.rsplit("/", 1)[-1]
                if op == "set":
                    st.change(lambda d: [nd.set_param(d, t, v, body.get("force", False)) for t, v in body["changes"]])
                elif op == "describe":
                    did = []
                    st.change(lambda d: did.extend(nd.describe(d, body["node"], body["text"], body.get("stage"))))
                    return self._json({"did": did, "state": st.state()})
                elif op == "tool_add":
                    made = []
                    st.change(lambda d: made.append(nd.add_tool(d, body["scene"], body["tool"], body["on"], **(body.get("params") or {}))))
                    if body.get("before"):
                        st.change(lambda d: nd.move_tool(d, made[0], before=body["before"]))
                    return self._json({"made": made[0], "state": st.state()})
                elif op == "tool_copy":
                    made = []

                    def dup(d):
                        t = nd.find(d, body["node"])
                        if not t or t["kind"] != "tool":
                            raise SystemExit("only a tool can be duplicated here; scenes copy from the strip")
                        p = {k: v for k, v in t["params"].items() if k not in ("tool", "on")}
                        made.append(nd.add_tool(d, t["of"], t["params"]["tool"], t["params"]["on"], **p))
                    st.change(dup)
                    return self._json({"made": made[0], "state": st.state()})
                elif op == "tool_toggle":
                    st.change(lambda d: nd.toggle_tool(d, body["node"], body.get("on", True)))
                elif op == "tool_move":
                    st.change(lambda d: nd.move_tool(d, body["node"], body.get("on"), body.get("before")))
                elif op == "layers":
                    st.change(lambda d: nd.set_layers(d, body["scene"], body["order"]))
                elif op == "lock":
                    st.change(lambda d: nd.lock(d, [body["node"]], body.get("on", True)))
                elif op == "switch":
                    st.change(lambda d: nd.switch(d, body["scene"], body["stage"], body.get("on", True)))
                elif op == "use":
                    st.change(lambda d: nd.use(d, body["style"], [body["scene"]], body.get("on", True)))
                elif op == "move":
                    st.change(lambda d: nd.move(d, body["scene"], body.get("after"), body.get("before"), body.get("first", False)))
                elif op == "copy":
                    st.change(lambda d: nd.copy_scene(d, body["scene"]))
                elif op == "remove":
                    st.change(lambda d: nd.remove(d, body["node"]))
                elif op == "clear":  # the person has seen what the AI changed
                    st.by_ai.clear()
                elif op == "undo":
                    st.undo()
                elif op == "redo":
                    st.undo(redo=True)
                elif op == "render":
                    st.start_render(bool(body.get("anyway")), body.get("export") if isinstance(body.get("export"), dict) else None)
                elif op == "version_save":
                    return self._json({"saved": st.save_version(str(body.get("name") or "")), "state": st.state()})
                elif op == "version_restore":
                    st.restore_version(str(body.get("id", "")))
                elif op == "reveal":
                    st.reveal(str(body.get("file", "")))
                elif op == "open_recent":  # another video from Recent videos: Studio starts again on it
                    if str(body.get("path")) not in {r["path"] for r in recent()}:
                        raise ValueError("that video is not in Recent videos")
                    threading.Timer(0.6, lambda: restart([str(body["path"])])).start()
                    return self._json({"restarting": True})
                elif op == "render_stop":
                    st.stop_render()
                elif op == "directions":
                    return self._json(st.start_directions())
                elif op == "direction_pick":
                    st.pick_direction(str(body.get("tag", "")))
                elif op == "check":
                    return self._json(st.story_check())
                elif op == "home":  # "New video": back to the welcome page, in the folder Studio was started from
                    threading.Timer(0.6, lambda: restart([])).start()
                    return self._json({"restarting": True})
                elif op == "update":  # the person pressed Update: back up, install, check, roll back on failure
                    return self._json(st.start_update())
                else:
                    return self._json({"error": "unknown"}, 404)
            except (ValueError, KeyError) as e:
                return self._json({"error": str(e)}, 400)
            self._json({"state": st.state()})

    return H


def serve(path: Path | None, port: int = 8765, open_browser: bool = True) -> None:
    if path is not None and not nd.is_nodes(path):
        raise SystemExit(f"{path} is not a node file; make one with: alvenus nodes init STORYBOARD.json")
    st = Studio(path) if path is not None else None
    h = handler(st) if st else home_handler(Path.cwd())
    for p in range(port, port + 20):
        try:
            # (after a restart the old socket may linger for a moment: try the same port a few times first)
            for _ in range(20 if p == port else 1):
                try:
                    srv = ThreadingHTTPServer(("127.0.0.1", p), h)
                    break
                except OSError:
                    time.sleep(0.15)
            else:
                raise OSError
            break
        except OSError:
            continue
    else:
        raise SystemExit("no free port for Studio")
    _PORT[0] = p
    if st:
        st.port = p
        remember(st.path, str(((nd.find(st.doc, "settings") or {}).get("params") or {}).get("title") or ""))
    url = f"http://127.0.0.1:{p}/"
    print(f"Venus is open at {url} (press Ctrl+C to close it)")
    if st is None:
        print("Describe a video on the welcome page; your AI picks it up with: alvenus ideas")
    else:
        print(f"Your AI can work on the same file: alvenus nodes show {path}; descriptions you write wait in: alvenus nodes listen {path}")
    if open_browser:
        import webbrowser

        threading.Timer(0.6, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nStudio closed")
