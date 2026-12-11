"""No cut and no music edit before its plan is approved.

`alvenus make` builds only from an approved storyboard. `cut`, `montage` and
`blend` hold the same line with their plans: the first run works out the plan
(the take per line, or the shot per beat), writes it with something to show
the creator, and stops. `alvenus approve PLAN --by NAME` records their yes;
the same command, or `--plan PLAN`, then renders. A changed plan needs a new
yes, exactly like a changed storyboard."""

from __future__ import annotations

import json
from pathlib import Path

from .approval import fingerprint, stamp_path


def kind(d: dict) -> str | None:
    """"cut", "montage", or "grade" when the file is one of their plans, else None (a storyboard)."""
    if not isinstance(d, dict) or "scenes" in d:
        return None
    if d.get("kind") == "grade" and "input" in d and "out" in d:
        return "grade"
    if isinstance(d.get("shots"), list):
        return "montage"
    if "takes" in d and "picks" in d:
        return "cut"
    return None


def approved(path: Path, plan: dict) -> tuple[bool, str]:
    """Is this exact plan the one the creator said yes to? (yes or no, a plain sentence saying so)"""
    sp = stamp_path(path)
    if not sp.exists():
        return False, "not approved yet"
    try:
        rec = json.loads(sp.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False, f"{sp.name} can't be read; approve it again"
    if rec.get("fingerprint") != fingerprint(json.loads(json.dumps(plan))):
        return False, f"changed since {rec.get('approved_by', 'someone')} approved it at {rec.get('at', '?')}"
    return True, f"approved by {rec.get('approved_by', '?')} at {rec.get('at', '?')}"


def stop(what: str, path: Path, why: str, show: list[str], again: str) -> None:
    """Say what to show the creator and how to go on; nothing is rendered."""
    print(f"\nno video yet: the plan is {why}. Venus renders {what} only from an approved plan.")
    print("  1. show the creator: " + ", ".join(show))
    print(f"  2. on their yes: alvenus approve {path} --by NAME")
    print(f"  3. then: {again}")


def shot_sheet(shots: list, out: Path, cols: int = 8, th: int = 150, aspect: str = "16:9", look: str = "natural") -> bool:
    """One page with a frame of every planned shot, in order, with its number, clip and length."""
    if any("rapid" in (getattr(s, "fx", None) or []) for s in shots):
        from .rapid import plan_sheet

        return plan_sheet(shots, out, aspect=aspect, look=look)

    from PIL import Image, ImageDraw

    from PIL import ImageFont

    from .creative import first_frame

    try:
        f = ImageFont.truetype(str(Path(__file__).with_name("fonts") / "Inter-SemiBold.otf"), 13)
    except OSError:
        f = None
    cells = []
    for k, s in enumerate(shots):
        fr = first_frame(str(s.clip), float(s.start) + 0.05, th)
        im = Image.fromarray(fr) if fr is not None else Image.new("RGB", (th, th), (60, 60, 60))
        cell = Image.new("RGB", (th, th + 34), (24, 23, 21))
        cell.paste(im, (0, 0))
        d = ImageDraw.Draw(cell)
        d.text((5, th + 2), f"{k + 1}  {float(s.length):.2f} s", fill=(246, 242, 234), font=f)
        d.text((5, th + 17), Path(str(s.clip)).stem[:20], fill=(160, 152, 140), font=f)
        cells.append(cell)
    if not cells:
        return False
    cols = min(cols, len(cells))
    rows = -(-len(cells) // cols)
    page = Image.new("RGB", (cols * (th + 6) + 6, rows * (th + 40) + 6), (24, 23, 21))
    for k, c in enumerate(cells):
        page.paste(c, (6 + (k % cols) * (th + 6), 6 + (k // cols) * (th + 40)))
    page.save(out, quality=88)
    return True
