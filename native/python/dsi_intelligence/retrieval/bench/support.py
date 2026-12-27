"""Scores how well a retriever knows that its sources do not answer a question (#213). See ABSTENTION.md for the protocol.

An abstention is the positive case here: precision says how many refusals were right, and recall how many questions without an
answer were refused. A question with two parts counts as refused when its unanswered part is not called supported.
"""

from __future__ import annotations

import tracemalloc
from collections.abc import Mapping, Sequence
from time import perf_counter
from typing import Any

from ...core.canonical import digest, sha256
from .scoring import _ids_of, _percentile, _rate

Row = dict[str, Any]
SETS: Mapping[str, str] = {"development": "support-development.v1.json", "opened": "support-opened.v1.json"}
#: What a change has to reach on questions that nobody saw before. It was fixed before the sealed set was opened.
GATE: Mapping[str, float] = {"abstention_recall": 0.85, "abstention_precision": 0.75, "answered_correctly": 0.65, "invalid_citations": 0}


def _row(q: Mapping[str, Any], r: Mapping[str, Any]) -> Row:
    expected, gap = set(q["expected"]), q.get("unanswered_part")
    supported = [p for p in r["passages"] if p["supported"]]
    right = any(expected.intersection(_ids_of(p)) for p in supported)
    shown = {i for p in r["passages"] for i in _ids_of(p)} | set(r.get("unsupported", ()))
    row = {"id": q["id"], "kind": q["kind"], "found": len(expected & shown) / len(expected) if expected else None}
    if gap is None:
        return {**row, "should_abstain": not expected, "abstained": r["status"] != "ok", "right": right, "other_part": None}
    parts = r.get("parts") or []
    if r["status"] != "ok":
        return {**row, "should_abstain": True, "abstained": True, "right": False, "other_part": False}
    # A question that was not recognised as two gives no part that could be refused.
    known = len(parts) == 2 and parts[gap]["status"] != "supported"
    other = len(parts) == 2 and bool(expected.intersection(parts[1 - gap]["passages"]))
    return {**row, "should_abstain": True, "abstained": known, "right": False, "other_part": other}


def summary(rows: Sequence[Row]) -> dict[str, Any]:
    no, yes = [r for r in rows if r["should_abstain"]], [r for r in rows if not r["should_abstain"]]
    refused, caught = sum(r["abstained"] for r in rows), sum(r["abstained"] for r in no)
    parts = [r for r in rows if r["other_part"] is not None]
    return {
        "questions": len(rows), "unanswerable": len(no), "answered_without_an_answer": len(no) - caught, "abstention_recall": _rate(caught, len(no)),
        "abstention_precision": _rate(caught, refused), "answerable": len(yes), "refused_with_an_answer": sum(r["abstained"] for r in yes),
        # The right passage is among those that are called support. This is what a reader can use.
        "answered_correctly": _rate(sum(r["right"] for r in yes), len(yes)), "found": _rate(sum(r["found"] for r in yes), len(yes)),
        "two_part": len(parts), "other_part_answered": sum(r["other_part"] for r in parts),
    }


async def evaluate_support(retriever: Any, *, questions: Sequence[Mapping[str, Any]], revision: str, as_of: str, k: int = 5) -> dict[str, Any]:
    """Every setting gets the same questions, passages, time and k. The first pass is not timed. Memory is measured in a third one."""
    async def ask(q: Mapping[str, Any]) -> Any:
        return await retriever.search(query=q["query"], revision=revision, as_of=q.get("as_of") or as_of, k=k)

    for q in questions:
        await ask(q)
    rows, ms, cited, invalid = [], [], 0, 0
    for q in questions:
        started = perf_counter()
        r = await ask(q)
        ms.append((perf_counter() - started) * 1000)
        rows.append(_row(q, r))
        for p in r["passages"]:
            cited += 1
            x = retriever.resolve(p["source"], as_of=q.get("as_of") or as_of)
            invalid += not x["ok"] or x["text"] != p["text"] or sha256(x["text"]) != p["digest"]
    tracemalloc.start()
    for q in questions:
        await ask(q)
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    kinds = dict.fromkeys(q["kind"] for q in questions)
    return {
        "k": k, "questions_digest": digest(questions), **summary(rows), "citations": cited, "invalid_citations": invalid,
        "latency_ms": {"p50": _percentile(ms, 0.5), "p95": _percentile(ms, 0.95)}, "peak_kib": peak // 1024,
        "by_kind": {kind: summary([r for r in rows if r["kind"] == kind]) for kind in kinds}, "rows": rows,
    }


def gate_problems(result: Mapping[str, Any], gate: Mapping[str, float] = GATE) -> list[str]:
    """What the result misses. An unmeasured number is a miss too."""
    out = [name for name in ("abstention_recall", "abstention_precision", "answered_correctly") if (result.get(name) or 0) < gate[name]]
    return out + (["invalid_citations"] if result.get("invalid_citations") != 0 or not result.get("citations") else [])
