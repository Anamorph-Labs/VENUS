"""Offline craft and reference guides accessible via `alvenus guide [TOPIC]`."""

from __future__ import annotations

import difflib

TOPICS: dict[str, tuple[str, str]] = {
    "how-to": (
        "How-to and walkthrough videos: screen recordings, callouts, following camera and step pacing",
        """# How-to videos

For walkthroughs and tutorials (`"kind": "how-to"` in `brief.json` or `"how_to": true` on a storyboard):

1. Set the brief `"kind": "how-to"` before laying out a storyboard with `alvenus storyboard`.
2. Screen-recording `clip` scenes automatically get `"screen": true` (a camera that follows activity smoothly) and `"slide"` transitions between consecutive screen steps.
3. Add `"callout": {"x": 0.5, "y": 0.4, "label": "Click Export"}` to point directly at a button or panel (coordinates 0..1 across and down the frame).
4. Pair steps with `"code"` scenes (`"mode": "focus"` or `"diff"`, `"chrome": "window"` or `"terminal"`, `"steps": [...]`) to step through snippets clearly without tiny terminal recordings.
5. Keep one clear action per scene (`alvenus check` catches two ideas merged into one beat), show `alvenus stills` at 1x, and build only after approval (`alvenus approve`).""",
    ),
    "speed": (
        "Faster builds: shared 2 GiB LRU scene cache, VENUS_CACHE_MB and --hw auto|off",
        """# Speed & hardware encoding

- Shared LRU cache (`alvenus/cache.py`): scene renders are cached atomically and capped at 2 GiB by default. Override with `VENUS_CACHE_MB=4096` or disable with `VENUS_CACHE_MB=0`.
- Parallel rendering: Venus automatically scales scene worker threads across available CPU cores and deduplicates identical scene keys within a build.
- Hardware H.264 acceleration (`--hw auto|off`): probes `h264_videotoolbox`, `h264_nvenc`, `h264_qsv` and `h264_vaapi` automatically, falling back to `libx264` seamlessly if unavailable. Check status with `alvenus doctor`.
- Inline end mark & single-pass modifiers: active frame modifiers (frames, pins, grows, stamps, strikes, notes) run in one pass, and end marks composite inside the final pass.""",
    ),
    "motion": (
        "Motion physics: springs, cubic-bezier, easings, swish transitions and shutter blur",
        """# Motion physics & timing

- Spring presets (`alvenus/easing.py`): `spring`, `snappy`, `bouncy`, `gentle`, `heavy` (closed-form damped harmonic oscillators).
- Standard curves: `linear`, `ease`, `ease_in`, `ease_out`, `ease_in_out`, `in_quad`..`back_in_out`, or custom `"cubic-bezier(x1, y1, x2, y2)"`.
- Set `"easing"` at storyboard or scene level (applies to push-in/pull-out camera moves, `flow` moves, `stamps`, `strikes`, `notes`, `drop` cards and `archive` scenes).
- `swish` transition: snappy horizontal motion transition with midpoint directional blur (`"transition": "swish"`).
- Motion blur: set `"shutter_angle": 180` (0..360 degrees) and `"motion_samples": 5` (1..16) on scenes, stamps or drops.""",
    ),
    "nle": (
        "Multi-track NLE export (.otio, .fcpxml, .xml, .edl) and audio/alpha stems",
        """# NLE timeline & stems export

- Use `--export-timeline otio|fcpxml|xml|edl|all` on `cut`, `montage`, `blend` or `make`.
  - `.otio`: OpenTimelineIO JSON with Video, Overlay, Voice, Music, SFX tracks and markers.
  - `.fcpxml`: Final Cut Pro XML v1.10 with connected overlay/audio lanes and roles.
  - `.xml`: Final Cut Pro 7 XMEML v5 (also read by Premiere Pro & DaVinci Resolve).
  - `.edl`: CMX3600 EDL with dissolve (`D`) transitions and `M2` hold freezes.
- Use `--export-stems` to write `<out>.stems/` containing `voice.wav`, `music.wav`, `sfx.wav` (48 kHz stereo PCM) and `overlays.mov` (alpha transparency ProRes 4444 / Animation RLE fallback).""",
    ),
    "graphics": (
        "2x SSAA charts (bar, horizontal, grouped, stacked, donut, pie, area), bento and code scenes",
        """# Charts, Bento KPIs & Code scenes

- 2x SSAA final quality: `alvenus/layout.py` draws graphics at 2x scale and LANCZOS-downsamples on final builds; `alvenus stills` renders at 1x and never touches the final cache.
- Chart scenes (`"type": "chart"`): choose `"chart_type"` from `bar`, `horizontal`, `grouped`, `stacked`, `donut`, `pie`, `area`. Supply either `"bars": [[label, value], ...]` or `"series": [{"name": "...", "values": [...]}]` + `"labels": [...]`.
- Bento KPI grids (`"type": "bento"`): `"cards": [{"label": "...", "value": "$12k", "delta": "+14%", "span": 2, "highlight": true, "sparkline": [...]}]`, optional `"columns"`.
- Code scenes (`"type": "code"`): `"code"`, `"language"`, `"mode"` (`reveal|type|focus|diff`), `"chrome"` (`window|terminal|minimal|none`), `"theme"` (`dark|light|midnight|paper`), `"focus"`, and timed `"steps"`.""",
    ),
    "schemas": (
        "Validating JSON files with `alvenus schema` and machine-readable `--json` CLI output",
        """# Schemas & JSON validation

- `alvenus schema`: list supported JSON schemas (`storyboard`, `brief`, `brand`, `plan`, `montage`, `recipe`).
- `alvenus schema storyboard`: inspect allowed keys and enum values.
- `alvenus schema --validate FILE --json`: strict validation catching unknown keys with fuzzy suggestions, missing required fields, and invalid enums.
- Pass `--json` on CLI commands for structured JSON responses and structured `{"ok": false, "error": {...}}` error payloads.""",
    ),
    "storyboard": (
        "Storyboard structure: scene types, pacing beats and clarity checks",
        """# Storyboards & pacing

- Every storyboard needs `"scenes"` (list of scene objects with `"type"` and `"seconds"`).
- Scene types: `title`, `text`, `stat`, `chart`, `line_chart`, `bento`, `code`, `quote`, `timeline`, `map`, `split`, `list`, `compare`, `archive`, `slam`, `date`, `scramble`, `chat`, `clip`, `image`.
- Check every storyboard with `alvenus check FILE`, review 1x previews with `alvenus stills FILE --aspect 16:9 --out stills/`, and record creator consent with `alvenus approve FILE --by "Name"` before running `alvenus make`.""",
    ),
    "brand": (
        "Brand kits: colours, contrast rules and bundled heading/body fonts",
        """# Brand kits

- Check active kit: `alvenus brand show`.
- Save a kit: `alvenus brand set --colour bg=#111317 --colour fg=#F4F1EA --colour accent=#FFD23F --background bg --text fg --accent accent`.
- Include custom fonts via `--heading-font FILE --body-font FILE` (or `"fonts"` inside the kit). Venus warns explicitly when any custom font is missing and falls back to its own.""",
    ),
    "grade": (
        "Direct colour grading on an existing video file while preserving source format and audio",
        """# Grading an existing video (`alvenus grade`)

`alvenus grade` grades a finished clip or master directly without changing its codec, bit depth, pixel format, frame rate, resolution, colour metadata, timecode, or audio stream.

- Controls: `--exposure EV` (`-4..4`), `--gamma` / `--midtones` (`0.2..4.0`), `--lift` / `--blacks` (`-0.5..0.5`), `--highlights` / `--gain` (`0.2..2.5`), `--saturation` (`0..3.0`).
- Workflow:
  1. `alvenus grade master.mov --exposure 0.25 --highlights 0.90 --lift -0.02 --out master-exposure.mov`
     Measures luminance first, selects representative dark, mid and bright scenes (or pass `--at D,M,B`), builds `<out>.grade.jpg` before/after stills and `<out>.grade.json`, and stops without rendering.
  2. Review `<out>.grade.jpg` with the creator and record their consent: `alvenus approve <out>.grade.json --by NAME`.
  3. Re-run `alvenus grade --plan <out>.grade.json` to render in 16-bit RGB and verify original vs new specs.
- Strict format guarantee: audio is copied untouched (`-c:a copy`); if Venus cannot match the exact source codec, profile, bit depth and pixel format (for example ProRes 422 HQ 10-bit `yuv422p10le`), it refuses explicitly instead of falling back to H.264/AAC.""",
    ),
}


def list_topics() -> list[dict[str, str]]:
    return [{"topic": k, "summary": v[0]} for k, v in TOPICS.items()]


def get_topic(name: str) -> dict[str, str]:
    key = str(name or "").strip().lower().replace("_", "-")
    if key not in TOPICS:
        close = difflib.get_close_matches(key, sorted(TOPICS), n=2, cutoff=0.4)
        hint = f"; did you mean '{close[0]}'?" if close else f"; available: {', '.join(TOPICS)}"
        raise KeyError(f"unknown guide topic {name!r}{hint}")
    summary, body = TOPICS[key]
    return {"topic": key, "summary": summary, "content": body}


def format_index() -> str:
    lines = ["Venus guides (run `alvenus guide TOPIC` to read one):", ""]
    for t in list_topics():
        lines.append(f"  {t['topic']:12} {t['summary']}")
    return "\n".join(lines)


def format_topic(name: str) -> str:
    return get_topic(name)["content"]
