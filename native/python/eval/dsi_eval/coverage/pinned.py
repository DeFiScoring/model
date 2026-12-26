"""Starts code that reads pinned website modules.

Files come from Git objects at a locked commit and must match their digests. The child gets an empty environment and
Node's permission model: it can read only the listed paths, and it cannot write or start a process. That model does not
cover connections in Node 22, so a preloaded guard refuses those. The guard stops ordinary calls. It is not a boundary
against hostile code, which is why only digest-checked files run.

The website is JavaScript, so this one comparison needs Node. Nothing else in the package does. Without Node or without
a clone the answer is `unavailable`, and never a pass. The small programs that load the modules are TypeScript, in
`native/typescript/website/`. Node removes their types while it loads them, so nothing is compiled or installed.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ..core.canonical import sha256
from ..core.errors import ROOT, fail

LEGACY = ROOT / "evaluation" / "network-coverage"
PROGRAMS = ROOT / "native" / "typescript" / "website"
GUARD, JOBS = PROGRAMS / "no-network.mts", PROGRAMS / "jobs.mts"
_OBJECT = re.compile(r"[0-9a-f]{40}")
_CONFIG = ("-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "core.quotePath=false")
_SAFE_ENV = {
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_TERMINAL_PROMPT": "0",
    "GIT_OPTIONAL_LOCKS": "0",
    "GIT_NO_LAZY_FETCH": "1",
    "GIT_NO_REPLACE_OBJECTS": "1",
    "GIT_ALLOW_PROTOCOL": "",
    "LC_ALL": "C",
}


def load_lock(name: str) -> Any:
    return json.loads((LEGACY / name).read_bytes())


def why_unavailable(repo: str | Path | None) -> str | None:
    """Why the comparison with the website cannot run here, or None."""
    if not repo or not Path(repo).is_dir():
        return "website_clone_missing"
    if shutil.which("node") is None:
        return "node_missing"
    return None if shutil.which("git") else "git_missing"


def website(repo: str | Path | None) -> Path:
    why = why_unavailable(repo)
    if why or not repo:
        fail("unavailable", why or "website_clone_missing")
    return Path(repo)


def _git(repo: Path, args: Sequence[str], *, given: bytes = b"", ok: Sequence[int] = (0,)) -> subprocess.CompletedProcess[bytes]:
    """One Git plumbing command that only reads. It takes no user configuration, runs no hook and contacts no remote."""
    env = {**{k: os.environ[k] for k in ("PATH", "HOME") if k in os.environ}, **_SAFE_ENV}
    try:
        run = subprocess.run(["git", *_CONFIG, "-C", str(repo), *args], input=given, capture_output=True, env=env, check=False)
    except OSError:
        fail("unavailable", "git_unavailable")
    if run.returncode not in ok:
        fail("failed", "git_failed", args[0])
    return run


def resolve_commit(repo: Path, revision: Any) -> str:
    if not isinstance(revision, str) or not revision or revision.startswith("-"):
        fail("usage", "bad_revision")
    run = _git(repo, ["rev-parse", "--verify", "--quiet", "--end-of-options", f"{revision}^{{commit}}"], ok=(0, 1, 128))
    commit = run.stdout.decode("ascii", "replace").strip()
    if run.returncode or not _OBJECT.fullmatch(commit):
        fail("drift", "unknown_revision")
    return commit


def _tree(repo: Path, commit: str) -> dict[bytes, str]:
    found = {}
    for record in _git(repo, ["ls-tree", "-r", "-z", "--full-tree", commit]).stdout.split(b"\0"):
        if record:
            facts, _, path = record.partition(b"\t")
            found[path] = facts.split(b" ")[2].decode("ascii")
    return found


def _blob(repo: Path, oid: str) -> bytes:
    out = _git(repo, ["cat-file", "--batch"], given=f"{oid}\n".encode()).stdout
    head, _, body = out.partition(b"\n")
    facts = head.split(b" ")
    if len(facts) != 3 or facts[0] != oid.encode() or facts[1] != b"blob":
        fail("drift", "object_missing", oid)
    return body[: int(facts[2])]


@contextmanager
def pinned(repo: Path, commit: str, files: Mapping[str, str]) -> Iterator[Path]:
    """The locked files, {path: sha256}, in a temporary directory. A file that is absent or differs stops everything."""
    tree = _tree(repo, resolve_commit(repo, commit))
    if any(path.encode() not in tree for path in files):
        fail("drift", "file_missing")
    with tempfile.TemporaryDirectory(prefix="dsi-pinned-") as name:
        folder = Path(name).resolve()
        for path, wanted in files.items():
            target = (folder / path).resolve()
            if not target.is_relative_to(folder):
                fail("usage", "bad_lock_path")
            body = _blob(repo, tree[path.encode()])
            if sha256(body) != wanted:
                fail("drift", "digest_mismatch", path)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(body)
        yield folder


def run_limited(script: Path, args: Sequence[str] = (), *, read: Sequence[Path] = (), given: str = "", timeout: float = 120) -> Any:
    """Runs one adapter under the limits and reads its JSON. What it wrote to stderr is dropped: it can repeat input."""
    node = shutil.which("node")
    if node is None:
        fail("unavailable", "node_missing")
    if not script.is_file() or not GUARD.is_file():
        fail("unavailable", "adapter_missing")
    allowed = [f"--allow-fs-read={path}" for path in (GUARD, JOBS, script, *read)]
    argv = [node, "--permission", *allowed, "--no-warnings", "--import", str(GUARD), str(script), *args]
    try:
        run = subprocess.run(argv, input=given.encode(), capture_output=True, env={}, timeout=timeout, check=False)
        if run.returncode == 0:
            return json.loads(run.stdout)
    except (subprocess.TimeoutExpired, ValueError):
        pass
    fail("failed", "limited_process_failed")


def ask_website(repo: Path, commit: str, files: Mapping[str, str], program: str, jobs: Any, *args: str) -> Any:
    """The answers of one program of `native/typescript/website/`, run on the pinned files."""
    with pinned(repo, commit, files) as folder:
        text = json.dumps(jobs, ensure_ascii=False, separators=(",", ":"))
        return run_limited(PROGRAMS / program, [str(folder), *args], read=[folder], given=text)
