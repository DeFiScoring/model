"""CSV as RFC 4180 describes it: a record is a list of fields, and a field is either quoted or plain."""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Sequence

from ...core.errors import refuse
from ..jstext import to_number, trim

_PLAIN, _BREAK = re.compile(r'[^",\r\n]*'), re.compile(r"\r\n|\r|\n")


def _quoted(text: str, at: int) -> tuple[str, int] | None:
    """The quoted field at this place and the place after it, or None."""
    if not text.startswith('"', at):
        return None
    end = text.find('"', at + 1)
    while end >= 0 and text.startswith('"', end + 1):
        end = text.find('"', end + 2)
    return None if end < 0 else (text[at + 1 : end].replace('""', '"'), end + 1)


def parse_csv(source: str) -> list[list[str]]:
    """Records in file order, empty ones included, so that a position in the result is the row number in a spreadsheet."""
    text = source.removeprefix("\ufeff")
    records: list[list[str]] = []
    record: list[str] = []
    at = 0
    while at < len(text) or record:
        found = _quoted(text, at)
        if found is None:
            m = _PLAIN.match(text, at)
            found = (m[0], m.end()) if m else ("", at)
        value, at = found
        record.append(value)
        if text.startswith(",", at):
            at += 1
            continue
        if at < len(text):
            m = _BREAK.match(text, at)
            if not m:
                refuse("csv_malformed", f"record {len(records) + 1}")
            at = m.end()
        records.append(record)
        record = []
    return records


def is_formula_like(v: str) -> bool:
    """A spreadsheet runs a cell that starts with one of these characters, unless it is a number. It is kept as text and flagged."""
    return v != "" and v[0] in "=+-@\t\r" and not (trim(v) != "" and math.isfinite(to_number(v)))


def _field(v: str) -> str:
    return '"' + v.replace('"', '""') + '"' if any(c in v for c in '",\r\n') else v


def to_csv(rows: Iterable[Sequence[str]]) -> str:
    return "".join(",".join(map(_field, r)) + "\r\n" for r in rows)
