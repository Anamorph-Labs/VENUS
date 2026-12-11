"""Command line: `python -m alvenus cut --script script.txt --takes clips/ --out cut.mp4`."""

from __future__ import annotations

import argparse
from dataclasses import asdict
import json
import re
import sys
import time
from pathlib import Path

from . import asr
from .cut import TRANSITIONS, Clip, hide_jump_cuts, positions, push_in, render, take_clips, total_length, write_srt
from .match import Take, as_said, assign, choose, edge_word_heard, join_paused
from .review import notes as review_notes
from .delivery import judge, measure
from .finish import auto_broll, finish, line_spans, parse_broll
from . import plan as plan_file
from .style import LOOKS, TITLE_STYLES
from .presets import PRESETS, defaults as preset_defaults, describe as describe_presets, pack
from .wordtime import timed_words
from .graphics import (mark as mark_words, parse_charts, parse_highlights, parse_line_charts, parse_lines, parse_lower_thirds,
                       parse_maps, parse_quotes, parse_stats, parse_timelines)
from .refine import find_fillers, has_restart, keep_last_attempt
from . import media
from .media import duration, frame_rate, has_video, load_audio, need_ffmpeg, speech_regions, video_size
from .timeline import write_edl

SR = asr.SAMPLE_RATE
EDGE = 0.1  # sound this close to a file's start or end means the take is clipped
MEDIA = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".mts", ".wav", ".mp3", ".m4a", ".aac", ".flac"}


def read_script(path: Path) -> list[str]:
    lines = [l.strip() for l in path.read_text(encoding="utf-8").splitlines()]
    return [l for l in lines if l and not l.startswith("#")]


def scene_breaks(path: Path) -> set[int]:
    """Lines (0-based) followed by a blank line: the end of a beat or scene,
    where the cut should breathe a little longer."""
    breaks, n, blank = set(), -1, False
    for raw in path.read_text(encoding="utf-8").splitlines():
        l = raw.strip()
        if l.startswith("#"):
            continue
        if not l:
            blank = True
            continue
        if blank and n >= 0:
            breaks.add(n)
        n, blank = n + 1, False
    return breaks


def quiet_around(t: Take, pieces: list[tuple[int, float, float]]) -> tuple[float, float]:
    """End of the sound before a take and start of the sound after it, in its file."""
    before = [e for k, s, e in pieces if k == t.source and e <= t.start + 0.01]
    after = [s for k, s, e in pieces if k == t.source and s >= t.end - 0.01]
    lo = max(before, default=0.0)
    if any("restarted inside the take" in n for n in t.notes):
        lo = max(lo, t.start - 0.1)  # don't reach back into the false start
    return lo, min(after, default=float("inf"))


def find_room_tone(pieces: list[tuple[int, float, float]], source: int, length: float) -> tuple[int, float, float] | None:
    """The longest quiet stretch in a file: a clean sample of the room."""
    spans = [(0.0, None)] + [(e, None) for k, s, e in pieces if k == source]
    starts = [s for k, s, e in pieces if k == source] + [length]
    best = max(((s - e, e, s) for (e, _), s in zip(spans, starts)), default=None)
    if not best or best[0] < 0.5:
        return None
    _, a, b = best
    return source, a + 0.1, b - 0.1


def find_sources(items: list[str]) -> list[Path]:
    """Files and folders, in name order (phones name clips in shooting order)."""
    out: list[Path] = []
    for it in items:
        p = Path(it)
        if p.is_dir():
            out += sorted(f for f in p.iterdir() if f.suffix.lower() in MEDIA)
        else:
            out.append(p)
    if not out:
        raise SystemExit("no media files found in --takes")
    return out


ASPECTS = {"16:9": "1920x1080", "9:16": "1080x1920", "1:1": "1080x1080", "4:5": "1080x1350"}
RESOLUTIONS = ("1080", "4k")


def size_of(aspect: str, resolution: str | None = None) -> str:
    """The frame size Venus draws at. "4k" is true 4K: every picture, word and line is
    drawn at 3840 x 2160 (2160 x 3840 tall), never a 1080p frame enlarged. Drafts
    stay small, whatever is asked."""
    w, h = (int(x) for x in ASPECTS[aspect].split("x"))
    res = str(resolution or "1080").lower()
    if res not in RESOLUTIONS:
        raise SystemExit(f"resolution {resolution!r}: choose 1080 or 4k")
    if res == "4k" and not media.DRAFT:
        w, h = w * 2, h * 2
    return f"{w}x{h}"


def apply_picks(choices, takes: list[Take], picks: list[str], n_lines: int) -> None:
    """Overrules from the person or their AI: "2=5" uses take 5 for line 2,
    "2=none" leaves line 2 out."""
    by_index = {t.index: t for t in takes}
    for p in picks:
        try:
            line_s, take_s = p.split("=")
            line = int(line_s) - 1
            assert 0 <= line < n_lines
        except (ValueError, AssertionError):
            raise SystemExit(f"--pick {p!r}: use LINE=TAKE, e.g. --pick 2=5 (or 2=none)")
        c = choices[line]
        if take_s.strip().lower() == "none":
            c.take, c.reason = None, "left out on request"
            continue
        t = by_index.get(int(take_s))
        if t is None:
            raise SystemExit(f"--pick {p}: there is no take {take_s} (see the take numbers in the decisions file)")
        c.take, c.reason = t, "chosen on request"
        if t not in c.candidates:
            c.candidates.append(t)


def write_sheet(out: Path, marks: list[tuple[float, str]]) -> None:
    """A one-page sheet with a frame from every scene, beside the video."""
    try:
        from .draft import sheet

        if len(marks) > 24:
            marks = [marks[round(i * (len(marks) - 1) / 23)] for i in range(24)]
        sheet(out, marks, out.with_suffix(".sheet.jpg"))
        print(f"   scene sheet: {out.with_suffix('.sheet.jpg')}")
    except Exception as e:  # a sheet must never cost the video
        print(f"   (no scene sheet: {e})")


def draft_mode(a: argparse.Namespace) -> None:
    if getattr(a, "draft", False):
        from .draft import enable

        enable(ASPECTS)
        print("draft: a third of the size, quickest settings; look, change, then render without --draft")


def extras_of(a, spans: dict, n_lines: int) -> dict:
    """The documentary and travel touches asked for on the command line (or by a preset)."""
    ex: dict = {}
    lb = getattr(a, "letterbox", None)
    if lb:
        ex["letterbox"] = True if lb in (True, "true", "on", "") else float(lb)
    if getattr(a, "datestamp", None):
        ex["datestamp"] = a.datestamp
    if getattr(a, "lower_third_style", None):
        ex["lower_third_style"] = a.lower_third_style
    places = []
    for it in getattr(a, "place", None) or []:
        line, _, text = it.partition("=")
        if not line.strip().isdigit() or not 0 < int(line) <= n_lines or not text.strip():
            raise SystemExit(f"--place {it!r}: use LINE=TEXT, e.g. --place \"2=Juniper Street, 3:12 AM\"")
        if int(line) - 1 in spans:
            t0, t1 = spans[int(line) - 1]
            places.append((text.strip(), t0 + 0.2, max(t1, t0 + 3.5)))
    if places:
        ex["places"] = places
    return ex


def _kit() -> dict | None:
    from . import brand

    try:
        return brand.load()
    except (OSError, ValueError):
        return None


def end_mark(a: argparse.Namespace, out: Path, sb: dict | None = None) -> None:
    """The small "Made with Venus" mark on a finished video (never on drafts); see endmark.py."""
    if getattr(a, "draft", False):
        return
    from . import endmark

    if endmark.wanted(getattr(a, "no_mark", False), sb):
        print("   " + endmark.apply(out))


def cmd_mark(a: argparse.Namespace) -> None:
    from . import endmark

    if a.state in ("on", "off"):
        p = endmark.set_home(a.state == "on")
        print(f"the \"Made with Venus\" mark is now {a.state} for every video on this computer ({p})")
    else:
        print(f"the \"Made with Venus\" mark is {'on' if endmark.home_default() else 'off'} on this computer; "
              "change it with: alvenus mark on | off (one video: --no-mark, or \"venus_mark\": false in the storyboard)")


def _lift_arg(spec) -> dict | bool | None:
    """--sound-lift 'on' or 'level=2,low=3' into what finish() takes."""
    if not spec:
        return None
    if isinstance(spec, (dict, bool)):
        return spec
    if str(spec).strip().lower() in ("on", "yes", "true"):
        return True
    out = {}
    for part in str(spec).split(","):
        k, _, v = part.partition("=")
        if k.strip() in ("level", "low", "space", "width"):
            try:
                out[k.strip()] = float(v)
            except ValueError:
                raise SystemExit(f"--sound-lift: {part!r} needs a number, e.g. level=2")
    return out or None


def cmd_cut(a: argparse.Namespace) -> None:
    if not getattr(a, "accent", None):
        from . import brand

        kit = _kit()
        a.accent = (brand.role(kit, "accent") if kit else None) or "#FFD23F"
    need_ffmpeg()
    draft_mode(a)
    missing = [f"--{k}" for k in ("script", "takes", "out") if not getattr(a, k)]
    if missing:
        raise SystemExit(f"cut needs {', '.join(missing)} (on the command line or in --plan)")
    t0 = time.time()
    script = read_script(Path(a.script))
    sources = find_sources(a.takes)
    cutaways = parse_broll(a.broll or [], len(script))
    lower_thirds = parse_lower_thirds(a.lower_third or [], len(script))
    card_lines = parse_lines(a.card or [], len(script), "--card")
    highlights = parse_highlights(a.highlight or [], script)
    stats = parse_stats(a.stat or [], len(script))
    charts = parse_charts(a.chart or [], len(script))
    line_charts = parse_line_charts(getattr(a, "line_chart", None) or [], len(script))
    quotes = parse_quotes(getattr(a, "quote", None) or [], script)
    maps = parse_maps(getattr(a, "map", None) or [], len(script))
    for mc in maps:
        if not Path(mc.image).exists():
            raise SystemExit(f"--map: {mc.image} not found")
    timelines = parse_timelines(getattr(a, "timeline", None) or [], len(script))
    from .talk import parse_chapters, parse_layouts

    layouts = parse_layouts(getattr(a, "layout", None) or [], len(script))
    chapters = parse_chapters(getattr(a, "chapter", None) or [], len(script))
    talk_on = bool(getattr(a, "talk", False) or layouts)
    kinetic = []
    for k in getattr(a, "kinetic", None) or []:
        line, _, emph = k.partition("=")
        if not line.strip().isdigit() or not 0 < int(line) <= len(script):
            raise SystemExit(f"--kinetic {k!r}: use LINE or LINE=word, word (the words to make big)")
        kinetic.append((int(line) - 1, {x.strip().lower() for x in emph.split(",") if x.strip()}))
    if getattr(a, "broll_dir", None):
        taken = ({c.line for c in cutaways} | set(card_lines) | {x.line for x in stats} | {x.line for x in charts}
                 | {x.line for x in line_charts} | {x.line for x in quotes} | {x.line for x in maps}
                 | {x.line for x in timelines} | {n for n, _ in kinetic})
        auto, auto_notes = auto_broll(script, Path(a.broll_dir), taken, {c.path.resolve() for c in cutaways},
                                      {c.line for c in cutaways})
        cutaways = sorted(cutaways + auto, key=lambda c: c.line)
        for n in auto_notes:
            print("   " + n)
    music = Path(a.music) if a.music else None
    if music is not None and not music.exists():
        raise SystemExit(f"--music: {music} not found")
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)

    if getattr(a, "resolution", None) == "4k" and not media.DRAFT:
        fw, fh = (int(x) for x in size_of(a.aspect, "4k").split("x"))
        small = media.below_frame([s for s in sources if has_video(s)], fw, fh)
        print("   true 4K: titles, captions and graphics are drawn at 4K"
              + (f"; these takes are smaller than 4K, so they are enlarged and stay as sharp as they were shot: {', '.join(small[:8])}"
                 if small else ""))
    print(f"1/5 finding takes in {len(sources)} file(s)")
    pieces: list[tuple[int, float, float]] = []
    lengths = [duration(src) for src in sources]
    for k, src in enumerate(sources):
        pieces += [(k, s, e) for s, e in speech_regions(src, a.noise_db, a.min_silence)]

    print(f"2/5 transcribing {len(pieces)} pieces on this computer (Whisper {a.model})")
    model = asr.Remembering(a.models, name=a.model, enabled=not a.fresh_listen)
    takes: list[Take] = []
    audio_cache: dict[int, object] = {}
    for i, (k, s, e) in enumerate(pieces):
        if k not in audio_cache:
            audio_cache.clear()
            audio_cache[k] = load_audio(sources[k], SR)
        audio = audio_cache[k]
        clip = audio[int(max(0, s - 0.1) * SR) : int((e + 0.1) * SR)]
        if e - s > 29:
            print(f"   warning: piece {i + 1} is {e - s:.0f}s long; only the first 30s are read")
        tr = model.transcribe(clip)
        takes.append(Take(i + 1, s, e, tr.text, tr.avg_logprob, source=k))
        print(f"   {i + 1:>2} {sources[k].name[:18]:18} {s:7.2f}-{e:7.2f}  {tr.text}")

    if model.hits:
        print(f"   {model.hits} of {model.hits + model.misses} pieces already heard in an earlier run; reused")
    print("3/5 matching takes to script lines")
    takes = join_paused(takes, script)
    assign(takes, script)
    for t in takes:
        # Sound running into the very start or end of a file only matters when
        # a word there was lost; a take that starts the instant recording does
        # is fine as long as its first word is all there.
        t.clipped = (t.start < EDGE and not edge_word_heard(t, script, first=True)) or \
                    (t.end > lengths[t.source] - EDGE and not edge_word_heard(t, script, first=False))
    restarts = [t for t in takes if t.line is not None and has_restart(t, script[t.line])]
    if restarts:
        print(f"   {len(restarts)} take(s) restart mid-line; finding the last clean attempt")
        for t in restarts:
            keep_last_attempt(t, script[t.line], sources[t.source], load_audio(sources[t.source], SR), model, SR, a.noise_db)
    print("   measuring delivery (level, pace, pitch, ending)")
    for k in sorted({t.source for t in takes if t.line is not None}):
        wav = load_audio(sources[k], SR)
        for t in takes:
            if t.source == k and t.line is not None:
                t.delivery = measure(wav, t.start, t.end)
                t.delivery.words_per_sec = round(len(t.text.split()) / max(t.length, 0.1), 2)
    if not a.keep_fillers:
        # Whisper tidies "um" out of what it hears, so two takes can read the
        # same when one hesitates. Where a line has rival takes, listen for
        # fillers in each: the clean take should win, and pace is measured
        # without the hesitation.
        by_line: dict[int, list] = {}
        for t in takes:
            if t.line is not None:
                by_line.setdefault(t.line, []).append(t)
        rivals = [t for group in by_line.values() if len(group) > 1
                  for t in group if t.score >= max(o.score for o in group) - 0.05]
        for k in sorted({t.source for t in rivals}):
            wav = load_audio(sources[k], SR)
            for t in rivals:
                if t.source == k:
                    t.filler_spans = find_fillers(t, sources[k], wav, model, SR, a.noise_db, script[t.line])
                    if t.filler_spans and t.delivery is not None:
                        t.fillers = max(t.fillers, len(t.filler_spans))
                        spoken = t.length - sum(e - s for s, e in t.filler_spans)
                        t.delivery.words_per_sec = round(len(t.text.split()) / max(spoken, 0.1), 2)
    judge(takes)
    choices = choose(takes, script)
    apply_picks(choices, takes, a.pick or [], len(script))
    picked = [c for c in choices if c.take]

    print("4/5 trimming" + ("" if a.keep_pauses else " (long pauses inside takes shortened)"))
    breaks = scene_breaks(Path(a.script))
    clips: list[Clip] = []
    room_end: dict[int, float] = {}  # clip index -> where the next sound starts in its file
    fillers_cut = 0
    for c in picked:
        t = c.take
        at_break = c.line in breaks
        if a.keep_fillers:
            remove = []
        elif getattr(t, "filler_spans", None) is not None:  # already listened for while comparing takes
            remove = t.filler_spans
        else:
            remove = find_fillers(t, sources[t.source], load_audio(sources[t.source], SR), model, SR, a.noise_db, script[c.line])
        if remove:
            fillers_cut += len(remove)
            t.notes.append(f"{len(remove)} filler sound(s) cut out")
        room = quiet_around(t, pieces)
        clips += take_clips(sources[t.source], t.source, c.line, t.start, t.end, lengths[t.source],
                            tail=a.scene_beat if at_break else a.beat,
                            max_pause=None if a.keep_pauses else a.max_pause,
                            room=room, hold_short=at_break, remove=remove)
        room_end[len(clips) - 1] = room[1] if room else lengths[t.source]
    if fillers_cut:
        print(f"   cut out {fillers_cut} filler sound(s) (um, uh) inside the chosen takes")
    if a.reframe == "auto":
        # Wide footage going into a taller frame follows the subject instead of blur-filling.
        from .reframe import track

        tw, th = (int(x) for x in ASPECTS[a.aspect].split("x"))
        for c in clips:
            sz = video_size(sources[c.source]) if has_video(sources[c.source]) else None
            if sz and sz[0] / sz[1] > 1.15 * tw / th:
                c.reframe = track(sources[c.source], c.start, c.end)
        if any(c.reframe for c in clips):
            print(f"   reframed {sum(1 for c in clips if c.reframe)} wide clip(s) to follow the subject")
    if not a.no_punch_in:
        hide_jump_cuts(clips)
    pushed = {int(x) - 1 for x in getattr(a, "push_in", None) or [] if str(x).isdigit()} | {line for line, _ in highlights}
    if pushed and not getattr(a, "no_push_in", False):
        print(f"   slow push-in on {push_in(clips, pushed)} line(s)")
    if TRANSITIONS.get(a.transition):
        # The first clip of each line that follows a blank line comes in with the transition.
        for prev, c in zip(clips, clips[1:]):
            if prev.line != c.line and prev.line in breaks:
                c.transition, c.tdur = a.transition, a.transition_seconds
    if music is not None and not getattr(a, "no_beat_sync", False) and clips:
        from .beats import beats_of, sync

        starts = {i for i in range(1, len(clips)) if clips[i - 1].line != clips[i].line and clips[i - 1].line in breaks}
        for n in sync(clips, beats_of(music, total_length(clips) + 2), starts, room_end):
            print("   " + n)
    room_tone = find_room_tone(pieces, picked[0].take.source, lengths[picked[0].take.source]) if picked else None

    heard = {  # every take heard, per line, and why each pick was made
        "lines": [
            {
                "line": c.line + 1,
                "script": script[c.line],
                "chosen_take": c.take.index if c.take else None,
                "reason": c.reason,
                "candidates": [
                    {
                        "take": t.index, "file": sources[t.source].name, "start": round(t.start, 2), "end": round(t.end, 2),
                        "heard": t.text, "match": round(t.score, 3), "notes": t.notes,
                        "delivery": vars(t.delivery) if t.delivery is not None else None,
                    }
                    for t in c.candidates
                ],
            }
            for c in choices
        ],
        "unused": [
            {"take": t.index, "file": sources[t.source].name, "start": round(t.start, 2), "end": round(t.end, 2),
             "heard": t.text, "notes": t.notes}
            for t in takes if t.line is None
        ],
    }
    from . import plangate

    plan_path = Path(a.plan) if getattr(a, "plan", None) else out.with_suffix(".plan.json")
    yes, why = plangate.approved(plan_path, plan_file.build(a, choices, cutaways))
    if not yes:  # no cut before the creator has seen the plan and said yes
        plan_file.write(plan_path, a, choices, cutaways)
        notes = review_notes(script, choices, takes, sources, total_length(clips))
        out.with_suffix(".notes.md").write_text(notes, encoding="utf-8")
        out.with_suffix(".decisions.json").write_text(json.dumps({"sources": [str(x) for x in sources], **heard}, indent=2), encoding="utf-8")
        print()
        for c in choices:
            pick = f"take {c.take.index} ({sources[c.take.source].name})" if c.take else "MISSING"
            print(f"line {c.line + 1}: {pick:28}  {c.reason}")
        print("\n" + notes)
        print(f"planned {total_length(clips):.1f} s from {len(picked)} of {len(script)} lines")
        plangate.stop("a cut", plan_path, why, [f"the take chosen for each line and the notes ({out.with_suffix('.notes.md')}; every take heard is in {out.with_suffix('.decisions.json').name})"],
                      f"alvenus cut --plan {plan_path}")
        return
    print(f"plan {why}")
    print("5/5 cutting")
    srt = out.with_suffix(".srt")
    # Captions show what was actually said in each chosen take, not the script.
    spoken = list(script)
    for c in picked:
        spoken[c.line] = as_said(script[c.line], c.take.text)
    write_srt(srt, clips, spoken)
    vids = [s for s in sources if has_video(s)]
    fps = frame_rate(vids[0]) if vids else 30.0
    finish_notes: list[str] = []
    pop = a.captions and a.caption_style in ("pop", "bracket", "keyword", "stack")
    from . import style as style_

    style_.CAPTION_MODE = a.caption_style if pop else "pop"
    graphics_wanted = talk_on or bool(getattr(a, "behind", None)) or bool(getattr(a, "letterbox", None) or getattr(a, "place", None) or getattr(a, "datestamp", None)) or bool(lower_thirds or card_lines or highlights or stats or charts or line_charts or quotes or maps or timelines or kinetic or getattr(a, "progress", False))
    sfx = None
    if not getattr(a, "no_sfx", False):
        sfx = [(t + c.tdur / 2, "whoosh") for c, t in zip(clips, positions(clips))
               if c.transition in ("whip", "slide", "swish", "zoom", "flash", "circle", "glitch") and c.tdur > 0]  # dissolves and dips stay silent
    if sfx or cutaways or music or a.title or a.end_card or pop or a.look != "natural" or graphics_wanted:
        # Cut first (at higher quality), then grade and lay B-roll, music and
        # titles on top; captions go on last.
        base = out.with_name(out.stem + ".base.mp4")
        render(sources, clips, base, None, size=size_of(a.aspect, getattr(a, "resolution", None)), fps=fps, room_tone=room_tone, crf=14, voice=a.voice)
        if getattr(a, "behind", None):  # big words on the wall behind the speaker (cut out, kept in front)
            from .fxrender import apply_spans

            at = positions(clips)
            todo = []
            for it in a.behind:
                ln, _, ws = it.partition("=")
                if not ln.strip().isdigit() or not ws.strip():
                    raise SystemExit(f"--behind {it!r}: use LINE=WORDS, e.g. 3=IDEAL MOMENT")
                mine = [(t, c) for t, c in zip(at, clips) if c.line == int(ln) - 1]
                if mine:
                    t0 = mine[0][0]
                    t1 = mine[-1][0] + mine[-1][1].length
                    todo.append((t0, t1, ["behind"], {"words": ws.strip(), "accent": a.behind_colour}))
            if todo:
                print(f"   words behind the speaker on {len(todo)} line(s) (cutting the person out; first use downloads a small free model)")
                apply_spans(base, todo)
                finish_notes.append(f"words behind the speaker on line(s) {', '.join(x.partition('=')[0] for x in a.behind)}")
        words = None
        if pop or card_lines or highlights or kinetic or talk_on:
            loaded: dict[int, object] = {}
            def audio_of(k: int):
                if k not in loaded:
                    loaded.clear()
                    loaded[k] = load_audio(sources[k], SR)
                return loaded[k]
            words = timed_words(clips, spoken, audio_of, SR)
            mark_words(words, highlights)
        talk = None
        if talk_on:
            from .talk import direct, why

            spans_ = line_spans(clips)
            graphic = {x.line for x in list(stats) + list(charts) + list(line_charts) + list(quotes) + list(timelines)}
            wordish = {n for n, _ in highlights} | {n for n, _ in kinetic}
            kinds = direct(spans_, graphic, wordish, set(card_lines) | {m.line for m in maps} | {c.line for c in cutaways}, layouts)
            emphasis = {n: e for n, e in kinetic if e}
            for n, ws in highlights:
                emphasis.setdefault(n, set()).update(re.sub(r"[^\w%']", "", x.lower()) for x in ws)
            talk = {"kinds": kinds, "emphasis": emphasis, "chapters": chapters, "label": a.title or "", "breaks": breaks,
                    "set": getattr(a, "talk_set", None) or "dark"}
            order = sorted(spans_)
            opened = [n for n in order if kinds[n] != "full"]
            print(f"   talk layout: {len(opened)} of {len(order)} line(s) open up beside the speaker")
            (out.with_suffix(".layout.md")).write_text(
                "# Layout of each line\n\nChange one with `--layout LINE=full` or `--layout LINE=side`.\n\n"
                + "".join(f"- Line {n + 1}: **{'full frame' if kinds[n] == 'full' else 'beside its ' + ('graphic' if kinds[n] == 'graphic' else 'words')}**, "
                          f"{why(kinds[n], n, graphic, wordish, layouts, i == 0, i == len(order) - 1)}\n" for i, n in enumerate(order)),
                encoding="utf-8")
        from . import genre

        genre.EXTRAS = extras_of(a, line_spans(clips), len(script))
        from . import brand, style as style_
        from .story import card_words

        style_.CARD_WORDS = card_words(getattr(a, "caption_words", None))
        style_.BRANDED = _kit() is not None
        font_notes = brand.font_setup((_kit() or {}).get("fonts"))
        from . import endmark as _endmark, nle as _nle

        stems_d = _nle.stems_dir_for(out) if getattr(a, "export_stems", False) else None
        want_mark = (not getattr(a, "draft", False)) and _endmark.wanted(getattr(a, "no_mark", False))
        finish_notes = font_notes + finish(base, out, size_of(a.aspect, getattr(a, "resolution", None)), fps, line_spans(clips), cutaways, music, a.music_lufs,
                              music_duck=getattr(a, "music_duck", 12.0), sfx_gain=getattr(a, "sfx_volume", 0.0), title=a.title, end_card=a.end_card,
                              voice_gap=getattr(a, "voice_gap", 10.0), sound_lift=_lift_arg(getattr(a, "sound_lift", None)), caption_places=False if getattr(a, "fixed_captions", False) else None,
                              srt=srt if a.captions and not pop else None,
                              words=words if pop else None, look=a.look, accent=a.accent,
                              lower_thirds=lower_thirds, card_lines=card_lines, all_words=words,
                              stats=stats, charts=charts, sfx=sfx, line_charts=line_charts, quotes=quotes,
                              progress=getattr(a, "progress", False), maps=maps, timelines=timelines, kinetic_lines=kinetic,
                              title_style=getattr(a, "title_style", "track"), talk=talk,
                              titles=[] if talk_on else [(chapters[n], line_spans(clips)[n][0], min(line_spans(clips)[n][1], line_spans(clips)[n][0] + 3.4))
                                                         for n in sorted(chapters) if n in line_spans(clips)],
                              scene_marks=[t for i, t in enumerate(positions(clips))
                                           if i and clips[i - 1].line != clips[i].line and clips[i - 1].line in breaks],
                              mark=want_mark, stems_dir=stems_d)
        genre.EXTRAS = {}
        style_.CARD_WORDS = (2, 6)
        style_.BRANDED = False
        brand.reset_fonts()
        thumb_from = base
    else:
        from . import nle as _nle

        stems_d = _nle.stems_dir_for(out) if getattr(a, "export_stems", False) else None
        thumb_from = None
        render(sources, clips, out, srt if a.captions else None, size=size_of(a.aspect, getattr(a, "resolution", None)), fps=fps, room_tone=room_tone, voice=a.voice)
        if stems_d is not None:
            _nle.export_stems(out, size_of(a.aspect, getattr(a, "resolution", None)), fps, total_length(clips), voice_src=out, stems_dir=stems_d)
    if stems_d is not None:
        print(f"   stems exported to {stems_d}/")
    try:
        from .thumb import make as make_thumb, pick_moment

        covered = (set(card_lines) | {x.line for x in list(stats) + list(charts) + list(line_charts) + list(quotes) + maps + timelines}
                   | {n for n, _ in kinetic}
                   | {c.line for c in cutaways})
        tw, th = (int(x) for x in size_of(a.aspect, getattr(a, "resolution", None)).split("x"))
        make_thumb(thumb_from or out, pick_moment(line_spans(clips), covered, pushed), out.with_suffix(".thumb.jpg"),
                   a.title or script[0], tw, th, a.accent, a.look if thumb_from else "natural")
    except Exception as e:  # a thumbnail must never cost the cut
        print(f"   (no thumbnail: {e})")
    if thumb_from is not None:
        base.unlink()
        for n in finish_notes:
            print("   " + n)
    write_edl(out.with_suffix(".edl"), out.stem, sources, clips, script, fps)
    try:
        from .handoff import write_xml

        alts = write_xml(out.with_suffix(".xml"), out.stem, sources, clips, script, fps, size_of(a.aspect, getattr(a, "resolution", None)), choices, music)
        print(f"   timeline for Premiere / Resolve: {out.with_suffix('.xml').name}"
              + (f" ({alts} unused take(s) on switched-off tracks, ready to swap in)" if alts else ""))
    except Exception as e:  # the hand-off must never cost the cut
        print(f"   (no XML timeline: {e})")
    if getattr(a, "export_timeline", None):
        from . import nle as _nle

        tl_paths = _nle.export_timeline(
            _nle.from_cut(out.stem, sources, clips, script, fps, size_of(a.aspect, getattr(a, "resolution", None)),
                          choices=choices, music=music, cutaways=cutaways, stems_dir=stems_d),
            out, a.export_timeline,
        )
        print("   timeline exported: " + ", ".join(p.name for p in tl_paths))
    write_sheet(out, [((a0 + a1) / 2, f"line {n + 1}") for n, (a0, a1) in sorted(line_spans(clips).items())])

    report = {
        "sources": [str(s) for s in sources],
        "output": str(out),
        "seconds_taken": round(time.time() - t0, 1),
        "lines": heard["lines"],
        "finishing": {
            "broll": [{"line": c.line + 1, "file": str(c.path), "from_second": c.offset} for c in cutaways],
            "music": str(music) if music else None,
            "title": a.title, "end_card": a.end_card, "notes": finish_notes,
        },
        "unused": heard["unused"],
    }
    out.with_suffix(".decisions.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    review = review_notes(script, choices, takes, sources, total_length(clips))
    if finish_notes:
        review += "\n## Finishing\n\n" + "".join(f"- {n}\n" for n in finish_notes)
    review += self_review(out, script, kit=_kit())
    out.with_suffix(".notes.md").write_text(review, encoding="utf-8")
    if thumb_from is None:
        end_mark(a, out)
    print()
    for c in choices:
        pick = f"take {c.take.index} ({sources[c.take.source].name})" if c.take else "MISSING"
        print(f"line {c.line + 1}: {pick:28}  {c.reason}")
    print("\n" + review)
    print(f"wrote {out} ({duration(out):.1f}s) + .edl timeline in {report['seconds_taken']}s")
    print(f"to change it, edit {plan_path}, show the creator, approve it again, and run: alvenus cut --plan {plan_path}")


def cmd_study(a: argparse.Namespace) -> None:
    from .reference import describe, study

    need_ffmpeg()
    if a.as_pack:
        from .learnstyle import learn

        pack_, path, report = learn(a.reference, a.as_pack)
        where = Path(a.out_dir) if a.out_dir else (Path(a.reference[0]) if Path(a.reference[0]).is_dir() else Path(a.reference[0]).parent)
        (where / f"{a.as_pack}.style.md").write_text(report, encoding="utf-8")
        print(pack_["about"])
        print(f"saved the style pack as {path}; what was measured: {where / (a.as_pack + '.style.md')}")
        print(f"use it: alvenus cut ... --preset {a.as_pack}  |  alvenus montage ... --style {a.as_pack}  |  alvenus make sb.json --style {a.as_pack}")
        return
    for ref in a.reference:
        path = Path(ref)
        style = study(path, Path(a.out_dir) if a.out_dir else path.parent, listen=not a.no_listen)
        print(describe(style) + "\n")


def by_place(shots, places: list[str]):
    """A travel reel visits its places one after another: shots of clips with
    no place come first (the opening), then each place's shots in the order
    the places were given. Shot lengths stay whole beats, so every cut still
    lands on the beat."""
    keys = [p.partition("=")[0].strip().lower() for p in places]

    def rank(s) -> int:
        n = Path(s.clip).name.lower()
        for i, k in enumerate(keys):
            if k in (n, Path(n).stem):
                return i + 1
        return 0

    return sorted(shots, key=rank)  # stable: the musical order inside each group stays


def montage_extras(a, shots) -> dict:
    """Arrival titles (--place CLIP=TEXT, shown when that clip first comes on),
    the camcorder date and the cinema bars, for a montage."""
    ex: dict = {}
    if getattr(a, "letterbox", None):
        ex["letterbox"] = float(a.letterbox)
    if getattr(a, "datestamp", None):
        ex["datestamp"] = a.datestamp
    pos = [sum(x.length for x in shots[:k]) for k in range(len(shots))]
    total = sum(x.length for x in shots)
    arrivals = []
    for it in getattr(a, "place", None) or []:
        clip, _, text = it.partition("=")
        key = clip.strip().lower()
        hit = next((p for p, s in zip(pos, shots) if key in (Path(s.clip).name.lower(), Path(s.clip).stem.lower())), None)
        if hit is None or not text.strip():
            raise SystemExit(f"--place {it!r}: use CLIP=Place|Country|coordinates, with CLIP a clip's file name in the montage")
        start = max(hit + 0.05, 3.1 if a.title else 0.0)  # never on top of the opening title
        arrivals.append((text.strip(), start, min(total - 0.3, start + 2.8)))
    if arrivals:
        ex["arrivals"] = arrivals
    if getattr(a, "band", None):
        ex["band"] = float(a.band)
        lines = [x.strip() for x in (getattr(a, "band_words", None) or "").split("|") if x.strip()]
        end = [x.strip() for x in (getattr(a, "band_end", None) or "").split("|")]
        stop = total - (3.2 if end and end[0] else 0.3)
        first = 3.2 if a.title else 0.6
        if lines:  # the lines spaced evenly through the film, each held about three seconds
            gap = max(3.4, (stop - first) / len(lines))
            ex["band_words"] = [(t, first + gap * k + 0.4, min(stop, first + gap * k + 0.4 + min(3.4, gap - 0.4)))
                                for k, t in enumerate(lines) if first + gap * k + 0.4 < stop - 1.0]
        if end and end[0]:
            ex["band_end"] = (end[0], end[1] if len(end) > 1 else "", max(0.0, total - 3.0), total)
    return ex


def cmd_fx(a: argparse.Namespace) -> None:
    from . import fx
    from .fxrender import apply_file, parse_opts

    if a.list:
        print(fx.__doc__)
        return
    if not a.input or not a.fx or not a.out:
        raise SystemExit("fx needs an input, --fx and --out (or --list)")
    need_ffmpeg()
    t0 = time.time()
    effects = fx.parse(a.fx)
    size = tuple(int(x) for x in ASPECTS[a.aspect].split("x")) if a.aspect else None
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    n = apply_file(a.input, out, effects, parse_opts(a.opt), seed=a.seed, size=size, seconds=a.seconds)
    print(f"wrote {out} ({n} frames, {', '.join(effects)}) in {time.time() - t0:.0f}s")


def cmd_grade(a: argparse.Namespace) -> None:
    from . import grade as _grade
    from . import plangate

    need_ffmpeg()
    as_json = bool(getattr(a, "json", False))

    loaded: dict = {}
    plan_path: Path | None = Path(a.plan) if getattr(a, "plan", None) else None
    if plan_path is not None:
        if not plan_path.exists():
            raise SystemExit(f"grade plan not found: {plan_path}")
        try:
            loaded = json.loads(plan_path.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise SystemExit(f"{plan_path}: can't read grade plan ({e})")
        if not isinstance(loaded, dict) or loaded.get("kind") != "grade":
            raise SystemExit(f"{plan_path}: not a grade plan file")

    src_arg = getattr(a, "input", None) or loaded.get("input")
    if not src_arg:
        raise SystemExit("grade needs an input video file or --plan FILE")
    src_path = Path(src_arg).resolve()
    info = _grade.probe_source(src_path)

    if getattr(a, "out", None):
        out_path = Path(a.out).resolve()
    elif loaded.get("out"):
        out_path = Path(loaded["out"]).resolve()
    else:
        out_path = src_path.with_name(f"{src_path.stem} - graded{src_path.suffix}")

    if plan_path is None:
        plan_path, stills_path = _grade.plan_paths(out_path)
    else:
        stills_path = Path(loaded.get("stills") or _grade.plan_paths(out_path)[1])
        if getattr(a, "out", None):
            stills_path = _grade.plan_paths(out_path)[1]

    custom_ts: tuple[float, float, float] | None = None
    if getattr(a, "at", None):
        parts = [x.strip() for x in str(a.at).split(",") if x.strip()]
        if len(parts) != 3:
            raise SystemExit("--at needs three comma-separated timestamps in seconds: DARK,MID,BRIGHT")
        try:
            vals = tuple(float(x) for x in parts)
        except ValueError:
            raise SystemExit("--at timestamps must be numbers in seconds")
        if any(v < 0 for v in vals):
            raise SystemExit("--at timestamps cannot be negative")
        custom_ts = vals  # type: ignore[assignment]

    if getattr(a, "measure_only", False):
        supported = True
        support_msg = ""
        try:
            enc_info = _grade.resolve_encoder(info, out_path)
            support_msg = f"{enc_info['encoder']} ({enc_info['profile']}, {enc_info['pix_fmt']})"
        except SystemExit as e:
            supported = False
            support_msg = str(e.code)
        measured = _grade.measure_brightness(src_path, info, custom_timestamps=custom_ts)
        if as_json:
            print(json.dumps({
                "ok": True,
                "input": str(src_path),
                "source": _grade._clean_source_summary(info),
                "format_supported": supported,
                "format_detail": support_msg,
                "measured": measured["overall"],
                "timestamps": measured["timestamps"],
            }, indent=2))
            return
        ov = measured["overall"]
        ts = measured["timestamps"]
        print(f"source: {src_path.name}  {info['codec_name']} ({info.get('profile') or '-'})  "
              f"{info['pix_fmt']} ({info['bit_depth']}-bit)  {info['width']}x{info['height']}  "
              f"{info['r_frame_rate']} fps  tc={info.get('timecode') or '-'}")
        print(f"format preservation: {'OK via ' + support_msg if supported else support_msg}")
        print(f"brightness ({ov['frames_sampled']} frames): mean {ov['mean']:.1f}%  median {ov['median']:.1f}%  "
              f"p5 blacks {ov['p5']:.1f}%  p95 highlights {ov['p95']:.1f}%  p99 {ov['p99']:.1f}%  "
              f"black(<2%) {ov['black_pct']:.1f}%  clip(>98%) {ov['clip_pct']:.1f}%")
        print(f"sample scenes: dark @ {ts['dark']:.2f}s, mid @ {ts['mid']:.2f}s, bright @ {ts['bright']:.2f}s")
        return

    # Fail loudly upfront if exact source format cannot be preserved (never silently fall back)
    enc_info = _grade.resolve_encoder(info, out_path)

    raw_settings = {
        "exposure": a.exposure if getattr(a, "exposure", None) is not None else loaded.get("exposure"),
        "gamma": a.gamma if getattr(a, "gamma", None) is not None else loaded.get("gamma"),
        "lift": a.lift if getattr(a, "lift", None) is not None else loaded.get("lift"),
        "highlights": a.highlights if getattr(a, "highlights", None) is not None else loaded.get("highlights"),
        "saturation": a.saturation if getattr(a, "saturation", None) is not None else loaded.get("saturation"),
    }
    settings = _grade.normalize_settings(raw_settings)

    existing_ts = None
    if custom_ts is None and plan_path.exists() and not loaded:
        try:
            old_plan = json.loads(plan_path.read_text(encoding="utf-8"))
            if isinstance(old_plan, dict) and old_plan.get("input") == str(src_path) and isinstance(old_plan.get("timestamps"), dict):
                existing_ts = old_plan["timestamps"]
        except (OSError, ValueError):
            existing_ts = None
    elif custom_ts is None and isinstance(loaded.get("timestamps"), dict):
        existing_ts = loaded["timestamps"]

    measured = _grade.measure_brightness(
        src_path,
        info,
        custom_timestamps=(
            custom_ts
            if custom_ts is not None
            else (
                (float(existing_ts["dark"]), float(existing_ts["mid"]), float(existing_ts["bright"]))
                if existing_ts and all(k in existing_ts for k in ("dark", "mid", "bright"))
                else None
            )
        ),
    )
    plan = _grade.build_plan(src_path, out_path, info, settings, measured, stills_path)
    ov = measured["overall"]
    ts = measured["timestamps"]
    if not as_json:
        print(f"source: {src_path.name}  {info['codec_name']} ({info.get('profile') or '-'})  "
              f"{info['pix_fmt']} ({info['bit_depth']}-bit)  {info['width']}x{info['height']}  "
              f"{info['r_frame_rate']} fps  tc={info.get('timecode') or '-'}")
        print(f"encoder: {enc_info['encoder']} ({enc_info['profile']}, {enc_info['pix_fmt']}, audio=copy)")
        print(f"measured brightness: mean {ov['mean']:.1f}%  median {ov['median']:.1f}%  "
              f"p5 {ov['p5']:.1f}%  p95 {ov['p95']:.1f}%  black {ov['black_pct']:.1f}%  clip {ov['clip_pct']:.1f}%")
        print(f"stills timestamps: dark={ts['dark']:.2f}s  mid={ts['mid']:.2f}s  bright={ts['bright']:.2f}s")

    yes, why = plangate.approved(plan_path, plan)
    if not yes:
        stills_res = _grade.make_stills_sheet(src_path, info, settings, ts, stills_path)
        plan_path.parent.mkdir(parents=True, exist_ok=True)
        plan_path.write_text(json.dumps(plan, indent=2), encoding="utf-8")
        if as_json:
            print(json.dumps({
                "ok": True,
                "approved": False,
                "rendered": False,
                "reason": why,
                "plan": str(plan_path),
                "stills": str(stills_path),
                "source": plan["source"],
                "measured": ov,
                "scenes": stills_res["scenes"],
                "next": [f"alvenus approve {plan_path} --by NAME", f"alvenus grade --plan {plan_path}"],
            }, indent=2))
            return
        for role in ("dark", "mid", "bright"):
            sc = stills_res["scenes"][role]
            b, af = sc["before"], sc["after"]
            print(f"  {role:6} @ {sc['timestamp']:6.2f}s  "
                  f"before: mean={b['mean']:.1f}% p5={b['p5']:.1f}% p95={b['p95']:.1f}% clip={b['clip_pct']:.1f}%  ->  "
                  f"after: mean={af['mean']:.1f}% p5={af['p5']:.1f}% p95={af['p95']:.1f}% clip={af['clip_pct']:.1f}%")
        plangate.stop(
            "a graded video",
            plan_path,
            why,
            [f"before/after stills ({stills_path})", f"grade plan ({plan_path})"],
            f"alvenus grade --plan {plan_path}",
        )
        return

    if not as_json:
        print(f"plan {why}")
        print(f"rendering to {out_path}")
    res = _grade.render_grade(plan)
    if as_json:
        print(json.dumps({"ok": True, "approved": True, "rendered": True, **res}, indent=2))
        return
    print(f"wrote {out_path}")
    print(_grade.format_comparison(res["source"], res["output"]))


def cmd_stills(a: argparse.Namespace) -> None:
    from . import nodes as nd
    from . import story
    from .stills import make

    need_ffmpeg()
    draft_mode(a)
    src = Path(a.storyboard)
    doc = nd.read(src) if nd.is_nodes(src) else None
    sb = story.load(src, nd.to_storyboard(doc)) if doc is not None else story.load(src)
    sb = {**pack(a.style or sb.get("style"), "aspect", "look", "accent", "transition", "transition_seconds", "title_style",
                 "background", "design", "letterbox", "lower_third_style", "quote_style", "caption_style"), **sb}
    aspect = sb.get("aspect", "16:9")
    if aspect not in ASPECTS:
        raise SystemExit(f"aspect {aspect!r}: choose from {', '.join(sorted(ASPECTS))}")
    out = Path(a.out) if a.out else src.with_name(src.stem.replace(".nodes", "") + ".stills")
    from .approval import changed_scenes, mark_seen

    n = len(sb["scenes"])
    only = None
    if a.changed:
        only = changed_scenes(src)
        if not only:
            print("no scene has changed since the last approval: nothing new to show")
            return
        print(f"drawing stills of the {len(only)} scene{'s' if len(only) > 1 else ''} changed since the last approval "
              f"({', '.join(map(str, only))}; no video is kept)")
    else:
        print(f"drawing a still of each of the {n} scenes (no video is kept)")
    files = make(sb, ASPECTS[aspect], out, story.build, moving=not a.no_motion, only=only)
    mark_seen(src, only or list(range(1, n + 1)))
    print(f"wrote {len(only) if only else n} stills and the sheet {out / 'stills.jpg'}" + ("" if a.no_motion else ", and a short moving "
          "preview of each (scene-01.gif ...)") + ": show them to the creator before they say yes")


def cmd_terminal(a: argparse.Namespace) -> None:
    from .terminal import render

    need_ffmpeg()
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    cols = rows = None
    if a.cols:
        cols, rows = (int(x) for x in a.cols.lower().split("x"))
    size = ASPECTS[a.aspect] if a.aspect else a.size
    r = render(a.input, out, size=size, fps=a.fps, cols=cols, rows=rows, theme=a.theme, speed=a.speed,
               max_wait=a.max_wait, hold=a.hold, title=a.title, bare=a.bare, timing=a.timing, start=a.start, end=a.end,
               hide=a.hide, keep_home=a.keep_home)
    print(f"wrote {r['out']}: {r['seconds']} s from {r['recorded_seconds']} s recorded "
          f"({r['read_as']}, {r['cols']}x{r['rows']} terminal)")


def cmd_cutout(a: argparse.Namespace) -> None:
    from .cutout import cutout_file

    need_ffmpeg()
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    print("wrote " + cutout_file(Path(a.input), out, a.kind))


def cmd_read(a: argparse.Namespace) -> None:
    from .read import compare, read, starter_recipe

    need_ffmpeg()
    readings = []
    for ref in a.reference:
        r = read(Path(ref), Path(a.out_dir) if a.out_dir else None, see=not a.no_see)
        readings.append(r)
        print(f"\n{r['in_one_line']}")
        for p in r["parts"]:
            print(f"   {p['from']:5.2f}-{p['to']:5.2f} s  {p['words']}")
        print(f"   wrote {', '.join(Path(f).name for f in r['_files'])}")
    if len(readings) > 1:
        where = Path(a.out_dir) if a.out_dir else Path(a.reference[0]).parent
        (where / "references.compare.md").write_text(compare(readings), encoding="utf-8")
        rec = starter_recipe(readings, [r["_files"][0] for r in readings])
        (where / "references.recipe.json").write_text(json.dumps(rec, indent=2), encoding="utf-8")
        print(f"\nside by side: {where / 'references.compare.md'}; a starting recipe to change: {where / 'references.recipe.json'}")


def cmd_blend(a: argparse.Namespace) -> None:
    from .blend import plan

    need_ffmpeg()
    if not a.clips or not a.music or not a.out:
        raise SystemExit("blend needs a recipe, --clips, --music and --out")
    out = Path(a.out)
    if out.suffix.lower() not in (".mp4", ".mov", ".webm"):
        out = out.with_name(out.name + ".mp4")
    shots, settings, plan_path = plan(
        Path(a.recipe), a.clips, Path(a.music), out, seed=a.seed, in_order=a.in_order,
        resolution=a.resolution, export_timeline=getattr(a, "export_timeline", None),
        export_stems=bool(getattr(a, "export_stems", False)),
    )
    for k, s in enumerate(shots):
        print(f"   {k + 1:>3} {s.length:5.2f}s  {Path(s.clip).name[:20]:20} {s.start:6.2f}s  {s.why}" + (f"  [{', '.join(s.fx)}]" if s.fx else ""))
    print(f"planned {len(shots)} shots, {sum(s.length for s in shots):.1f} s, {settings['aspect']}, look {settings['look']}")
    print(f"check before rendering: {out.with_suffix('.blend.jpg')} (reference above, yours below) and {out.with_suffix('.blend.md')}")
    if a.render:
        cmd = ["montage", "--plan", str(plan_path)]
        if getattr(a, "export_timeline", None):
            cmd += ["--export-timeline", a.export_timeline]
        if getattr(a, "export_stems", False):
            cmd += ["--export-stems"]
        main(cmd)
    else:
        if getattr(a, "export_timeline", None):
            from . import nle as _nle

            tl_paths = _nle.export_timeline(
                _nle.from_montage(out.stem, shots, Path(a.music), 30.0, size_of(settings["aspect"], settings.get("resolution"))),
                out, a.export_timeline,
            )
            print("   planned timeline exported: " + ", ".join(p.name for p in tl_paths))
        print(f"when it's right, show the creator the sheet; on their yes: alvenus approve {plan_path} --by NAME, "
              f"then: alvenus montage --plan {plan_path}")


def cmd_montage(a: argparse.Namespace) -> None:
    from . import montage as mt

    need_ffmpeg()
    draft_mode(a)
    t0 = time.time()
    settings: dict = {}
    given: set = set()
    if a.plan:
        shots, settings = mt.load_plan(Path(a.plan))
        given = {k for k in ("music", "aspect", "resolution", "look", "title", "accent", "out", "title_style", "place", "datestamp",
                             "letterbox", "band", "band_words", "band_end") if getattr(a, k, None) not in (None, [])}
        if settings.get("look_filter") and settings.get("look"):  # a look read from a reference (alvenus blend)
            LOOKS[settings["look"]] = settings["look_filter"]
        for k in ("music", "aspect", "resolution", "look", "title", "accent", "out", "title_style"):
            if getattr(a, k) is None:  # flags typed now win over the plan
                setattr(a, k, settings.get(k))
    sty = pack(a.style, "aspect", "look", "accent", "title_style", "band")
    if not getattr(a, "band", None) and sty.get("band"):
        a.band = sty["band"]
    a.aspect, a.look, a.accent = a.aspect or sty.get("aspect", "9:16"), a.look or sty.get("look", "punchy"), a.accent or sty.get("accent", "#FFD23F")
    if not a.music or not a.out or not (a.plan or a.clips):
        raise SystemExit("montage needs --clips, --music and --out (or --plan)")
    music, out = Path(a.music), Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if not a.plan:
        files = mt.find_clips(a.clips)
        if not files:
            raise SystemExit("no video clips found")
        print(f"1/3 looking at {len(files)} clip(s)")
        infos = [mt.analyse(f) for f in files]
        print("2/3 listening to the music")
        beats, energy, down = mt.song_map(music)
        total = min(a.length or duration(music), duration(music))
        tempo = 60 / (beats[1] - beats[0]) if len(beats) > 1 else 0
        print(f"   {tempo:.0f} beats a minute, {len(beats)} beats; quiet parts {sum(e < 0.4 for e in energy)}, loud {sum(e >= 0.75 for e in energy)}")
        creative = bool(getattr(a, "creative", False) or (a.style and preset_defaults(a.style).get("creative")))
        rapid = bool(getattr(a, "rapid", False) or (a.style and preset_defaults(a.style).get("rapid")))
        if rapid:
            from . import rapid as rp

            aw, ah = (int(x) for x in ASPECTS[a.aspect or "9:16"].split("x"))
            shots = rp.plan(infos, beats, total, seed=a.seed, turn=getattr(a, "turn", None) or 0, aspect=aw / ah)
            poses = [s for s in shots if s.fx]
            print(f"   RAPID: {len(poses)} poses held still with clips flipping behind "
                  f"({', '.join(dict.fromkeys(s.fxo.get('window', 'full') for s in poses))}), "
                  f"{sum(1 for s in shots if not s.fx) } plain shots; it flashes a lot: post it with a flashing-lights warning")
            creative = False
        else:
            shots = mt.plan(infos, beats, energy, down, total, seed=a.seed, fast=creative,
                            in_order=getattr(a, "in_order", False))
            if getattr(a, "turn", None):
                for s in shots:
                    s.turn = a.turn
        if getattr(a, "match_cut", False):
            from .matchcut import order_shots

            aw, ah = (int(x) for x in ASPECTS[a.aspect].split("x"))
            shots, groups = order_shots(shots, aw / ah)
            linked = [g for g in groups if len(g) > 1]
            print(f"   match cuts: {sum(len(g) for g in linked)} shots in {len(linked)} run(s) of the same framing, lined up shot to shot")
        if getattr(a, "place", None):
            shots = by_place(shots, a.place)
            print(f"   shots grouped by place, in the order given: {', '.join(p.partition('=')[2].split('|')[0] for p in a.place)}")
        if creative:
            from .creative import dress

            dress(shots, words=getattr(a, "words", None), shape=getattr(a, "shape", None), seed=a.seed)
            print(f"   creative edit: {sum(1 for s in shots if s.fx)} of {len(shots)} shots dressed "
                  f"({', '.join(sorted({x for s in shots for x in s.fx}))})")
    from . import genre

    for k in ("place", "datestamp", "letterbox", "band", "band_words", "band_end"):
        if getattr(a, k, None) in (None, []) and settings.get(k) not in (None, []):
            setattr(a, k, settings[k])
    genre.EXTRAS = montage_extras(a, shots)
    mt.BAND = float(a.band) if getattr(a, "band", None) else 0.0
    if size_of(a.aspect, a.resolution) != ASPECTS[a.aspect]:
        fw, fh = (int(x) for x in size_of(a.aspect, a.resolution).split("x"))
        small = media.below_frame([s.clip for s in shots if not str(s.clip).startswith("venus:")], fw, fh)
        print("   true 4K: titles and effects are drawn at 4K"
              + (f"; these clips are smaller than 4K, so they are enlarged and stay as sharp as they were shot: {', '.join(small[:8])}"
                 + (f" and {len(small) - 8} more" if len(small) > 8 else "") if small else ""))
    from . import plangate

    plan_path = Path(a.plan) if a.plan else out.with_suffix(".montage.json")
    typed = {"music": str(music.resolve()), "out": str(out.resolve()), "aspect": a.aspect, "resolution": a.resolution or "1080",
             "look": a.look, "title": a.title, "accent": a.accent, "title_style": a.title_style or sty.get("title_style", "stamp"),
             "place": a.place or [], "datestamp": a.datestamp, "letterbox": a.letterbox, "band": getattr(a, "band", None),
             "band_words": getattr(a, "band_words", None), "band_end": getattr(a, "band_end", None)}
    if a.plan:  # the plan as written, with only what was typed now laid over it
        typed = {**settings, **{k: v for k, v in typed.items() if k in given}}
    plan_now = {**typed, "shots": [asdict(s) for s in shots]}
    yes, why = plangate.approved(plan_path, plan_now)
    if not yes:  # no music edit before the creator has seen the plan and said yes
        mt.save_plan(plan_path, shots, typed)
        genre.EXTRAS, mt.BAND = {}, 0.0
        for k, s in enumerate(shots):
            fxs = f"  [{', '.join(s.fx)}]" if s.fx else ""
            print(f"   {k + 1:>2} {Path(s.clip).name[:22]:22} {s.start:6.2f}s  {s.length:4.2f}s on screen  {s.why}{fxs}")
        print(f"planned {len(shots)} shots, {sum(s.length for s in shots):.1f} s, {a.aspect}, look {a.look}")
        sheet = out.with_suffix(".plan.jpg")
        show = [f"the shots in order ({sheet})"] if plangate.shot_sheet(shots, sheet, aspect=a.aspect, look=a.look) else ["the shot list above"]
        blend_sheet = out.with_suffix(".blend.jpg")
        if blend_sheet.exists():
            show.insert(0, f"the reference beside your shots ({blend_sheet})")
        plangate.stop("a music edit", plan_path, why, show, f"alvenus montage --plan {plan_path}")
        return
    print(f"plan {why}")
    print(f"3/3 cutting {len(shots)} shots")
    from . import endmark as _endmark, nle as _nle

    want_stems = bool(getattr(a, "export_stems", False) or settings.get("export_stems"))
    export_tl = getattr(a, "export_timeline", None) or settings.get("export_timeline")
    stems_d = _nle.stems_dir_for(out) if want_stems else None
    want_mark = (not getattr(a, "draft", False)) and _endmark.wanted(getattr(a, "no_mark", False))
    m_notes = mt.render(shots, music, out, size_of(a.aspect, a.resolution), look=a.look, title=a.title, accent=a.accent,
                        title_style=a.title_style or sty.get("title_style", "stamp"), mark=want_mark, stems_dir=stems_d)
    if not a.draft and not any(s.fx for s in shots):  # flashing found? calm the shots there (no white flash, no zoom kick) and cut again
        try:
            from .selfcheck import review

            hot = [t for f in review(out) if getattr(f, "kind", "") == "flash" for t in f.times]
        except Exception:
            hot = []
        pos = [sum(x.length for x in shots[:k]) for k in range(len(shots))]
        calm = [k for k, (p, s) in enumerate(zip(pos, shots)) if any(p - 1.0 < t < p + s.length + 1.0 for t in hot) and (s.flash or s.pulse)]
        if calm:
            for k in calm:
                shots[k].flash, shots[k].pulse = False, 0.0
            print(f"self-review: too much flashing; calmed shot(s) {', '.join(str(k + 1) for k in calm)} and cutting again")
            m_notes = mt.render(shots, music, out, size_of(a.aspect, a.resolution), look=a.look, title=a.title, accent=a.accent,
                                title_style=a.title_style or sty.get("title_style", "stamp"), mark=want_mark, stems_dir=stems_d)
    genre.EXTRAS = {}
    mt.BAND = 0.0
    if stems_d is not None:
        print(f"   stems exported to {stems_d}/")
    if export_tl:
        tl_paths = _nle.export_timeline(
            _nle.from_montage(out.stem, shots, music, float(settings.get("fps", 30.0)), size_of(a.aspect, a.resolution), stems_dir=stems_d),
            out, export_tl,
        )
        print("   timeline exported: " + ", ".join(p.name for p in tl_paths))
    for k, s in enumerate(shots):
        fxs = f"  [{', '.join(s.fx)}]" if s.fx else ""
        print(f"   {k + 1:>2} {Path(s.clip).name[:22]:22} {s.start:6.2f}s  {s.length:4.2f}s on screen  {s.why}{fxs}")
    pos = [sum(x.length for x in shots[:k]) for k in range(len(shots))]
    write_sheet(out, [(p + s.length / 2, f"{k + 1} {Path(s.clip).stem[:18]}") for k, (p, s) in enumerate(zip(pos, shots))])
    print(self_review(out).strip())
    for mn in m_notes:
        print("   " + mn)
    print(f"wrote {out} ({sum(s.length for s in shots):.1f}s) in {time.time() - t0:.0f}s")
    print(f"to change it, edit {plan_path}, show the creator, approve it again, and run: alvenus montage --plan {plan_path}")


def cmd_sfx(a: argparse.Namespace) -> None:
    from .sfx import export_pack

    files = export_pack(Path(a.out))
    print(f"wrote {len(files)} sounds to {a.out}/: {', '.join(f.stem for f in files)}")
    print("made by Venus from numbers (no samples), free to use in anything")


def self_review(out: Path, spoken=(), kit: dict | None = None) -> str:
    """Venus watches the finished video once more; never fails the run.
    With a brand kit, it also looks for colours that aren't the kit's."""
    try:
        from .selfcheck import review

        notes = review(out, spoken=spoken)
        if kit:
            from . import brand

            notes += brand.check_video(out, kit)
    except Exception as e:
        return f"\n## Self-review\n\n- could not run: {e}\n"
    if not notes:
        return "\n## Self-review\n\nAll clear: text readable and on long enough, no stray black, no flashing, sound and picture in step.\n"
    return "\n## Self-review\n\n" + "".join(f"- {n}\n" for n in notes)


def cmd_brand(a: argparse.Namespace) -> None:
    from . import brand

    if a.what == "set":
        if a.file:
            kit = brand.load(Path(a.file))
        else:
            cols = dict(c.split("=", 1) for c in a.colour or [])
            kit = brand.load({"name": a.name or "", "colours": cols, "background": a.background, "text": a.text, "accent": a.accent})
        if not kit:
            raise SystemExit("no colours: give a kit file, or --colour NAME=#RRGGBB (as many as the brand has)")
        fonts = {r: v for r, v in (("heading", getattr(a, "heading_font", None)), ("body", getattr(a, "body_font", None))) if v}
        if fonts or isinstance(kit.get("fonts"), dict):
            base = Path(a.file).resolve().parent if a.file else Path.cwd()
            kit["fonts"] = {r: brand._abs(v, base) for r, v in {**(kit.get("fonts") or {}), **fonts}.items()}
            for r, v in kit["fonts"].items():  # say now, not at render time, if a font can't be used
                if v.lower().endswith((".ttf", ".otf")) and not brand.font_family(Path(v)):
                    raise SystemExit(f"{r} font {v}: can't be read (is the path right?)")
        for role in ("background", "text", "accent"):
            if kit.get(role) and not brand.role(kit, role):
                raise SystemExit(f"--{role} {kit[role]!r} is not one of the kit's colours ({', '.join(kit['colours'])})")
        p = brand.home_kit()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({k: v for k, v in kit.items() if v}, indent=1), encoding="utf-8")
        print(f"brand kit saved: {p}. Every video now uses it first; a storyboard can say \"brand\": false to go without.")
        return
    kit = brand.load(Path(a.kit)) if a.kit else brand.load()
    if not kit:
        raise SystemExit("no brand kit yet: alvenus brand set --colour NAME=#RRGGBB ... --background NAME --text NAME --accent NAME")
    if a.what == "show":
        print(json.dumps(kit, indent=1))
        bg, tx = brand.role(kit, "background"), brand.role(kit, "text")
        if bg and tx:
            c = brand.contrast(bg, tx)
            print(f"text on background: contrast {c:.1f}:1 ({'easy to read' if c >= 4.5 else 'hard to read: suggest a change to the creator'})")
        return
    if not a.video:
        raise SystemExit("brand check needs the video")
    notes = brand.check_video(Path(a.video), kit)
    print("\n".join(notes) if notes else "every flat colour in the video is from the brand kit (or a blend of two of its colours)")


def cmd_cast(a: argparse.Namespace) -> None:
    from . import cast, story
    from .approval import content

    p = Path(a.storyboard)
    sb = story.load(p, json.loads(json.dumps(content(p))))
    sheet = p.with_name((p.name[:-5] if p.name.endswith(".json") else p.name) + ".cast.jpg")
    notes, data = cast.check(sb, sheet, measure=not a.no_measure)
    if a.json:
        print(json.dumps({"sheet": str(sheet) if data else None, "notes": notes, "cast": data}, indent=1))
        return
    for name, rows in data.items():
        print(f"{name}: scenes " + ", ".join(str(r["scene"]) + (" (may look different)" if r["odd"] else "") for r in rows))
    print("\n".join(notes) if notes else "each one looks alike across their scenes (measured); still glance at the sheet")
    if data:
        print(f"sheet: {sheet} (show it to the creator before approving)")


def cmd_fit(a: argparse.Namespace) -> None:
    from . import fit, story
    from .approval import content

    p = Path(a.storyboard)
    sb = story.load(p, json.loads(json.dumps(content(p))))
    notes, rows = fit.check(sb)
    if a.json:
        print(json.dumps({"notes": notes, "scenes": rows}, indent=1))
        return
    for r in rows:
        m = "not measured" if r["match"] is None else f"{r['match']:.2f}" + ("  <- may not match" if r["weak"] else "")
        print(f"scene {r['scene']}: {m}   \"{r['line'][:60]}\"")
    print("\n".join(notes) if notes else ("every picture fits its line about as well as the rest (measured)" if rows else
                                          "no scene has both a picture and words to compare"))


def cmd_listen(a: argparse.Namespace) -> None:
    from . import listen

    if not a.music and not a.voice:
        raise SystemExit("listen needs a song, --voice FILE, or both")
    m = listen.music_map(Path(a.music)) if a.music else None
    v = listen.voice_map(Path(a.voice)) if a.voice else None
    if a.json:
        print(json.dumps({"music": m, "voice": v}, indent=1))
    else:
        print(listen.report(m, v))


def cmd_review(a: argparse.Namespace) -> None:
    need_ffmpeg()
    print(self_review(Path(a.video)).strip())


def cmd_make(a: argparse.Namespace) -> None:
    from . import story

    if a.example:
        Path(a.example).write_text(json.dumps(story.EXAMPLE, indent=2), encoding="utf-8")
        print(f"wrote an example storyboard to {a.example}; every scene type is in it")
        return
    if a.template:
        from .templates import TEMPLATES

        if not a.storyboard:
            raise SystemExit("--template needs a file name to write the starter storyboard to")
        p = Path(a.storyboard)
        if p.exists():
            raise SystemExit(f"{p} already exists; give a new file name for the starter storyboard")
        p.write_text(json.dumps(TEMPLATES[a.template], indent=2), encoding="utf-8")
        print(f"wrote the {a.template} starter to {p}: swap the words for your subject, keep the shape, then: "
              f"alvenus check {p}, show the creator, alvenus approve {p} --by NAME, alvenus make {p} --out video.mp4")
        return
    if not a.storyboard or not a.out:
        raise SystemExit("make needs a storyboard file and --out (or --example FILE to see one)")
    from .approval import require

    print(f"storyboard {require(Path(a.storyboard))}")
    need_ffmpeg()
    draft_mode(a)
    t0 = time.time()
    from . import nodes as nd

    src = Path(a.storyboard)
    doc = nd.read(src) if nd.is_nodes(src) else None
    if doc is not None:  # a node file: check the nodes and locks, then build its storyboard
        problems = nd.check(doc)
        if problems:
            raise SystemExit("node file problems:\n  " + "\n  ".join(problems))
        changed = nd.changes(doc, nd.read_last(src))
        if changed:
            print("changed since the last build: " + ", ".join(c if not c.startswith("-") else f"{c[1:]} (removed)" for c in changed))
        sb = story.load(src, nd.to_storyboard(doc))
    else:
        sb = story.load(src)
    style = a.style or sb.get("style")
    sb = {**pack(style, "aspect", "look", "accent", "transition", "transition_seconds", "title_style", "background", "design", "letterbox", "lower_third_style", "quote_style", "caption_style"), **sb}
    aspect = a.aspect or sb.get("aspect", "16:9")
    if aspect not in ASPECTS:
        raise SystemExit(f"aspect {aspect!r}: choose from {', '.join(sorted(ASPECTS))}")
    res = a.resolution or sb.get("resolution")
    size_of(aspect, res)  # a wrong resolution stops here, before anything is drawn
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    if a.scene:
        ids = [x["id"] for x in nd.scenes_of(doc)] if doc else []
        n = ids.index(a.scene) + 1 if a.scene in ids else int(a.scene) if a.scene.isdigit() else 0
        if not 1 <= n <= len(sb["scenes"]):
            raise SystemExit(f"--scene {a.scene}: the storyboard has scenes 1 to {len(sb['scenes'])}"
                             + (f" ({', '.join(ids)})" if ids else ""))
        one = {**sb, "scenes": [sb["scenes"][n - 1]], "end_card": None, "music": None, "progress": False,
               "_place": (n - 1, len(sb["scenes"]))}
        first = next((x for x in sb["scenes"] if x["type"] == "title" and x.get("text")), None)
        if first and not sb.get("label"):  # the page header names the whole video, as in the full build
            from .paper import plain

            one["label"] = plain(first["text"])
        print(f"scene {n} on its own, to check it quickly")
        story.build(one, out, size_of(aspect, res))
        print(f"wrote {out} ({duration(out):.1f}s) in {time.time() - t0:.0f}s")
        return
    if a.versions:
        return make_versions(sb, style, aspect, out, t0)
    print(f"building {len(sb['scenes'])} scenes at {aspect}" + (", in true 4K" if size_of(aspect, res) != ASPECTS[aspect] else ""))
    if size_of(aspect, res) != ASPECTS[aspect]:
        fw, fh = (int(x) for x in size_of(aspect, res).split("x"))
        small = media.below_frame([sc.get(k) for sc in sb["scenes"] for k in ("file", "left", "right") if isinstance(sc.get(k), str)], fw, fh)
        if small:
            print("   words, graphics and drawings are drawn in 4K; these pictures are smaller than 4K, so they are enlarged "
                  "and stay as sharp as they were shot: " + ", ".join(small[:8]) + (f" and {len(small) - 8} more" if len(small) > 8 else ""))
    from . import endmark as _endmark, nle as _nle

    stems_d = _nle.stems_dir_for(out) if getattr(a, "export_stems", False) else None
    if stems_d is not None:
        sb["_stems_dir"] = str(stems_d)
    want_mark = (not getattr(a, "draft", False)) and _endmark.wanted(getattr(a, "no_mark", False), sb)
    for n in story.build(sb, out, size_of(aspect, res), mark=want_mark):
        print("   " + n)
    fixed: list[str] = []
    asked = [dict(x) for x in sb["scenes"]], sb.get("end_card_seconds")
    for _ in range(2 if not (a.no_fix or a.draft) else 0):  # watch, fix, build again; twice at most
        try:
            from .selfcheck import review

            story.progress("checking", len(sb["scenes"]), len(sb["scenes"]))
            changes = story.autofix(sb, review(out), nd.frozen(doc) if doc else frozenset())
        except Exception as e:
            print(f"   (self-review could not run: {e})")
            break
        if not changes:
            break
        fixed += changes
        print("self-review: fixing " + "; ".join(changes) + ". Building again.")
        for n in story.build(sb, out, size_of(aspect, res), mark=want_mark):
            print("   " + n)
    if fixed and doc is not None:  # the fixes go back on the nodes they belong to, in a copy beside the video
        fixed_doc = json.loads(json.dumps(doc))
        ids = [x["id"] for x in nd.scenes_of(fixed_doc)]
        for i, (before, sc) in enumerate(zip(asked[0], sb["scenes"])):
            for key in ("seconds", "darken", "transition"):
                if sc.get(key) != before.get(key):
                    nd.set_scene_key(fixed_doc, ids[i], key, sc[key])
        if sb.get("end_card_seconds") != asked[1]:
            nd.find(fixed_doc, "settings")["params"]["end_card_seconds"] = sb["end_card_seconds"]
        if out.parent.resolve() != src.parent.resolve():
            nd.absolute_files(fixed_doc, src.parent)
        nd.relock(fixed_doc)
        nd.write(out.with_suffix(".nodes.json"), fixed_doc)
        print(f"   fixed nodes saved as {out.with_suffix('.nodes.json')} (locked nodes were left as they are)")
    elif fixed:
        keep = {k: v for k, v in sb.items() if not k.startswith("_")}
        keep["scenes"] = [{k: v for k, v in sc.items() if not k.startswith("_")} for sc in sb["scenes"]]
        out.with_suffix(".storyboard.json").write_text(json.dumps(keep, indent=2), encoding="utf-8")
        print(f"   fixed storyboard saved as {out.with_suffix('.storyboard.json')}")
    if stems_d is not None:
        print(f"   stems exported to {stems_d}/")
    if getattr(a, "export_timeline", None):
        tl_paths = _nle.export_timeline(
            _nle.from_make(out.stem, sb, sb["_spans"], float(sb.get("fps", 30.0)), size_of(aspect, res),
                           scene_files=sb.get("_scene_files") or (), stems_dir=stems_d),
            out, a.export_timeline,
        )
        print("   timeline exported: " + ", ".join(p.name for p in tl_paths))
    write_sheet(out, [(a0 + (a1 - a0) * 0.6, f"{i + 1} {sb['scenes'][i]['type']}") for i, (a0, a1) in sorted(sb["_spans"].items())])
    out.with_suffix(".why.md").write_text(story.explain(sb), encoding="utf-8")
    redrawn = sb.get("_redrawn")
    if doc is not None:
        ids = [x["id"] for x in nd.scenes_of(doc)]
        nd.save_last(src, doc, out, sb["_spans"], [ids[i] for i in redrawn or []])
        if redrawn is not None and len(redrawn) < len(ids):
            print(f"   redrew {', '.join(ids[i] for i in redrawn) or 'no scenes'} ({len(redrawn)} of {len(ids)}); "
                  "the rest were kept from the last build")
    elif redrawn is not None and len(redrawn) < len(sb["scenes"]):
        print(f"   redrew {len(redrawn)} of {len(sb['scenes'])} scenes; the rest were kept from the last build")
    from . import brand

    print(self_review(out, kit=brand.load(sb.get("brand"), src.parent)).strip())
    print(f"wrote {out} ({duration(out):.1f}s) in {time.time() - t0:.0f}s; why it is cut this way: {out.with_suffix('.why.md')}")


def cmd_brief(a: argparse.Namespace) -> None:
    from . import brief

    p = Path(a.file)
    if a.idea is None:  # check a filled brief
        b = brief.read(p)
        probs = brief.problems(b, p.parent)
        if probs:
            raise SystemExit("the brief still needs:\n  " + "\n  ".join(probs))
        print(f"brief ready: a {b['seconds']} s {brief.NAMES[b['kind']]} for {b['audience']}; the point: {b['point']}\n"
              f"next: alvenus storyboard {p} sb.json")
        return
    if p.exists() and not a.force:
        raise SystemExit(f"{p} already exists; give a new file name (or --force to start it again)")
    p.write_text(json.dumps(brief.new(a.idea), indent=2), encoding="utf-8")
    print(f"wrote a brief to {p}. Fill in every field (ask the creator what you can't tell from the idea), "
          f"then: alvenus brief {p}")


def cmd_storyboard(a: argparse.Namespace) -> None:
    from . import brief

    b = brief.read(Path(a.brief))
    probs = brief.problems(b, Path(a.brief).parent)
    if probs:
        raise SystemExit("the ask isn't clear yet, so nothing is laid out. Finish the brief first:\n  " + "\n  ".join(probs))
    out = Path(a.out)
    if out.exists() and not a.force:
        raise SystemExit(f"{out} already exists; give a new file name (or --force to lay it out again)")
    sb = brief.skeleton(b)
    out.write_text(json.dumps(sb, indent=2), encoding="utf-8")
    r = brief.RECIPES[b["kind"]]
    print(f"laid out {'an' if b['kind'][0] in 'aeiou' else 'a'} {brief.NAMES[b['kind']]} storyboard in {out}: {len(sb['scenes'])} beats, {r['about']}")
    for i, sc in enumerate(sb["scenes"], 1):
        print(f"  {i}. {sc['beat']:9} {sc['seconds']:>4.1f} s  {sc['type']:10} {sc['_job']}")
    print(f"write each scene's words for its beat, then: alvenus check {out}")


def cmd_check(a: argparse.Namespace) -> None:
    from . import storycheck
    from .approval import content, status

    p = Path(a.storyboard)
    sb = content(p)
    findings = storycheck.check(sb)
    try:
        from . import story

        loaded = story.load(p, json.loads(json.dumps(sb)))
        from .pictures import board_sheet

        if sheet := board_sheet(loaded, p.with_name((p.name[:-5] if p.name.endswith(".json") else p.name) + ".pictures.jpg")):
            print(f"the drawn pictures, to show with the board: {sheet}")
        from . import fit

        _, rows = fit.check(loaded, fetch=False)  # only when its model is already here: a check never downloads
        for r in rows:
            if r["weak"]:
                findings.append(storycheck.Finding("note", r["scene"], "", f"the picture may not show what is said over it (match {r['match']:.2f}, measured)",
                                                   "look at it: swap the picture, or keep it if the contrast is meant", "picture-off-line"))
        from . import themecheck

        for n, b, side in themecheck.clashes(loaded):  # a dark site in a light video, or the other way round
            findings.append(storycheck.Finding("note", n, "", f"this screen is {'dark' if b < side else 'bright'} in a "
                                               f"{'light' if side > 0.5 else 'dark'} video (brightness {b:.2f} against {side:.2f}, measured)",
                                               themecheck.advice(b, side), "screen-theme"))
    except SystemExit as e:  # the storyboard can't be built as written: that is weak too
        for line in str(e).splitlines()[1:]:
            findings.insert(0, storycheck.Finding("weak", 0, "", line.strip(), "fix the storyboard file"))
    from .approval import changed_since

    for where, keys in changed_since(p):  # approved parts stay locked: a fix changes only what was asked
        n = re.findall(r"\d+", where)
        findings.append(storycheck.Finding("note", int(n[-1]) if n else 0, "",
                                           f"already approved{f' as scene {n[0]}' if len(n) > 1 else ''}, and changed since ({', '.join(keys)})",
                                           "keep it only if the creator asked for this change; otherwise put it back as approved",
                                           "approved-changed"))
    from . import taste

    taste.seen(p, findings)
    if a.json:
        print(json.dumps({"promise": storycheck.promise(sb), "question": storycheck.question(sb, findings),
                          "openings": storycheck.openings(sb, findings),
                          "findings": [{"level": f.level, "scene": f.scene, "at": f.at, "code": f.code, "what": f.what, "fix": f.fix}
                                       for f in findings]}, indent=1, ensure_ascii=False))
        if storycheck.weak(findings):
            raise SystemExit(1)
        return
    page = storycheck.board(sb, findings, every=a.all)
    bp = p.with_name((p.name[:-5] if p.name.endswith(".json") else p.name) + ".board.md")
    bp.write_text(page, encoding="utf-8")
    print(page)
    w = storycheck.weak(findings)
    ok, why = status(p)
    print(f"board saved as {bp}; show it to the creator.")
    if w:
        raise SystemExit(f"not ready: fix the {len(w)} weak point{'s' if len(w) > 1 else ''} above, then check again")
    print(f"story check passed ({why}). When the creator says yes: alvenus approve {p} --by NAME")


def cmd_approve(a: argparse.Namespace) -> None:
    from . import storycheck
    from .approval import approve, content

    p = Path(a.storyboard)
    sb = content(p)
    from . import plangate

    what = plangate.kind(sb)
    if what:  # the plan of a cut or a music edit: the creator's yes to the takes or shots it lists
        rec = approve(p, a.by, a.anyway or a.no_stills or "")
        print(f"approved by {rec['approved_by']} at {rec['at']}. Now: alvenus {what} --plan {p} "
              "(any change to the plan needs a new approval)")
        return
    found = storycheck.check(sb)
    w = storycheck.weak(found)
    if w and not a.anyway:
        raise SystemExit(f"the story check still finds {len(w)} weak point{'s' if len(w) > 1 else ''} (alvenus check {p}). "
                         "Fix them, or if the creator wants it as it is: approve --anyway \"their reason\"")
    from .approval import changed_since, unseen

    left = unseen(p)
    if left and not a.no_stills:
        raise SystemExit(f"the creator hasn't seen a still of scene{'s' if len(left) > 1 else ''} {', '.join(map(str, left))} as "
                         f"{'they are' if len(left) > 1 else 'it is'} now. Before any render, show every changed scene:\n"
                         f"  alvenus stills {p} --changed     (then show them the sheet and the moving previews)\n"
                         "and approve on their yes. If the creator said they don't need to see them: approve --no-stills \"their words\"")
    moved = changed_since(p)
    rec = approve(p, a.by, a.anyway or a.no_stills or "")
    if moved:
        print("changed since the last approval (approved parts stay as they were unless the creator asked):\n"
              + "\n".join(f"   {where}: {', '.join(keys)}" for where, keys in moved)
              + "\nmake sure the creator asked for each of these; put back any they didn't")
    from . import taste

    taste.approved(p, sb, found)  # what still stands is how this creator likes it
    print(f"approved by {rec['approved_by']} at {rec['at']}. Now: alvenus make {p} --out video.mp4 "
          "(any change to the storyboard needs a new approval)")


def cmd_taste(a: argparse.Namespace) -> None:
    from . import taste

    if a.action in ("keep", "aside", "pick") and not a.name:
        raise SystemExit(f"alvenus taste {a.action} needs a name (a note's code from alvenus check --json, or a pick like opening-turn)")
    if a.action == "keep":
        taste.mark(a.name, True, a.why)
    elif a.action == "aside":
        taste.mark(a.name, False, a.why)
    elif a.action == "pick":
        taste.pick(a.name)
    elif a.action == "forget":
        taste.forget(a.name)
    s = taste.summary()
    if a.json:
        print(json.dumps(s, indent=1, ensure_ascii=False))
        return
    if a.action != "show":
        print("noted.")
    print("Venus keeps this on this computer only: " + s["file"])
    print("Quiet now (this creator usually leaves these as they are): " + (", ".join(s["quiet"]) or "nothing yet"))
    print("Advice they usually take: " + (", ".join(s["takes"]) or "nothing yet"))
    print("What they like: " + (", ".join(s["likes"]) or "nothing yet"))


def cmd_suggest(a: argparse.Namespace) -> None:
    from . import community as cm

    if a.addons:
        from .brief import RECIPES
        from .presets import PRESETS

        st = [f"  style  {n:16} {p['about']}" for n, p in PRESETS.items() if p.get("addon")]
        rc = [f"  recipe {n:16} {r['about']}" for n, r in RECIPES.items() if r.get("addon")]
        print("Add-ons from the community:\n" + ("\n".join(st + rc) or "  none yet"))
        if cm.NOTES:
            print("Skipped:\n  " + "\n  ".join(cm.NOTES))
        return
    if not a.idea:
        raise SystemExit('give an idea in quotes to start one (alvenus suggest "your idea" idea.json), or a suggestion file to check it')
    p = Path(a.idea)
    if p.suffix == ".json" and p.exists() and a.file is None:
        try:
            s = json.loads(p.read_text(encoding="utf-8"))
        except ValueError as e:
            raise SystemExit(f"{p}: can't read it ({e})")
        if not isinstance(s, dict) or "venus_suggestion" not in s:
            raise SystemExit(f"{p}: not a Venus suggestion")
        probs = cm.suggestion_problems(s)
        if probs:
            raise SystemExit("before it can be sent:\n  " + "\n  ".join(probs))
        url, paste = cm.form_link(s)
        md = p.with_suffix(".md")
        md.write_text(f"# {s['title']}\n\n{paste}\n", encoding="utf-8")
        print(cm.HOW_IT_WORKS + "\n")
        print("Ready. Open this link, read it over, and press Submit yourself (Venus never sends anything for you):\n" + url)
        if len(url) > 7000:
            print(f"\nThe link is long; if the form opens empty, paste the text from {md} into it.")
        print("\nWant a thank-you by email? Send it to Anamorph Labs privately (see the form); never put it in the public form.")
        return
    out = Path(a.file or "idea.json")
    if out.exists() and not a.force:
        raise SystemExit(f"{out} already exists; give a new file name (or --force)")
    out.write_text(json.dumps(cm.new_suggestion(a.idea), indent=2), encoding="utf-8")
    print(f"wrote {out}. Fill it in with the person (what, why, one example, the name to credit), then: alvenus suggest {out}\n\n"
          + cm.HOW_IT_WORKS)


def cmd_nodes(a: argparse.Namespace) -> None:
    """Work on a node file: the video as named nodes you can show, set, lock and move."""
    from . import nodes as nd
    from . import story

    f = Path(a.file)
    if a.action == "init":
        try:
            sb = json.loads(f.read_text(encoding="utf-8"))
        except (OSError, ValueError) as e:
            raise SystemExit(f"{f}: can't read the storyboard ({e})")
        if "venus_nodes" in sb:
            raise SystemExit(f"{f} is already a node file")
        out = Path(a.out) if a.out else f.with_name((f.name[:-5] if f.name.endswith(".json") else f.name) + ".nodes.json")
        if out.exists() and not a.force:
            raise SystemExit(f"{out} already exists; add --force to replace it")
        doc = nd.to_nodes(sb)
        if nd.to_storyboard(doc) != sb:  # never lose anything on the way
            raise SystemExit("this storyboard didn't survive the round trip into nodes; please report it")
        nd.write(out, doc)
        print(f"wrote {out}: {len(nd.scenes_of(doc))} scenes as {len(doc['nodes'])} nodes\n")
        print(nd.show(doc))
        return
    if a.action == "guide":
        print(nd.guide())
        return
    doc = nd.read(f)
    if a.action == "show":
        print(nd.show(doc, nd.read_last(f), a.ids or None))
        problems = nd.check(doc)
        if problems:
            print("\nproblems:\n  " + "\n  ".join(problems))
        return
    if a.action in ("asks", "listen"):
        import time as _time

        end = _time.time() + (a.timeout or 0)
        nd.ai_mark(f)  # Studio shows the person that their AI is connected
        while a.action == "listen" and not nd.asks(doc) and _time.time() < end:
            _time.sleep(1.0)  # wait for the person to describe something in Studio
            nd.ai_mark(f)
            doc = nd.read(f)
        print(nd.asks_text(doc, str(f)))
        return
    if a.action == "check":
        problems = nd.check(doc)
        if not problems:
            try:
                story.load(f, nd.to_storyboard(doc))
            except SystemExit as e:
                problems = str(e).splitlines()[1:] or [str(e)]
        print("\n".join(["problems:"] + ["  " + x.strip() for x in problems]) if problems else "all good")
        return
    if a.action == "export":
        if not a.out:
            raise SystemExit("export needs --out FILE for the storyboard")
        Path(a.out).write_text(json.dumps(nd.to_storyboard(doc), indent=2, ensure_ascii=False), encoding="utf-8")
        print(f"wrote the storyboard to {a.out}")
        return
    if a.action == "view":
        from .nodeview import write_view

        out = Path(a.out) if a.out else f.with_name((f.name[:-5] if f.name.endswith(".json") else f.name) + ".html")
        write_view(f, doc, out)
        print(f"wrote {out}: open it in a browser to see the node map")
        return
    ids = a.ids or []
    if a.action == "set":
        if not ids:
            raise SystemExit("set needs NODE.PARAM=VALUE, like scene3.words.size=1.3 (null removes a setting)")
        done = []
        for item in ids:
            target, eq, raw = item.partition("=")
            if not eq:
                raise SystemExit(f"{item}: write it as NODE.PARAM=VALUE")
            nd.set_param(doc, target.strip(), nd.parse_value(raw), a.force)
            done.append(f"{target.strip()} = {raw}")
    elif a.action in ("lock", "unlock"):
        done = nd.lock(doc, ids, a.action == "lock")
        done = [f"{a.action}ed {x}" for x in done]
    elif a.action == "move":
        if len(ids) != 1:
            raise SystemExit("move one scene: alvenus nodes move FILE scene4 --after scene1")
        nd.move(doc, ids[0], a.after, a.before, a.first)
        done = [f"moved {ids[0]}"]
    elif a.action == "copy":
        if len(ids) != 1:
            raise SystemExit("copy one scene: alvenus nodes copy FILE scene2 [--as scene2b]")
        new = nd.copy_scene(doc, ids[0], a.as_id)
        if a.after or a.before or a.first:
            nd.move(doc, new, a.after, a.before, a.first)
        done = [f"copied {ids[0]} as {new}"]
    elif a.action == "remove":
        done = [f"removed {x}" for nid in ids for x in nd.remove(doc, nid, a.force)]
    elif a.action == "describe":
        if len(ids) < 2:
            raise SystemExit('describe a node in plain words: alvenus nodes describe FILE scene3.words "bigger and slower"')
        got = nd.describe(doc, ids[0], " ".join(ids[1:]))
        ask = (nd.find(doc, ids[0]) or {}).get("ask") or {}
        done = [f"did: {'; '.join(got)}" if got else "nothing Venus could do on its own"]
        if ask.get("left"):
            done.append(f"left for your AI: {'; '.join(ask['left'])}")
    elif a.action == "answer":
        if len(ids) < 2:
            raise SystemExit('answer a description: alvenus nodes answer FILE scene3.words "made the words bigger and slower"')
        nd.answer(doc, ids[0], " ".join(ids[1:]))
        nd.ai_mark(f)
        done = [f"answered {ids[0]}"]
    elif a.action in ("off", "on") and len(ids) == 1 and (nd.find(doc, ids[0]) or {}).get("kind") == "tool":
        nd.toggle_tool(doc, ids[0], a.action == "on", a.force)
        done = [f"{ids[0]} {a.action}"]
    elif a.action == "add":
        if len(ids) < 2 or not a.on:
            raise SystemExit("add a tool: alvenus nodes add FILE scene3 blur amount=0.4 --on background  (see: alvenus nodes guide)")
        params = {}
        for item in ids[2:]:
            k, eq, raw = item.partition("=")
            if not eq:
                raise SystemExit(f"{item}: write tool settings as NAME=VALUE")
            params[k.strip()] = nd.parse_value(raw)
        new = nd.add_tool(doc, ids[0], ids[1], a.on, a.force, **params)
        if a.before:
            nd.move_tool(doc, new, before=a.before, force=a.force)
        done = [f"added {new} on the {a.on}"]
    elif a.action == "layers":
        if len(ids) < 2:
            raise SystemExit("say the layers bottom to top: alvenus nodes layers FILE scene3 shape words picture marks")
        done = ["layers, bottom to top: " + ", ".join(nd.set_layers(doc, ids[0], ids[1:], a.force))]
    elif a.action in ("off", "on"):
        if len(ids) != 2:
            raise SystemExit(f"switch a stage of a scene {a.action}: alvenus nodes {a.action} FILE scene3 shape (look, shape, words, marks)")
        done = [nd.switch(doc, ids[0], ids[1], a.action == "on", a.force)]
    elif a.action in ("use", "unuse"):
        if len(ids) < 2:
            raise SystemExit(f"{a.action} a style on scenes: alvenus nodes {a.action} FILE STYLE scene2 scene4")
        got = nd.use(doc, ids[0], ids[1:], a.action == "use", a.force)
        done = [f"{', '.join(got)} {'now use' if a.action == 'use' else 'no longer use'} {ids[0]}"
                + (f"; give it settings with: alvenus nodes set {f} {ids[0]}.words.size=1.2" if a.action == "use"
                   and not (nd.find(doc, ids[0]).get("params")) else "")]
    else:
        raise SystemExit(f"unknown action {a.action}")
    problems = nd.check(doc)
    if not problems:
        try:
            story.load(f, nd.to_storyboard(doc))
        except SystemExit as e:
            problems = [x.strip() for x in str(e).splitlines()[1:]] or [str(e)]
    if problems:
        raise SystemExit("not saved, because:\n  " + "\n  ".join(problems))
    nd.write(f, doc)
    print("; ".join(done))
    touched = {x.split(" = ")[0].rsplit(".", 1)[0] for x in done if " = " in x}
    if touched:
        print(nd.show(doc, nd.read_last(f), sorted({t.split(".")[0] for t in touched} | touched)))


ENERGETIC = {"reels-punchy", "hype"}


def make_versions(sb: dict, style: str | None, aspect: str, out: Path, t0: float) -> None:
    """Three takes on the same storyboard, side by side, each with the reason it
    exists, so choosing is a glance instead of a guess. Quick drafts: pick one,
    then build it in full from its saved storyboard."""
    from PIL import Image, ImageDraw

    from . import story
    from .draft import enable
    from .selfcheck import review

    vertical = aspect in ("9:16", "4:5")
    own = style or ("reels-punchy" if vertical else "explainer")
    other = ("editorial" if not vertical else "calm-story") if own in ENERGETIC else ("hype" if vertical else "reels-punchy")
    plans = [
        ("A", own, 1.0, "as you wrote it" + (f", in the {own} style" if style else f", in the {own} style (a fit for {aspect})")),
        ("B", other, 1.0, ("calmer: slower scene changes, softer titles, a warmer look" if own in ENERGETIC
                           else "punchier: quicker, bolder scene changes and titles that land hard")
                          + f" ({other} style), to see if the idea plays better that way"),
        ("C", own, 0.85, "the same style, every scene 15% shorter, for feeds where attention is short "
                         "(scenes with words stay long enough to read)"),
    ]
    enable(ASPECTS)
    rows, sheets = [], []
    for tag, pk, pace, reason in plans:
        keys = ("look", "accent", "transition", "transition_seconds", "title_style", "background")
        mine = {k: v for k, v in sb.items() if k not in keys or pk == own}
        v = {**pack(pk, *keys), **mine, "style": pk, "aspect": aspect}
        v["scenes"] = [{k: x for k, x in sc.items() if not k.startswith("_")} for sc in sb["scenes"]]
        if pace != 1.0:
            for sc in v["scenes"]:
                sc["seconds"] = round(max(1.6, float(sc.get("seconds", 3.0)) * pace), 2)
        o = out.with_name(f"{out.stem}-{tag}{out.suffix}")
        print(f"version {tag}: {reason}")
        story.build(v, o, ASPECTS[aspect])
        changes = story.autofix(v, review(o))
        if changes:
            print("   self-review: " + "; ".join(changes) + ". Building again.")
            story.build(v, o, ASPECTS[aspect])
        write_sheet(o, [(a0 + (a1 - a0) * 0.6, f"{i + 1} {v['scenes'][i]['type']}") for i, (a0, a1) in sorted(v["_spans"].items())])
        keep = {k: x for k, x in v.items() if not k.startswith("_")}
        keep["scenes"] = [{k: x for k, x in sc.items() if not k.startswith("_")} for sc in v["scenes"]]
        o.with_suffix(".storyboard.json").write_text(json.dumps(keep, indent=2), encoding="utf-8")
        rows.append(f"| {tag} | {o.name} | {pk} | {duration(o):.1f} s | {reason} |")
        sheets.append((tag, o.with_suffix(".sheet.jpg")))
    imgs = [(t, Image.open(p)) for t, p in sheets if p.exists()]
    if imgs:
        wmax = max(im.width for _, im in imgs)
        band = 70
        page = Image.new("RGB", (wmax, sum(im.height + band for _, im in imgs)), (18, 18, 20))
        d, y = ImageDraw.Draw(page), 0
        from .style import FONTS
        from PIL import ImageFont

        try:
            font = ImageFont.truetype(str(Path(FONTS) / "InterDisplay-Black.otf"), 44)
        except OSError:
            font = ImageFont.load_default()
        for (t, im), r in zip(imgs, rows):
            d.text((20, y + 12), f"{t}   {r.split('|')[3].strip()}   {r.split('|')[4].strip()}", fill=(255, 255, 255), font=font)
            page.paste(im, (0, y + band))
            y += im.height + band
        page.save(out.with_name(f"{out.stem}-versions.jpg"), quality=88)
    md = ["# Three versions", "", "Quick drafts of the same storyboard. Pick one, then build it in full:",
          f"`alvenus make {out.stem}-B.storyboard.json --out final.mp4` (or A, or C).", "",
          "| | file | style | length | why this version |", "|---|---|---|---|---|"] + rows
    out.with_name(f"{out.stem}-versions.md").write_text("\n".join(md) + "\n", encoding="utf-8")
    print(f"wrote 3 versions, {out.stem}-versions.jpg to compare them and {out.stem}-versions.md with the reasons, in {time.time() - t0:.0f}s")


def cmd_scan(a: argparse.Namespace) -> None:
    from .scan import scan

    need_ffmpeg()
    r = scan(a.clips, Path(a.out_dir) if a.out_dir else None)
    for c in r["clips"]:
        sound = "has sound" if c["own_sound"] else "silent"
        print(f"{Path(c['file']).name}: {c['seconds']}s, {c['shape']} ({c['size']}), {sound}, "
              f"{len(c['cuts_inside_at'])} cut(s) inside")
    print("frames to look at: " + ", ".join(r["contact_sheets"]))


def cmd_find(a: argparse.Namespace) -> None:
    from .footage import SHEET, find, sheet

    need_ffmpeg()
    hits = find(a.query, a.clips, a.top)
    if not hits:
        print("nothing found")
        return
    print(f'moments that look like "{a.query}" (best first):')
    for i, h in enumerate(hits, 1):
        print(f"  {i}. {h['file']}  {h['from']:.1f}s to {h['to']:.1f}s  (match {h['match']})")
    out = Path(a.sheet) if a.sheet else Path(a.clips[0] if Path(a.clips[0]).is_dir() else Path(a.clips[0]).parent) / f"{SHEET}.jpg"
    try:
        sheet(hits, a.query, out)
        print(f"frames side by side: {out}")
    except Exception as e:
        print(f"   (no picture of the results: {e})")
    best = hits[0]
    print(f"use it as a cutaway: --broll LINE={best['file']}@{best['from']:g}, or in a storyboard: "
          f'{{"type": "clip", "file": "{best["file"]}", "from": {best["from"]:g}}}')


def cmd_doctor(a: argparse.Namespace) -> None:
    """Check everything the cutter needs, in plain words."""
    import shutil
    import subprocess
    import sys

    ok = True

    def say(good: bool, what: str, fix: str = "") -> None:
        nonlocal ok
        ok &= good
        print(f"  {'OK ' if good else 'NO '} {what}" + ("" if good else f"\n       fix: {fix}"))

    print("Checking your setup:")
    say(sys.version_info >= (3, 10), f"Python {sys.version.split()[0]}", "install Python 3.10 or newer")
    for mod in ("numpy", "onnxruntime", "PIL"):
        try:
            __import__(mod)
            say(True, f"{mod} installed")
        except ImportError:
            say(False, f"{mod} missing", f"pip install {mod}")
    ff = shutil.which("ffmpeg")
    say(bool(ff and shutil.which("ffprobe")), "FFmpeg installed", "install FFmpeg from https://ffmpeg.org/download.html")
    if ff:
        enc = subprocess.run([ff, "-hide_banner", "-encoders"], capture_output=True, text=True).stdout
        fil = subprocess.run([ff, "-hide_banner", "-filters"], capture_output=True, text=True).stdout
        say("libx264" in enc, "FFmpeg can write H.264 MP4", "install a full FFmpeg build (with libx264)")
        hw = media.detect_hw_encoder()
        print(f"  {'OK ' if hw else '-- '} hardware H.264 encoder: {hw or 'none (using libx264)'}")
        say(" subtitles " in fil, "FFmpeg can burn captions (only needed for --captions)", "install a full FFmpeg build (with libass)")
        say(" silencedetect " in fil and " loudnorm " in fil, "FFmpeg audio tools present", "install a full FFmpeg build")
    for name in sorted(asr.MODELS):
        d = asr.default_model_dir(name)
        have = all((d / Path(f).name).exists() for f in asr.MODEL_FILES)
        fast = (d / Path(asr.FAST_DECODER).name).exists()
        if name == asr.DEFAULT_MODEL or have:
            say(have, f"Whisper {name} downloaded" + (" (fast decoder too)" if have and fast else ""),
                f"alvenus fetch-models --model {name}")
    from .footage import FILES, model_dir

    clip = all((model_dir() / Path(f).name).exists() for f in FILES)
    print(f"  {'OK ' if clip else '-- '} footage search model {'downloaded' if clip else 'not downloaded (optional: alvenus fetch-models --find, or it downloads the first time you use alvenus find)'}")
    print("\nAll set." if ok else "\nFix the NO lines above, then run this again.")
    raise SystemExit(0 if ok else 1)


START = """Venus: a free video agent on your own computer, driven by your own AI.

  Open your AI (Claude Code, Codex...) in the Venus folder and tell it: "Make a video about ..."
  It reads AGENTS.md, shows you the storyboard, and makes nothing until you say yes.

  alvenus cut --script S --takes CLIPS --out cut.mp4     your script + your takes -> the best cut
  alvenus make --template explainer idea.json            a starter storyboard to fill in
  alvenus about                  what Venus can do and can't
  alvenus doctor                 check that everything is ready
  alvenus update --check         is there a new version?

Every command: alvenus -h. Your AI can drive all of it: see AGENTS.md."""


LAYOUTS_T = ("face", "collage", "poster", "versus", "behind")


def main(argv: list[str] | None = None) -> None:
    from .community import load_addons

    load_addons()  # community style packs and story recipes (data only, each one checked)
    p = argparse.ArgumentParser(prog="alvenus", description="Cut a video from a script and your takes.")
    p.add_argument("--json", action="store_true", help="machine-readable JSON output and structured errors")
    sub = p.add_subparsers(dest="cmd", required=True)

    c = sub.add_parser("cut", help="pick the best take per script line and build the cut")
    c.add_argument("--preset", help="starting style: " + ", ".join(PRESETS) + " (see: alvenus presets)")
    c.add_argument("--plan", help="edit plan JSON (each cut writes one beside its output); flags typed here win over it")
    c.add_argument("--script", help="text file, one spoken line per row")
    c.add_argument("--takes", nargs="+", help="recording(s) or folder(s) of clips, video or audio")
    c.add_argument("--draft", action="store_true", help="quick look: a third of the size, fastest settings, plus a sheet of every scene")
    c.add_argument("--hw", choices=("auto", "off"), default="auto", help="hardware H.264 encode: auto (default, falls back to libx264) or off")
    c.add_argument("--no-mark", action="store_true", help="leave off the small \"Made with Venus\" mark at the end (alvenus mark off: for every video)")
    c.add_argument("--out", help="output MP4 (an .edl timeline, .srt captions and .notes.md review are written beside it)")
    c.add_argument("--export-timeline", choices=("otio", "fcpxml", "xml", "edl", "all"), help="export timeline beside --out (otio, fcpxml, xml, edl, or all)")
    c.add_argument("--export-stems", action="store_true", help="export voice.wav, music.wav, sfx.wav and alpha overlays.mov into <out>.stems/")
    c.add_argument("--captions", action="store_true", help="burn the script lines in as captions")
    c.add_argument("--aspect", default="16:9", choices=sorted(ASPECTS), help="frame shape: 16:9 wide, 9:16 vertical, 1:1 square, 4:5 feed")
    c.add_argument("--resolution", choices=RESOLUTIONS, help="1080 (default) or 4k: true 4K, every picture, word and line drawn at 3840 x 2160 (2160 x 3840 tall), not enlarged")
    c.add_argument("--pick", action="append", metavar="LINE=TAKE", help="overrule a pick, e.g. --pick 2=5 or --pick 4=none (repeatable)")
    c.add_argument("--model", default=asr.DEFAULT_MODEL, choices=sorted(asr.MODELS), help="Whisper size (small.en hears better, is slower)")
    c.add_argument("--models", help="Whisper model folder (default ~/.cache/al-venus/whisper-<model>)")
    c.add_argument("--noise-db", type=float, default=-35.0, help="silence threshold in dB")
    c.add_argument("--min-silence", type=float, default=0.35, help="shortest pause that splits pieces, seconds")
    c.add_argument("--max-pause", type=float, default=0.6, help="pauses inside a take longer than this are shortened")
    c.add_argument("--keep-pauses", action="store_true", help="never shorten pauses inside a take")
    c.add_argument("--beat", type=float, default=0.25, help="breathing room after each line, seconds")
    c.add_argument("--scene-beat", type=float, default=0.9, help="longer breath after a line followed by a blank line in the script")
    c.add_argument("--voice", choices=["studio", "clean", "off"], default="studio", help="voice treatment: studio (cleaned, warm, even; default), clean (noise and harsh s removed only), off")
    c.add_argument("--no-beat-sync", action="store_true", help="with --music, don't move scene changes onto the music's beat")
    c.add_argument("--line-chart", action="append", metavar="LINE=LABEL N, ...|TITLE", help="turn a line into a line chart that draws itself, e.g. --line-chart \"3=2019 4, 2021 6, 2023 11|Stalls per night\" (repeatable)")
    c.add_argument("--quote", action="append", metavar="LINE[=WHO]", help="show a line as a pull-quote card, e.g. --quote \"4=Mara Ilić\" (repeatable)")
    c.add_argument("--map", action="append", metavar="LINE=IMAGE|x,y Label; ...", help="lay a map (any image) over a line; pins drop in order and a route joins them; x and y from 0 to 1, e.g. --map \"3=city.png|0.3,0.6 Old port; 0.7,0.4 Market\"")
    c.add_argument("--timeline", action="append", metavar="LINE=WHEN what, ...|TITLE", help="a timeline that draws itself, e.g. --timeline \"2=1990 First stall, 2005 Market opens, 2024 500 stalls|How it grew\"")
    c.add_argument("--behind", action="append", metavar="LINE=WORDS", help="interviews: big condensed words stacked on the wall behind the speaker during that line (the person is cut out and stays in front), e.g. 3=IDEAL MOMENT")
    c.add_argument("--behind-colour", default="#C8102E", help="colour of the --behind words (default deep red)")
    c.add_argument("--kinetic", action="append", metavar="LINE[=word, word]", help="the line as big kinetic type, words slamming in as said; listed words (or long ones) big and in accent")
    c.add_argument("--letterbox", nargs="?", const="2.39", metavar="RATIO", help="cinema bars on a wide frame (2.39 by default, or e.g. 2.0)")
    c.add_argument("--place", action="append", metavar="LINE=TEXT", help="a place-and-time stamp typed out low on the left as the line starts, e.g. --place \"2=Juniper Street, 3:12 AM\"")
    c.add_argument("--datestamp", metavar="TEXT", help="a camcorder date in the corner, e.g. --datestamp \"NOV 21 2026\"")
    c.add_argument("--lower-third-style", choices=["bar", "doc"], help="name tags: bar (accent bar, bold) or doc (hairline, serif name, spaced role)")
    c.add_argument("--talk", action="store_true", help="produced-show layout: some lines open up into a designed set, the speaker in a window beside the line's words or graphic (stacked in tall frames)")
    c.add_argument("--talk-set", choices=["dark", "paper"], help="the talk layout's set: dark (ink, default) or paper (light grey editorial paper, ink type)")
    c.add_argument("--layout", action="append", metavar="LINE=full|side", help="overrule the talk layout of one line, e.g. --layout 3=side (turns --talk on)")
    c.add_argument("--chapter", action="append", metavar="LINE=TITLE", help="a chapter starts at this line: its name and number sit on the talk set's header, e.g. --chapter \"3=How it works\"")
    c.add_argument("--progress", action="store_true", help="a thin bar along the bottom that fills as the video plays, notched at each new scene")
    c.add_argument("--push-in", action="append", metavar="LINE", help="a slow camera push-in across this line (repeatable); highlighted lines get one automatically")
    c.add_argument("--no-push-in", action="store_true", help="no slow push-ins at all")
    c.add_argument("--formats", metavar="A,B,...", help="make several shapes in one go, e.g. --formats 9:16,16:9,1:1 (files are named out-9x16.mp4 and so on)")
    c.add_argument("--no-sfx", action="store_true", help="no sound effects (by default soft whooshes and pops sit under transitions and graphics)")
    c.add_argument("--broll-dir", metavar="FOLDER", help="pick cutaway shots from this folder by matching their names (and tags in its broll.json) to the script's words")
    c.add_argument("--broll", action="append", metavar="LINE=FILE[@SEC]", help="lay a cutaway shot over a line, voice kept, e.g. --broll 3=market.mp4@4.5 (repeatable)")
    c.add_argument("--music", help="music file to play under the cut; it dips whenever someone speaks")
    c.add_argument("--music-lufs", type=float, default=-22.0, help="music loudness between lines (voice sits at -16)")
    c.add_argument("--music-duck", type=float, default=12.0,
                   help="how far the music dips under the voice, in dB (default 12: well under it). Lower only if the creator asks")
    c.add_argument("--sfx-volume", type=float, default=0.0, help="sound effects louder (+) or softer (-), in dB")
    c.add_argument("--voice-gap", type=float, default=10.0,
                   help="how far (dB) the voice always sits over the music, measured on every line; the music goes further down where needed (0 = off)")
    c.add_argument("--sound-lift", metavar="SPEC",
                   help="boost the sound already there, never adding new sounds: 'on' for a gentle lift, or "
                        "'level=2,low=3,space=0.3,width=0.3' (dB, dB, 0-1, 0-1)")
    c.add_argument("--caption-words", default="2-6", help="words per caption card, fewest-most (default 2-6)")
    c.add_argument("--fixed-captions", action="store_true", help="keep captions in one spot instead of placing them shot by shot")
    c.add_argument("--title", help="opening title, shown over the first seconds")
    c.add_argument("--end-card", help="text on a closing card after the last line (e.g. a call to action)")
    c.add_argument("--look", default="natural", choices=sorted(LOOKS), help="colour grade for the whole cut, B-roll included")
    c.add_argument("--caption-style", default="pop", choices=["pop", "classic", "bracket", "keyword", "stack"], help="pop: short phrases, each word lights up as it is said; classic: one plain line; bracket: one word at a time, small mono [word] at chest height (interviews); keyword: each phrase small with its key word big in gold italic serif above (podcasts); stack: one big bold word with the rest of the card in a small row above and below, all on one edge (short-form reels)")
    c.add_argument("--accent", help="accent colour for captions, title bar and end card, as #RRGGBB (default: the brand kit's accent)")
    c.add_argument("--transition", default="cut", choices=list(TRANSITIONS), help="how a new scene (after a blank line in the script) comes in")
    c.add_argument("--title-style", default="track", choices=list(TITLE_STYLES), help="how the opening title and end card animate in")
    c.add_argument("--transition-seconds", type=float, default=0.5, help="length of that transition")
    c.add_argument("--lower-third", action="append", metavar="LINE=NAME|ROLE", help="animated name tag when a line starts, e.g. --lower-third \"1=Mara Ilić|Night baker\"")
    c.add_argument("--card", action="append", metavar="LINE", help="show this line as a full-screen kinetic text card, words appearing as they are said (voice kept)")
    c.add_argument("--highlight", action="append", metavar="LINE=WORDS", help="put a marker highlight behind words, e.g. --highlight \"3=broken clocks\"")
    c.add_argument("--stat", action="append", metavar="LINE=NUMBER|LABEL", help="big-number card over a line, counting up as it is said, e.g. --stat \"3=73%%|of stalls open after midnight\"")
    c.add_argument("--chart", action="append", metavar="LINE=BARS|TITLE", help="animated bar chart over a line, e.g. --chart \"2=Mon 3, Tue 5, Wed 9|Stalls open\"")
    c.add_argument("--no-captions", dest="captions", action="store_false", help="turn captions off (when a preset turns them on)")
    c.add_argument("--reframe", default="auto", choices=["auto", "blur"], help="wide footage in a taller frame: auto follows the subject; blur fits it whole on a blurred copy")
    c.add_argument("--keep-fillers", action="store_true", help="leave filler sounds (um, uh) inside takes instead of cutting them out")
    c.add_argument("--no-punch-in", action="store_true", help="don't zoom in to hide jump cuts between shots from the same camera")
    c.add_argument("--fresh-listen", action="store_true", help="listen to every take again instead of reusing what was heard before")
    c.set_defaults(func=cmd_cut)
    args = list(sys.argv[1:] if argv is None else argv)
    # Settings stack up: preset, then plan, then flags typed now.
    if args and args[0] == "cut":
        from_plan = plan_file.load(Path(args[args.index("--plan") + 1])) if "--plan" in args[:-1] else {}
        preset = args[args.index("--preset") + 1] if "--preset" in args[:-1] else from_plan.get("preset")
        if preset:
            c.set_defaults(preset=preset, **preset_defaults(preset))
        c.set_defaults(**from_plan)

    mo = sub.add_parser("montage", help="cut a folder of clips to a song: on the beat, calm or punchy with the music")
    mo.add_argument("--clips", nargs="+", help="clip files or folders")
    mo.add_argument("--music", help="the song")
    mo.add_argument("--draft", action="store_true", help="quick look: a third of the size, fastest settings, plus a sheet of every scene")
    mo.add_argument("--hw", choices=("auto", "off"), default="auto", help="hardware H.264 encode: auto (default, falls back to libx264) or off")
    mo.add_argument("--no-mark", action="store_true", help="leave off the small \"Made with Venus\" mark at the end (alvenus mark off: for every video)")
    mo.add_argument("--out", help="output MP4")
    mo.add_argument("--plan", help="a .montage.json from an earlier run, edited or not")
    mo.add_argument("--aspect", choices=sorted(ASPECTS), help="default 9:16")
    mo.add_argument("--resolution", choices=RESOLUTIONS, help="1080 (default) or 4k: true 4K, every picture, word and line drawn at 3840 x 2160 (2160 x 3840 tall), not enlarged")
    mo.add_argument("--length", type=float, help="seconds (default: the whole song)")
    mo.add_argument("--look", choices=sorted(LOOKS), help="default punchy")
    mo.add_argument("--title", help="opening title")
    mo.add_argument("--place", action="append", metavar="CLIP=PLACE|COUNTRY|COORDS", help="an arrival title when this clip first comes on, e.g. --place \"lisbon.mp4=Lisbon|Portugal|38.72 N, 9.14 W\" (repeatable)")
    mo.add_argument("--datestamp", metavar="TEXT", help="a camcorder date in the corner, e.g. --datestamp \"NOV 21 2026\"")
    mo.add_argument("--letterbox", nargs="?", const="2.39", metavar="RATIO", help="cinema bars on a wide frame")
    mo.add_argument("--band", nargs="?", const="4.74", metavar="RATIO", help="the ultra-wide band: the film as a thin strip across black (4.74:1 by default), even on a vertical frame")
    mo.add_argument("--band-words", metavar="LINE|LINE", help="with --band: lines spread word by word across the band, spaced through the film, e.g. \"Speak louder than words.|But it feels so pure.\"")
    mo.add_argument("--band-end", metavar="TITLE|LINE", help="with --band: the closing card, e.g. \"Bali|Lives forever in the heart\"")
    mo.add_argument("--accent", help="#RRGGBB for the title bar")
    mo.add_argument("--title-style", choices=list(TITLE_STYLES), help="how the title animates in (default stamp)")
    mo.add_argument("--style", choices=list(PRESETS), help="a style pack: sets aspect, look, title animation and colour (flags still win)")
    mo.add_argument("--match-cut", action="store_true", help="put shots with the same framing (an eye, a figure on the horizon, "
                    "one object) one after another and line them up, so the cut matches")
    mo.add_argument("--in-order", action="store_true", help="use the clips in the order given (file names in a folder), "
                    "for a story or a thing changing step by step (seed, sprout, plant)")
    mo.add_argument("--creative", action="store_true", help="the creative-edit cut: a shot every half beat, silhouettes, "
                    "light strobes, sketch and x-ray looks, cut-outs on flipping colours (also: --style creative-edit)")
    mo.add_argument("--words", help="creative edit: words set behind the subject of one shot, e.g. \"HIGHS AND LOWS\"")
    mo.add_argument("--shape", help="creative edit: the last shot turns to dots that gather into this shape "
                    "(infinity, heart, circle, or any short text)")
    mo.add_argument("--rapid", action="store_true", help="the RAPID cut: each pose of the subject held still while other clips "
                    "flip behind it through growing and shrinking shapes, white outlines between poses (also: --style rapid)")
    mo.add_argument("--turn", type=int, choices=[90, -90], help="turn wide clips on their side to fill a tall frame "
                    "(90 = a quarter turn clockwise)")
    mo.add_argument("--export-timeline", choices=("otio", "fcpxml", "xml", "edl", "all"), help="export timeline beside --out (otio, fcpxml, xml, edl, or all)")
    mo.add_argument("--export-stems", action="store_true", help="export voice.wav, music.wav, sfx.wav and alpha overlays.mov into <out>.stems/")
    mo.add_argument("--seed", type=int, default=0, help="a different number gives a different edit of the same material")
    mo.set_defaults(func=cmd_montage)

    fxp = sub.add_parser("fx", help="creative effects on one clip or picture: silhouettes, light strobes, cut-outs, looks")
    fxp.add_argument("input", nargs="?", help="a video clip or a picture")
    fxp.add_argument("--fx", help="effects in order, e.g. glow or solid,speedlines (see --list)")
    fxp.add_argument("--opt", action="append", metavar="NAME=VALUE", help="a setting, e.g. copies=3, words=\"HIGHS AND LOWS\", "
                     "shape=infinity, colour=#E3101A, cutout=person (repeatable)")
    fxp.add_argument("--out", help="output MP4")
    fxp.add_argument("--aspect", choices=sorted(ASPECTS), help="reframe to this shape (default: the input's own)")
    fxp.add_argument("--seconds", type=float, default=2.0, help="how long a picture lasts (default 2)")
    fxp.add_argument("--hw", choices=("auto", "off"), default="auto", help="hardware H.264 encode: auto or off")
    fxp.add_argument("--seed", type=int, default=0)
    fxp.add_argument("--list", action="store_true", help="list the effects and what they do")
    fxp.set_defaults(func=cmd_fx)

    gp = sub.add_parser(
        "grade",
        help="colour-grade an existing video file directly while keeping exact source codec, pixel format, colour metadata, timecode and untouched audio",
    )
    gp.add_argument("input", nargs="?", help="the existing video file to grade")
    gp.add_argument("--plan", metavar="FILE", help="existing <out>.grade.json plan to review or render after approval")
    gp.add_argument("--out", "-o", help="output path (defaults to '<name> - graded.<ext>' beside source; must keep source container)")
    gp.add_argument("--exposure", type=float, default=None, help="exposure shift in EV stops (-4.0..4.0, default 0)")
    gp.add_argument("--gamma", "--midtones", dest="gamma", type=float, default=None, help="midtones / gamma (>1 lifts midtones, 0.2..4.0, default 1.0)")
    gp.add_argument("--lift", "--blacks", dest="lift", type=float, default=None, help="lift / blacks (-0.5..0.5, negative keeps deep blacks, default 0)")
    gp.add_argument("--highlights", "--gain", dest="highlights", type=float, default=None, help="highlights / gain (<1 rolls highlights to avoid clipping, 0.2..2.5, default 1.0)")
    gp.add_argument("--saturation", type=float, default=None, help="colour saturation multiplier (0..3.0, default 1.0)")
    gp.add_argument("--at", metavar="DARK,MID,BRIGHT", help="custom sample timestamps in seconds for the three before/after stills")
    gp.add_argument("--measure-only", action="store_true", help="measure brightness and check source format support without writing stills or plans")
    gp.set_defaults(func=cmd_grade)

    st = sub.add_parser("stills", help="a finished still of every scene and one sheet of them, before the yes: no video is made")
    st.add_argument("storyboard", help="the storyboard or node file (it does not need to be approved yet)")
    st.add_argument("--out", help="folder for the stills (default: NAME.stills beside the storyboard)")
    st.add_argument("--style", help="a style pack, as for make")
    st.add_argument("--draft", action="store_true", help="smaller and quicker stills")
    st.add_argument("--hw", choices=("auto", "off"), default="auto", help="hardware H.264 encode: auto or off")
    st.add_argument("--no-motion", action="store_true", help="stills only, without the short moving preview of each scene")
    st.add_argument("--changed", action="store_true", help="only the scenes new or changed since the last approval")
    st.set_defaults(func=cmd_stills)

    tm = sub.add_parser("terminal", help="a terminal recording (macOS script -r, asciinema, script --timing) drawn as a sharp "
                        "video clip at its real timing")
    tm.add_argument("input", help="the recording: a typescript from script -r, a .cast file, or a typescript with --timing")
    tm.add_argument("--out", required=True, help="output MP4")
    tm.add_argument("--timing", help="the timing file from Linux script --timing=FILE")
    tm.add_argument("--cols", metavar="COLSxROWS", help="terminal size, e.g. 117x33 (default: from the recording, "
                    "a NAME.termsize file beside it, else 80x24)")
    tm.add_argument("--theme", default="venus", choices=["venus", "paper", "colour"],
                    help="venus: ivory on ink; paper: ink on ivory; colour: the terminal's own colours")
    tm.add_argument("--speed", type=float, default=1.0, help="play this many times faster (default 1)")
    tm.add_argument("--max-wait", type=float, default=1.5, help="cut any wait longer than this to this many seconds "
                    "(default 1.5; 0 keeps every wait)")
    tm.add_argument("--start", type=float, default=0.0, help="begin this many seconds into the recording")
    tm.add_argument("--end", type=float, help="stop this many seconds into the recording")
    tm.add_argument("--hold", type=float, default=2.0, help="hold the last screen this long (default 2)")
    tm.add_argument("--title", help="text on the window's title bar (default: the title the terminal set)")
    tm.add_argument("--bare", action="store_true", help="just the terminal, filling the frame (no window or page)")
    tm.add_argument("--size", default="1920x1080", help="frame size in pixels (default 1920x1080)")
    tm.add_argument("--aspect", choices=sorted(ASPECTS), help="frame shape instead of --size")
    tm.add_argument("--fps", type=float, default=30)
    tm.add_argument("--hw", choices=("auto", "off"), default="auto", help="hardware H.264 encode: auto or off")
    tm.add_argument("--hide", action="append", metavar="TEXT=SHOWN", help="private text to swap before drawing, e.g. "
                    "--hide \"me@mail.com=you@mail.com\" or --hide SECRET (shown as ***); repeatable")
    tm.add_argument("--keep-home", action="store_true", help="show the home folder and account name as recorded "
                    "(by default the home folder shows as ~ and the account name as \"you\")")
    tm.set_defaults(func=cmd_terminal)

    co = sub.add_parser("cutout", help="lift the person or object off the background: a PNG or a MOV with see-through background")
    co.add_argument("input", help="a video clip or a picture")
    co.add_argument("--out", required=True, help="output path (.png for a picture, .mov for a video)")
    co.add_argument("--kind", default="auto", choices=["auto", "plain", "person", "object"],
                    help="plain: background of one colour (no model); person: people, fast; object: any main subject")
    co.set_defaults(func=cmd_cutout)

    mk = sub.add_parser("make", help="build a video from a storyboard (scenes of clips, images, titles, numbers, charts, maps...)")
    mk.add_argument("storyboard", nargs="?", help="storyboard JSON or node file (see: alvenus make --example sb.json; alvenus nodes init)")
    mk.add_argument("--draft", action="store_true", help="quick look: a third of the size, fastest settings, plus a sheet of every scene")
    mk.add_argument("--hw", choices=("auto", "off"), default="auto", help="hardware H.264 encode: auto (default, falls back to libx264) or off")
    mk.add_argument("--no-mark", action="store_true", help="leave off the small \"Made with Venus\" mark at the end (alvenus mark off: for every video)")
    mk.add_argument("--out", help="output MP4")
    mk.add_argument("--aspect", choices=sorted(ASPECTS), help="overrides the storyboard's aspect")
    mk.add_argument("--resolution", choices=RESOLUTIONS, help="overrides the storyboard's \"resolution\": " + "1080 (default) or 4k: true 4K, every picture, word and line drawn at 3840 x 2160 (2160 x 3840 tall), not enlarged")
    mk.add_argument("--style", choices=list(PRESETS), help="a style pack: look, colour, transitions and titles (the storyboard's own settings still win)")
    mk.add_argument("--scene", metavar="N", help="build only scene N (or a node file's scene id, like scene3), "
                    "to check a change before building it all")
    mk.add_argument("--versions", action="store_true", help="three quick versions side by side (your style, the opposite energy, "
                    "tighter pace), each with the reason it exists")
    mk.add_argument("--no-fix", action="store_true", help="only report what the self-review finds; don't change and rebuild")
    mk.add_argument("--export-timeline", choices=("otio", "fcpxml", "xml", "edl", "all"), help="export timeline beside --out (otio, fcpxml, xml, edl, or all)")
    mk.add_argument("--export-stems", action="store_true", help="export voice.wav, music.wav, sfx.wav and alpha overlays.mov into <out>.stems/")
    mk.add_argument("--example", metavar="FILE", help="write an example storyboard with every scene type, then stop")
    from .templates import TEMPLATES

    mk.add_argument("--template", choices=list(TEMPLATES), help="start from a proven shape with a hook in the first 2 seconds: "
                    "explainer, story, list (top-5), ad or trailer; writes it to the storyboard file to fill in, check and approve")
    mk.set_defaults(func=cmd_make)

    sx = sub.add_parser("sfx", help="the free sound-effects pack: write every sound (whoosh, pop, hit, riser, boom, braam, snap, "
                        "glitch, tick, swell, shutter) as a WAV file to use in any editor; made by Venus, free to use")
    sx.add_argument("--out", default="venus-sfx", help="folder to write them into (default venus-sfx)")
    sx.set_defaults(func=cmd_sfx)

    sg = sub.add_parser("suggest", help="suggest an idea or an add-on for Venus: written up by you or your AI, checked for "
                        "anything private, sent by you through a GitHub form. Anamorph Labs reviews it and builds the good ones")
    sg.add_argument("idea", nargs="?", help="the idea in quotes (starts a suggestion file), or a suggestion file to check")
    sg.add_argument("file", nargs="?", help="where to write the suggestion (default idea.json)")
    sg.add_argument("--force", action="store_true")
    sg.add_argument("--addons", action="store_true", help="list the community add-ons this Venus has, and any it skipped")
    sg.set_defaults(func=cmd_suggest)

    br = sub.add_parser("brief", help="start a video from an idea: write the brief (who, the one point, length, kind, mood...), "
                        "or check a filled one")
    br.add_argument("idea", nargs="?", help="the idea in the creator's words (leave out to check FILE)")
    br.add_argument("file", nargs="?", default="brief.json", help="the brief file (default brief.json)")
    br.add_argument("--force", action="store_true", help="start the brief again over an existing file")

    def brief_args(a):
        if a.idea and not a.idea.strip().startswith("{") and a.file == "brief.json" and Path(a.idea).suffix == ".json" and Path(a.idea).exists():
            a.idea, a.file = None, a.idea  # "alvenus brief my.json": check it
        cmd_brief(a)

    br.set_defaults(func=brief_args)
    sk = sub.add_parser("storyboard", help="lay out a storyboard from a filled brief, by the story recipe for its kind")
    sk.add_argument("brief")
    sk.add_argument("out", nargs="?", default="sb.json")
    sk.add_argument("--force", action="store_true")
    sk.set_defaults(func=cmd_storyboard)
    ck = sub.add_parser("check", help="the story check: hook, one idea per scene, turn, payoff, facts, pace; writes a board to show the creator")
    ck.add_argument("storyboard")
    ck.add_argument("--all", action="store_true", help="list every small note too (by default only the ones that matter most)")
    ck.add_argument("--json", action="store_true", help="the promise, the one question, better openings and every finding, for the AI")
    ck.set_defaults(func=cmd_check)
    tg = sub.add_parser("taste", help="what Venus has learned from the notes this creator keeps or sets aside (kept on this computer only)")
    tg.add_argument("action", nargs="?", default="show", choices=["show", "keep", "aside", "pick", "forget"])
    tg.add_argument("name", nargs="?", help="a note's code (from alvenus check --json), or a pick such as opening-number")
    tg.add_argument("--why", default="", help="the creator's reason, in their words")
    tg.add_argument("--json", action="store_true")
    tg.set_defaults(func=cmd_taste)
    ap = sub.add_parser("approve", help="record the creator's yes to a storyboard, or to the plan of a cut or a music edit; videos are made only from approved ones")
    ap.add_argument("storyboard")
    ap.add_argument("--by", required=True, help="who said yes (the creator's name)")
    ap.add_argument("--anyway", metavar="REASON", help="approve although the story check finds weak points, with the creator's reason")
    ap.add_argument("--no-stills", metavar="REASON", help="approve without stills of the changed scenes, only when the creator said so (their words)")
    ap.set_defaults(func=cmd_approve)

    nd = sub.add_parser("nodes", help="the video as named nodes your AI can point at: show, set, lock, move, and a map to look at",
                        description="Actions: init (storyboard -> node file), show, guide, set NODE.PARAM=VALUE..., lock ID..., "
                                    "unlock ID..., move SCENE, copy SCENE, remove ID..., use STYLE SCENE... (wire scenes to a shared style), "
                                    "unuse STYLE SCENE..., check, view (an HTML map), export --out sb.json, describe NODE TEXT, "
                                    "asks (descriptions waiting for your AI), listen (wait for the next one), answer NODE NOTE, "
                                    "off/on SCENE STAGE (switch look, shape, words or marks off to compare) or off/on TOOL, "
                                    "add SCENE TOOL [p=v...] --on BRANCH (blur, glow, grade, vignette), layers SCENE LAYER... (bottom to top)")
    nd.add_argument("action", choices=["init", "show", "guide", "set", "lock", "unlock", "move", "copy", "remove", "use", "unuse", "check", "view",
                                       "export", "describe", "asks", "listen", "answer", "off", "on", "add", "layers"])
    nd.add_argument("file", nargs="?", default="", help="the node file (for init: the storyboard)")
    nd.add_argument("ids", nargs="*", help="node ids, or NODE.PARAM=VALUE for set")
    nd.add_argument("--out", "-o", help="where to write (init, view, export)")
    nd.add_argument("--force", action="store_true", help="change a locked node anyway (it stays locked), or replace a file")
    nd.add_argument("--after", metavar="SCENE")
    nd.add_argument("--before", metavar="ID", help="move: the scene to go before; add: the tool to go before")
    nd.add_argument("--on", metavar="BRANCH", help="add: background, picture, words, marks or output")
    nd.add_argument("--first", action="store_true")
    nd.add_argument("--as", dest="as_id", metavar="ID", help="copy: the new scene's id")
    nd.add_argument("--timeout", type=float, default=600, help="listen: seconds to wait for a description (default 600)")

    def run_nodes(a: argparse.Namespace) -> None:
        if a.action != "guide" and not a.file:
            raise SystemExit(f"nodes {a.action} needs a file")
        cmd_nodes(a)

    nd.set_defaults(func=run_nodes)

    so = sub.add_parser("studio", help="open Venus in your browser: a node editor for a node file, in your browser, on this computer")
    so.add_argument("file", nargs="?", help="a node file (make one with: alvenus nodes init storyboard.json); "
                    "leave it out for the welcome page, where you describe a new video")
    so.add_argument("--port", type=int, default=8765)
    so.add_argument("--no-open", action="store_true", help="don't open the browser")

    def run_studio(a: argparse.Namespace) -> None:
        from .studio import serve

        need_ffmpeg()
        serve(Path(a.file) if a.file else None, a.port, not a.no_open)

    so.set_defaults(func=run_studio)

    mkk = sub.add_parser("mark", help="the small \"Made with Venus\" mark at the end of each video: on by default")
    mkk.add_argument("state", nargs="?", choices=("on", "off"), help="on or off for every video on this computer; nothing to see where it stands")
    mkk.set_defaults(func=cmd_mark)
    br = sub.add_parser("brand", help="the creator's brand kit: Venus uses its colours first and checks videos against it")
    br.add_argument("what", choices=["set", "show", "check"])
    br.add_argument("video", nargs="?", help="check: the finished video")
    br.add_argument("--file", help="set: a kit JSON file")
    br.add_argument("--colour", action="append", help="set: NAME=#RRGGBB, once per brand colour")
    br.add_argument("--name", help="set: the brand's name")
    br.add_argument("--background", help="set: which colour is the background")
    br.add_argument("--text", help="set: which colour the words are")
    br.add_argument("--accent", help="set: the accent colour")
    br.add_argument("--heading-font", help="set: the brand's heading font (a .ttf/.otf file, or an installed font's name)")
    br.add_argument("--body-font", help="set: the brand's body font (a .ttf/.otf file, or an installed font's name)")
    br.add_argument("--kit", help="show/check: a kit file instead of the saved one")
    br.set_defaults(func=cmd_brand)
    ca = sub.add_parser("cast", help="check that each person and key object looks the same in every scene (scenes say \"cast\")")
    ca.add_argument("storyboard")
    ca.add_argument("--json", action="store_true")
    ca.add_argument("--no-measure", action="store_true", help="only the sheet, no likeness model")
    ca.set_defaults(func=cmd_cast)
    fi = sub.add_parser("fit", help="measure how well each scene's picture shows what is said over it; points out the weakest")
    fi.add_argument("storyboard")
    fi.add_argument("--json", action="store_true")
    fi.set_defaults(func=cmd_fit)
    li = sub.add_parser("listen", help="read a song and a voice precisely: tempo, bars, sections, hits, stops; spoken phrases and the gaps between")
    li.add_argument("music", nargs="?", help="the song")
    li.add_argument("--voice", help="a voiceover or any speech track")
    li.add_argument("--json", action="store_true", help="every time, for your AI")
    li.set_defaults(func=cmd_listen)
    rv = sub.add_parser("review", help="check a finished video: reading time, contrast, black frames, flashing, sound and picture")
    rv.add_argument("video")
    rv.set_defaults(func=cmd_review)

    ps = sub.add_parser("presets", help="list the style packs")
    ps.set_defaults(func=lambda a: print("Style packs (use with: alvenus cut --preset NAME, montage --style NAME, make --style NAME):\n" + describe_presets()))

    f = sub.add_parser("fetch-models", help="download the free models once (Whisper to hear; with --find, CLIP to search footage)")
    f.add_argument("--model", default=asr.DEFAULT_MODEL, choices=sorted(asr.MODELS))
    f.add_argument("--models")
    f.add_argument("--find", action="store_true", help="also the footage-search model (about 150 MB)")

    def fetch_all(a: argparse.Namespace) -> None:
        print(asr.fetch_models(a.models, a.model))
        if a.find:
            from .footage import fetch

            print(fetch())

    f.set_defaults(func=fetch_all)

    rd = sub.add_parser("read", help="read reference videos shot by shot: every cut, what each shot is (flash, negative, "
                        "drawing, dots...), what's in it, how it moves, the beat, and the parts of the clip in plain words")
    rd.add_argument("reference", nargs="+", help="reference video file(s); two or more also get a side-by-side and a starting recipe")
    rd.add_argument("--out-dir", help="where to write .read.json, .read.md and .shots.jpg (default: beside each reference)")
    rd.add_argument("--no-see", action="store_true", help="skip CLIP (what's in each shot); light and shape only")
    rd.set_defaults(func=cmd_read)

    bl = sub.add_parser("blend", help="cut your clips the way parts of one or more references are cut (a recipe from alvenus read); "
                        "plans and shows a side-by-side sheet first, renders only with --render")
    bl.add_argument("recipe", help="recipe JSON: refs, parts (ref, from, to, take: rhythm/effects/light/content), look, shape, length, on_beat")
    bl.add_argument("--clips", nargs="+", help="your clip files or folders")
    bl.add_argument("--music", help="your song")
    bl.add_argument("--out", help="output MP4 (the plan, sheet and report are written beside it)")
    bl.add_argument("--in-order", action="store_true", help="use your clips in the order given")
    bl.add_argument("--resolution", choices=RESOLUTIONS, help="1080 (default) or 4k, kept in the plan for the render: true 4K, drawn at that size, not enlarged")
    bl.add_argument("--hw", choices=("auto", "off"), default="auto", help="hardware H.264 encode: auto or off")
    bl.add_argument("--export-timeline", choices=("otio", "fcpxml", "xml", "edl", "all"), help="export timeline beside --out (otio, fcpxml, xml, edl, or all)")
    bl.add_argument("--export-stems", action="store_true", help="export voice.wav, music.wav, sfx.wav and alpha overlays.mov into <out>.stems/")
    bl.add_argument("--render", action="store_true", help="render straight after planning (only once the plan has been approved)")
    bl.add_argument("--seed", type=int, default=0)
    bl.set_defaults(func=cmd_blend)

    r = sub.add_parser("study", help="measure the style of a reference video (shape, cut rhythm, pace, pauses)")
    r.add_argument("reference", nargs="+", help="reference video file(s) on this computer")
    r.add_argument("--out-dir", help="where to write .style.json and .sheet.png (default: beside the reference)")
    r.add_argument("--no-listen", action="store_true", help="skip transcribing (faster; no words-per-minute)")
    r.add_argument("--as", dest="as_pack", metavar="NAME", help="learn a style pack from these references (a folder of about 5 "
                   "videos of one kind) and save it as NAME, to use like any pack: cut --preset NAME, make --style NAME")
    r.set_defaults(func=cmd_study)

    fd = sub.add_parser("find", help='ask your footage: find the moment you describe ("someone laughing") in a folder of clips')
    fd.add_argument("query", help="what you are looking for, in plain words")
    fd.add_argument("clips", nargs="+", help="clip folders or files")
    fd.add_argument("--top", type=int, default=5, help="how many moments to show (default 5)")
    fd.add_argument("--sheet", help="where to save the picture of the results (default venus-found.jpg in the folder)")
    fd.set_defaults(func=cmd_find)

    b = sub.add_parser("scan", help="look through cutaway clips (B-roll): length, shape, and a contact sheet of frames with times")
    b.add_argument("clips", nargs="+", help="B-roll folder(s) or file(s)")
    b.add_argument("--out-dir", help="where to write broll.json and the sheets (default: the folder scanned)")
    b.set_defaults(func=cmd_scan)

    ic = sub.add_parser("icons", help="pictures without footage: find icons and drawn scenes to use as \"file\": \"icon:NAME\" or \"scene:NAME\"")
    ic.add_argument("what", choices=("search", "sheet", "scenes"), help="search WORDS, sheet NAMES (a page to look at), or scenes (the drawn scenes)")
    ic.add_argument("words", nargs="*")
    ic.add_argument("--out", default="icons.png", help="where sheet saves the page")
    ic.add_argument("-n", type=int, default=12, help="how many search results")

    def run_icons(a: argparse.Namespace) -> None:
        from . import pictures as pic

        if a.what == "scenes":
            print("Drawn scenes (use as \"file\": \"scene:NAME\"):")
            for k, v in pic.SCENES.items():
                print(f"  {k:9} {v['about']}")
            return
        if not a.words:
            raise SystemExit(f"alvenus icons {a.what} needs words or names")
        if a.what == "search":
            hits = pic.search(" ".join(a.words), a.n)
            if not hits:
                raise SystemExit("no icon matches; try a simpler word (\"phone\", \"money\", \"cold\")")
            for name, cat, tags in hits:
                print(f"  {name:28} {cat:14} {tags[:60]}")
            print("use one as \"file\": \"icon:NAME\" (or icon:A+B badge, icon:A>B>C flow, icon:A/B versus, icon:A,B,C row)")
            return
        for n in a.words:
            if not pic.known(n):
                raise SystemExit(f"no icon called {n!r}; close ones: {pic.suggest(n)}")
        print(f"saved {pic.sheet(a.words, Path(a.out))}")

    ic.set_defaults(func=run_icons)

    pc = sub.add_parser("picture", help="draw one picture without footage (icon:... or scene:...) in a style, to look at it")
    pc.add_argument("spec", help='e.g. "icon:device-mobile+snowflake", "icon:bulb>pencil>rocket", "scene:city"')
    pc.add_argument("--style", default="explainer", help="a style pack (alvenus presets): sets the paper, ink and accent")
    pc.add_argument("--accent", help="#RRGGBB instead of the style's accent")
    pc.add_argument("--aspect", default="16:9", choices=("16:9", "9:16", "1:1", "4:5"))
    pc.add_argument("--out", default="picture.png")

    def run_picture(a: argparse.Namespace) -> None:
        from . import pictures as pic

        paint, accent = pic.paint_for({"style": a.style, "accent": a.accent})
        w, h = pic.size_for(a.aspect)
        pic.render(a.spec, w, h, paint, accent).save(a.out)
        print(f"saved {a.out} ({paint} paper, accent {accent})")

    pc.set_defaults(func=run_picture)

    idp = sub.add_parser("ideas", help="ideas typed into Studio's \"Describe your video\" box, waiting for you (the AI) to write them")
    idp.add_argument("action", nargs="?", default="list", choices=("list", "start", "ready", "show"))
    idp.add_argument("id", nargs="?", help="the idea's id (its folder name)")
    idp.add_argument("--wait", action="store_true", help="wait until an idea arrives, then show it (for an AI that listens)")
    idp.add_argument("--json", action="store_true")

    def run_ideas(a: argparse.Namespace) -> None:
        from . import ideas

        if a.action == "list":
            got = ideas.entries("waiting") + ideas.entries("writing")
            while not got and a.wait:
                time.sleep(2)
                got = ideas.entries("waiting")
            if a.json:
                print(json.dumps(got, indent=1))
                return
            if not got:
                print("No ideas waiting. When the creator types one in Studio's \"Describe your video\" box, it shows up here "
                      "(alvenus ideas --wait waits for it).")
                return
            for e in got:
                print(ideas.instructions(e) + "\n")
            return
        if not a.id:
            raise SystemExit(f"alvenus ideas {a.action} needs the idea's id (see: alvenus ideas)")
        if a.action == "show":
            print(ideas.instructions(ideas.find(a.id)))
        elif a.action == "start":
            e = ideas.start(a.id)
            print(f"brief OK; {e['id']} is laid out as {'an' if e['kind'][0] in 'aeiou' else 'a'} {e['kind']} of {e['seconds']:g} s. Studio shows it as being written.\n"
                  f"Now write each scene: alvenus nodes show {e['nodes']}")
        elif a.action == "ready":
            from . import storycheck
            from .approval import content

            e = ideas.find(a.id)
            weak = storycheck.weak(storycheck.check(content(Path(e["nodes"]))))
            if weak:
                raise SystemExit("not ready yet:\n  " + "\n  ".join(f.line() for f in weak))
            ideas.set_status(e, "ready")
            print(f"{e['id']} is ready: Studio tells the creator to read it and press Render when they like it.")

    idp.set_defaults(func=run_ideas)

    dp = sub.add_parser("directions", help="three directions for one storyboard (your look, the opposite energy, tighter), "
                        "with frames and the story check of each, to pick from before anything is made")
    dp.add_argument("storyboard", help="a storyboard or node file")
    dp.add_argument("--pick", choices=("A", "B", "C", "a", "b", "c"), help="use this direction")
    dp.add_argument("--no-frames", action="store_true", help="skip the page of frames (quicker)")

    def run_directions(a: argparse.Namespace) -> None:
        from . import directions as dr

        if a.pick:
            dr.pick(Path(a.storyboard), a.pick)
            print(f"{a.storyboard} is now direction {a.pick.upper()}. Show the creator the board (alvenus check {a.storyboard}) "
                  "and get their yes again before making it.")
            return
        if not a.no_frames:
            need_ffmpeg()
        dirs, md, jpg = dr.write(Path(a.storyboard), frames=not a.no_frames)
        for d in dirs:
            ok = sum(1 for _, g in d["glance"] if g)
            print(f"{d['tag']}. {d['name']:20} {d['style']:15} {d['seconds']:>5g} s  story {ok}/4  {d['why']}")
        print(f"show the creator {jpg or md} (reasons in {md}); then: alvenus directions {a.storyboard} --pick A|B|C")

    dp.set_defaults(func=run_directions)

    from .update import add_parser as add_update

    add_update(sub)

    tn = sub.add_parser("thumbnail", help="three thumbnail options from the video's strongest frame (or a picture), in the brand, each checked at phone size; learns thumbnail styles from references")
    tn.add_argument("source", nargs="?", help="the video (its strongest frame of the subject is found) or a picture")
    tn.add_argument("--words", help='the few words on the thumbnail (4 or fewer read best); *marked* words get the accent: "LUCK *is hard work*"')
    tn.add_argument("--small", default="", help="an optional small line (a kicker, a channel name)")
    tn.add_argument("--title", default="", help="the video's title, so the words can add to it instead of repeating it")
    tn.add_argument("--style", help="up to three thumbnail styles (comma-separated): ready ones (--list-styles) or one learned with --learn")
    tn.add_argument("--kind", help="the kind of video, to pick ready styles that suit it when there are no references: "
                    "documentary, history, story, essay, news, explainer, how-to, tech, travel, vlog, music")
    tn.add_argument("--design", default="", help='change any setting on every option: "subject=left, background=dark, type=serif" '
                    "(--list-styles shows every setting)")
    tn.add_argument("--layout", default="auto", help=f"up to three of {', '.join(LAYOUTS_T)} (comma-separated), or auto")
    tn.add_argument("--versus", default="", help='two sides for the versus layout: "$2 billion|$0.00"')
    tn.add_argument("--behind", default="", help="the giant word or number behind the subject, for the behind layout")
    tn.add_argument("--at", type=float, help="use the frame at this second instead of finding the strongest one")
    tn.add_argument("--aspect", default="16:9", help="16:9 (YouTube), 9:16 (Shorts, Reels covers), 4:5 or 1:1")
    tn.add_argument("--accent", help="accent colour #RRGGBB (default: the brand kit's)")
    tn.add_argument("--font", help="the font for the words of this thumbnail: a font file, or the name of an installed font "
                    "(default: the brand kit's heading font where it fits, else Venus's own)")
    tn.add_argument("--no-brand", action="store_true", help="don't use the saved brand kit")
    tn.add_argument("--cutout", default="auto", help="how to lift the subject: auto (person), person, object, plain, or none")
    tn.add_argument("--out", help="thumb.jpg: writes thumb-A.jpg, -B, -C, thumb.sheet.jpg and thumb.thumb.md")
    tn.add_argument("--learn", nargs="+", metavar="REF", help="learn a thumbnail style from reference thumbnails "
                    "(pictures or a folder of them); give it a name with --as")
    tn.add_argument("--as", dest="as_style", metavar="NAME", help="with --learn: the name to save the style as")
    tn.add_argument("--list-styles", action="store_true", help="the ready and learned thumbnail styles, and every design setting")
    tn.add_argument("--new-brief", metavar="FILE", help="start a thumbnail brief: the questions to settle with the creator "
                    "(what the video is, where it's posted, the feeling, words, picture, their design taste, references) "
                    "before anything is drawn")
    tn.add_argument("--brief", metavar="FILE", help="design from a filled thumbnail brief: checks it, shows the plan, and "
                    "with --out draws the options")
    tn.add_argument("--no-brief", metavar="WORDS", help="only when the creator says to go ahead without the questions: "
                    "their own words, kept in the notes")

    def run_thumbnail(a):
        from . import brand, thumbnail, thumbstyle

        if a.list_styles:
            print("Ready thumbnail styles:")
            for n, (d, why, _r) in thumbstyle.BUILTIN.items():
                print(f"  {n:18} {why}")
            own = thumbstyle.names()[len(thumbstyle.BUILTIN):]
            if own:
                print("Learned: " + ", ".join(own))
            print("\nDesign settings (--design \"setting=value, ...\"):")
            for k, (ch, dv, hl) in thumbnail.DESIGN.items():
                rng = f"{ch[0]:g} to {ch[1]:g}" if isinstance(ch[0], float) else ("true or false" if isinstance(ch[0], bool) else " | ".join(ch))
                print(f"  {k:11} {rng}  (default {dv}): {hl}")
            print("\nWhen there are no references, --kind picks three styles that suit the video: "
                  + ", ".join(thumbstyle.BY_KIND))
            return
        if a.learn:
            if not a.as_style:
                raise SystemExit("--learn needs --as NAME, the name to save the style as")
            style, path, rep = thumbstyle.learn([Path(x) for x in a.learn], a.as_style, cut=a.cutout)
            first = Path(a.learn[0])
            where = first if first.is_dir() else first.parent
            md = where / f"{a.as_style}.thumbstyle.md"
            md.write_text(rep, encoding="utf-8")
            sh = thumbstyle.sheet(style, where / f"{a.as_style}.thumbstyle.jpg")
            print(f"learned {len(style['variants'])} design{'s' if len(style['variants']) != 1 else ''} from "
                  f"{len(style['measured'])} references; saved as {path}")
            for k, v in enumerate(style["variants"], 1):
                print(f"  {k}. {v['why']}")
            print(f"what was measured: {md}; each reference with its measurements: {sh} (look at it, and correct any "
                  "setting with --design)")
            print(f"use it: alvenus thumbnail VIDEO --words \"...\" --style {a.as_style} --out thumb.jpg")
            return
        from . import thumbbrief

        if a.new_brief:
            p = Path(a.new_brief)
            if p.exists():
                raise SystemExit(f"{p} already exists; check it with: alvenus thumbnail --brief {p}")
            p.write_text(json.dumps(thumbbrief.new(a.source or ""), indent=2), encoding="utf-8")
            print(f"wrote a thumbnail brief to {p}. Nothing is drawn until it is answered. Ask the creator a few "
                  "questions at a time, in this order:")
            for n, ks in thumbbrief.ROUNDS:
                print(f"  {n}: {', '.join(ks)}")
            print(f"then say your understanding back to them, copy their yes, and: alvenus thumbnail --brief {p}")
            return
        kit = None if a.no_brand else brand.load()
        if a.brief:
            bp = Path(a.brief)
            b = thumbbrief.read(bp)
            probs = thumbbrief.problems(b, bp.parent, kit)
            if probs:
                raise SystemExit("the design isn't clear yet, so nothing is drawn. The brief still needs:\n  "
                                 + "\n  ".join(probs))
            pl = thumbbrief.plan(b)
            print("brief clear. Venus will design from it:")
            for w in pl["why"]:
                print(f"  - {w}")
            for n in thumbbrief.advice(b):
                print(f"  note: {n}")
            if not a.out:
                print(f"to draw the options: alvenus thumbnail --brief {bp} --out thumb.jpg")
                return
            need_ffmpeg()
            src = thumbbrief._path(pl["file"] or b["video"], bp.parent)
            over = dict(pl["design_over"], **thumbnail.parse_design(a.design))
            thumbnail.make(src, Path(a.out), pl["words"], small=pl["small"], title=pl["title"],
                           aspect=pl["aspect"], kit=pl["kit"] or kit, accent=a.accent, at=pl["at"], cut=a.cutout,
                           style=a.style or pl["style"], design_over=over, font=a.font, brief_why=pl["why"],
                           fit=pl["fit"])
            return
        if not a.no_brief:
            raise SystemExit("Venus designs a thumbnail from a brief, not from a guess. Start one and talk it through "
                             "with the creator:\n  alvenus thumbnail --new-brief thumb.brief.json VIDEO\n"
                             "then: alvenus thumbnail --brief thumb.brief.json --out thumb.jpg\n"
                             "(Only if the creator says to go ahead without the questions: --no-brief \"their words\".)")
        if not (a.source and a.words and a.out):
            raise SystemExit("alvenus thumbnail needs a video or picture, --words and --out "
                             "(or --learn refs/ --as NAME, or --list-styles)")
        need_ffmpeg()
        thumbnail.make(Path(a.source), Path(a.out), a.words, small=a.small, title=a.title, layout=a.layout,
                       versus=a.versus, behind=a.behind, aspect=a.aspect, kit=kit, accent=a.accent, at=a.at, cut=a.cutout,
                       style=a.style, kind=a.kind, design_over=thumbnail.parse_design(a.design), font=a.font,
                       brief_why=[f"no brief: the creator said to go ahead without the questions (\"{a.no_brief}\")"])

    tn.set_defaults(func=run_thumbnail)

    ab = sub.add_parser("about", help="what this Venus can do and can't, for your AI to check before it promises anything")
    ab.add_argument("--json", action="store_true", help="the same as JSON")

    def run_about(a):
        from . import about

        about.run(a, sub)

    ab.set_defaults(func=run_about)

    d = sub.add_parser("doctor", help="check that FFmpeg, Python packages and models are ready")
    d.set_defaults(func=cmd_doctor)

    sc_p = sub.add_parser("schema", help="inspect or strictly validate JSON schemas (storyboard, brief, brand, plan, montage, recipe)")
    sc_p.add_argument("target", nargs="?", help="schema kind to inspect (storyboard, brief, brand, plan, montage, recipe)")
    sc_p.add_argument("--validate", metavar="FILE", help="strictly validate a JSON file (flags unknown keys with fuzzy suggestions)")
    sc_p.add_argument("--kind", help="schema kind for --validate (default: auto-detect)")
    sc_p.add_argument("--json", action="store_true", help="output schema or validation result as JSON")

    def run_schema(a):
        from . import schema as _schema

        as_json = bool(getattr(a, "json", False))
        if getattr(a, "validate", None):
            res = _schema.validate_file(Path(a.validate), kind=getattr(a, "kind", None))
            if as_json:
                print(json.dumps(res, indent=2))
            else:
                if res["ok"]:
                    print(f"OK ({res['kind']}): {a.validate}")
                else:
                    print(f"invalid {res['kind']} ({a.validate}):")
                    for err in res["errors"]:
                        sug = f" ({err['suggestion']})" if err.get("suggestion") else ""
                        print(f"  - {err['path']}: {err['message']}{sug}")
            if not res["ok"]:
                raise SystemExit(2)
            return
        try:
            if getattr(a, "target", None):
                out_obj = _schema.describe(a.target)
                txt = _schema.format_text(a.target)
            else:
                out_obj = _schema.describe()
                txt = _schema.format_text()
        except ValueError as e:
            raise SystemExit(str(e))
        print(json.dumps(out_obj, indent=2) if as_json else txt)

    sc_p.set_defaults(func=run_schema)

    gd_p = sub.add_parser("guide", help="read offline guides by topic (e.g. alvenus guide how-to)")
    gd_p.add_argument("topic", nargs="?", help="guide topic (omit to list all topics)")
    gd_p.add_argument("--json", action="store_true", help="output guide as JSON")

    def run_guide(a):
        from . import guide as _guide

        as_json = bool(getattr(a, "json", False))
        if not getattr(a, "topic", None):
            if as_json:
                print(json.dumps({"ok": True, "topics": _guide.list_topics()}, indent=2))
            else:
                print(_guide.format_index())
            return
        try:
            doc = _guide.get_topic(a.topic)
        except KeyError as e:
            raise SystemExit(str(e.args[0] if e.args else e))
        if as_json:
            print(json.dumps({"ok": True, **doc}, indent=2))
        else:
            print(doc["content"])

    gd_p.set_defaults(func=run_guide)

    for _sp in sub.choices.values():
        if "--json" not in _sp._option_string_actions:
            _sp.add_argument("--json", action="store_true", help="machine-readable JSON output and structured errors")

    preview = {"studio", "ideas"}  # Studio is in preview: it works, but isn't offered to creators yet
    sub._choices_actions[:] = [x for x in sub._choices_actions if x.dest not in preview]
    sub.metavar = "{" + ",".join(k for k in sub.choices if k not in preview) + "}"
    if not args:
        print(START)
        return

    want_json = "--json" in args
    if not want_json:
        a = p.parse_args(args)
        media.set_hw(getattr(a, "hw", "auto") or "auto")
        if a.cmd == "cut" and getattr(a, "formats", None):
            # One cut in several shapes. What was heard is remembered, so each
            # extra shape costs only the trimming and rendering.
            shapes = [x.strip() for x in a.formats.split(",") if x.strip()]
            bad = [x for x in shapes if x not in ASPECTS]
            if bad or not a.out:
                raise SystemExit(f"--formats: choose from {', '.join(sorted(ASPECTS))}" if bad else "--formats needs --out")
            base_out = Path(a.out)
            for shape in shapes:
                one = argparse.Namespace(**vars(a))
                one.aspect, one.formats = shape, None
                one.out = str(base_out.with_name(f"{base_out.stem}-{shape.replace(':', 'x')}{base_out.suffix}"))
                print(f"=== {shape} ===")
                cmd_cut(one)
            return
        a.func(a)
        return

    import contextlib
    import io

    cmd_hint = next((tok for tok in args if not tok.startswith("-")), "")
    buf_out = io.StringIO()
    buf_err = io.StringIO()

    def _is_json_text(s: str) -> bool:
        t = s.strip()
        if not t or t[0] not in ("{", "["):
            return False
        try:
            json.loads(t)
            return True
        except ValueError:
            return False

    try:
        with contextlib.redirect_stdout(buf_out), contextlib.redirect_stderr(buf_err):
            a = p.parse_args(args)
            setattr(a, "json", True)
            cmd_hint = getattr(a, "cmd", cmd_hint)
            media.set_hw(getattr(a, "hw", "auto") or "auto")
            if a.cmd == "cut" and getattr(a, "formats", None):
                shapes = [x.strip() for x in a.formats.split(",") if x.strip()]
                bad = [x for x in shapes if x not in ASPECTS]
                if bad or not a.out:
                    raise SystemExit(f"--formats: choose from {', '.join(sorted(ASPECTS))}" if bad else "--formats needs --out")
                base_out = Path(a.out)
                for shape in shapes:
                    one = argparse.Namespace(**vars(a))
                    one.aspect, one.formats = shape, None
                    one.out = str(base_out.with_name(f"{base_out.stem}-{shape.replace(':', 'x')}{base_out.suffix}"))
                    cmd_cut(one)
            else:
                a.func(a)
    except SystemExit as exc:
        captured = buf_out.getvalue()
        if exc.code in (None, 0):
            if _is_json_text(captured):
                sys.stdout.write(captured if captured.endswith("\n") else captured + "\n")
            elif captured.strip():
                print(json.dumps({"ok": True, "command": cmd_hint, "output": captured.strip()}, indent=2))
            return
        if _is_json_text(captured):
            sys.stdout.write(captured if captured.endswith("\n") else captured + "\n")
            raise SystemExit(exc.code if isinstance(exc.code, int) else 1)
        err_msg = (
            str(exc.code)
            if not isinstance(exc.code, int)
            else (buf_err.getvalue().strip() or f"command exited with status {exc.code}")
        )
        code_val = exc.code if isinstance(exc.code, int) and exc.code != 0 else 1
        print(json.dumps({
            "ok": False,
            "error": {"code": "cli_error", "message": err_msg, "exit_code": int(code_val), "command": cmd_hint},
        }, indent=2))
        raise SystemExit(int(code_val))
    except Exception as exc:
        print(json.dumps({
            "ok": False,
            "error": {"code": type(exc).__name__, "message": str(exc), "exit_code": 1, "command": cmd_hint},
        }, indent=2))
        raise SystemExit(1)

    captured = buf_out.getvalue()
    if _is_json_text(captured):
        sys.stdout.write(captured if captured.endswith("\n") else captured + "\n")
    else:
        print(json.dumps({"ok": True, "command": cmd_hint, "output": captured.strip()}, indent=2))
