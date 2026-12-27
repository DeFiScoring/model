"""`dsi-intelligence restored check`."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ..core.canonical import pretty
from ..core.errors import EXIT, fail
from ..core.options import OptionError, parse
from .check import check_restored

NAME = "restored"
SUMMARY = "Whether a restored copy of the private stores is as new as the kept watermarks: restored check DIR --watermarks DIR"
_EXIT = {"current": "ok", "unproven": "failed", "refused": "refused"}


def run(argv: Sequence[str], io: Any) -> int:
    try:
        values, args = parse(argv, {"watermarks": "text"}, positionals=True)
    except OptionError:
        fail("usage", "invalid_arguments", SUMMARY)
    if len(args) != 2 or args[0] != "check" or not args[1] or not values.get("watermarks"):
        fail("usage", "invalid_arguments", SUMMARY)
    r = check_restored(args[1], values["watermarks"])
    io.out(pretty(r))
    return EXIT[_EXIT[r["state"]]]
