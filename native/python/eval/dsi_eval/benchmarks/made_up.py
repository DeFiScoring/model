"""Made-up Git repositories for the benches. Author and time are fixed, so equal files always give the same commit."""

from __future__ import annotations

import os
import subprocess
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory

_WHEN = "2026-01-01T00:00:00Z"
_WHO = {"NAME": "S", "EMAIL": "s@example.invalid", "DATE": _WHEN}


class Lcg:
    """The generator of the old benches: the same seed gives the same numbers."""

    def __init__(self, seed: int) -> None:
        self.state = seed

    def next(self) -> int:
        self.state = (self.state * 1103515245 + 12345) & 0x7FFFFFFF
        return self.state

    def below(self, n: int) -> int:
        return self.next() % n

    def chance(self) -> float:
        return self.next() / 0x80000000


@dataclass(frozen=True)
class Workspace:
    """A clone with one commit, and a folder for what the tested program stores. Its evaluation exclusion list is empty."""

    clone: Path
    home: Path
    revision: str


def _git(folder: Path, *args: str) -> str:
    people = {f"GIT_{role}_{k}": v for role in ("AUTHOR", "COMMITTER") for k, v in _WHO.items()}
    env = {"PATH": os.environ.get("PATH", ""), "HOME": "/nonexistent", "GIT_CONFIG_NOSYSTEM": "1", **people}
    return subprocess.run(["git", "-C", str(folder), *args], env=env, capture_output=True, text=True, check=True).stdout.strip()


@contextmanager
def workspace(files: Mapping[str, str]) -> Iterator[Workspace]:
    with TemporaryDirectory(prefix="dsi-bench-") as root:
        clone, home = Path(root, "repo"), Path(root, "home")
        clone.mkdir()
        (home / "research").mkdir(parents=True)
        (home / "research" / "exclusion.v1.json").write_text('{"version":"bench","ids":[],"digests":[],"families":[]}', "utf-8")
        _git(clone, "init", "-q", "-b", "main")
        for name, text in files.items():
            file = clone / name
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(text.encode())
        _git(clone, "add", "-A")
        _git(clone, "commit", "-q", "-m", "made up")
        yield Workspace(clone, home, _git(clone, "rev-parse", "HEAD"))
