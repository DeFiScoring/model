"""What this machine has, and what a server and its workers use of it. None means unknown."""

from __future__ import annotations

import os
import platform
import subprocess
import sys
from pathlib import Path
from typing import Any


def _linux_groups() -> dict[int, int]:
    """Memory in use by each process group. A dead process that nobody has collected uses none."""
    page, out = os.sysconf("SC_PAGE_SIZE"), {}
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            group = int(Path("/proc", pid, "stat").read_text("latin-1").rpartition(")")[2].split()[2])
            used = int(Path("/proc", pid, "statm").read_text().split()[1]) * page
        except (OSError, ValueError, IndexError):
            continue  # it ended while we looked
        out[group] = out.get(group, 0) + used
    return out


def _other_groups() -> dict[int, int] | None:
    try:
        r = subprocess.run(["/bin/ps", "-axo", "pgid=,rss=,stat="], capture_output=True, timeout=5, check=True, env={})
        rows = [line.split() for line in r.stdout.decode("ascii").splitlines() if line.strip()]
        out: dict[int, int] = {}
        for group, kib, state in rows:
            if not state.startswith("Z"):
                out[int(group)] = out.get(int(group), 0) + int(kib) * 1024
        return out
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def group_memory(group: int) -> int | None:
    """Resident memory of every process in the group, 0 when none is left. Pages that two of them share count twice.

    Memory of a separate graphics card is not in it.
    """
    groups = _linux_groups() if sys.platform == "linux" else _other_groups()
    return None if groups is None else groups.get(group, 0)


def total_memory() -> int | None:
    try:
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (OSError, ValueError):
        return None


def free_memory() -> int | None:
    """What a new program can get without swapping. Only Linux says it."""
    try:
        for line in Path("/proc/meminfo").read_text("ascii").splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        return None
    return None


def describe() -> dict[str, Any]:
    """For a receipt. No host name, user or path."""
    return {
        "os": platform.system().lower(), "arch": platform.machine(), "python": platform.python_version(), "cpus": os.cpu_count(),
        "memory_bytes": total_memory(),
    }
