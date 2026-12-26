"""Runs the tests of a repair case against a set of files, one Node process per test.

The repair cases are small JavaScript programs. They are task data, so their tests need Node. Without a usable
Node nothing ran, and the status is `unavailable`: that says nothing about the submitted files.

This is NOT a sandbox. The Node permission flag limits file access and child processes but not the network, and
the tested code shares a process with its test. It is only for code that is already trusted: the suite's own files
and reference patches. Anything a model wrote needs a qualified isolated runner (#114), which callers pass in.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile
import threading
import uuid
from collections.abc import Mapping
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache
from pathlib import Path
from typing import IO, Any, Literal, TypedDict

from ..core.canonical import well_joined
from .values import in_order, units

_SAFE_PATH = re.compile(r"(?!.*(?:^|/)\.{1,2}(?:/|\Z))[A-Za-z0-9_][A-Za-z0-9_./-]*\.mjs")
_ERROR_LINE = re.compile("^\\w*(?:Error|error)\\b[^\\n\\r\u2028\u2029]*", re.ASCII | re.MULTILINE)
_MAX_FILE = 100_000
_MAX_OUT, _MAX_ERR = 100_000, 10_000


class RepairResult(TypedDict):
    """`regressed` and `resolved` are None, and so is each test, when nothing ran."""

    status: Literal["run", "unavailable"]
    f2p: dict[str, bool | None]
    p2p: dict[str, bool | None]
    failures: list[str]
    regressed: bool | None
    resolved: bool | None


def file_map_problems(case_files: Mapping[str, str], files: Any) -> list[str]:
    """Problems of a submitted file map: only existing case files, as plain text."""
    if not isinstance(files, Mapping) or not files:
        return ["files_missing"]
    found = []
    for path, content in files.items():
        if not isinstance(path, str) or not _SAFE_PATH.fullmatch(path) or path not in case_files:
            found.append(f"file_not_in_case:{path}")
        if not isinstance(content, str) or units(content) > _MAX_FILE:
            found.append(f"file_invalid:{path}")
    return found


@lru_cache(maxsize=4)
def _supports_permission(node: str) -> bool:
    try:
        probe = subprocess.run([node, "--permission", "-e", ""], capture_output=True, stdin=subprocess.DEVNULL, env={"TZ": "UTC"}, timeout=30, check=False)
    except (OSError, subprocess.SubprocessError):
        return False
    return probe.returncode == 0


def node_path() -> str | None:
    """A Node that knows the permission flag, or None. An older Node would fail every test for a wrong reason."""
    node = shutil.which("node")
    return node if node and _supports_permission(node) else None


def _utf8(content: str) -> bytes:
    """A lone surrogate becomes U+FFFD. Python would refuse to write it, and an answer may hold one."""
    return well_joined(content).encode("utf-16-le", "surrogatepass").decode("utf-16-le", "replace").encode()


def _drain(pipe: IO[bytes], limit: int, kept: list[bytes]) -> None:
    """Keeps the first part of a stream and reads the rest, so that endless output neither blocks nor fills memory."""
    size = 0
    while chunk := pipe.read1(65_536):  # type: ignore[attr-defined]
        if size < limit:
            kept.append(chunk)
            size += len(chunk)


def _run_one(node: str, folder: Path, imports: str, body: str, timeout_s: float) -> tuple[bool, str]:
    """Runs one test. A pass needs exit code 0 and the closing mark, so an early exit is not a pass."""
    mark = str(uuid.uuid4())
    entry = folder / f"t-{mark}.mjs"
    entry.write_bytes(_utf8(f'import assert from "node:assert/strict";\n{imports}\n{body}\nprocess.stdout.write("{mark}");\n'))
    argv = [node, "--permission", f"--allow-fs-read={folder}/*", "--no-warnings", str(entry)]
    out: list[bytes] = []
    err: list[bytes] = []
    with subprocess.Popen(argv, cwd=folder, env={"TZ": "UTC"}, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE) as child:
        assert child.stdout is not None and child.stderr is not None  # noqa: S101
        readers = [threading.Thread(target=_drain, args=args) for args in ((child.stdout, _MAX_OUT, out), (child.stderr, _MAX_ERR, err))]
        for reader in readers:
            reader.start()
        timed_out = False
        try:
            child.wait(timeout_s)
        except subprocess.TimeoutExpired:
            timed_out = True
            child.kill()
        for reader in readers:
            reader.join()
    if not timed_out and child.returncode == 0 and b"".join(out).endswith(mark.encode()):
        return True, ""
    line = _ERROR_LINE.search(b"".join(err).decode("utf-8", "replace")) if child.returncode != 0 else None
    return False, (" (timeout)" if timed_out else "") + (f" {line[0][:200]}" if line else "")


def run_trusted_repair(spec: Mapping[str, Any], files: Mapping[str, str], *, timeout_s: float = 10) -> RepairResult:
    """`spec` holds files, imports, f2p and p2p. `files` replaces files of the case."""
    if not spec.get("f2p") or spec.get("p2p") is None:
        raise TypeError("a repair case needs at least one fail-to-pass test")
    merged = {**spec["files"], **files}
    if not all(_SAFE_PATH.fullmatch(path) for path in merged):
        raise ValueError("unsafe path")
    result: RepairResult = {"status": "unavailable", "f2p": dict.fromkeys(spec["f2p"]), "p2p": dict.fromkeys(spec["p2p"]), "failures": [], "regressed": None, "resolved": None}
    node = node_path()
    if node is None:
        return result
    jobs = [(group, name, body) for group in ("f2p", "p2p") for name, body in spec[group].items()]
    with tempfile.TemporaryDirectory(prefix="dsi-repair-") as made:
        folder = Path(made).resolve()
        for path, content in merged.items():
            (folder / path).parent.mkdir(parents=True, exist_ok=True)
            (folder / path).write_bytes(_utf8(content))
        with ThreadPoolExecutor(min(len(jobs), max(2, os.cpu_count() or 1))) as pool:
            outcomes = list(pool.map(lambda job: _run_one(node, folder, spec["imports"], job[2], timeout_s), jobs))
    f2p = {name: passed for (group, name, _), (passed, _) in zip(jobs, outcomes, strict=True) if group == "f2p"}
    p2p = {name: passed for (group, name, _), (passed, _) in zip(jobs, outcomes, strict=True) if group == "p2p"}
    result["status"] = "run"
    result["f2p"], result["p2p"] = {**f2p}, {**p2p}
    result["failures"] = in_order(f"{group}:{name}{why}" for (group, name, _), (passed, why) in zip(jobs, outcomes, strict=True) if not passed)
    result["regressed"] = not all(p2p.values())
    result["resolved"] = all(p2p.values()) and all(f2p.values())
    return result
