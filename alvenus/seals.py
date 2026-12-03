"""A seal on every file Venus downloads.

Each model file is fetched from one fixed version of its source and its SHA-256
fingerprint is compared with the one written here. A file that does not match
(changed at the source, swapped on the way, or cut short) is deleted and
refused, with a plain message. Nothing is loaded from a file that failed.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

HF = "https://huggingface.co/{repo}/resolve/{at}/{file}"

# source -> the fixed version ("at") and the fingerprint of every file taken from it
SEALS: dict[str, dict] = {
    "onnx-community/whisper-base.en": {
        "at": "51eefc0af78b103839eda9e7e4f4186acc6517fe",
        "files": {
            "onnx/encoder_model.onnx": "1cc86302d480b061452d348638064383ab41b6f3333ddd0e423532d14edaf535",
            "onnx/decoder_model.onnx": "381195952316e01d2cd5f3e51611e56959e660909a1f636de151af13166d23cc",
            "onnx/decoder_with_past_model.onnx": "308f41bf5ec752330c2ac46cc5e5dac39a8510d144f4a717cf1de568e90cb0ce",
            "vocab.json": "f6bd25a65e4e63ca31360e9fb11c7e4f9a391a78385d640acd814092dd6eee4f",
            "added_tokens.json": "560be47bea388757f8d4cc185c5d82067426cbb6361e38016dd90ddc01ab203a",
            "generation_config.json": "3479b1f44a07e41db799e22599222fee5816738036def94a39841cb9cdbb4120",
        },
    },
    "onnx-community/whisper-small.en": {
        "at": "482fb8ba081b6e906f92efe103622316b2a0cc69",
        "files": {
            "onnx/encoder_model.onnx": "695836adae236d456605813b548bdab33df8924587e2252d7eba01cdfeb015b3",
            "onnx/decoder_model.onnx": "bed700d3e64f9bbc7852b2ddf7d83c3a0faa1baf6e760c8cf387379a75c7048a",
            "onnx/decoder_with_past_model.onnx": "c0d217aeda9eb1999dc8027bcae039456669001ee08a13a5656172ccd8c95f02",
            "vocab.json": "f6bd25a65e4e63ca31360e9fb11c7e4f9a391a78385d640acd814092dd6eee4f",
            "added_tokens.json": "560be47bea388757f8d4cc185c5d82067426cbb6361e38016dd90ddc01ab203a",
            "generation_config.json": "5490747ca976d6b3765280a0697d66489020c2afa6e754244d9cd093e1639331",
        },
    },
    "Xenova/clip-vit-base-patch32": {
        "at": "6b7c523703ae26e39be4b03774966f8571c7f523",
        "files": {
            "onnx/text_model_quantized.onnx": "73baab855d406190da9faa498cfedf65f15cf309f4cc7385b7b032e6d08e5c3a",
            "onnx/vision_model_quantized.onnx": "583fd1110a514667812fee7d684952aaf82a99b959760c8d7dca7e0ab9839299",
            "tokenizer.json": "f7f3b7af117d467b58374797691a6438d3e6b9e9cef800dfd5dced7f697a90cd",
        },
    },
    "Xenova/modnet": {
        "at": "fa2fa546052fba4c08921230a26cc69a333fca12",
        "files": {"onnx/model.onnx": "07c308cf0fc7e6e8b2065a12ed7fc07e1de8febb7dc7839d7b7f15dd66584df9"},
    },
    "danielgatis/rembg": {  # a release file, not a Hugging Face repo
        "at": "v0.0.0",
        "url": "https://github.com/danielgatis/rembg/releases/download/{at}/{file}",
        "files": {"u2net.onnx": "8d10d2f3bb75ae3b6d527c77944fc5e7dcd94b29809d47a739a7a728a912b491"},
    },
}
MEMO = ".venus-seals.json"  # beside the files: which ones were already checked, so a big file is read once


class Broken(RuntimeError):
    """A downloaded file is not the file Venus expects."""


def url(repo: str, file: str) -> str:
    s = SEALS[repo]
    return s.get("url", HF).format(repo=repo, at=s["at"], file=file)


def fingerprint(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for part in iter(lambda: f.read(1 << 20), b""):
            h.update(part)
    return h.hexdigest()


def _memo(folder: Path) -> dict:
    try:
        d = json.loads((folder / MEMO).read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def _remember(dest: Path, seal: str) -> None:
    st = dest.stat()
    m = _memo(dest.parent)
    m[dest.name] = [seal, st.st_size, st.st_mtime_ns]
    try:
        (dest.parent / MEMO).write_text(json.dumps(m, indent=1), encoding="utf-8")
    except OSError:
        pass  # a folder that can't be written to: the file is simply checked again next time


def sound(dest: Path, repo: str, file: str) -> bool:
    """Is the file already on this computer the sealed one? Read in full once, then remembered
    by its size and time, so a changed file is always read again."""
    if not dest.exists() or dest.stat().st_size == 0:
        return False
    seal = SEALS[repo]["files"][file]
    st = dest.stat()
    if _memo(dest.parent).get(dest.name) == [seal, st.st_size, st.st_mtime_ns]:
        return True
    if fingerprint(dest) != seal:
        return False
    _remember(dest, seal)
    return True


def get(repo: str, file: str, dest: Path, say: str | None = None) -> Path:
    """Make sure `dest` is the sealed file: keep it when it is, else download it and check it."""
    import urllib.request

    if sound(dest, repo, file):
        return dest
    if dest.exists() and dest.stat().st_size > 0:
        print(f"{dest.name} on this computer is not the file Venus expects; downloading it again")
    dest.parent.mkdir(parents=True, exist_ok=True)
    print(say or f"downloading {dest.name} (once)")
    tmp = dest.with_name(dest.name + ".part")
    try:
        urllib.request.urlretrieve(url(repo, file), tmp)  # nosec B310 (https only, fixed sources above)
        got = fingerprint(tmp)
        if got != SEALS[repo]["files"][file]:
            raise Broken(
                f"The download of {dest.name} is not the file Venus expects, so it was deleted and nothing was used. "
                "It may have been cut short or changed on the way. Try again; if it happens again, tell us: "
                f"creative@anamorphlabs.com (expected {SEALS[repo]['files'][file][:12]}, got {got[:12]}).")
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    os.replace(tmp, dest)
    _remember(dest, SEALS[repo]["files"][file])
    return dest


def tree(tar_path: Path) -> str:
    """The fingerprint of the code inside a .tar or .tar.gz: every file's path, whether it can be
    run, and its contents, in name order. The folder the archive wraps everything in is left out,
    and so is how it was packed, so the same code always gives the same fingerprint."""
    import tarfile

    rows = []
    with tarfile.open(tar_path) as t:
        for m in t:
            if not m.isfile():
                if m.isdir() or m.type in (tarfile.XGLTYPE, tarfile.XHDTYPE):
                    continue
                raise Broken(f"the download holds something that is not a plain file: {m.name}")
            name = m.name.split("/", 1)[1] if "/" in m.name else ""
            if not name:
                raise Broken(f"the download has a file outside its folder: {m.name}")
            h = hashlib.sha256()
            f = t.extractfile(m)
            for part in iter(lambda: f.read(1 << 20), b""):  # type: ignore[union-attr]
                h.update(part)
            rows.append(f"{name}\0{'x' if m.mode & 0o100 else '-'}\0{h.hexdigest()}\n")
    return hashlib.sha256("".join(sorted(rows)).encode("utf-8")).hexdigest()
