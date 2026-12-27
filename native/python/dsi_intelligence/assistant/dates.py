"""Dates of a text, and the event that each one belongs to. All functions take text in the units() form."""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from datetime import date

from .patterns import rx

# A chain ID that names its chain. The chain rule compares it, so "chain 8453" can stand for Base.
_CHAIN_ID = rx(r"\bchain[_ ]?(?:id)?\b\W{0,4}(?:1|10|137|8453|42161|43114)\b(?![.,]?\d)", "i")
_MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september", "october", "november", "december")
_MONTH = "|".join("May" if m == "may" else f"[{m[0].upper()}{m[0]}]{m[1:3]}(?:{m[3:]})?" for m in _MONTHS)
_DATE = rx(
    r"\b(\d{4})-(\d\d)(?:-(\d\d))?(?!\d)(?:T(?=\d))?"
    rf"|\b(?:(\d{{1,2}})(?:st|nd|rd|th)?(?: of)? )?({_MONTH})\.?(?: (\d{{1,2}})(?:st|nd|rd|th)?(?!\d),?)?(?: (\d{{4}})\b)?"
)
_CLAUSE = rx(r"[.;,\n]\s|\b(?:and|but|then|while)\b")
_FULL = rx(r"^\d{4}-\d\d-\d\d$")
_UNIX, _OTHER_ZONE = rx(r"(?<!\d)(1\d{9})(?!\d)"), rx(r"\bUTC\s?[+-]\d{1,2}\b")
_CYCLE = 146097  # days in 400 years, after which the calendar repeats
_EPOCH = date(1970, 1, 1).toordinal()


@dataclass(frozen=True, slots=True)
class Date:
    key: str  # 2026-03-01, 2026-03 or, without a year, --03-01
    at: int
    length: int
    before: str
    clause: str


def dates(s: str) -> list[Date]:
    """A month alone, such as "May", is no date."""
    out = []
    for m in _DATE.finditer(s):
        year, month, month_day, day_first, name, day_last, named_year = m.groups()
        if name:
            day = day_first or day_last
            if not day and not named_year:
                continue
            n = next(i for i, x in enumerate(_MONTHS, 1) if x.startswith(name[:3].lower()))
            key = f"{named_year or '-'}-{n:02d}{f'-{day.zfill(2)}' if day else ''}"
        else:
            key = f"{year}-{month}{f'-{month_day}' if month_day else ''}"
        at = m.start()
        out.append(Date(key, at, m.end() - at, s[max(0, at - 24) : at].lower(), _CLAUSE.split(s[max(0, at - 60) : at])[-1]))
    return out


def same_date(a: str, b: str) -> bool:
    """One date can say more than the other. They agree when the shorter one is a part of the longer one."""
    x, y = a.removeprefix("--"), b.removeprefix("--")
    if a.startswith("--") or b.startswith("--"):
        return x.endswith(y) or y.endswith(x)
    return x.startswith(y) or y.startswith(x)


def mask_compared(s: str) -> str:
    """Blanks the digits that the rules for dates and chains compare."""
    out, done = [], 0
    for d in dates(s):
        out += [s[done : d.at], " " * d.length]
        done = d.at + d.length
    return _CHAIN_ID.sub(lambda m: " " * len(m[0]), "".join(out) + s[done:])


def days(s: str) -> list[int]:
    """Days since 1970 of the full dates."""
    found = (_day(d.key) for d in dates(s) if _FULL.search(d.key))
    return list(dict.fromkeys(d for d in found if d is not None))


def _day(key: str) -> int | None:
    y, m, d = (int(x) for x in key.split("-"))
    if not (1 <= m <= 12 and 1 <= d <= 31):
        return None
    # 30 February is read as two days after the 28th, as the stored results have it. Year 0 is outside the library's range.
    shift = _CYCLE if y == 0 else 0
    return date(y or 400, m, 1).toordinal() - shift - _EPOCH + d - 1


def _iso(day: int) -> str | None:
    n = day + _EPOCH
    if n > date.max.toordinal() or n < 1 - 366:
        return None
    if n >= 1:
        return date.fromordinal(n).isoformat()
    return f"0000{date.fromordinal(n + _CYCLE).isoformat()[4:]}"


def derived_dates(s: str, spans: Sequence[int]) -> list[str]:
    """Dates that the source gives in another form: Unix time, or a date and a number of days after it."""
    base = days(s)
    found: Iterable[int] = [int(m[1]) // 86400 for m in _UNIX.finditer(s)]
    zone = [x for d in base for x in (d - 1, d + 1)] if _OTHER_ZONE.search(s) else []
    return [k for d in (*found, *zone, *(d + n for d in base for n in spans)) if (k := _iso(d))]


# What happens on a date, from the last such word before it. Announcing a change is not making it.
_ROLES = (
    ("told", rx(r"\b(?:announce[sd]?|published?|proposed|posted|disclosed|reported|drafted|filed)\b", "i")),
    ("decided", rx(r"\b(?:voted?|approved|passed|ratified|accepted|agreed|signed)\b", "i")),
    ("starts", rx(
        r"\b(?:takes? effect|took effect|effective|enters? into force|activat\w+|enabled|dropped|changed|switched|became"
        r"|starts?(?:_?(?:at|on|date|time))?|started|begins?|began|applies|applied|in force|opens?|opened)\b", "i")),
    ("ends", rx(
        r"\b(?:expires?(?:_?(?:at|on|date|time))?|expired|expiry|ends?(?:_?(?:at|on|date|time))?|ended|closes?|closed|sunsets?|removed"
        r"|retired|until|through)\b", "i")),
)


def role(d: Date) -> str | None:
    found = [(m.start(), name) for name, pattern in _ROLES for m in pattern.finditer(d.clause)]
    return max(found, key=lambda x: x[0])[1] if found else None
