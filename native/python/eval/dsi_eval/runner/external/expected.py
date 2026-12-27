"""The form of an expectation: labels, stretches that are not scored, and verdicts that are tolerated. The content lives in `eval-answers/`."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from ...core.canonical import MAX_SAFE, digest, sha256
from .tape import TICK, Case, Record, iso, subject_key

#: (markets, from tick, to tick, accepted verdicts). The first verdict names the category.
Label = tuple[tuple[str, ...], int, int, tuple[str, ...]]


def _plain(value: Any) -> bool:
    if isinstance(value, dict):
        return all(isinstance(k, str) and _plain(v) for k, v in value.items())
    if isinstance(value, list):
        return all(map(_plain, value))
    return value is None or type(value) in (str, bool) or (type(value) is int and abs(value) <= MAX_SAFE)


@dataclass(frozen=True)
class Exam:
    """One tape and, apart from it, what is expected of a classifier. Only `tape` may reach a classifier."""

    case: Case
    tape: Record
    labels: list[Record]
    unscored: list[Record] | None = None
    tolerated: list[Record] | None = None

    def digest(self) -> str:
        """The canonical digest of the whole exam.

        An exam holds ASCII text and integers only, so the C encoder writes the same bytes as `core.canonical`, many times
        faster. `_plain` refuses everything where the two could differ, and a test compares them.
        """
        record = self.record()
        if not _plain(record):
            return digest(record)
        text = json.dumps(record, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        return sha256(text.encode("ascii")) if text.isascii() and text.isprintable() else digest(record)

    def record(self) -> Record:
        """The whole exam as the frozen set digest covers it."""
        out = {**self.tape, "family": self.case.family, "seed": self.case.seed, "labels": self.labels}
        if self.unscored is not None and self.tolerated is not None:
            out |= {"unscored": self.unscored, "tolerated": self.tolerated}
        return out


def stretches(start: int, rows: Iterable[Label], extra: Mapping[str, Any] | None = None, accept: bool = True) -> list[Record]:
    """One entry for each market of each row."""
    out = []
    for markets, begin, end, verdicts in rows:
        for market in markets:
            entry: Record = {"subject": subject_key(market), "from": iso(start + begin * TICK), "to": iso(start + end * TICK)}
            if extra is not None:
                entry |= {"category": verdicts[0], **extra}
            if accept:
                entry["accept"] = list(verdicts)
            out.append(entry)
    return out
