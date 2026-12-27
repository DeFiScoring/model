"""What this machine is. A part that is not there is "absent" and a part that nobody can read is "unknown"."""

from __future__ import annotations

import os
import platform
import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import Any

from ..core.errors import ROOT


def _text(path: str) -> str:
    try:
        return Path(path).read_text("utf-8", "replace")
    except OSError:
        return ""


def _field(text: str, name: str) -> str | None:
    for line in text.splitlines():
        key, _, value = line.partition(":")
        if key.strip() == name:
            return value.strip() or None
    return None


def cpu_model(read: Callable[[str], str] = _text) -> str:
    return _field(read("/proc/cpuinfo"), "model name") or "unknown"


def memory_bytes(read: Callable[[str], str] = _text) -> int | None:
    value = _field(read("/proc/meminfo"), "MemTotal")
    return int(value.removesuffix(" kB")) * 1024 if value and value.endswith(" kB") else None


def gpu(root: Path = Path("/"), system: str = "") -> str:
    """Only a driver that lists a card counts. A tool on the path does not show that there is a card."""
    if (system or platform.system()) != "Linux":
        return "unknown"
    nvidia = sorted((root / "proc/driver/nvidia/gpus").glob("*/information"))
    names = [_field(_text(str(f)), "Model") or "nvidia, model unknown" for f in nvidia]
    if names:
        return ", ".join(names)
    return "amd, model unknown" if (root / "dev/kfd").exists() else "absent"


def describe() -> dict[str, Any]:
    """No host name and no path, because results may be published."""
    return {
        "cpu": cpu_model(),
        "cpus": len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count(),
        "memory_bytes": memory_bytes(),
        "gpu": gpu(),
        "system": f"{platform.system()} {platform.machine()}",
    }


def source_revision(root: Path = ROOT) -> dict[str, Any]:
    """The commit, and whether files differ from it. None when Git cannot tell."""

    def git(*args: str) -> str | None:
        try:
            run = subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True, timeout=30, check=False)
        except (OSError, subprocess.TimeoutExpired):
            return None
        return run.stdout.strip() if run.returncode == 0 else None

    commit, changes = git("rev-parse", "HEAD"), git("status", "--porcelain")
    return {"commit": commit, "changed_files": None if changes is None else bool(changes)}
