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


def _whole_file(f: Path) -> int | None:
    try:
        return int(f.read_text("ascii"))
    except (OSError, ValueError):
        return None  # "max" means no limit


#: Version 2 and version 1 of the control groups of Linux: the files of the limit, the use, and the name of the cache.
_GROUPS = (("0::", "", "memory.max", "memory.current", "inactive_file "),
           (":memory:", "memory", "memory.limit_in_bytes", "memory.usage_in_bytes", "total_inactive_file "))


def group_room(root: Path = Path("/sys/fs/cgroup"), own: Path = Path("/proc/self/cgroup")) -> int | None:
    """What a container or a systemd unit still allows, None without a limit. Every level above has a limit of its own."""
    try:
        lines = own.read_text("utf-8").splitlines()
    except (OSError, ValueError):
        return None
    rooms = []
    for mark, folder, most, used, cache in _GROUPS:
        for path in (line.partition(mark)[2] for line in lines if mark in line):
            top = root / folder
            for level in (at := top / path.strip("/"), *at.parents):
                if not level.is_relative_to(top):
                    break
                limit, now = _whole_file(level / most), _whole_file(level / used)
                if limit is not None and now is not None:
                    rooms.append(max(0, limit - now + _reclaimable(level, cache)))
    return min(rooms, default=None)


def _reclaimable(level: Path, name: str) -> int:
    """Pages of files that nobody used lately. The system gives them back before it refuses memory."""
    try:
        return next(int(line.removeprefix(name)) for line in (level / "memory.stat").read_text("ascii").splitlines() if line.startswith(name))
    except (OSError, ValueError, StopIteration):
        return 0


def free_memory() -> int | None:
    """What a new program can get without swapping, also inside a container with a limit. Only Linux says it."""
    machine, group = _available(), group_room()
    return machine if group is None else group if machine is None else min(machine, group)


def _available() -> int | None:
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
