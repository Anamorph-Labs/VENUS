import json
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from alvenus import handoff, media, montage, nle, timeline
from alvenus.cut import Clip


def _solid_mp4(path: Path, seconds: float = 1.0, color: str = "#224466", size: str = "320x180", fps: float = 10.0, audio: bool = True) -> None:
    cmd = ["ffmpeg", "-y", "-f", "lavfi", "-i", f"color={color}:s={size}:r={fps}:d={seconds}"]
    if audio:
        cmd += ["-f", "lavfi", "-i", f"anullsrc=r=44100:cl=stereo:d={seconds}", "-shortest"]
    cmd += ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
    if audio:
        cmd += ["-c:a", "aac"]
    cmd.append(str(path))
    media.run(cmd)


def _tone_wav(path: Path, seconds: float = 1.5, freq: int = 440) -> None:
    media.run([
        "ffmpeg", "-y", "-f", "lavfi", "-i", f"sine=frequency={freq}:sample_rate=48000:duration={seconds}",
        "-ac", "2", "-c:a", "pcm_s16le", str(path),
    ])


class LegacyTimelineBugFixTests(unittest.TestCase):
    def test_handoff_xml_video_only_transitions_and_holds(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            vonly = tdir / "silent.mp4"
            va = tdir / "talk.mp4"
            _solid_mp4(vonly, seconds=2.0, audio=False)
            _solid_mp4(va, seconds=2.0, audio=True)

            clips = [
                Clip(source=0, start=0.0, end=1.0, line=0, hold=0.5),
                Clip(source=1, start=0.0, end=1.0, line=1, transition="crossfade", tdur=0.2),
            ]
            out_xml = tdir / "fixed.xml"
            handoff.write_xml(out_xml, "TestCut", [vonly, va], clips, ["first line", "second line"], 10.0, "320x180")
            root = ET.parse(out_xml).getroot()

            # file-1 (video-only) should have video and NO bogus audio descriptor.
            files = {f.get("id"): f for f in root.iter("file") if f.find("pathurl") is not None}
            self.assertIsNotNone(files["file-1"].find("media/video"))
            self.assertIsNone(files["file-1"].find("media/audio"))
            self.assertIsNotNone(files["file-2"].find("media/audio"))

            v_track = root.find("sequence/media/video/track")
            clipitems = v_track.findall("clipitem")
            transitems = v_track.findall("transitionitem")
            self.assertEqual(len(transitems), 1)
            # clip 1 [0..10], freeze hold [10..15], overlap 2 frames -> clip 2 starts at 13.
            self.assertEqual([c.get("id") for c in clipitems], ["v1-1", "v1-1-hold", "v1-2"])
            self.assertEqual(clipitems[1].findtext("start"), "10")
            self.assertEqual(clipitems[1].findtext("end"), "15")
            self.assertEqual(clipitems[2].findtext("start"), "13")

            a_track = root.find("sequence/media/audio/track")
            # Only clip 2 has an audio stream.
            self.assertEqual([c.get("id") for c in a_track.findall("clipitem")], ["a1-2"])

    def test_edl_hold_freeze_and_dissolve(self):
        with tempfile.TemporaryDirectory() as tmp:
            edl_path = Path(tmp) / "cut.edl"
            clips = [
                Clip(source=0, start=1.0, end=3.0, line=0, hold=0.5),
                Clip(source=1, start=0.0, end=2.0, line=1, transition="crossfade", tdur=0.2),
            ]
            timeline.write_edl(edl_path, "EDLTest", [Path("a.mp4"), Path("b.mp4")], clips, ["one", "two"], 30.0)
            txt = edl_path.read_text(encoding="utf-8")
            # Body clip 001 matches 2s source & 2s record (01:00:00:00 -> 01:00:02:00).
            self.assertIn("001  AX1      AA/V  C        00:00:01:00 00:00:03:00 01:00:00:00 01:00:02:00", txt)
            # Separate hold event with M2 000.0 speed ramp.
            self.assertIn("M2   AX1      000.0", txt)
            self.assertIn("HOLD FREEZE: 0.50s", txt)
            # Dissolve transition on event 003 overlaps by 006 frames -> starts at 01:00:02:09.
            self.assertIn("003  AX2      AA/V  D    006 00:00:00:00 00:00:02:00 01:00:02:09 01:00:04:09", txt)


class NLEExportTests(unittest.TestCase):
    def test_all_timeline_formats_and_stems(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            clip_a = tdir / "a.mp4"
            clip_b = tdir / "b.mp4"
            song = tdir / "song.wav"
            _solid_mp4(clip_a, seconds=1.5, color="#335577", size="320x180", fps=10.0, audio=True)
            _solid_mp4(clip_b, seconds=1.5, color="#775533", size="320x180", fps=10.0, audio=True)
            _tone_wav(song, seconds=2.5, freq=220)

            ass = tdir / "subs.ass"
            ass.write_text(
                "[Script Info]\nScriptType: v4.00+\nPlayResX: 320\nPlayResY: 180\n\n"
                "[V4+ Styles]\n"
                "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
                "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
                "Alignment, MarginL, MarginR, MarginV, Encoding\n"
                "Style: Default,Sans,28,&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,1,0,0,0,100,100,0,0,1,2,0,2,10,10,16,1\n\n"
                "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                "Dialogue: 0,0:00:00.10,0:00:01.00,Default,,0,0,0,,TITLE OVERLAY\n",
                encoding="utf-8",
            )

            out_video = tdir / "final.mp4"
            stems_d = nle.stems_dir_for(out_video)
            self.assertEqual(stems_d, tdir / "final.stems")
            stems = nle.export_stems(
                out_video, "320x180", 10.0, 1.5,
                voice_src=clip_a, music_wav=song, sfx_wav=None, ass_path=ass, stems_dir=stems_d,
            )
            for key in ("voice", "music", "sfx", "overlays"):
                self.assertTrue(stems[key].exists(), f"missing stem {key}")
                st = media.probe_streams(stems[key])
                self.assertGreater(st["duration"], 1.0)
                if key == "overlays":
                    self.assertTrue(st["has_video"])
                    self.assertFalse(st["has_audio"])
                else:
                    self.assertTrue(st["has_audio"])

            clips = [
                Clip(source=0, start=0.0, end=0.8, line=0, hold=0.2),
                Clip(source=1, start=0.0, end=0.7, line=1, transition="crossfade", tdur=0.2),
            ]
            tl_cut = nle.from_cut("CutProject", [clip_a, clip_b], clips, ["Hello", "World"], 10.0, "320x180", music=song, stems_dir=stems_d)
            written = nle.export_timeline(tl_cut, out_video, "all")
            self.assertEqual({p.suffix for p in written}, {".otio", ".fcpxml", ".xml", ".edl"})

            otio = json.loads((tdir / "final.otio").read_text(encoding="utf-8"))
            self.assertEqual(otio["OTIO_SCHEMA"], "Timeline.1")
            track_names = [t["name"] for t in otio["tracks"]["children"]]
            self.assertIn("V1", track_names)
            self.assertIn("V-Overlays", track_names)
            self.assertIn("Voice", track_names)
            self.assertIn("Music", track_names)
            self.assertIn("SFX", track_names)
            self.assertEqual(len(otio["tracks"]["markers"]), 2)

            fcpxml_root = ET.parse(tdir / "final.fcpxml").getroot()
            self.assertEqual(fcpxml_root.tag, "fcpxml")
            self.assertIsNotNone(fcpxml_root.find(".//spine"))
            self.assertGreaterEqual(len(fcpxml_root.findall(".//marker")), 2)

            xml_root = ET.parse(tdir / "final.xml").getroot()
            self.assertEqual(xml_root.tag, "xmeml")
            self.assertGreaterEqual(len(xml_root.findall("sequence/media/video/track")), 2)
            self.assertGreaterEqual(len(xml_root.findall("sequence/media/audio/track")), 3)

            # Verify from_montage and from_make builders also export cleanly.
            shots = [montage.Shot(clip=clip_a, start=0.0, length=0.6, why="open"), montage.Shot(clip=clip_b, start=0.0, length=0.6, why="drop")]
            tl_mon = nle.from_montage("MonProject", shots, song, 10.0, "320x180", stems_dir=stems_d)
            self.assertAlmostEqual(tl_mon.total_duration, 1.2, places=3)
            nle.write_otio(tl_mon, tdir / "mon.otio")
            self.assertTrue((tdir / "mon.otio").exists())

            sb = {"music": str(song), "scenes": [{"type": "clip", "file": str(clip_a), "text": "One"}, {"type": "text", "text": "Two"}]}
            tl_mk = nle.from_make("MakeProject", sb, {0: (0.0, 0.7), 1: (0.7, 1.5)}, 10.0, "320x180", stems_dir=stems_d)
            nle.write_fcpxml(tl_mk, tdir / "make.fcpxml")
            self.assertEqual(ET.parse(tdir / "make.fcpxml").getroot().tag, "fcpxml")


if __name__ == "__main__":
    unittest.main()
