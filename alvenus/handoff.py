"""Hand the cut to a real editor: an XML timeline that Premiere Pro (File >
Import) and DaVinci Resolve (File > Import > Timeline) open with the media
already linked.

What makes it more than a list of cuts:
- every clip points at the original file by its full path, so nothing needs
  relinking on the same computer;
- the takes Venus did not use sit on tracks above, switched off, lined up
  with the line they belong to: swapping a take is a toggle, not a search;
- a marker on each line says which take was picked and why;
- music, when there is any, is on its own audio track.

The format is Final Cut Pro 7 XML (xmeml version 5), which both programs
import. Effects drawn by Venus (titles, captions, grade) stay in the MP4;
the timeline carries the edit."""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import quote
from xml.sax.saxutils import escape

from .cut import Clip


def _rate(fps: float) -> tuple[int, bool]:
    base = int(round(fps))
    return base, abs(fps - base) > 0.01  # 29.97 is "30, NTSC"


def _url(p: Path) -> str:
    s = str(p.resolve()).replace("\\", "/")
    return "file://localhost" + ("" if s.startswith("/") else "/") + quote(s)


class _Sources:
    """Each file is described in full once, then referred to by id."""

    def __init__(self, paths: list[Path], rate: str):
        from .media import probe_streams

        self.paths, self.rate, self.seen = paths, rate, set()
        self.info = [probe_streams(p) for p in paths]

    def ref(self, k: int, fps: float) -> str:
        fid = f"file-{k + 1}"
        if fid in self.seen:
            return f'<file id="{fid}"/>'
        self.seen.add(fid)
        st = self.info[k]
        d = float(st.get("duration") or 0.0)
        w, h = st.get("width"), st.get("height")
        p = self.paths[k]
        video = (f"<video><samplecharacteristics><width>{w}</width><height>{h}</height></samplecharacteristics></video>"
                 if st.get("has_video", True) and w and h else "")
        sr = int(st.get("sample_rate") or 48000)
        ch = int(st.get("channels") or 2)
        audio = (f"<audio><samplecharacteristics><depth>16</depth>"
                 f"<samplerate>{sr}</samplerate></samplecharacteristics><channelcount>{ch}</channelcount></audio>"
                 if st.get("has_audio", True) else "")
        return (f'<file id="{fid}"><name>{escape(p.name)}</name><pathurl>{_url(p)}</pathurl>{self.rate}'
                f"<duration>{round(d * fps)}</duration><media>{video}{audio}</media></file>")


def _item(cid: str, name: str, src: str, rate: str, start: int, end: int, cin: int, cout: int, on: bool, link: str = "",
          dur: int = 0, extra: str = "") -> str:
    return (f'<clipitem id="{cid}"><name>{escape(name)}</name><enabled>{"TRUE" if on else "FALSE"}</enabled>'
            f"<duration>{max(dur, cout)}</duration>{rate}"
            f"<start>{start}</start><end>{end}</end><in>{cin}</in><out>{cout}</out>{src}{link}{extra}</clipitem>")


def _link(vid: str, aid: str, k: int) -> str:
    return (f"<link><linkclipref>{vid}</linkclipref><mediatype>video</mediatype><trackindex>1</trackindex><clipindex>{k}</clipindex></link>"
            f"<link><linkclipref>{aid}</linkclipref><mediatype>audio</mediatype><trackindex>1</trackindex><clipindex>{k}</clipindex></link>")


def _transition_item(name: str, rate: str, start: int, end: int) -> str:
    label = {
        "crossfade": "Cross Dissolve",
        "dip": "Dip to Color Dissolve",
        "flash": "Dip to Color Dissolve",
        "slide": "Slide",
        "swish": "Push",
        "whip": "Push",
    }.get(name, "Cross Dissolve")
    return (f"<transitionitem>{rate}<start>{start}</start><end>{end}</end><alignment>center</alignment>"
            f"<effect><name>{escape(label)}</name><effectid>{escape(label)}</effectid>"
            f"<effecttype>transition</effecttype><mediatype>video</mediatype></effect></transitionitem>")


_FREEZE_FILTER = (
    "<filter><effect><name>Speed</name><effectid>timeremap</effectid>"
    "<effecttype>motion</effecttype><mediatype>video</mediatype>"
    "<parameter><parameterid>speed</parameterid><value>0</value></parameter></effect></filter>"
)


def write_xml(path: Path, title: str, sources: list[Path], clips: list[Clip], script: list[str], fps: float,
              size: str, choices=(), music: Path | None = None) -> int:
    """Write the timeline; returns how many unused takes were laid on the
    tracks above for swapping."""
    base, ntsc = _rate(fps)
    rate = f"<rate><timebase>{base}</timebase><ntsc>{'TRUE' if ntsc else 'FALSE'}</ntsc></rate>"
    w, h = (int(x) for x in size.split("x"))
    src = _Sources(sources, rate)
    f = lambda t: int(round(t * fps))

    v1, a1, markers = [], [], []
    rec, first_at = 0, {}
    prev_len = 0
    for n, c in enumerate(clips, 1):
        length = max(1, f(c.end) - f(c.start))
        if n > 1 and c.transition and c.transition != "cut" and c.tdur > 0:
            ov = min(prev_len // 2, length // 2, max(1, f(c.tdur)))
            if ov > 0:
                rec = max(0, rec - ov)
                v1.append(_transition_item(c.transition, rate, rec, rec + ov))
        vid, aid = f"v1-{n}", f"a1-{n}"
        first_at.setdefault(c.line, rec)
        st = src.info[c.source]
        has_aud = bool(st.get("has_audio", True))
        sdur = f(float(st.get("duration") or 0.0))
        name = f"line {c.line + 1}: {sources[c.source].name}"
        a_idx = len(a1) + 1
        lnk = _link(vid, aid, a_idx) if has_aud else ""
        v1.append(_item(vid, name, src.ref(c.source, fps), rate, rec, rec + length, f(c.start), f(c.end), True, lnk, sdur))
        if has_aud:
            a1.append(_item(aid, name, src.ref(c.source, fps), rate, rec, rec + length, f(c.start), f(c.end), True, lnk, sdur))
        hold_f = f(c.hold)
        if hold_f > 0:
            cin_h = max(0, f(c.end) - 1)
            cout_h = max(cin_h + 1, f(c.end))
            v1.append(_item(f"{vid}-hold", f"{name} (hold)", src.ref(c.source, fps), rate,
                            rec + length, rec + length + hold_f, cin_h, cout_h, True, "", sdur, _FREEZE_FILTER))
        rec += length + hold_f
        prev_len = length + hold_f
    total = rec

    # Takes not used, on switched-off tracks above, starting where their line starts.
    alt_tracks: list[list[tuple[int, int, str, str]]] = []
    count = 0
    for ch in choices:
        if ch.take is None or ch.line not in first_at:
            continue
        others = sorted((t for t in ch.candidates if t is not ch.take and t.recall >= 0.5), key=lambda t: -t.score)[:2]
        for t in others:
            at, length = first_at[ch.line], f(t.end) - f(t.start)
            row = next((r for r in alt_tracks if all(at >= e or at + length <= s for s, e, _, _ in r)), None)
            if row is None:
                row = []
                alt_tracks.append(row)
            count += 1
            sdur = f(float(src.info[t.source].get("duration") or 0.0))
            name = f"line {ch.line + 1}, other take {t.index}: {sources[t.source].name}"
            row.append((at, at + length, f"alt-{count}", _item("{id}", name, src.ref(t.source, fps), rate, at, at + length,
                                                                f(t.start), f(t.end), False, "", sdur)))
        why = ch.reason[0].upper() + ch.reason[1:] if ch.reason else ""
        alts = ", ".join(f"take {t.index}" for t in others)
        markers.append(f"<marker><name>Line {ch.line + 1}: take {ch.take.index}</name><comment>{escape(why)}"
                       f"{escape('. Other takes on the tracks above (switched off): ' + alts) if alts else ''}</comment>"
                       f"<in>{first_at[ch.line]}</in><out>-1</out></marker>")

    def track(items: list[str], on: bool = True) -> str:
        return f"<track><enabled>{'TRUE' if on else 'FALSE'}</enabled>{''.join(items)}</track>"

    vtracks = [track(v1)] + [track([x.replace('"{id}"', f'"{cid}v"') for _, _, cid, x in sorted(r)], False) for r in alt_tracks]
    ref_only = lambda x: re.sub(r'<file id="(file-\d+)">.*?</file>', r'<file id="\1"/>', x)
    atracks = ([track(a1)] if a1 else []) + [
        track([ref_only(x.replace('"{id}"', f'"{cid}a"')) for _, _, cid, x in sorted(r)
               if any(src.info[s_i].get("has_audio", True) for s_i in range(len(sources)))], False)
        for r in alt_tracks
    ]
    if music and Path(music).exists():
        from .media import duration

        mlen = min(total, f(duration(music)))
        msrc = _Sources([Path(music)], rate)
        atracks.append(track([_item("music-1", f"music: {Path(music).name}", msrc.ref(0, fps).replace('"file-1"', '"file-music"'),
                                    rate, 0, mlen, 0, mlen, True)]))
    fmt = (f"<format><samplecharacteristics>{rate}<width>{w}</width><height>{h}</height>"
           f"<pixelaspectratio>square</pixelaspectratio></samplecharacteristics></format>")
    xml = (f'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE xmeml>\n<xmeml version="5"><sequence id="sequence-1">'
           f"<name>{escape(title)}</name><duration>{total}</duration>{rate}"
           f"<timecode>{rate}<string>01:00:00:00</string><frame>{3600 * base}</frame><displayformat>NDF</displayformat></timecode>"
           f"<media><video>{fmt}{''.join(vtracks)}</video><audio>{''.join(atracks)}</audio></media>"
           f"{''.join(markers)}</sequence></xmeml>\n")
    path.write_text(xml, encoding="utf-8")
    return count
