#!/usr/bin/env python3
"""Seal a release: write its fixed copy of the code and that code's fingerprint into RELEASES.json.

    python3 tools/seal_release.py            seal the code as it is committed now (HEAD)
    python3 tools/seal_release.py COMMIT     seal that commit

The version is read from alvenus/__init__.py in that commit. Commit RELEASES.json afterwards
(a later commit: a release cannot hold its own fingerprint) and push it; from then on
`alvenus update` offers that release, and installs it only when the download matches.
"""

from __future__ import annotations

import json
import re
import subprocess  # nosec B404
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from alvenus import seals  # noqa: E402


def git(*a: str) -> bytes:
    return subprocess.run(["git", "-C", str(ROOT), *a], check=True, capture_output=True).stdout  # nosec B603 B607


def main() -> None:
    commit = git("rev-parse", (sys.argv[1] if len(sys.argv) > 1 else "HEAD") + "^{commit}").decode().strip()
    m = re.search(r'__version__\s*=\s*"([^"]+)"', git("show", f"{commit}:alvenus/__init__.py").decode())
    if not m:
        raise SystemExit("no __version__ in alvenus/__init__.py at that commit")
    version = m.group(1)
    with tempfile.TemporaryDirectory() as t:
        tar = Path(t) / "v.tar"
        tar.write_bytes(git("archive", "--format=tar", "--prefix=Venus/", commit))
        seal = seals.tree(tar)
    p = ROOT / "RELEASES.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    old = d["releases"].get(version)
    if old and old != {"commit": commit, "sha256": seal}:
        raise SystemExit(f"Venus {version} is already sealed as {old['commit'][:7]}. A released version never changes: "
                         "bump the version for new code.")
    d["releases"][version] = {"commit": commit, "sha256": seal}
    p.write_text(json.dumps(d, indent=1) + "\n", encoding="utf-8")
    print(f"Venus {version} sealed: commit {commit[:7]}, fingerprint {seal[:12]}... Now commit and push RELEASES.json.")


if __name__ == "__main__":
    main()
