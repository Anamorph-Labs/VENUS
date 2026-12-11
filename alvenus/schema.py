"""Strict JSON schema inspection and unknown-key validation with fuzzy suggestions."""

from __future__ import annotations

import difflib
import json
from pathlib import Path
from typing import Any

from . import archive, brief, charts, codecard, cut, easing, grade, paper, presets, story, style

SCHEMA_KINDS: tuple[str, ...] = ("storyboard", "brief", "brand", "plan", "montage", "recipe", "grade")

ASPECTS = ("16:9", "9:16", "4:5", "1:1")
RESOLUTIONS = ("1080", "4k")

STORYBOARD_TOP_KEYS: tuple[str, ...] = (
    "aspect", "resolution", "size", "fps", "look", "style", "accent", "accent_words",
    "background", "bg", "design", "brand", "brand_exceptions", "fonts", "music",
    "music_lufs", "music_duck", "music_open", "music_stop", "voiceover", "voice_words",
    "voice_words_at", "voice_gap", "caption_sync", "caption_style", "caption_words",
    "captions", "sound_effects", "sfx_volume", "sound_lift", "transition",
    "transition_seconds", "cut_on_beat", "camera", "easing", "shutter_angle",
    "motion_samples", "progress", "end_card", "end_card_seconds", "title_style",
    "quote_style", "letterbox", "lower_third_style", "credits", "label", "how_to",
    "venus_mark", "brief", "scenes",
)

SCENE_KEYS: tuple[str, ...] = (
    "type", "beat", "seconds", "text", "caption", "caption_big", "caption_order",
    "caption_place", "caption_small", "caption_small_x", "caption_small_y",
    "caption_big_x", "caption_big_y", "caption_above_x", "caption_above_y",
    "caption_below_x", "caption_below_y", "caption_times", "big_words", "subtitle",
    "title", "label", "value", "who", "year", "tag", "detail", "credit", "font",
    "file", "from", "image", "left", "right", "push", "move", "darken", "background",
    "bg", "frame", "alive", "scan_lift", "card", "camera_move", "sky_to", "water_from",
    "crop", "drop", "page", "pin", "grow", "callout", "note", "stamp", "strike",
    "notes", "bars", "series", "labels", "chart_type", "kind", "unit", "center_label",
    "colors", "cards", "columns", "code", "language", "lang", "mode", "chrome",
    "theme", "steps", "highlight", "focus", "added", "removed", "line_numbers",
    "filename", "points", "lines", "slope", "name", "items", "pins", "route", "chat",
    "small", "texture", "to", "style", "screen", "arrive", "place", "transition",
    "easing", "shutter_angle", "motion_samples", "layers", "tools", "cast", "why",
    *sorted(paper.CONTROLS),
)

BRIEF_KEYS: tuple[str, ...] = tuple(brief.QUESTIONS.keys()) + ("notes", "brand", "resolution")

BRAND_KEYS: tuple[str, ...] = (
    "name", "colours", "colors", "background", "text", "accent", "accent_words", "fonts", "exceptions",
)

PLAN_KEYS: tuple[str, ...] = (
    "help", "script", "takes", "out", "aspect", "resolution", "captions", "model",
    "max_pause", "keep_pauses", "beat", "scene_beat", "music", "music_lufs",
    "music_duck", "voice_gap", "title", "end_card", "look", "caption_style",
    "accent", "transition", "title_style", "transition_seconds", "preset", "reframe",
    "broll_dir", "voice", "progress", "talk", "talk_set", "letterbox", "datestamp",
    "lower_third_style", "noise_db", "min_silence", "beat_sync", "sound_effects",
    "punch_in", "slow_push_ins", "picks", "chosen_now", "broll", "lower_thirds",
    "cards", "push_ins", "highlights", "stats", "charts", "line_charts", "quotes",
    "maps", "timelines", "kinetic", "chapters", "layouts", "places",
    "export_timeline", "export_stems",
)

MONTAGE_KEYS: tuple[str, ...] = (
    "music", "out", "aspect", "resolution", "fps", "look", "look_filter", "title",
    "accent", "title_style", "recipe", "place", "datestamp", "letterbox", "band",
    "band_words", "band_end", "export_timeline", "export_stems", "shots",
)

RECIPE_KEYS: tuple[str, ...] = ("refs", "parts", "look", "shape", "resolution", "length", "on_beat")

GRADE_KEYS: tuple[str, ...] = (
    "kind", "input", "out", "exposure", "gamma", "lift", "highlights", "saturation",
    "timestamps", "source", "measured", "stills",
)

_CARD_KEYS = {"label", "value", "delta", "note", "span", "highlight", "sparkline", "color"}
_SERIES_KEYS = {"name", "values", "color"}
_PART_KEYS = {"ref", "from", "to", "take"}
_SHOT_KEYS = {"clip", "start", "length", "speed", "speed_end", "push", "flash", "gain", "why", "pulse", "beat", "frame", "fx", "fxo", "into", "turn"}

_INTERNAL_KEYS = {
    "_job", "_why", "_spans", "_redrawn", "_scene_files", "_place", "_no_cache",
    "_cache_dir", "_stems_dir", "_k", "_dir", "_bg", "_accent", "_fonts", "_verse",
    "_howto", "_len", "_seg", "_move", "_drop", "_pile", "_grow_to", "_exit",
    "_design", "_total", "_label", "_words", "_page_text", "_page_times",
    "_easing", "_shutter_angle", "_motion_samples", "_uncropped", "_branded",
}

SCHEMAS: dict[str, dict[str, Any]] = {
    "storyboard": {
        "description": "Storyboard JSON for `alvenus make` and `alvenus check`.",
        "required": ["scenes"],
        "keys": list(STORYBOARD_TOP_KEYS),
        "scene_keys": list(SCENE_KEYS),
        "enums": {
            "aspect": list(ASPECTS),
            "resolution": list(RESOLUTIONS),
            "transition": sorted(cut.TRANSITIONS),
            "title_style": list(style.TITLE_STYLES),
            "look": list(style.LOOKS),
            "style": list(presets.PRESETS),
            "design": list(paper.DESIGNS),
            "scene.type": sorted(story.KINDS),
            "scene.chart_type": list(charts.CHART_KINDS),
            "scene.mode": list(codecard.MODES),
            "scene.theme": list(codecard.THEMES),
            "scene.chrome": list(codecard.CHROMES),
            "scene.frame": list(archive.FRAMES),
            "scene.easing": list(easing.EASING_NAMES) + ["cubic-bezier(x1,y1,x2,y2)"],
        },
    },
    "brief": {
        "description": "Creative brief JSON for `alvenus brief` and `alvenus storyboard`.",
        "required": ["idea", "audience", "point", "kind", "seconds", "aspect", "mood"],
        "keys": list(BRIEF_KEYS),
        "enums": {"aspect": list(ASPECTS), "resolution": list(RESOLUTIONS)},
    },
    "brand": {
        "description": "Brand kit JSON with colours, roles and font files.",
        "required": ["colours"],
        "keys": list(BRAND_KEYS),
        "enums": {"accent_words": ["ivory-italic", "ivory", "italic", "#RRGGBB"]},
    },
    "plan": {
        "description": "Edit plan JSON (<out>.plan.json) for `alvenus cut --plan`.",
        "required": ["script", "takes"],
        "keys": list(PLAN_KEYS),
        "enums": {
            "aspect": list(ASPECTS),
            "resolution": list(RESOLUTIONS),
            "transition": sorted(cut.TRANSITIONS),
            "export_timeline": ["otio", "fcpxml", "xml", "edl", "all"],
        },
    },
    "montage": {
        "description": "Montage plan JSON (<out>.montage.json) for `alvenus montage --plan`.",
        "required": ["music", "shots"],
        "keys": list(MONTAGE_KEYS),
        "enums": {
            "aspect": list(ASPECTS),
            "resolution": list(RESOLUTIONS),
            "export_timeline": ["otio", "fcpxml", "xml", "edl", "all"],
        },
    },
    "recipe": {
        "description": "Reference-edit recipe JSON for `alvenus blend`.",
        "required": ["refs", "parts"],
        "keys": list(RECIPE_KEYS),
        "enums": {"shape": list(ASPECTS), "resolution": list(RESOLUTIONS)},
    },
    "grade": {
        "description": "Direct video colour-grade plan (<out>.grade.json) for `alvenus grade --plan`.",
        "required": ["input", "out"],
        "keys": list(GRADE_KEYS),
        "enums": {},
    },
}


def _suggest(key: str, allowed: set[str] | tuple[str, ...] | list[str]) -> str:
    hits = difflib.get_close_matches(str(key), sorted(str(a) for a in allowed), n=2, cutoff=0.55)
    if hits:
        return f"Did you mean '{hits[0]}'?"
    return ""


def _err(path: str, code: str, message: str, suggestion: str = "") -> dict[str, str]:
    out = {"path": path, "code": code, "message": message}
    if suggestion:
        out["suggestion"] = suggestion
    return out


def _check_unknown(obj: dict, allowed: set[str], prefix: str, errors: list[dict], allow_internal: bool = False) -> None:
    for k in obj:
        if allow_internal and k in _INTERNAL_KEYS:
            continue
        if k not in allowed:
            sug = _suggest(k, allowed)
            errors.append(_err(f"{prefix}.{k}" if prefix else k, "unknown_key", f"unknown key {k!r}", sug))


def detect_kind(data: Any, path: Path | None = None) -> str:
    if not isinstance(data, dict):
        return "storyboard"
    if "scenes" in data:
        return "storyboard"
    if data.get("kind") == "grade" or ("input" in data and "out" in data and any(k in data for k in ("exposure", "gamma", "lift", "highlights", "saturation"))):
        return "grade"
    if "refs" in data and "parts" in data:
        return "recipe"
    if "shots" in data and "music" in data:
        return "montage"
    if "colours" in data or "colors" in data:
        return "brand"
    if "picks" in data or "takes" in data:
        return "plan"
    if "idea" in data or "playback" in data or "creator_yes" in data:
        return "brief"
    if path is not None:
        name = path.name.lower()
        for k in SCHEMA_KINDS:
            if k in name:
                return k
    return "storyboard"


def validate(data: Any, kind: str | None = None, path: Path | None = None) -> dict:
    if not isinstance(data, dict):
        return {
            "ok": False,
            "kind": kind or "unknown",
            "errors": [_err("$", "invalid_type", "root JSON value must be an object")],
        }
    resolved = kind or detect_kind(data, path)
    if resolved not in SCHEMAS:
        return {
            "ok": False,
            "kind": resolved,
            "errors": [_err("$", "unknown_schema", f"unknown schema {resolved!r}", _suggest(resolved, SCHEMA_KINDS))],
        }
    errors: list[dict[str, str]] = []
    if resolved == "storyboard":
        _validate_storyboard(data, errors)
    elif resolved == "brief":
        _validate_brief(data, errors)
    elif resolved == "brand":
        _validate_brand(data, errors)
    elif resolved == "plan":
        _validate_plan(data, errors)
    elif resolved == "montage":
        _validate_montage(data, errors)
    elif resolved == "recipe":
        _validate_recipe(data, errors)
    elif resolved == "grade":
        _validate_grade(data, errors)
    return {"ok": len(errors) == 0, "kind": resolved, "errors": errors}


def _check_motion_fields(obj: dict, prefix: str, errors: list[dict]) -> None:
    if obj.get("easing") is not None and not easing.is_valid_easing(obj["easing"]):
        sug = _suggest(str(obj["easing"]), easing.EASING_NAMES)
        errors.append(_err(f"{prefix}.easing" if prefix else "easing", "invalid_enum", f"invalid easing {obj['easing']!r}", sug))
    if obj.get("shutter_angle") is not None:
        try:
            ang = float(obj["shutter_angle"])
            if not (0.0 <= ang <= 360.0):
                errors.append(_err(f"{prefix}.shutter_angle" if prefix else "shutter_angle", "out_of_range", "shutter_angle must be between 0 and 360"))
        except (TypeError, ValueError):
            errors.append(_err(f"{prefix}.shutter_angle" if prefix else "shutter_angle", "invalid_type", "shutter_angle must be a number"))
    if obj.get("motion_samples") is not None:
        try:
            ms = int(obj["motion_samples"])
            if not (1 <= ms <= 16):
                errors.append(_err(f"{prefix}.motion_samples" if prefix else "motion_samples", "out_of_range", "motion_samples must be between 1 and 16"))
        except (TypeError, ValueError):
            errors.append(_err(f"{prefix}.motion_samples" if prefix else "motion_samples", "invalid_type", "motion_samples must be an integer"))


def _validate_storyboard(sb: dict, errors: list[dict]) -> None:
    _check_unknown(sb, set(STORYBOARD_TOP_KEYS), "", errors, allow_internal=True)
    if sb.get("aspect") is not None and sb["aspect"] not in ASPECTS:
        errors.append(_err("aspect", "invalid_enum", f"aspect {sb['aspect']!r} not in {ASPECTS}", _suggest(str(sb["aspect"]), ASPECTS)))
    if sb.get("resolution") is not None and str(sb["resolution"]).lower() not in RESOLUTIONS:
        errors.append(_err("resolution", "invalid_enum", f"resolution {sb['resolution']!r} not in {RESOLUTIONS}"))
    if sb.get("transition") is not None and sb["transition"] not in cut.TRANSITIONS:
        errors.append(_err("transition", "invalid_enum", f"unknown transition {sb['transition']!r}", _suggest(str(sb["transition"]), cut.TRANSITIONS)))
    _check_motion_fields(sb, "", errors)
    if isinstance(sb.get("brief"), dict):
        _check_unknown(sb["brief"], set(BRIEF_KEYS), "brief", errors, allow_internal=False)
    scenes = sb.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        errors.append(_err("scenes", "required", "storyboard must include a non-empty 'scenes' list"))
        return
    scene_allowed = set(SCENE_KEYS)
    for idx, sc in enumerate(scenes):
        sp = f"scenes[{idx}]"
        if not isinstance(sc, dict):
            errors.append(_err(sp, "invalid_type", "scene entry must be an object"))
            continue
        _check_unknown(sc, scene_allowed, sp, errors, allow_internal=True)
        stype = sc.get("type")
        if not stype:
            errors.append(_err(f"{sp}.type", "required", "scene requires 'type'"))
        elif stype not in story.KINDS:
            errors.append(_err(f"{sp}.type", "invalid_enum", f"unknown scene type {stype!r}", _suggest(str(stype), story.KINDS)))
        if sc.get("seconds") is not None:
            try:
                if float(sc["seconds"]) <= 0:
                    errors.append(_err(f"{sp}.seconds", "out_of_range", "seconds must be positive"))
            except (TypeError, ValueError):
                errors.append(_err(f"{sp}.seconds", "invalid_type", "seconds must be a number"))
        if sc.get("transition") is not None and sc["transition"] not in cut.TRANSITIONS:
            errors.append(_err(f"{sp}.transition", "invalid_enum", f"unknown transition {sc['transition']!r}", _suggest(str(sc["transition"]), cut.TRANSITIONS)))
        _check_motion_fields(sc, sp, errors)
        if stype == "chart":
            ck = sc.get("chart_type") or sc.get("kind")
            if ck is not None and str(ck).lower() not in charts.CHART_KINDS:
                errors.append(_err(f"{sp}.chart_type", "invalid_enum", f"unknown chart_type {ck!r}", _suggest(str(ck), charts.CHART_KINDS)))
            if isinstance(sc.get("series"), list):
                for si, ser in enumerate(sc["series"]):
                    if isinstance(ser, dict):
                        _check_unknown(ser, _SERIES_KEYS, f"{sp}.series[{si}]", errors)
        elif stype == "bento":
            cards = sc.get("cards")
            if not isinstance(cards, list) or not cards:
                errors.append(_err(f"{sp}.cards", "required", "bento scene requires non-empty 'cards' list"))
            else:
                for ci, card in enumerate(cards):
                    if isinstance(card, dict):
                        _check_unknown(card, _CARD_KEYS, f"{sp}.cards[{ci}]", errors)
        elif stype == "code":
            if sc.get("mode") is not None and str(sc["mode"]).lower() not in codecard.MODES:
                errors.append(_err(f"{sp}.mode", "invalid_enum", f"unknown code mode {sc['mode']!r}", _suggest(str(sc["mode"]), codecard.MODES)))
            if sc.get("theme") is not None and str(sc["theme"]).lower() not in codecard.THEMES:
                errors.append(_err(f"{sp}.theme", "invalid_enum", f"unknown code theme {sc['theme']!r}", _suggest(str(sc["theme"]), codecard.THEMES)))
            if sc.get("chrome") is not None and str(sc["chrome"]).lower() not in codecard.CHROMES:
                errors.append(_err(f"{sp}.chrome", "invalid_enum", f"unknown code chrome {sc['chrome']!r}", _suggest(str(sc["chrome"]), codecard.CHROMES)))


def _validate_brief(d: dict, errors: list[dict]) -> None:
    _check_unknown(d, set(BRIEF_KEYS), "", errors)
    for req in brief.REQUIRED:
        if d.get(req) in (None, ""):
            errors.append(_err(req, "required", f"brief requires {req!r}"))
    if d.get("aspect") is not None and d["aspect"] not in ASPECTS:
        errors.append(_err("aspect", "invalid_enum", f"aspect {d['aspect']!r} not in {ASPECTS}", _suggest(str(d["aspect"]), ASPECTS)))


def _validate_brand(d: dict, errors: list[dict]) -> None:
    _check_unknown(d, set(BRAND_KEYS), "", errors)
    if not (isinstance(d.get("colours"), dict) or isinstance(d.get("colors"), dict)):
        errors.append(_err("colours", "required", "brand kit requires a 'colours' mapping"))


def _validate_plan(d: dict, errors: list[dict]) -> None:
    _check_unknown(d, set(PLAN_KEYS), "", errors)
    if d.get("aspect") is not None and d["aspect"] not in ASPECTS:
        errors.append(_err("aspect", "invalid_enum", f"aspect {d['aspect']!r} not in {ASPECTS}", _suggest(str(d["aspect"]), ASPECTS)))
    if d.get("export_timeline") is not None and d["export_timeline"] not in ("otio", "fcpxml", "xml", "edl", "all"):
        errors.append(_err("export_timeline", "invalid_enum", "choose otio, fcpxml, xml, edl or all"))


def _validate_montage(d: dict, errors: list[dict]) -> None:
    _check_unknown(d, set(MONTAGE_KEYS), "", errors)
    shots = d.get("shots")
    if not isinstance(shots, list):
        errors.append(_err("shots", "required", "montage plan requires a 'shots' list"))
        return
    for idx, sh in enumerate(shots):
        if isinstance(sh, dict):
            _check_unknown(sh, _SHOT_KEYS, f"shots[{idx}]", errors)


def _validate_recipe(d: dict, errors: list[dict]) -> None:
    _check_unknown(d, set(RECIPE_KEYS), "", errors)
    if not isinstance(d.get("refs"), dict) or not d["refs"]:
        errors.append(_err("refs", "required", "recipe requires non-empty 'refs' object"))
    parts = d.get("parts")
    if not isinstance(parts, list) or not parts:
        errors.append(_err("parts", "required", "recipe requires non-empty 'parts' list"))
    else:
        for idx, pt in enumerate(parts):
            if isinstance(pt, dict):
                _check_unknown(pt, _PART_KEYS, f"parts[{idx}]", errors)


def _validate_grade(d: dict, errors: list[dict]) -> None:
    _check_unknown(d, set(GRADE_KEYS), "", errors)
    for req in ("input", "out"):
        if not d.get(req):
            errors.append(_err(req, "required", f"grade plan requires non-empty {req!r}"))
    for key, (lo, hi) in grade.BOUNDS.items():
        val = d.get(key)
        if val is None:
            continue
        try:
            fval = float(val)
        except (TypeError, ValueError):
            errors.append(_err(key, "invalid_type", f"{key} must be a number"))
            continue
        if not (lo <= fval <= hi):
            errors.append(_err(key, "out_of_range", f"{key} must be between {lo:g} and {hi:g}"))


def validate_file(path: Path, kind: str | None = None) -> dict:
    p = Path(path)
    if not p.exists():
        return {"ok": False, "kind": kind or "unknown", "file": str(p), "errors": [_err("$", "file_not_found", f"file not found: {p}")]}
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return {"ok": False, "kind": kind or "unknown", "file": str(p), "errors": [_err("$", "invalid_json", f"could not parse JSON: {e}")]}
    res = validate(data, kind=kind, path=p)
    res["file"] = str(p)
    return res


def describe(kind: str | None = None) -> dict:
    if kind is not None:
        if kind not in SCHEMAS:
            raise ValueError(f"unknown schema {kind!r}; choose from {', '.join(SCHEMA_KINDS)}")
        return {"schema": kind, **SCHEMAS[kind]}
    return {
        "schemas": {k: {"description": v["description"], "required": v["required"], "keys": v["keys"]} for k, v in SCHEMAS.items()},
    }


def format_text(kind: str | None = None) -> str:
    if kind is not None:
        info = describe(kind)
        out = [f"Schema: {kind} — {info['description']}", f"Required keys: {', '.join(info['required'])}", f"Allowed keys ({len(info['keys'])}): {', '.join(info['keys'])}"]
        if "scene_keys" in info:
            out.append(f"Scene keys ({len(info['scene_keys'])}): {', '.join(info['scene_keys'])}")
        return "\n".join(out)
    rows = ["Available schemas (use: alvenus schema KIND or alvenus schema --validate FILE --json):", ""]
    for k, v in SCHEMAS.items():
        rows.append(f"  {k:12} {v['description']}")
    return "\n".join(rows)
