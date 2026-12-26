"""Contract timestamps. Time is always passed in, never read here."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

_UTC = re.compile(r"(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2}):(\d{2})(?:\.(\d{3}))?Z", re.ASCII)
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)


def utc_ms(s: object) -> int | None:
    """Milliseconds of a contract timestamp, or None. 2026-02-30 is not a time."""
    m = _UTC.fullmatch(s) if isinstance(s, str) else None
    if not m:
        return None
    y, mo, d, h, mi, sec, ms = (int(x or 0) for x in m.groups())
    # datetime has no year 0, and the contract allows it. The calendar repeats after 400 years, which are 146,097 days.
    shift = 400 if y < 400 else 0
    try:
        at = datetime(y + shift, mo, d, h, mi, sec, ms * 1000, tzinfo=UTC)
    except ValueError:
        return None
    return (at - _EPOCH) // timedelta(milliseconds=1) - (146_097 * 86_400_000 if shift else 0)


def is_utc(s: object) -> bool:
    return utc_ms(s) is not None


def iso(ms: int | float) -> str:
    """2026-01-01T00:00:00.000Z"""
    t = _EPOCH + timedelta(milliseconds=int(ms))
    return f"{t.year:04d}-{t:%m-%dT%H:%M:%S}.{t.microsecond // 1000:03d}Z"
