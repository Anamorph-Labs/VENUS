import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from alvenus import asr, cutout, footage, seals
from alvenus import update as up


def fake(repo, file, body):
    return mock.patch.dict(seals.SEALS, {repo: {"at": "0" * 40, "files": {file: hashlib.sha256(body).hexdigest()}}})


def serve(body):
    def put(url, tmp):
        Path(tmp).write_bytes(body)
    return mock.patch("urllib.request.urlretrieve", side_effect=put)


class Seals(unittest.TestCase):
    def test_every_download_has_a_seal_and_a_fixed_version(self):
        wanted = [(asr.MODELS[n], f) for n in asr.MODELS for f in asr.MODEL_FILES + [asr.FAST_DECODER]]
        wanted += [(footage.REPO, f) for f in footage.FILES]
        wanted += [(m[0], m[1]) for m in cutout.MODELS.values()]
        for repo, f in wanted:
            self.assertRegex(seals.SEALS[repo]["files"][f], r"^[0-9a-f]{64}$", f"{repo} {f}")
            u = seals.url(repo, f)
            self.assertTrue(u.startswith("https://"), u)
            self.assertNotIn("/main/", u)
            self.assertIn(seals.SEALS[repo]["at"], u)

    def test_the_right_file_is_kept(self):
        with tempfile.TemporaryDirectory() as t, fake("r/x", "a.bin", b"good"), serve(b"good") as net:
            dest = Path(t) / "a.bin"
            seals.get("r/x", "a.bin", dest)
            self.assertEqual(dest.read_bytes(), b"good")
            seals.get("r/x", "a.bin", dest)  # already here and sound: not fetched again
            self.assertEqual(net.call_count, 1)

    def test_a_changed_download_is_deleted_and_refused(self):
        with tempfile.TemporaryDirectory() as t, fake("r/x", "a.bin", b"good"), serve(b"evil"):
            dest = Path(t) / "a.bin"
            with self.assertRaises(seals.Broken):
                seals.get("r/x", "a.bin", dest)
            self.assertEqual([p.name for p in Path(t).iterdir()], [])

    def test_a_file_changed_on_the_computer_is_fetched_again(self):
        with tempfile.TemporaryDirectory() as t, fake("r/x", "a.bin", b"good"), serve(b"good") as net:
            dest = Path(t) / "a.bin"
            seals.get("r/x", "a.bin", dest)
            dest.write_bytes(b"evil!")
            self.assertFalse(seals.sound(dest, "r/x", "a.bin"))
            seals.get("r/x", "a.bin", dest)
            self.assertEqual(dest.read_bytes(), b"good")
            self.assertEqual(net.call_count, 2)

    def test_whisper_refuses_a_changed_model_file(self):
        with tempfile.TemporaryDirectory() as t:
            for f in asr.MODEL_FILES:
                (Path(t) / Path(f).name).write_bytes(b"not the model")
            with self.assertRaises(seals.Broken):
                asr.Whisper(t, name="base.en")


class SealedUpdates(unittest.TestCase):
    def code(self, t, version="9.9.9", extra=b""):
        import io
        import tarfile
        tar = Path(t) / f"v{len(extra)}.tar.gz"
        with tarfile.open(tar, "w:gz") as z:
            for name, body in (("Venus-abc/pyproject.toml", b"[project]\n"),
                               ("Venus-abc/alvenus/__init__.py", f'__version__ = "{version}"\n'.encode() + extra)):
                i = tarfile.TarInfo(name)
                i.size = len(body)
                z.addfile(i, io.BytesIO(body))
        return tar

    def net(self, releases, tar=None, notes="## 9.9.9 (1 Jan 2027)\n- new\n## 9.9.8 (1 Dec 2026)\n- old\n"):
        import json

        def fetch(url, timeout=8.0):
            if url == up.RELEASES_URL:
                return json.dumps({"releases": releases}).encode()
            if url == up.NOTES_URL:
                return notes.encode()
            self.assertIn("c" * 40, url)
            return tar.read_bytes()
        return mock.patch.object(up, "_fetch", side_effect=fetch)

    def test_the_fingerprint_ignores_packing_but_not_one_changed_byte(self):
        with tempfile.TemporaryDirectory() as t:
            a, b = self.code(t), self.code(t, extra=b"#")
            self.assertRegex(seals.tree(a), r"^[0-9a-f]{64}$")
            self.assertNotEqual(seals.tree(a), seals.tree(b))

    def test_only_a_sealed_release_is_offered(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.dict("os.environ", {"VENUS_HOME": t}):
            with self.net({}):  # a version in the notes with no seal is not released yet
                self.assertFalse(up.check()["update"])
            with self.net({"9.9.8": {"commit": "c" * 40, "sha256": "0" * 64}}):
                r = up.check()
                self.assertTrue(r["update"])
                self.assertEqual(r["latest"], "9.9.8")
            with self.net({"9.9.9": {"commit": "main", "sha256": "0" * 64}}):  # not one fixed copy: dropped
                self.assertFalse(up.check()["update"])

    def test_a_release_that_matches_is_unpacked_and_one_that_does_not_is_refused(self):
        with tempfile.TemporaryDirectory() as t:
            good, bad = self.code(t), self.code(t, extra=b"import evil\n")
            rel = {"9.9.9": {"commit": "c" * 40, "sha256": seals.tree(good)}}
            for w in "abc":
                (Path(t) / w).mkdir()
            with self.net(rel, good):
                src = up.get_source(None, Path(t) / "a")
                self.assertTrue((src / "pyproject.toml").exists())
            with self.net(rel, bad), self.assertRaises(ValueError):
                up.get_source(None, Path(t) / "b")
            self.assertFalse((Path(t) / "b" / "src").exists())
            with self.net({}), self.assertRaises(ValueError):
                up.get_source(None, Path(t) / "c")

    def test_the_releases_list_in_the_repository_is_well_formed(self):
        import json
        root = Path(__file__).resolve().parent.parent
        d = json.loads((root / "RELEASES.json").read_text())
        self.assertEqual(up.read_releases(json.dumps(d)), d["releases"])


if __name__ == "__main__":
    unittest.main()
