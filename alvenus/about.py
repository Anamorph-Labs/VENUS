"""What this Venus can do, and what it can't, for the AI that drives it.

`alvenus about` is the answer an AI checks before it promises the creator
anything. The commands are read from this Venus itself, so the list is never
out of date; the rest is written plainly so the AI can say it in its own words.
"""

from __future__ import annotations

import json

from . import __version__

MAKES = [
    ("a talking-head cut", "a script and takes of someone saying it", "alvenus cut"),
    ("a music edit", "a folder of clips and a song", "alvenus montage"),
    ("a video built scene by scene", "an idea, plus their clips or images (or none)", "alvenus make"),
]

STRENGTHS = [
    "Tells a story: lays an idea out by a story recipe (hook, steps, turn, payoff) and checks the story before anything is made.",
    "Hears every take with a local speech model, picks the best one per line and says why.",
    "Cuts clips to a song: every cut on the beat, the strongest moment on the drop.",
    "Reads reference videos shot by shot and cuts the creator's clips the same way.",
    "Designs thumbnails from a brief the creator answered (what the video is, where it's posted, the feeling, words, picture, their design taste, references): three options in the brand, each checked at feed size, with the reason for every choice; learns a thumbnail style from the creator's references (`alvenus thumbnail --new-brief`, then `--brief`).",
    "Makes true 4K (`--resolution 4k` on cut, montage, make and blend, or `\"resolution\": \"4k\"` in a storyboard): every word, line, chart and drawing is drawn at 3840 x 2160 (2160 x 3840 tall), not a 1080p video enlarged.",
    "Draws crisp 2x SSAA graphics: charts (`bar`, `horizontal`, `grouped`, `stacked`, `donut`, `pie`, `area` from `bars` or `series`+`labels`), bento KPI cards, syntax-highlighted code scenes (`reveal`, `type`, `focus`, `diff`), icons, maps, and designed pages; `alvenus stills` previews stay 1x without polluting the scene cache.",
    "Applies spring physics (`spring`, `snappy`, `bouncy`, `gentle`, `heavy`), `cubic-bezier(...)` curves, `swish` motion transitions, sub-pixel compositing and shutter-angle motion blur (`shutter_angle`, `motion_samples`).",
    "Accelerates renders with a shared 2 GiB LRU scene cache (`VENUS_CACHE_MB`), `--hw auto|off` hardware H.264 encoding (with `libx264` fallback), inline end marks, single-pass modifiers and parallel scene builders.",
    "Validates storyboards, briefs, brand kits, plans and recipes strictly (`alvenus schema --validate`), ships offline guides (`alvenus guide`), and returns structured `--json` errors.",
    "Grades existing video files directly (`alvenus grade`): measures brightness, builds dark/mid/bright before/after stills for approval, grades in 16-bit RGB keeping exact source codec/profile/10-bit pixel format/colour/timecode with untouched audio, and refuses rather than falling back to H.264/AAC.",
    "Uses the creator's brand colours and fonts first, and checks every render against them.",
    "Waits for a clear ask: lays out nothing until the references are read and the creator has agreed to what their AI understood.",
    "Shows a storyboard and stills first (for a cut or a music edit: the plan of takes or shots); makes no video until the creator says yes.",
    "Runs on the creator's computer: nothing is uploaded.",
]

# What Venus does not do, each with what to do instead. Keep every line true
# for the code as it is: an AI repeats these to the creator.
DOES_NOT = [
    ("make AI pictures or AI video", "use the creator's own photos and clips, or Venus's drawn pictures (`alvenus picture`, `icon:` and `scene:` in a storyboard)"),
    ("make a voice or music", "use the creator's own narration and music; Venus makes only sound effects (`alvenus sfx`)"),
    ("write the words for the creator", "you (the AI) write the scenes with the creator; Venus lays out the recipe and checks the story"),
    ("download footage, music or pictures from the internet", "ask the creator for their files; they download anything themselves"),
    ("upload, post or send anything", "the creator posts the finished file; `alvenus suggest` only prints a link they submit themselves"),
    ("recognise faces or read the words on a screen", "its checks measure detail, brightness, colour and movement; look at the frames yourself"),
    ("add detail a clip or photo doesn't have: footage smaller than the video (a 1080p clip in a 4K video) is enlarged and stays as sharp as it was shot",
     "for a sharp 4K video use clips and photos of 4K or larger; Venus names the smaller ones when it builds"),
    ("open or change a Premiere Pro or DaVinci Resolve project", "it writes timelines (.otio, .fcpxml, .xml, .edl) and audio/overlay stems those apps can import"),
]

RULES = [
    "Clarity before anything is made: talk it through with the creator until the ask is clear, ask for references and read each one shot by shot (`alvenus read`), play your understanding back, and start only on their yes.",
    "Check before you promise: run `alvenus about` and `alvenus COMMAND -h`. If Venus can't do it, tell them plainly, offer the closest thing it can do, and offer `alvenus suggest` to ask for it.",
    "Do what the creator asked, and only that. If you think something else should change, ask first.",
    "Say who did what: what Venus measured or chose (its notes and reports) apart from what you chose. Never present your guess as Venus's measurement.",
    "When something goes wrong, say whose step it was. If it was yours (a wrong setting, a misread request, a picture you picked), say so and fix it. If Venus failed, report its exact message.",
    "Speak in your own natural voice, not ours: these lines are for you, not a script. Explain and reply the way you naturally would, in your own words and in the creator's language.",
    "Narration you write for the creator is calm by default: a natural, conversational read at a good pace, no heavy emotion tags or dramatic delivery, unless they ask for it (`voice_direction` in --json).",
    "Report only what happened: a video is ready only when Venus printed its path and the file is there.",
]

VOICE_DIRECTION = ("Calm, natural documentary narration at a good, even pace. Low and steady; conversational, "
                   "like telling a friend a true story. No dramatic emphasis or theatrical emotion.")

PREVIEW = {"studio", "ideas"}  # in preview: not offered to creators yet


def commands(sub) -> list[tuple[str, str]]:
    """Every command this Venus has, with its one-line help, preview ones left out."""
    return [(x.dest, " ".join((x.help or "").split())) for x in sub._choices_actions if x.dest not in PREVIEW]


def facts(sub) -> dict:
    return {
        "venus": __version__,
        "makes": [{"what": w, "from": f, "command": c} for w, f, c in MAKES],
        "good_at": STRENGTHS,
        "does_not": [{"what": w, "instead": i} for w, i in DOES_NOT],
        "commands": [{"name": n, "does": h} for n, h in commands(sub)],
        "rules_for_your_ai": RULES,
        "voice_direction": VOICE_DIRECTION,  # the default read for any narration you write for the creator; theirs wins
        "guide": "AGENTS.md (start with its first section), craft: CRAFT.md",
    }


def text(sub) -> str:
    out = [f"Venus {__version__}: a video editor that tells a story, on the creator's own computer.", "", "It makes:"]
    out += [f"  {w}, from {f}: {c}" for w, f, c in MAKES]
    out += ["", "Good at:"] + [f"  - {s}" for s in STRENGTHS]
    out += ["", "It does not:"] + [f"  - {w}. Instead: {i}." for w, i in DOES_NOT]
    out += ["", "Commands (details: alvenus COMMAND -h):"] + [f"  {n:13} {h}" for n, h in commands(sub)]
    out += ["", "For your AI:"] + [f"  - {r}" for r in RULES]
    return "\n".join(out)


def run(a, sub) -> None:
    print(json.dumps(facts(sub), indent=2) if a.json else text(sub))
