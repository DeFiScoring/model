"""UTC timestamps. A date that does not exist is None and never rolls over to another one."""

from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta
from typing import Any

_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_FORM = re.compile(r"(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)(?:\.(\d{3}))?Z", re.ASCII)


def _millis(value: Any, fraction: bool) -> int | None:
    m = _FORM.fullmatch(value) if isinstance(value, str) else None
    if m is None or (m[7] is not None and not fraction):
        return None
    try:
        at = datetime(*(int(m[i]) for i in range(1, 7)), int(m[7] or 0) * 1000, tzinfo=UTC)  # type: ignore[misc,arg-type]
    except ValueError:
        return None
    return (at - _EPOCH) // timedelta(milliseconds=1)


def contract_ms(value: Any) -> int | None:
    """Milliseconds of a contract timestamp, with or without a fraction of three digits."""
    return _millis(value, True)


def utc_ms(value: Any) -> int | None:
    """Milliseconds of a timestamp of the validation packages, which has whole seconds only."""
    return _millis(value, False)


def iso(ms: int) -> str:
    """The text of the reference's `toISOString()`: always three digits of a second."""
    return (_EPOCH + timedelta(milliseconds=ms)).strftime("%Y-%m-%dT%H:%M:%S.") + f"{ms % 1000:03d}Z"
