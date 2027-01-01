"""`dsi-intelligence workflow`. The work is in running.py, which is imported only when this command runs."""

from __future__ import annotations

import os
import time
from collections.abc import Callable, Mapping, Sequence
from typing import TYPE_CHECKING, Any

from ..core.errors import fail
from ..core.options import parse

if TYPE_CHECKING:
    from .cohort import HistoricalCohorts

NAME = "workflow"
SUMMARY = (
    "One protocol question over approved research and one exact calculation, for development: "
    "workflow run REQUEST.json --cohort FILE (--calculator FILE | --domain-tools FILE) [--website DIR] [--knowledge FILE] [--exclusion FILE] "
    "[--backend FILE] [--authority FILE] [--json]"
    " | workflow verify ID [--json]"
    " | workflow replay ID (--calculator FILE | --domain-tools FILE) [--website DIR] [--knowledge FILE] [--exclusion FILE] "
    "[--backend FILE --authority FILE] [--json]"
)
_SOURCES = ("website", "knowledge", "exclusion")
_PROGRAMS = ("calculator", "domain-tools")
_OPTIONS = {
    "run": ({"cohort"}, {*_SOURCES, *_PROGRAMS, "backend", "authority", "json"}), "verify": (set(), {"json"}),
    "replay": (set(), {*_SOURCES, *_PROGRAMS, "backend", "authority", "json"}),
}


async def run(
    argv: Sequence[str], io: Any, *, env: Mapping[str, str] | None = None, clock: Callable[[], float] = lambda: time.time() * 1000,
    provider: Any = None, historical: HistoricalCohorts | None = None,
) -> int:
    """The private operator may inject a live cohort resolver. provider is a scripted model for tests."""
    names = {n: "flag" if n == "json" else "text" for need, may in _OPTIONS.values() for n in (*need, *may)}
    given, words = parse(argv, names, positionals=True)
    need, may = _OPTIONS.get(words[0] if words else "", (None, set()))
    if need is None or len(words) != 2:
        fail("usage", "unknown_action", "run REQUEST.json, verify ID or replay ID")
    if not need <= given.keys() or not given.keys() <= need | may:
        fail("usage", "options_do_not_fit")
    from .running import act

    return await act(words[0], words[1], given, io, env=os.environ if env is None else env, clock=clock, provider=provider, historical=historical)
