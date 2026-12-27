"""`dsi-intelligence inference`."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ..core.errors import EXIT, fail
from ..core.options import parse
from ..core.state import store_dir
from .kill_switch import read_switch, set_switch

NAME = "inference"
SUMMARY = "Emergency stop for local inference: inference status|stop|enable"


def switch_file(env: Mapping[str, str] | None = None) -> Path:
    return store_dir("attempts", env) / "inference.switch"


def run(argv: Sequence[str], io: Any) -> int:
    _, words = parse(argv, {}, positionals=True)
    if len(words) != 1 or words[0] not in ("status", "stop", "enable"):
        fail("usage", "unknown_action", "status, stop or enable")
    file = switch_file()
    if words[0] != "status":
        set_switch(file, "stopped" if words[0] == "stop" else "enabled")
    io.out(f"{read_switch(file)}\n")
    return EXIT["ok"]
