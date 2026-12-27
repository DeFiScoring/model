"""Emergency stop shared by every process on the machine.

The file holds exactly "enabled" to allow work. Any other content, a missing file or a read error means stopped, so
deleting the file is a valid stop.
"""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from pathlib import Path

from ..core.kit import trim


def read_switch(file: str | Path) -> str:
    try:
        return "enabled" if trim(Path(file).read_bytes().decode("utf-8", "replace")) == "enabled" else "stopped"
    except (OSError, ValueError):
        return "stopped"


def set_switch(file: str | Path, state: str) -> None:
    if state not in ("enabled", "stopped"):
        raise ValueError("state must be enabled or stopped")
    tmp = f"{file}.{os.getpid()}.tmp"
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "wb") as f:
        f.write(f"{state}\n".encode())
    os.replace(tmp, file)


def watch_switch(file: str | Path, on_stop: Callable[[str], object], *, interval_ms: float = 250) -> Callable[[], None]:
    """Calls on_stop once when the switch is thrown. Needs a running event loop. Returns a function that ends the watch."""
    loop, timer = asyncio.get_running_loop(), None
    over = False

    def look() -> None:
        nonlocal timer
        if over:
            return
        if read_switch(file) != "enabled":
            on_stop("kill_switch")
        else:
            timer = loop.call_later(interval_ms / 1000, look)

    def end() -> None:
        nonlocal over
        over = True
        timer.cancel()

    timer = loop.call_later(interval_ms / 1000, look)
    return end
