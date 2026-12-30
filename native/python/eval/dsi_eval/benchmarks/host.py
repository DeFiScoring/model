"""What this machine is. A part that is not there is "absent" and a part that nobody can read is "unknown"."""

from __future__ import annotations

import os
import platform
import subprocess
from collections.abc import Callable
from fractions import Fraction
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


def _quota(values: list[str]) -> tuple[int, int] | None:
    if len(values) != 2 or not all(v.isascii() and v.isdigit() and 0 < len(v) <= 18 for v in values):
        return None
    quota, period = map(int, values)
    return (quota, period) if quota > 0 and period > 0 else None


def cpu_quota(read: Callable[[str], str] = _text) -> tuple[int, int] | None:
    """The tightest readable cgroup quota and period, in microseconds."""
    root = Path("/sys/fs/cgroup")
    quotas = []
    levels: list[tuple[Path, Path, bool]] = [(root, root, True)]
    for line in read("/proc/self/cgroup").splitlines():
        _, _, rest = line.partition(":")
        controllers, sep, group = rest.partition(":")
        if not sep or not group.startswith("/") or ".." in Path(group).parts:
            continue
        if not controllers:
            levels.append((root, root / group.lstrip("/"), True))
        elif "cpu" in controllers.split(","):
            for mount in ("cpu", "cpu,cpuacct"):
                base = root / mount
                levels.append((base, base / group.lstrip("/"), False))
    for base, path, v2 in levels:
        for folder in (path, *path.parents):
            if not folder.is_relative_to(base):
                break
            values = (
                read(str(folder / "cpu.max")).split()
                if v2 else [read(str(folder / f"cpu.cfs_{kind}_us")).strip() for kind in ("quota", "period")]
            )
            if limit := _quota(values):
                quotas.append(limit)
    return min(quotas, key=lambda p: Fraction(*p), default=None)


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
    visible = len(os.sched_getaffinity(0)) if hasattr(os, "sched_getaffinity") else os.cpu_count()
    quota = cpu_quota()
    budget = -(-quota[0] // quota[1]) if quota else None
    return {
        "cpu": cpu_model(),
        "cpus": min((n for n in (visible, budget) if n is not None), default=None),
        "visible_cpus": visible,
        "cpu_quota": {"quota_us": quota[0], "period_us": quota[1]} if quota else None,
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
