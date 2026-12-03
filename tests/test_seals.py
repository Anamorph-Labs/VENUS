import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from alvenus import asr, cutout, footage, seals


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


if __name__ == "__main__":
    unittest.main()
