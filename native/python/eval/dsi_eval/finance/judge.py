"""Compares the answers of an engine with the oracle, exactly, one JSON line per case.

The judge computes the expected value again from the input of each case. It never trusts a file of expected
values. A case without an answer is `missing`, and one that the engine does not support is `unsupported`.
Neither counts as agreement.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..core.canonical import CanonicalError, digest, loads, same
from ..core.errors import fail
from .oracle import FAMILIES, answer
from .ranges import Ranges, range_problems
from .vectors import CASE, RESULT

MAX_LINE = 1024 * 1024
ABSENT = object()
RESULT_FIELDS = {
    frozenset(("schema", "id", "input_digest", "output")),
    frozenset(("schema", "id", "input_digest", "unsupported")),
}


@dataclass
class Judgement:
    """Everything that is not agreement has a name here."""

    cases: Counter[str] = field(default_factory=Counter)
    agree: Counter[str] = field(default_factory=Counter)
    agree_by_status: dict[str, Counter[str]] = field(default_factory=dict)
    failed_by_family: dict[str, Counter[str]] = field(default_factory=dict)
    discrepancies: list[dict[str, Any]] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)
    unsupported: list[dict[str, str]] = field(default_factory=list)
    invalid: list[dict[str, Any]] = field(default_factory=list)
    unexpected: list[str] = field(default_factory=list)
    other_reason: list[dict[str, str]] = field(default_factory=list)
    ranges: Ranges = field(default_factory=Ranges)

    def agreed(self, family: str, status: str) -> None:
        self.agree[family] += 1
        self.agree_by_status.setdefault(family, Counter())[status] += 1

    def failed(self, family: str, reason: str) -> None:
        self.failed_by_family.setdefault(family, Counter())[reason] += 1

    def status(self) -> str:
        if self.discrepancies or self.invalid or self.unexpected:
            return "differs"
        return "incomplete" if self.missing or self.unsupported else "agrees"


def _lines(path: Path, seen: Any) -> Iterator[tuple[int, Any]]:
    """Line number and value. A line that cannot be read gives None. `seen` hashes the bytes of the file."""
    with path.open("rb") as file:
        for number, line in enumerate(iter(lambda: file.readline(MAX_LINE + 1), b""), 1):
            seen.update(line)
            if len(line) > MAX_LINE:
                fail("usage", "line_too_long", str(number))
            if not line.strip():
                continue
            try:
                yield number, loads(line)
            except CanonicalError:
                yield number, None


def _results(path: Path, seen: Any, out: Judgement) -> dict[str, Any]:
    """Answers by case id. An id with two answers has none that can be used."""
    found: dict[str, Any] = {}
    twice: set[str] = set()
    for number, row in _lines(path, seen):
        if not isinstance(row, dict) or row.get("schema") != RESULT or not isinstance(row.get("id"), str) or frozenset(row) not in RESULT_FIELDS:
            out.invalid.append({"line": number, "why": "not_a_result"})
            continue
        if row["id"] in found and row["id"] not in twice:
            twice.add(row["id"])
            out.invalid.append({"id": row["id"], "why": "two_results"})
        found[row["id"]] = row
    for name in twice:
        found[name] = None
    return found


def _case(number: int, row: Any) -> tuple[str, str, Any]:
    if not isinstance(row, dict) or row.get("schema") != CASE or not isinstance(row.get("id"), str) or row.get("family") not in FAMILIES or "input" not in row:
        fail("usage", "invalid_case", f"line {number}")
    if digest(row["input"]) != row.get("input_digest"):
        fail("drift", "case_changed", f"line {number}")
    return row["id"], row["family"], row["input"]


def differences(expected: Any, got: Any, path: str = "") -> Iterator[tuple[str, Any, Any]]:
    """Every field that is not equal, with ABSENT where one side has none. "1" and 1 are not equal."""
    if isinstance(expected, Mapping) and isinstance(got, Mapping):
        for key in sorted({*expected, *got}):
            yield from differences(expected.get(key, ABSENT), got.get(key, ABSENT), f"{path}.{key}" if path else key)
    elif expected is ABSENT or got is ABSENT or not same(expected, got):
        yield path, expected, got


def _shown(value: Any) -> dict[str, Any]:
    return {"absent": True} if value is ABSENT else {"value": value}


def _without_range(output: Any) -> Any:
    """An answer without the one field that is not compared for equality."""
    if not isinstance(output, Mapping) or not isinstance(output.get("value"), Mapping):
        return output
    return {**output, "value": {k: v for k, v in output["value"].items() if k != "shortfall"}}


def _compare(out: Judgement, name: str, family: str, expected: dict[str, Any], got: Any) -> None:
    if (
        isinstance(got, Mapping)
        and expected["status"] == got.get("status") != "ok"
        and set(got) == {"status", "reason"}
        and isinstance(got["reason"], str)
        and got["reason"].strip()
    ):
        out.agreed(family, expected["status"])  # why a number cannot be given may be found in another order
        if got["reason"] != expected["reason"]:
            out.other_reason.append({"id": name, "expected": expected["reason"], "got": str(got["reason"])[:80]})
        return
    gap = None
    if "shortfall" in (expected.get("value") or {}) and isinstance(got, Mapping) and isinstance(got.get("value"), Mapping):
        pairs = list(differences(_without_range(expected), _without_range(got)))
        problems, gap = range_problems(out.ranges, name, expected["value"], got["value"].get("shortfall", ABSENT))
        pairs += problems
    else:
        pairs = list(differences(expected, got))
    out.discrepancies += [{"id": name, "family": family, "field": where, "expected": _shown(a), "got": _shown(b)} for where, a, b in pairs]
    if pairs:
        out.failed(family, "mismatch")
    elif gap:
        out.unsupported.append({"id": name, "reason": f"oracle:{gap}"})
        out.failed(family, "unsupported")
    else:
        out.agreed(family, expected["status"])


def judge(cases: Path, results: Path) -> dict[str, Any]:
    out, case_bytes, result_bytes = Judgement(), hashlib.sha256(), hashlib.sha256()
    found = _results(results, result_bytes, out)
    known: set[str] = set()
    for number, row in _lines(cases, case_bytes):
        name, family, value = _case(number, row)
        if name in known:
            fail("usage", "duplicate_case_id", f"line {number}")
        known.add(name)
        out.cases[family] += 1
        got = found.get(name, ABSENT)
        if got is ABSENT:
            out.missing.append(name)
            out.failed(family, "missing")
        elif got is None:
            out.failed(family, "invalid")
        elif got.get("input_digest") != row["input_digest"]:
            out.invalid.append({"id": name, "why": "answer_for_other_input"})
            out.failed(family, "invalid")
        elif "unsupported" in got:
            reason = got["unsupported"]
            if isinstance(reason, str) and reason.strip():
                out.unsupported.append({"id": name, "reason": reason[:80]})
                out.failed(family, "unsupported")
            else:
                out.invalid.append({"id": name, "why": "unsupported_reason_invalid"})
                out.failed(family, "invalid")
        else:
            _compare(out, name, family, answer(family, value), got["output"])
    if not known:
        fail("usage", "no_cases")
    out.unexpected = sorted(set(found) - known)
    total, agree = sum(out.cases.values()), sum(out.agree.values())
    return {
        "schema": "dsi.finance-judgement/1",
        "status": out.status(),
        "cases": total,
        "agree": agree,
        "families": {
            f: {
                "cases": out.cases[f],
                "agree": out.agree[f],
                "agreed_by_status": {s: out.agree_by_status.get(f, Counter())[s] for s in ("ok", "unknown", "refused")},
                **dict.fromkeys(("mismatch", "unsupported", "missing", "invalid"), 0),
                **out.failed_by_family.get(f, {}),
            }
            for f in sorted(out.cases)
        },
        "not_covered": sorted(set(FAMILIES) - set(out.cases)),
        "discrepancies": out.discrepancies,
        "missing": out.missing,
        "unsupported": out.unsupported,
        "invalid": out.invalid,
        "unexpected": out.unexpected,
        "other_reason": out.other_reason,
        "shortfall_ranges": out.ranges.report(),
        "cases_sha256": case_bytes.hexdigest(),
        "results_sha256": result_bytes.hexdigest(),
        "statement": "Agreement with one independent reference on synthetic cases. It is no qualification and no release.",
    }
