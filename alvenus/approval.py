"""No video before the storyboard is approved.

The creator (or their AI, on the creator's word) approves a storyboard with
`alvenus approve FILE --by NAME`. That writes FILE.approved.json beside it:
who, when, and a fingerprint of the storyboard's content. `alvenus make`
builds only when the fingerprint still matches, so a storyboard changed after
approval has to be shown and approved again. Notes for the AI (keys starting
with "_") don't count as content.

Venus Studio stamps approval itself when the creator presses a build or
preview button there: pressing it is the creator's approval of what is on
screen."""

from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path


def _clean(x):
    if isinstance(x, dict):
        return {k: _clean(v) for k, v in sorted(x.items()) if not str(k).startswith("_")}
    if isinstance(x, list):
        return [_clean(v) for v in x]
    return x


def content(path: Path) -> dict:
    """The storyboard a file describes, as written (before paths are resolved)."""
    from . import nodes as nd

    path = Path(path)
    if nd.is_nodes(path):
        sb = nd.to_storyboard(nd.read(path))
        side = path.with_name("brief.json")
        if sb.get("_idea") and side.exists():  # an idea from Studio: the brief file is where the AI keeps it up to date
            try:
                from .brief import QUESTIONS

                b = json.loads(side.read_text(encoding="utf-8"))
                sb["brief"] = {**(sb.get("brief") or {}), **{k: b[k] for k in QUESTIONS if k in b}}
            except (OSError, ValueError):
                pass
        return sb
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise SystemExit(f"{path}: can't read the storyboard ({e})")


def fingerprint(sb: dict) -> str:
    if isinstance(sb, dict) and sb.get("kind") == "grade" and "scenes" not in sb:
        sb = {k: v for k, v in sb.items() if k not in ("source", "measured", "stills")}
    elif isinstance(sb, dict) and "takes" in sb and "picks" in sb and "scenes" not in sb:
        # a cut plan: "chosen_now" records what the last cut used; the choices are "picks" and the settings
        sb = {k: v for k, v in sb.items() if k != "chosen_now"}
    return hashlib.sha256(json.dumps(_clean(sb), sort_keys=True, ensure_ascii=False).encode()).hexdigest()[:16]


def stamp_path(path: Path) -> Path:
    path = Path(path)
    return path.with_name(path.name + ".approved.json") if not path.name.endswith(".json") else path.with_name(path.name[:-5] + ".approved.json")


def approve(path: Path, by: str, note: str = "") -> dict:
    sb = content(path)
    rec = {"approved_by": by, "at": time.strftime("%Y-%m-%d %H:%M"), "fingerprint": fingerprint(sb),
           # what was approved, kept so a later change to an approved part can be shown (see changed_since)
           "approved": _clean(sb)}
    if note:
        rec["note"] = note
    stamp_path(path).write_text(json.dumps(rec, indent=2), encoding="utf-8")
    return rec


def changed_since(path: Path) -> list[tuple[str, list[str]]]:
    """What changed in parts the creator already approved: [(where, [keys])].
    A fix should change only what the creator asked for; anything else listed
    here has to be put back or shown to them. Scenes are matched by content
    first, so adding or moving a scene doesn't count as changing the others."""
    sp = stamp_path(path)
    try:
        old = json.loads(sp.read_text(encoding="utf-8")).get("approved")
    except (OSError, ValueError):
        return []
    if not isinstance(old, dict):
        return []
    cur = _clean(content(path))
    out = []
    top = sorted(k for k in set(old) | set(cur) if k != "scenes" and old.get(k) != cur.get(k))
    if top:
        out.append(("whole video", top))
    now = cur.get("scenes") or []
    olds = old.get("scenes") or []
    kept = {fingerprint(o) for o in olds}
    fresh = [(j, c) for j, c in enumerate(now, 1) if fingerprint(c) not in kept]  # new or edited scenes
    same = {fingerprint(sc) for sc in now}
    for i, o in enumerate(olds, 1):
        if fingerprint(o) in same:
            continue
        # the edited version is the new scene most like it (same picture, same kind, most settings alike)
        best = max(fresh, key=lambda jc: (jc[1].get("file") == o.get("file") and bool(o.get("file")),
                                          sum(1 for k in o if k not in ("type", "seconds") and jc[1].get(k) == o[k]),
                                          jc[1].get("type") == o.get("type"), -abs(jc[0] - i)), default=None)
        if best is None or not any(best[1].get(k) == o[k] for k in o if k != "seconds"):
            out.append((f"scene {i}", ["removed"]))
            continue
        fresh.remove(best)
        c = best[1]
        where = f"scene {i}" if best[0] == i else f"scene {i} (now scene {best[0]})"
        out.append((where, sorted(k for k in set(o) | set(c) if o.get(k) != c.get(k))))
    return out


def status(path: Path) -> tuple[bool, str]:
    """(approved and unchanged since, a plain sentence saying so)."""
    sp = stamp_path(path)
    if not sp.exists():
        return False, "not approved yet"
    try:
        rec = json.loads(sp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False, f"{sp.name} can't be read; approve it again"
    if rec.get("fingerprint") != fingerprint(content(path)):
        return False, f"changed since {rec.get('approved_by', 'someone')} approved it at {rec.get('at', '?')}"
    return True, f"approved by {rec.get('approved_by', '?')} at {rec.get('at', '?')}"


def require(path: Path) -> str:
    ok, why = status(path)
    if not ok:
        raise SystemExit(
            f"{Path(path).name}: {why}. Venus makes a video only from an approved storyboard.\n"
            f"  1. alvenus check {path}      (the story check, and a board to show the creator)\n"
            f"  2. show the creator the board and get their yes\n"
            f"  3. alvenus approve {path} --by NAME\n"
            f"  then make it again.")
    return why


# ---------------------------------------------------------------- stills seen before the yes
# Before any render, the creator sees a still of every scene that is new or
# changed since they last said yes (`alvenus stills FILE --changed`). Drawing
# the stills records which versions of the scenes were shown, in
# FILE.seen.json; `alvenus approve` refuses while a changed scene has no
# still of its current version.


def seen_path(path: Path) -> Path:
    path = Path(path)
    stem = path.name[:-5] if path.name.endswith(".json") else path.name
    return path.with_name(stem + ".seen.json")


def _scene_prints(sb: dict) -> list[str]:
    return [fingerprint(sc) for sc in _clean(sb).get("scenes") or []]


def changed_scenes(path: Path) -> list[int]:
    """Scene numbers (from 1) that are new or edited since the last approval (all of them before the first)."""
    try:
        old = json.loads(stamp_path(path).read_text(encoding="utf-8")).get("approved")
    except (OSError, ValueError):
        old = None
    before = set(_scene_prints(old)) if isinstance(old, dict) else set()
    return [i for i, fp in enumerate(_scene_prints(content(path)), 1) if fp not in before]


def mark_seen(path: Path, numbers: list[int]) -> None:
    """Record that stills of these scenes, as they are now, were drawn to show the creator."""
    prints = _scene_prints(content(path))
    sp = seen_path(path)
    try:
        rec = json.loads(sp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        rec = {}
    have = set(rec.get("scenes") or [])
    have |= {prints[n - 1] for n in numbers if 0 < n <= len(prints)}
    sp.write_text(json.dumps({"scenes": sorted(have), "at": time.strftime("%Y-%m-%d %H:%M")}, indent=1), encoding="utf-8")


def unseen(path: Path) -> list[int]:
    """Changed scenes with no still drawn of their current version."""
    try:
        have = set(json.loads(seen_path(path).read_text(encoding="utf-8")).get("scenes") or [])
    except (OSError, ValueError):
        have = set()
    prints = _scene_prints(content(path))
    return [n for n in changed_scenes(path) if prints[n - 1] not in have]
