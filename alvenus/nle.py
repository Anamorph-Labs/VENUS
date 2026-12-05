"""Multi-track NLE timeline and stem export (.otio, .fcpxml, .xml, .edl + .stems/)."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from urllib.parse import quote
from xml.sax.saxutils import escape

from . import media
from .cut import Clip, positions

TIMELINE_FORMATS = ("otio", "fcpxml", "xml", "edl", "all")


def _file_url(p: Path) -> str:
    s = str(p.resolve()).replace("\\", "/")
    return "file://localhost" + ("" if s.startswith("/") else "/") + quote(s)


def _rate_info(fps: float) -> tuple[int, bool]:
    base = max(1, int(round(fps)))
    return base, abs(fps - base) > 0.01


def _rational_str(seconds: float, fps: float) -> str:
    base, ntsc = _rate_info(fps)
    den = base * (1000 if ntsc else 1)
    num = int(round(max(0.0, seconds) * fps * (1001 if ntsc else 1)))
    if ntsc:
        frames = int(round(max(0.0, seconds) * fps))
        frac = Fraction(frames * 1001, base * 1000).limit_denominator(100000)
        return f"{frac.numerator}/{frac.denominator}s"
    return f"{num}/{den}s"


@dataclass
class NLEClip:
    name: str
    media_path: Path | None
    src_in: float
    src_out: float
    rec_start: float
    rec_end: float
    kind: str = "video"  # video | audio | overlay
    speed: float = 1.0
    hold: float = 0.0
    transition: str = ""
    tdur: float = 0.0
    enabled: bool = True
    role: str = ""
    metadata: dict = field(default_factory=dict)

    @property
    def duration(self) -> float:
        return max(0.0, self.rec_end - self.rec_start)


@dataclass
class NLETrack:
    name: str
    kind: str  # video | audio | overlay
    clips: list[NLEClip] = field(default_factory=list)
    enabled: bool = True
    role: str = ""


@dataclass
class NLEMarker:
    at: float
    duration: float = 0.0
    name: str = ""
    comment: str = ""
    color: str = "GREEN"


@dataclass
class NLETimeline:
    title: str
    fps: float
    width: int
    height: int
    tracks: list[NLETrack] = field(default_factory=list)
    markers: list[NLEMarker] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)

    @property
    def total_duration(self) -> float:
        end = 0.0
        for tr in self.tracks:
            for c in tr.clips:
                end = max(end, c.rec_end)
        return end


def stems_dir_for(out_video: Path) -> Path:
    return out_video.with_suffix(".stems")


def _build_overlay_track(overlay_mov: Path | None, total: float, name: str = "Overlays") -> NLETrack:
    clips = []
    if overlay_mov and overlay_mov.exists() and total > 0:
        clips.append(
            NLEClip(
                name="Venus Overlays",
                media_path=overlay_mov,
                src_in=0.0,
                src_out=total,
                rec_start=0.0,
                rec_end=total,
                kind="overlay",
                role="titles",
            )
        )
    return NLETrack(name=name, kind="overlay", clips=clips, enabled=True, role="titles")


def from_cut(
    title: str,
    sources: list[Path],
    clips: list[Clip],
    script: list[str],
    fps: float,
    size: str,
    choices=(),
    music: Path | None = None,
    cutaways=(),
    overlay_mov: Path | None = None,
    stems_dir: Path | None = None,
) -> NLETimeline:
    w, h = (int(x) for x in size.split("x"))
    probed = [media.probe_streams(p) for p in sources]
    v_clips: list[NLEClip] = []
    a_clips: list[NLEClip] = []
    markers: list[NLEMarker] = []
    pos_list = positions(clips)
    first_at: dict[int, float] = {}

    for i, (c, rec) in enumerate(zip(clips, pos_list)):
        body = max(1.0 / max(1.0, fps), c.end - c.start)
        first_at.setdefault(c.line, rec)
        src_p = sources[c.source]
        st = probed[c.source]
        label = f"line {c.line + 1}: {src_p.name}"
        tr_name = c.transition if (i > 0 and c.transition and c.transition != "cut" and c.tdur > 0) else ""
        tr_dur = c.tdur if tr_name else 0.0
        v_clips.append(
            NLEClip(
                name=label,
                media_path=src_p,
                src_in=c.start,
                src_out=c.end,
                rec_start=rec,
                rec_end=rec + body,
                kind="video",
                hold=c.hold,
                transition=tr_name,
                tdur=tr_dur,
                role="video",
                metadata={"line": c.line + 1, "script": script[c.line] if c.line < len(script) else "", "src_duration": st.get("duration") or 0.0},
            )
        )
        if c.hold > 0:
            v_clips.append(
                NLEClip(
                    name=f"{label} (hold)",
                    media_path=src_p,
                    src_in=max(0.0, c.end - 1.0 / max(1.0, fps)),
                    src_out=c.end,
                    rec_start=rec + body,
                    rec_end=rec + body + c.hold,
                    kind="video",
                    speed=0.0,
                    role="video",
                    metadata={"freeze": True, "hold": c.hold, "src_duration": st.get("duration") or 0.0},
                )
            )
        if st.get("has_audio", True):
            a_clips.append(
                NLEClip(
                    name=label,
                    media_path=src_p,
                    src_in=c.start,
                    src_out=c.end,
                    rec_start=rec,
                    rec_end=rec + body,
                    kind="audio",
                    role="dialogue",
                    metadata={"line": c.line + 1, "src_duration": st.get("duration") or 0.0},
                )
            )

    # Alternate takes on disabled video tracks.
    alt_rows: list[list[NLEClip]] = []
    for ch in choices:
        if getattr(ch, "take", None) is None or ch.line not in first_at:
            continue
        at = first_at[ch.line]
        others = sorted((t for t in ch.candidates if t is not ch.take and t.recall >= 0.5), key=lambda t: -t.score)[:2]
        for t in others:
            dur = max(0.05, t.end - t.start)
            placed = False
            alt_clip = NLEClip(
                name=f"line {ch.line + 1}, other take {t.index}: {sources[t.source].name}",
                media_path=sources[t.source],
                src_in=t.start,
                src_out=t.end,
                rec_start=at,
                rec_end=at + dur,
                kind="video",
                enabled=False,
                role="alternate",
                metadata={"src_duration": probed[t.source].get("duration") or 0.0},
            )
            for row in alt_rows:
                if all(at >= ex.rec_end or at + dur <= ex.rec_start for ex in row):
                    row.append(alt_clip)
                    placed = True
                    break
            if not placed:
                alt_rows.append([alt_clip])
        why = ch.reason[0].upper() + ch.reason[1:] if ch.reason else ""
        alts = ", ".join(f"take {t.index}" for t in others)
        comment = why + (f". Other takes on tracks above (switched off): {alts}" if alts else "")
        markers.append(NLEMarker(at=at, name=f"Line {ch.line + 1}: take {ch.take.index}", comment=comment))

    if not markers:
        for ln, at in sorted(first_at.items()):
            markers.append(NLEMarker(at=at, name=f"Line {ln + 1}", comment=script[ln] if ln < len(script) else ""))

    tracks: list[NLETrack] = [NLETrack(name="V1", kind="video", clips=v_clips, role="video")]
    # Cutaways on B-roll overlay track when present.
    spans_map: dict[int, tuple[float, float]] = {}
    for vc in v_clips:
        ln = vc.metadata.get("line")
        if ln:
            s0, s1 = spans_map.get(ln - 1, (vc.rec_start, vc.rec_end))
            spans_map[ln - 1] = (min(s0, vc.rec_start), max(s1, vc.rec_end))
    broll_clips: list[NLEClip] = []
    for cw in cutaways or ():
        if cw.line in spans_map:
            t0, t1 = spans_map[cw.line]
            dur = max(0.1, t1 - t0)
            broll_clips.append(
                NLEClip(
                    name=f"B-roll L{cw.line + 1}: {Path(cw.path).name}",
                    media_path=Path(cw.path),
                    src_in=cw.offset,
                    src_out=cw.offset + dur,
                    rec_start=t0,
                    rec_end=t1,
                    kind="overlay",
                    role="broll",
                )
            )
    if broll_clips:
        tracks.append(NLETrack(name="V2 B-Roll", kind="overlay", clips=broll_clips, role="broll"))

    ov_mov = overlay_mov or (stems_dir / "overlays.mov" if stems_dir else None)
    total = max((c.rec_end for c in v_clips), default=0.0)
    ov_tr = _build_overlay_track(ov_mov, total, name="V-Overlays")
    if ov_tr.clips:
        tracks.append(ov_tr)
    for idx, row in enumerate(alt_rows, 1):
        tracks.append(NLETrack(name=f"Alternates {idx}", kind="video", clips=sorted(row, key=lambda c: c.rec_start), enabled=False, role="alternate"))

    voice_stem = stems_dir / "voice.wav" if stems_dir and (stems_dir / "voice.wav").exists() else None
    if voice_stem and total > 0:
        tracks.append(NLETrack(name="Voice", kind="audio", clips=[NLEClip("Voice Stem", voice_stem, 0.0, total, 0.0, total, kind="audio", role="dialogue")], role="dialogue"))
    elif a_clips:
        tracks.append(NLETrack(name="Dialogue", kind="audio", clips=a_clips, role="dialogue"))

    music_stem = stems_dir / "music.wav" if stems_dir and (stems_dir / "music.wav").exists() else None
    mus_path = music_stem or (Path(music) if music and Path(music).exists() else None)
    if mus_path and total > 0:
        md = media.probe_streams(mus_path).get("duration") or total
        mlen = min(total, md) if md > 0 else total
        tracks.append(
            NLETrack(
                name="Music",
                kind="audio",
                clips=[NLEClip(f"music: {mus_path.name}", mus_path, 0.0, mlen, 0.0, mlen, kind="audio", role="music")],
                role="music",
            )
        )
    sfx_stem = stems_dir / "sfx.wav" if stems_dir and (stems_dir / "sfx.wav").exists() else None
    if sfx_stem and total > 0:
        tracks.append(NLETrack(name="SFX", kind="audio", clips=[NLEClip("SFX Stem", sfx_stem, 0.0, total, 0.0, total, kind="audio", role="effects")], role="effects"))

    return NLETimeline(title=title, fps=fps, width=w, height=h, tracks=tracks, markers=markers)


def from_montage(
    title: str,
    shots,
    music: Path | None,
    fps: float,
    size: str,
    overlay_mov: Path | None = None,
    stems_dir: Path | None = None,
) -> NLETimeline:
    w, h = (int(x) for x in size.split("x"))
    v_clips: list[NLEClip] = []
    markers: list[NLEMarker] = []
    rec = 0.0
    for k, sh in enumerate(shots, 1):
        d = max(0.05, float(sh.length))
        src_p = Path(sh.clip)
        src_len = d * float(sh.speed or 1.0)
        v_clips.append(
            NLEClip(
                name=f"shot {k}: {src_p.name}",
                media_path=src_p,
                src_in=float(sh.start),
                src_out=float(sh.start) + src_len,
                rec_start=rec,
                rec_end=rec + d,
                kind="video",
                speed=float(sh.speed or 1.0),
                transition=str(getattr(sh, "into", "") or ""),
                role="video",
                metadata={"why": sh.why},
            )
        )
        markers.append(NLEMarker(at=rec, name=f"Shot {k}", comment=str(sh.why or "")))
        rec += d
    total = rec
    tracks: list[NLETrack] = [NLETrack(name="V1", kind="video", clips=v_clips, role="video")]
    ov_mov = overlay_mov or (stems_dir / "overlays.mov" if stems_dir else None)
    ov_tr = _build_overlay_track(ov_mov, total, name="V-Overlays")
    if ov_tr.clips:
        tracks.append(ov_tr)
    music_stem = stems_dir / "music.wav" if stems_dir and (stems_dir / "music.wav").exists() else None
    mus_path = music_stem or (Path(music) if music and Path(music).exists() else None)
    if mus_path and total > 0:
        md = media.probe_streams(mus_path).get("duration") or total
        mlen = min(total, md) if md > 0 else total
        tracks.append(
            NLETrack(
                name="Music",
                kind="audio",
                clips=[NLEClip(f"music: {mus_path.name}", mus_path, 0.0, mlen, 0.0, mlen, kind="audio", role="music")],
                role="music",
            )
        )
    sfx_stem = stems_dir / "sfx.wav" if stems_dir and (stems_dir / "sfx.wav").exists() else None
    if sfx_stem and total > 0:
        tracks.append(NLETrack(name="SFX", kind="audio", clips=[NLEClip("SFX Stem", sfx_stem, 0.0, total, 0.0, total, kind="audio", role="effects")], role="effects"))
    return NLETimeline(title=title, fps=fps, width=w, height=h, tracks=tracks, markers=markers)


def from_make(
    title: str,
    sb: dict,
    spans: dict[int, tuple[float, float]],
    fps: float,
    size: str,
    scene_files=(),
    overlay_mov: Path | None = None,
    stems_dir: Path | None = None,
) -> NLETimeline:
    w, h = (int(x) for x in size.split("x"))
    scenes = sb.get("scenes") or []
    v_clips: list[NLEClip] = []
    markers: list[NLEMarker] = []
    trans_def = str(sb.get("transition", "crossfade"))
    td_def = float(sb.get("transition_seconds", 0.4))
    scene_map = list(scene_files) if scene_files else [None] * len(scenes)
    for i, sc in enumerate(scenes):
        if i not in spans:
            continue
        t0, t1 = spans[i]
        dur = max(0.05, t1 - t0)
        src_p = Path(sc["file"]) if sc.get("file") else (Path(scene_map[i]) if i < len(scene_map) and scene_map[i] else None)
        tr = str(sc.get("transition", trans_def)) if i > 0 else ""
        td = td_def if tr and tr != "cut" else 0.0
        src_in = float(sc.get("from", 0.0)) if sc.get("file") else 0.0
        name = f"scene {i + 1}: {sc.get('type', 'scene')}"
        v_clips.append(
            NLEClip(
                name=name,
                media_path=src_p,
                src_in=src_in,
                src_out=src_in + dur,
                rec_start=t0,
                rec_end=t1,
                kind="video",
                transition=tr,
                tdur=td,
                role="video",
            )
        )
        words = str(sc.get("text") or sc.get("title") or sc.get("caption") or sc.get("why") or "")
        markers.append(NLEMarker(at=t0, name=f"Scene {i + 1} ({sc.get('type', '')})", comment=words[:120]))

    total = max((t1 for _, t1 in spans.values()), default=0.0)
    tracks: list[NLETrack] = [NLETrack(name="V1", kind="video", clips=v_clips, role="video")]
    ov_mov = overlay_mov or (stems_dir / "overlays.mov" if stems_dir else None)
    ov_tr = _build_overlay_track(ov_mov, total, name="V-Overlays")
    if ov_tr.clips:
        tracks.append(ov_tr)
    voice_stem = stems_dir / "voice.wav" if stems_dir and (stems_dir / "voice.wav").exists() else None
    vo_file = Path(sb["voiceover"]) if sb.get("voiceover") and Path(sb["voiceover"]).exists() else None
    v_audio = voice_stem or vo_file
    if v_audio and total > 0:
        tracks.append(NLETrack(name="Voice", kind="audio", clips=[NLEClip("Voiceover", v_audio, 0.0, total, 0.0, total, kind="audio", role="dialogue")], role="dialogue"))
    music_stem = stems_dir / "music.wav" if stems_dir and (stems_dir / "music.wav").exists() else None
    mus_path = music_stem or (Path(sb["music"]) if sb.get("music") and Path(sb["music"]).exists() else None)
    if mus_path and total > 0:
        md = media.probe_streams(mus_path).get("duration") or total
        mlen = min(total, md) if md > 0 else total
        tracks.append(NLETrack(name="Music", kind="audio", clips=[NLEClip(f"music: {mus_path.name}", mus_path, 0.0, mlen, 0.0, mlen, kind="audio", role="music")], role="music"))
    sfx_stem = stems_dir / "sfx.wav" if stems_dir and (stems_dir / "sfx.wav").exists() else None
    if sfx_stem and total > 0:
        tracks.append(NLETrack(name="SFX", kind="audio", clips=[NLEClip("SFX Stem", sfx_stem, 0.0, total, 0.0, total, kind="audio", role="effects")], role="effects"))
    return NLETimeline(title=title, fps=fps, width=w, height=h, tracks=tracks, markers=markers)


def _rt(seconds: float, fps: float) -> dict:
    return {"OTIO_SCHEMA": "RationalTime.1", "value": float(round(seconds * fps, 4)), "rate": float(fps)}


def _tr(start: float, dur: float, fps: float) -> dict:
    return {"OTIO_SCHEMA": "TimeRange.1", "start_time": _rt(start, fps), "duration": _rt(max(0.0, dur), fps)}


def write_otio(tl: NLETimeline, path: Path) -> Path:
    fps = tl.fps
    otio_tracks = []
    for tr_idx, tr in enumerate(tl.tracks):
        kind_str = "Audio" if tr.kind == "audio" else "Video"
        children = []
        cursor = 0.0
        for ci, c in enumerate(sorted(tr.clips, key=lambda x: x.rec_start)):
            gap = c.rec_start - cursor
            if gap > 1.0 / (2.0 * fps):
                children.append({"OTIO_SCHEMA": "Gap.1", "source_range": _tr(0.0, gap, fps)})
            if tr.kind == "video" and tr_idx == 0 and ci > 0 and c.transition and c.tdur > 0:
                half = round(c.tdur / 2.0, 4)
                children.append({
                    "OTIO_SCHEMA": "Transition.1",
                    "name": c.transition,
                    "transition_type": "SMPTE_Dissolve",
                    "in_offset": _rt(half, fps),
                    "out_offset": _rt(half, fps),
                })
            src_dur = max(0.01, c.src_out - c.src_in)
            effects = []
            if c.speed == 0.0:
                effects.append({"OTIO_SCHEMA": "FreezeFrame.1", "name": "Hold"})
            elif abs(c.speed - 1.0) > 1e-3:
                effects.append({"OTIO_SCHEMA": "LinearTimeWarp.1", "name": "Speed", "time_scalar": float(c.speed)})
            ref = (
                {
                    "OTIO_SCHEMA": "ExternalReference.1",
                    "target_url": _file_url(c.media_path),
                    "available_range": _tr(0.0, float(c.metadata.get("src_duration") or c.src_out), fps),
                }
                if c.media_path
                else {"OTIO_SCHEMA": "MissingReference.1", "name": c.name}
            )
            clip_obj: dict = {
                "OTIO_SCHEMA": "Clip.1",
                "name": c.name,
                "enabled": bool(c.enabled),
                "source_range": _tr(c.src_in, src_dur, fps),
                "media_reference": ref,
                "effects": effects,
                "markers": [],
                "metadata": {"role": c.role or tr.role, **c.metadata},
            }
            if tr_idx == 0 and tr.kind == "video":
                # Attach timeline markers falling within this clip cleanly.
                for m in tl.markers:
                    if c.rec_start - 1e-4 <= m.at < c.rec_end - 1e-4:
                        clip_obj["markers"].append({
                            "OTIO_SCHEMA": "Marker.2",
                            "name": m.name,
                            "color": m.color,
                            "marked_range": _tr(c.src_in + (m.at - c.rec_start), max(0.0, m.duration), fps),
                            "metadata": {"comment": m.comment},
                        })
            children.append(clip_obj)
            cursor = max(cursor, c.rec_end)
        otio_tracks.append({
            "OTIO_SCHEMA": "Track.1",
            "name": tr.name,
            "kind": kind_str,
            "enabled": bool(tr.enabled),
            "children": children,
            "metadata": {"role": tr.role or tr.kind},
        })
    doc = {
        "OTIO_SCHEMA": "Timeline.1",
        "name": tl.title,
        "global_start_time": _rt(3600.0, fps),
        "tracks": {
            "OTIO_SCHEMA": "Stack.1",
            "name": "tracks",
            "children": otio_tracks,
            "markers": [
                {
                    "OTIO_SCHEMA": "Marker.2",
                    "name": m.name,
                    "color": m.color,
                    "marked_range": _tr(m.at, m.duration, fps),
                    "metadata": {"comment": m.comment},
                }
                for m in tl.markers
            ],
        },
        "metadata": {"width": tl.width, "height": tl.height, **tl.metadata},
    }
    path.write_text(json.dumps(doc, indent=2), encoding="utf-8")
    return path


def write_fcpxml(tl: NLETimeline, path: Path) -> Path:
    fps = tl.fps
    base, ntsc = _rate_info(fps)
    f_dur = f"{1001 if ntsc else 1}/{base * (1000 if ntsc else 1)}s"
    total = tl.total_duration
    total_s = _rational_str(total, fps)
    fmt_id = "r1"

    assets: dict[str, tuple[str, Path, float, bool, bool]] = {}
    for tr in tl.tracks:
        for c in tr.clips:
            if not c.media_path:
                continue
            key = str(c.media_path.resolve())
            if key not in assets:
                st = media.probe_streams(c.media_path)
                aid = f"r{len(assets) + 2}"
                dur = max(float(st.get("duration") or 0.0), c.src_out)
                assets[key] = (
                    aid,
                    c.media_path,
                    dur,
                    bool(st.get("has_video", c.kind != "audio")),
                    bool(st.get("has_audio", c.kind == "audio")),
                )

    res_parts = [f'<format id="{fmt_id}" name="FFVideoFormat{tl.height}p{base}" frameDuration="{f_dur}" width="{tl.width}" height="{tl.height}"/>']
    for _, (aid, p, dur, hv, ha) in assets.items():
        attrs = (f'id="{aid}" name="{escape(p.name)}" start="0s" duration="{_rational_str(dur, fps)}" '
                 f'hasVideo="{"1" if hv else "0"}" hasAudio="{"1" if ha else "0"}" format="{fmt_id}"')
        res_parts.append(f'<asset {attrs}><media-rep kind="original-media" src="{escape(_file_url(p))}"/></asset>')

    primary_v = next((tr for tr in tl.tracks if tr.kind == "video" and tr.enabled), NLETrack("V1", "video"))
    spine_items: list[str] = []
    cursor = 0.0
    v_clips = sorted(primary_v.clips, key=lambda c: c.rec_start)
    for ci, c in enumerate(v_clips):
        if c.rec_start > cursor + 1.0 / (2.0 * fps):
            gap_d = c.rec_start - cursor
            spine_items.append(f'<gap name="Gap" offset="{_rational_str(cursor, fps)}" duration="{_rational_str(gap_d, fps)}"/>')
        if ci > 0 and c.transition and c.tdur > 0:
            spine_items.append(
                f'<transition name="{escape(c.transition)}" offset="{_rational_str(max(0.0, c.rec_start - c.tdur / 2.0), fps)}" '
                f'duration="{_rational_str(c.tdur, fps)}"><filter-video ref="{fmt_id}" name="Cross Dissolve"/></transition>'
            )
        dur = max(0.01, c.duration)
        aid = assets[str(c.media_path.resolve())][0] if c.media_path and str(c.media_path.resolve()) in assets else None
        inner = []
        if ci == 0:
            # Attach markers and connected lanes on the opening/timeline root element.
            pass
        if aid:
            tag = (
                f'<asset-clip ref="{aid}" offset="{_rational_str(c.rec_start, fps)}" name="{escape(c.name)}" '
                f'duration="{_rational_str(dur, fps)}" start="{_rational_str(c.src_in, fps)}">'
                f'{"".join(inner)}</asset-clip>'
            )
        else:
            tag = f'<gap name="{escape(c.name)}" offset="{_rational_str(c.rec_start, fps)}" duration="{_rational_str(dur, fps)}"/>'
        spine_items.append(tag)
        cursor = max(cursor, c.rec_end)

    # Connected tracks (overlay tracks lane > 0, audio tracks lane < 0) + timeline markers inside a wrapper gap/spine anchor.
    connected: list[str] = []
    ov_lane = 1
    aud_lane = -1
    for tr in tl.tracks:
        if tr is primary_v or not tr.clips:
            continue
        if tr.kind in ("overlay", "video"):
            lane = ov_lane
            ov_lane += 1
        else:
            lane = aud_lane
            aud_lane -= 1
        role_attr = f' audioRole="{escape(tr.role)}"' if tr.kind == "audio" and tr.role else ""
        en_attr = ' enabled="0"' if not tr.enabled else ""
        for c in tr.clips:
            if not c.media_path:
                continue
            aid = assets[str(c.media_path.resolve())][0]
            connected.append(
                f'<asset-clip ref="{aid}" lane="{lane}" offset="{_rational_str(c.rec_start, fps)}" '
                f'name="{escape(c.name)}" duration="{_rational_str(max(0.01, c.duration), fps)}" '
                f'start="{_rational_str(c.src_in, fps)}"{role_attr}{en_attr}/>'
            )

    marker_tags = [
        f'<marker start="{_rational_str(m.at, fps)}" duration="{_rational_str(max(1.0 / fps, m.duration), fps)}" '
        f'value="{escape(m.name)}" note="{escape(m.comment)}"/>'
        for m in tl.markers
    ]
    anchor = (
        f'<gap name="Timeline Anchor" offset="0s" duration="{total_s}">{"".join(connected)}{"".join(marker_tags)}</gap>'
        if (connected or marker_tags) and not spine_items
        else ""
    )
    if (connected or marker_tags) and spine_items:
        # Inject connected lanes & timeline markers inside first clip/gap of primary spine.
        first = spine_items[0]
        if first.endswith("/>"):
            head, tail = first[:-2] + ">", f"</{first[1:].split()[0]}>"
            spine_items[0] = f"{head}{''.join(connected)}{''.join(marker_tags)}{tail}"
        elif first.endswith("</asset-clip>"):
            spine_items[0] = first[:-13] + "".join(connected) + "".join(marker_tags) + "</asset-clip>"
    elif anchor:
        spine_items.append(anchor)

    fcpxml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE fcpxml>\n'
        '<fcpxml version="1.10">\n'
        f'  <resources>{"".join(res_parts)}</resources>\n'
        '  <library><event name="Venus Export">\n'
        f'    <project name="{escape(tl.title)}">\n'
        f'      <sequence format="{fmt_id}" duration="{total_s}" tcStart="3600s" tcFormat="NDF">\n'
        f'        <spine>{"".join(spine_items)}</spine>\n'
        '      </sequence>\n'
        '    </project>\n'
        '  </event></library>\n'
        '</fcpxml>\n'
    )
    path.write_text(fcpxml, encoding="utf-8")
    return path


def write_xml(tl: NLETimeline, path: Path) -> Path:
    fps = tl.fps
    base, ntsc = _rate_info(fps)
    rate = f"<rate><timebase>{base}</timebase><ntsc>{'TRUE' if ntsc else 'FALSE'}</ntsc></rate>"
    f = lambda t: int(round(max(0.0, t) * fps))
    seen: dict[str, str] = {}

    def file_ref(c: NLEClip) -> str:
        if not c.media_path:
            return ""
        key = str(c.media_path.resolve())
        if key in seen:
            return f'<file id="{seen[key]}"/>'
        fid = f"file-{len(seen) + 1}"
        seen[key] = fid
        st = media.probe_streams(c.media_path)
        dur = f(float(st.get("duration") or c.src_out))
        vw, vh = st.get("width") or tl.width, st.get("height") or tl.height
        hv = bool(st.get("has_video", c.kind != "audio"))
        ha = bool(st.get("has_audio", c.kind == "audio"))
        vxml = f"<video><samplecharacteristics><width>{vw}</width><height>{vh}</height></samplecharacteristics></video>" if hv else ""
        axml = (
            f"<audio><samplecharacteristics><depth>16</depth><samplerate>{int(st.get('sample_rate') or 48000)}</samplerate></samplecharacteristics>"
            f"<channelcount>{int(st.get('channels') or 2)}</channelcount></audio>"
            if ha
            else ""
        )
        return (
            f'<file id="{fid}"><name>{escape(c.media_path.name)}</name><pathurl>{escape(_file_url(c.media_path))}</pathurl>'
            f"{rate}<duration>{dur}</duration><media>{vxml}{axml}</media></file>"
        )

    vtracks, atracks = [], []
    for ti, tr in enumerate(tl.tracks, 1):
        items = []
        for ci, c in enumerate(tr.clips, 1):
            if tr.kind == "video" and tr.enabled and ci > 1 and c.transition and c.tdur > 0:
                ov = max(1, f(c.tdur))
                items.append(
                    f"<transitionitem>{rate}<start>{f(c.rec_start)}</start><end>{f(c.rec_start) + ov}</end>"
                    f"<alignment>center</alignment><effect><name>{escape(c.transition)}</name>"
                    f"<effectid>{escape(c.transition)}</effectid><effecttype>transition</effecttype><mediatype>video</mediatype></effect></transitionitem>"
                )
            cid = f"t{ti}-c{ci}"
            sdur = f(float(c.metadata.get("src_duration") or c.src_out))
            cin, cout = f(c.src_in), max(f(c.src_in) + 1, f(c.src_out))
            extra = (
                "<filter><effect><name>Speed</name><effectid>timeremap</effectid><effecttype>motion</effecttype><mediatype>video</mediatype>"
                "<parameter><parameterid>speed</parameterid><value>0</value></parameter></effect></filter>"
                if c.speed == 0.0
                else ""
            )
            items.append(
                f'<clipitem id="{cid}"><name>{escape(c.name)}</name><enabled>{"TRUE" if c.enabled else "FALSE"}</enabled>'
                f"<duration>{max(sdur, cout)}</duration>{rate}"
                f"<start>{f(c.rec_start)}</start><end>{f(c.rec_end)}</end><in>{cin}</in><out>{cout}</out>"
                f"{file_ref(c)}{extra}</clipitem>"
            )
        t_xml = f"<track><enabled>{'TRUE' if tr.enabled else 'FALSE'}</enabled>{''.join(items)}</track>"
        if tr.kind in ("video", "overlay"):
            vtracks.append(t_xml)
        else:
            atracks.append(t_xml)

    marks = "".join(
        f"<marker><name>{escape(m.name)}</name><comment>{escape(m.comment)}</comment><in>{f(m.at)}</in><out>-1</out></marker>"
        for m in tl.markers
    )
    fmt = (
        f"<format><samplecharacteristics>{rate}<width>{tl.width}</width><height>{tl.height}</height>"
        "<pixelaspectratio>square</pixelaspectratio></samplecharacteristics></format>"
    )
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n'
        f'<xmeml version="5"><sequence id="sequence-1"><name>{escape(tl.title)}</name>'
        f"<duration>{f(tl.total_duration)}</duration>{rate}"
        f"<timecode>{rate}<string>01:00:00:00</string><frame>{3600 * base}</frame><displayformat>NDF</displayformat></timecode>"
        f"<media><video>{fmt}{''.join(vtracks)}</video><audio>{''.join(atracks)}</audio></media>{marks}</sequence></xmeml>\n"
    )
    path.write_text(xml, encoding="utf-8")
    return path


def _edl_tc(seconds: float, rate: int) -> str:
    f = max(0, int(round(seconds * rate)))
    hh, f = divmod(f, 3600 * rate)
    mm, f = divmod(f, 60 * rate)
    ss, ff = divmod(f, rate)
    return f"{hh:02d}:{mm:02d}:{ss:02d}:{ff:02d}"


def write_edl(tl: NLETimeline, path: Path) -> Path:
    rate = max(1, int(round(tl.fps)))
    rows = [f"TITLE: {tl.title}", "FCM: NON-DROP FRAME", ""]
    ev = 0
    for tr in tl.tracks:
        if not tr.enabled:
            continue
        chan = "V" if tr.kind != "audio" else "AA"
        for c in tr.clips:
            ev += 1
            reel = f"AX{((ev - 1) % 99) + 1:<6}"[:8]
            ed = f"D    {min(999, max(1, int(round(c.tdur * rate)))):03d} " if (c.transition and c.tdur > 0 and tr.kind == "video") else "C        "
            rows.append(
                f"{ev:03d}  {reel:<8} {chan:<4}  {ed}"
                f"{_edl_tc(c.src_in, rate)} {_edl_tc(c.src_out, rate)} "
                f"{_edl_tc(3600.0 + c.rec_start, rate)} {_edl_tc(3600.0 + c.rec_end, rate)}"
            )
            if c.speed != 1.0:
                rows.append(f"M2   {reel:<8} {c.speed * 100.0:05.1f}        {_edl_tc(c.src_in, rate)}")
            if c.media_path:
                rows.append(f"* FROM CLIP NAME: {c.media_path.name}")
            rows.append(f"* TRACK: {tr.name} ({c.role or tr.kind})")
            if c.transition and c.tdur > 0:
                rows.append(f"* TRANSITION IN: {c.transition} {c.tdur:g}s")
            rows.append("")
    for m in tl.markers:
        rows.append(f"* MARKER AT {_edl_tc(3600.0 + m.at, rate)}: {m.name}" + (f" - {m.comment}" if m.comment else ""))
    path.write_text("\n".join(rows) + "\n", encoding="utf-8")
    return path


def export_timeline(tl: NLETimeline, out_video: Path, fmt: str) -> list[Path]:
    choice = str(fmt or "").strip().lower()
    if choice not in TIMELINE_FORMATS:
        raise ValueError(f"unknown timeline format {fmt!r}; choose from {', '.join(TIMELINE_FORMATS)}")
    targets = ("otio", "fcpxml", "xml", "edl") if choice == "all" else (choice,)
    written: list[Path] = []
    writers = {
        "otio": write_otio,
        "fcpxml": write_fcpxml,
        "xml": write_xml,
        "edl": write_edl,
    }
    for ext in targets:
        dst = out_video.with_suffix(f".{ext}")
        dst.parent.mkdir(parents=True, exist_ok=True)
        written.append(writers[ext](tl, dst))
    return written


def _write_audio_stem(dst: Path, total: float, src: Path | None = None) -> Path:
    d = max(0.05, float(total))
    if src is not None and src.exists() and media.probe_streams(src).get("has_audio"):
        media.run([
            "ffmpeg", "-nostdin", "-y", "-v", "error", "-i", str(src), "-vn",
            "-af", f"aformat=sample_rates=48000:channel_layouts=stereo,apad=whole_dur={d:.3f},atrim=0:{d:.3f},asetpts=PTS-STARTPTS",
            "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(dst),
        ])
    else:
        media.run([
            "ffmpeg", "-nostdin", "-y", "-v", "error",
            "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={d:.3f}",
            "-c:a", "pcm_s16le", "-ar", "48000", "-ac", "2", str(dst),
        ])
    return dst


def _write_overlays_mov(dst: Path, size: str, fps: float, total: float, ass_path: Path | None = None) -> Path:
    d = max(0.05, float(total))
    w, h = (int(x) for x in size.split("x"))
    vf_chain = "format=rgba"
    if ass_path is not None and ass_path.exists():
        from .style import ass_filter

        vf_chain += "," + ass_filter(ass_path)
    base_in = ["-f", "lavfi", "-i", f"color=c=black@0.0:s={w}x{h}:r={fps:g}:d={d:.3f}"]
    try:
        media.run([
            "ffmpeg", "-nostdin", "-y", "-v", "error", *base_in,
            "-vf", f"{vf_chain},format=yuva444p10le",
            "-t", f"{d:.3f}", "-an", "-c:v", "prores_ks", "-profile:v", "4444", "-pix_fmt", "yuva444p10le",
            str(dst),
        ])
    except RuntimeError:
        media.run([
            "ffmpeg", "-nostdin", "-y", "-v", "error", *base_in,
            "-vf", f"{vf_chain},format=argb",
            "-t", f"{d:.3f}", "-an", "-c:v", "qtrle", "-pix_fmt", "argb",
            str(dst),
        ])
    return dst


def export_stems(
    out_video: Path,
    size: str,
    fps: float,
    total: float,
    voice_src: Path | None = None,
    music_wav: Path | None = None,
    sfx_wav: Path | None = None,
    ass_path: Path | None = None,
    stems_dir: Path | None = None,
) -> dict[str, Path]:
    """Export clean audio stems (voice/music/sfx WAVs) and alpha overlays.mov into <out>.stems/."""
    sdir = stems_dir or stems_dir_for(out_video)
    sdir.mkdir(parents=True, exist_ok=True)
    voice = _write_audio_stem(sdir / "voice.wav", total, voice_src)
    music = _write_audio_stem(sdir / "music.wav", total, music_wav)
    sfx = _write_audio_stem(sdir / "sfx.wav", total, sfx_wav)
    overlays = _write_overlays_mov(sdir / "overlays.mov", size, fps, total, ass_path)
    return {
        "dir": sdir,
        "voice": voice,
        "music": music,
        "sfx": sfx,
        "overlays": overlays,
    }
