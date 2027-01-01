"""`dsi-intelligence readiness`."""

from __future__ import annotations

import time
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any, NoReturn

from ..core.canonical import pretty
from ..core.errors import EXIT, DsiError, fail
from ..core.options import OptionError, parse
from ..core.strict import parse as strict
from ..core.times import iso
from .inputs import read
from .report import compare, report
from .text import render

NAME = "readiness"
SUMMARY = (
    "Specialist readiness from current local sources or saved reports. "
    "readiness report [SUMMARY.json...] [--text --max-age-days N] "
    "[--at TIME --historical | --sources FILE [--rehearsal]] | readiness compare OLD.json NEW.json"
)
_LIMIT = 16 * 1024 * 1024
_AUTHORITY = ("program", "state", "anchor", "policy", "tools")


def _usage() -> NoReturn:
    fail("usage", "invalid_arguments", "dsi-intelligence help readiness")


def _bytes(file: str) -> bytes:
    try:
        with Path(file).open("rb") as f:
            data = f.read(_LIMIT + 1)
    except OSError:
        fail("usage", "input_unreadable")
    return data if len(data) <= _LIMIT else fail("usage", "input_too_large")


def _report_file(file: str) -> Any:
    try:
        return strict(_bytes(file))
    except (ValueError, RecursionError, DsiError):
        fail("usage", "not_a_readiness_report")


def _source_file(file: str) -> Any:
    try:
        return strict(_bytes(file))
    except (ValueError, RecursionError, DsiError):
        fail("usage", "readiness_source_unreadable")


def run(argv: Sequence[str], io: Any, *, clock: Callable[[], float] = lambda: time.time() * 1000) -> int:
    try:
        values, words = parse(argv, {
            **dict.fromkeys(("at", "max-age-days", "sources", *_AUTHORITY), "text"),
            **dict.fromkeys(("text", "historical", "rehearsal"), "flag"),
        }, positionals=True)
    except OptionError:
        _usage()
    days = values.get("max-age-days", "90")
    if not days.isascii() or not days.isdigit() or len(days) > 5:
        _usage()
    match words:
        case ["report", *files]:
            summaries = read(map(_bytes, files), historical=bool(values.get("historical")))
            authority = {k: values[k] for k in _AUTHORITY if k in values}
            if "sources" in values:
                if "at" in values or summaries.historical:
                    _usage()
                from .live import observe

                observe(summaries, _source_file(values["sources"]), authority=authority, clock=clock, read=_source_file,
                        rehearsal=bool(values.get("rehearsal")))
            elif authority or values.get("rehearsal"):
                _usage()
            r = report(summaries, at=values.get("at") or iso(clock()), max_age_days=int(days))
            io.out(render(r) if values.get("text") else pretty(r))
            return EXIT["ok"]
        case ["compare", old, new] if not values:
            io.out(pretty(compare(_report_file(old), _report_file(new))))
            return EXIT["ok"]
    _usage()
