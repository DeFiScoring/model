"""Pinned files of a local website clone, read from its Git objects.

Nothing is copied into this repository, and what the clone has checked out does not matter. This module runs no
website code. A caller that wants to run it passes its own runner, and without one the answer is `unavailable`.
"""

from __future__ import annotations

import io
import re
import subprocess
import tarfile
import tempfile
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ..core.canonical import sha256
from ..core.errors import DsiError, fail

LONGEST = 1 << 28  # bytes of one Git answer
_COMMIT = re.compile(r"[0-9a-f]{40}")


def _git(repo: Path, args: Sequence[str]) -> bytes:
    try:
        run = subprocess.run(["git", "-C", str(repo), *args], capture_output=True, timeout=120, check=False)  # noqa: S603, S607
    except (OSError, ValueError, subprocess.TimeoutExpired):
        fail("refused", "commit_not_readable")
    if run.returncode != 0 or len(run.stdout) > LONGEST:
        fail("refused", "commit_not_readable")
    return run.stdout


def file_digests(repo: Path, commit: str, files: Sequence[str]) -> dict[str, str]:
    if not isinstance(commit, str) or not _COMMIT.fullmatch(commit):
        fail("refused", "commit_not_full")
    return {f: sha256(_git(repo, ["show", f"{commit}:{f}"])) for f in files}


@contextmanager
def tree(repo: Path, commit: str) -> Iterator[Path]:
    """The worker folder of one commit in a temporary folder, which is removed afterwards."""
    if not _COMMIT.fullmatch(commit):
        fail("refused", "commit_not_full")
    packed = _git(repo, ["archive", commit, "worker", "package.json"])
    with tempfile.TemporaryDirectory(prefix="dsi-website-") as folder:
        root = Path(folder).resolve()
        with tarfile.open(fileobj=io.BytesIO(packed)) as archive:
            archive.extractall(root, filter="data")  # refuses links and names that leave the folder
        yield root


def refusal(e: DsiError) -> dict[str, Any]:
    return {"status": e.kind, "reason": e.code}
