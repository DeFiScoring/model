"""`dsi-intelligence status`."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ..core.canonical import pretty
from ..core.errors import EXIT
from ..core.options import parse
from .status import report

NAME = "status"
SUMMARY = "Version, contracts, private stores and what is unavailable: status"


def run(argv: Sequence[str], io: Any) -> int:
    parse(argv, {})
    r = report()
    io.out(pretty(r))
    return EXIT["ok"] if r["private_state"]["status"] == "ok" else EXIT["refused"]
