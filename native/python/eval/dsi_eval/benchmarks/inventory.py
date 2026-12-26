"""What this machine has: processor, memory, accelerators, installed runtimes and model files.

It reads, and it runs version commands. It downloads nothing. A file is not approved by being found: its digest must be
in the sheet and a person must have reviewed its licence.
"""

from __future__ import annotations

import hashlib
import os
import platform
import re
import subprocess
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from . import host
from .sheets import load_candidates

RUNTIMES = ("llama-server", "mlx_lm.server", "vllm", "ollama")
_FEATURES = ("avx2", "avx512f", "avx512_vnni", "avx512_bf16", "amx_int8", "amx_bf16")
_LIMITS = ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes")
_ARCH = {"x86_64": "x64", "AMD64": "x64", "aarch64": "arm64"}
_DEPTH = 3


def _run(file: Path, *args: str) -> tuple[bool, str, str]:
    """Whether the command worked, and its two streams."""
    try:
        run = subprocess.run([str(file), *args], stdin=subprocess.DEVNULL, capture_output=True, timeout=10, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return False, "", ""
    return run.returncode == 0, run.stdout.decode("utf-8", "replace"), run.stderr.decode("utf-8", "replace")


def _which(name: str, folders: Sequence[Path]) -> Path | None:
    for folder in folders:
        file = folder / name
        if file.is_file() and os.access(file, os.X_OK):
            return file.resolve()
    return None


def _digest(file: Path) -> str:
    with file.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def _version(name: str, file: Path) -> str | None:
    ok, out, err = _run(file, "--version")
    # llama-server writes its version to the error stream.
    text = f"{out}\n{err}" if name == "llama-server" else out if ok else ""
    return next((line.strip()[:200] for line in text.split("\n") if line.strip()), None)


def _runtime(name: str, folders: Sequence[Path]) -> dict[str, Any]:
    file = _which(name, folders)
    if file is None:
        return {"name": name, "installed": False}
    return {"name": name, "installed": True, "sha256": _digest(file), "version": _version(name, file)}


def _weights(folder: Path, depth: int = _DEPTH) -> list[Path]:
    """Model files in the folder. A link is not followed."""
    try:
        entries = sorted(folder.iterdir())
    except OSError:
        return []
    found: list[Path] = []
    for entry in entries:
        if entry.is_symlink():
            continue
        if entry.is_dir() and depth > 0:
            found += _weights(entry, depth - 1)
        elif entry.is_file() and entry.name.endswith((".gguf", ".safetensors")):
            found.append(entry)
    return found


def _model(file: Path, known: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    digest = _digest(file)
    candidate = known.get(digest)
    reviewed = candidate is not None and candidate["licence"].get("reviewed") is True
    return {"file": file.name, "size_bytes": file.stat().st_size, "sha256": digest, "candidate": candidate["id"] if candidate else None, "approved": reviewed}


def _memory_limit(total: int | None) -> int | None:
    for name in _LIMITS:
        try:
            text = Path(name).read_text("ascii").strip()
        except (OSError, UnicodeDecodeError):
            continue
        if re.fullmatch(r"[0-9]+", text) and (total is None or int(text) < total):
            return int(text)
    return None


def _accelerators(folders: Sequence[Path], system: str) -> dict[str, Any]:
    """No tool found is not proof that there is no accelerator, and a tool that fails has read nothing."""
    tool = _which("nvidia-smi", folders)
    if tool is None:
        return {"state": "shared_with_processor" if system == "darwin" else "no_tool_found", "list": []}
    ok, out, _ = _run(tool, "--query-gpu=name,memory.total", "--format=csv,noheader")
    return {"state": "read", "list": [line for line in out.split("\n") if line]} if ok else {"state": "tool_failed", "list": []}


def inventory(model_dirs: Sequence[str | Path] = (), *, env: Mapping[str, str] | None = None, candidates: Sequence[Mapping[str, Any]] | None = None) -> dict[str, Any]:
    """`model_dirs` are folders to look in for weights. Their paths stay out of the result. Only file names are shown."""
    search = (os.environ if env is None else env).get("PATH", "")
    folders = [Path(p) for p in search.split(os.pathsep) if Path(p).is_absolute()]
    sheet = load_candidates()["candidates"] if candidates is None else candidates
    known = {f["sha256"]: c for c in sheet for f in c["files"] if f.get("sha256")}
    system, here, cpu = platform.system().lower(), host.describe(), host.cpu_model()
    flags = (host._field(host._text("/proc/cpuinfo"), "flags") or "").split()
    return {
        "schema": "dsi.inventory.v1",
        "machine": {
            "platform": system,
            "arch": _ARCH.get(platform.machine(), platform.machine()),
            "kernel": platform.release(),
            "cpu": None if cpu == "unknown" else cpu,
            "cpus": here["cpus"],
            "memory_bytes": here["memory_bytes"],
            "memory_limit_bytes": _memory_limit(here["memory_bytes"]),
            "cpu_features": [f for f in _FEATURES if f in flags],
        },
        "accelerators": _accelerators(folders, system),
        "runtimes": [_runtime(name, folders) for name in RUNTIMES],
        "models": [_model(file, known) for folder in model_dirs for file in _weights(Path(folder))],
    }
