"""Read-only access to one repository's object database.

It never checks out a tree, runs a hook, reads user Git configuration, or contacts a remote.
"""

from __future__ import annotations

import os
import re
import subprocess
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from .canonical import u16
from .errors import DsiError, fail

_HEX40 = re.compile(r"[0-9a-f]{40}")
_SAFE_ENV = {
    "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0", "GIT_OPTIONAL_LOCKS": "0",
    "GIT_NO_LAZY_FETCH": "1", "GIT_NO_REPLACE_OBJECTS": "1", "GIT_ALLOW_PROTOCOL": "", "LC_ALL": "C",
}
_SAFE_CONFIG = ["-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "core.quotePath=false"]


def git_read(repo: str | Path, args: Sequence[str], *, stdin: bytes | None = None, ok: Sequence[int] = (0,)) -> tuple[int, bytes]:
    """Runs one Git plumbing command. Only PATH and HOME pass through from the caller's environment."""
    env = {**{k: os.environ[k] for k in ("PATH", "HOME") if k in os.environ}, **_SAFE_ENV}
    try:
        r = subprocess.run(["git", *_SAFE_CONFIG, "-C", str(repo), *args], input=stdin, capture_output=True, env=env, check=False)
    except (OSError, ValueError) as e:
        raise DsiError("unavailable", "git_unavailable") from e
    if r.returncode not in ok:
        raise DsiError("failed", "git_failed", f"{args[0]} exited {r.returncode}")
    return r.returncode, r.stdout


def resolve_commit(repo: str | Path, rev: object) -> str:
    if not isinstance(rev, str) or rev == "" or rev.startswith("-") or "\0" in rev:
        fail("usage", "bad_revision")
    status, out = git_read(repo, ["rev-parse", "--verify", "--quiet", "--end-of-options", f"{rev}^{{commit}}"], ok=(0, 1, 128))
    sha = out.decode("utf-8", "replace").strip()
    if status != 0 or not _HEX40.fullmatch(sha):
        fail("drift", "unknown_revision")
    return sha


@dataclass(frozen=True, slots=True)
class TreeEntry:
    path: str
    mode: str
    type: str
    oid: str
    bytes: int | None
    valid_path: bool


def commit_time(repo: str | Path, commit: str) -> int:
    """When the commit was made, in milliseconds."""
    return int(git_read(repo, ["show", "-s", "--format=%ct", resolve_commit(repo, commit)])[1]) * 1000


def list_tree(repo: str | Path, commit: str) -> list[TreeEntry]:
    """Every entry of a commit's tree, sorted by path. Paths that are not valid UTF-8 are reported, not guessed."""
    entries = []
    for rec in git_read(repo, ["ls-tree", "-r", "-z", "--long", "--full-tree", commit])[1].split(b"\0")[:-1]:
        head, _, raw = rec.partition(b"\t")
        mode, kind, oid, size = head.decode("latin-1").split()
        try:
            path, valid = raw.decode("utf-8"), True
        except UnicodeDecodeError:
            path, valid = raw.decode("latin-1"), False
        entries.append(TreeEntry(path, mode, kind, oid, None if size == "-" else int(size), valid))
    return sorted(entries, key=lambda e: u16(e.path))


def read_blobs(repo: str | Path, oids: Iterable[str]) -> dict[str, bytes]:
    """Reads many blobs in one process. A missing object is an error, never a silent gap."""
    want = list(dict.fromkeys(oids))
    if not want:
        return {}
    if not all(isinstance(o, str) and _HEX40.fullmatch(o) for o in want):
        fail("usage", "bad_object_id")
    out = git_read(repo, ["cat-file", "--batch"], stdin=("\n".join(want) + "\n").encode())[1]
    blobs, at = {}, 0
    for oid in want:
        nl = out.index(b"\n", at)
        head = out[at:nl].decode("latin-1").split(" ")
        if head[0] != oid or head[1] != "blob":
            fail("drift", "object_missing", oid)
        end = nl + 1 + int(head[2])
        blobs[oid] = out[nl + 1 : end]
        at = end + 1
    return blobs


def is_ancestor(repo: str | Path, ancestor: str, descendant: str) -> bool:
    return git_read(repo, ["merge-base", "--is-ancestor", ancestor, descendant], ok=(0, 1))[0] == 0


def merge_base(repo: str | Path, a: str, b: str) -> str | None:
    status, out = git_read(repo, ["merge-base", a, b], ok=(0, 1))
    return out.decode("latin-1").strip() if status == 0 else None


def changed_paths(repo: str | Path, old: str, new: str) -> list[tuple[str, str]]:
    """(status, path) between two commits. Renames are off: a rename is a delete and an add."""
    args = ["diff-tree", "-r", "-z", "--no-renames", "--name-status", old, new]
    f = git_read(repo, args)[1].decode("utf-8", "replace").split("\0")
    return sorted(((f[i][0], f[i + 1]) for i in range(0, len(f) - 1, 2)), key=lambda c: u16(c[1]))
