"""`dsi-intelligence inference`."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ..core.canonical import pretty
from ..core.errors import EXIT, fail
from ..core.options import parse
from ..core.state import store_dir
from .kill_switch import read_switch, set_switch

NAME = "inference"
SUMMARY = "Emergency stop for local inference, and the pin of a backend for the authority: inference status|stop|enable | inference pin BACKEND.json"


def switch_file(env: Mapping[str, str] | None = None) -> Path:
    return store_dir("attempts", env) / "inference.switch"


def _pin(file: str, io: Any) -> int:
    """Opens no connection: the digest covers the configuration only."""
    from ..approvals.worker import pin_of
    from ..assistant.backend import create_backend
    from ..assistant.sources import read_json

    config = read_json(file, "bad_backend_file")
    backend = create_backend(config) if isinstance(config, dict) else fail("usage", "bad_backend_file")
    if backend is None:
        fail("refused", "no_model_is_qualified")
    try:
        io.out(pretty(pin_of(backend.tool)))
    finally:
        backend.close()
    return EXIT["ok"]


def run(argv: Sequence[str], io: Any) -> int:
    _, words = parse(argv, {}, positionals=True)
    if len(words) == 2 and words[0] == "pin":
        return _pin(words[1], io)
    if len(words) != 1 or words[0] not in ("status", "stop", "enable"):
        fail("usage", "unknown_action", "status, stop or enable")
    file = switch_file()
    if words[0] != "status":
        set_switch(file, "stopped" if words[0] == "stop" else "enabled")
    io.out(f"{read_switch(file)}\n")
    return EXIT["ok"]
