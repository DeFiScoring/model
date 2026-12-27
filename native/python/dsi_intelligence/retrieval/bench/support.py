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
from ...core.errors import fail
from ...knowledge.release.exclusion import exclusion_list
from ..retriever import create_retriever
from .corpus import REVISION, load_cases, pools_of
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
    parts, right = [r for r in rows if r["other_part"] is not None], sum(r["right"] for r in yes)
    return {
        "questions": len(rows), "unanswerable": len(no), "answered_without_an_answer": len(no) - caught, "abstention_recall": _rate(caught, len(no)),
        "abstention_precision": _rate(caught, refused), "answerable": len(yes), "refused_with_an_answer": sum(r["abstained"] for r in yes),
        # The right passage is among those that are called support. This is what a reader can use.
        "answered_correctly": _rate(right, len(yes)), "found": _rate(sum(r["found"] for r in yes), len(yes)),
        # Read these together. Refusing everything has a perfect recall and no use.
        "false_answer_rate": _rate(len(no) - caught, len(no)), "coverage": _rate(len(rows) - refused, len(rows)),
        "answer_accuracy": _rate(right, len(rows) - refused),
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


#: What the calibration may choose from: how many words a passage has to share, what a word counts that no passage has, and the demands.
CURVE: Sequence[Mapping[str, Any]] = tuple(
    {"demands": on, "demand_coverage": share, "min_coverage": share, "absent_weight": absent}
    for on in (False, True) for absent in (0.5, 1) for share in (0.35, 0.45, 0.55, 0.65, 0.8)
)


async def _curve(cases: Mapping[str, Any], as_of: str) -> list[Row]:
    out = []
    for config in CURVE:
        r = create_retriever(**pools_of(cases, exclusion_list(version="support")), config={**config, "cache_size": 0})
        rows = [_row(q, await r.search(query=q["query"], revision=REVISION, as_of=q.get("as_of") or as_of, k=5)) for q in cases["questions"]]
        out.append(summary(rows))
    return out


def _missed(p: Mapping[str, Any]) -> list[str]:
    # Citations are checked by evaluate_support() and do not depend on these settings.
    return gate_problems({**p, "invalid_citations": 0, "citations": 1})


def choose(points: Sequence[Mapping[str, Any]]) -> int:
    """The setting that a calibration takes: the smallest sum of what is missing to each number of the gate, then the most right answers.

    A setting is never taken for its recall alone, because refusing everything would win.
    """
    def short(p: Mapping[str, Any]) -> float:
        return sum(1 - (p[name] or 0) / GATE[name] for name in _missed(p))

    return min(range(len(points)), key=lambda i: (short(points[i]), -(points[i]["answered_correctly"] or 0), i))


async def calibrate(files: Mapping[str, str] = SETS, *, as_of: str = "2026-03-01T00:00:00Z") -> dict[str, Any]:
    """Chooses a setting on every world but one and measures it on the one that was left out. All sets here are spent.

    The result can say that a rule is not good enough. It can never allow one, because the author of the rules has seen every set.
    """
    if len(files) < 2:
        fail("usage", "calibration_needs_two_worlds")
    curves = {name: await _curve(load_cases(file), as_of) for name, file in files.items()}
    held_out = {}
    for name, points in curves.items():
        # The worst world counts, so one easy world cannot hide another.
        rest = [c for other, c in curves.items() if other != name]
        names = ("abstention_recall", "abstention_precision", "answered_correctly")
        worst = [{k: min(c[i][k] or 0 for c in rest) for k in names} for i in range(len(CURVE))]
        i = choose(worst)
        held_out[name] = {"setting": CURVE[i], "chosen_on": worst[i], "held_out": points[i], "misses": _missed(points[i])}
    # The most right answers that any setting keeps, even one chosen with knowledge of the answers, while it reaches the recall of the gate.
    best = {
        name: max((p["answered_correctly"] or 0 for p in points if (p["abstention_recall"] or 0) >= GATE["abstention_recall"]), default=None)
        for name, points in curves.items()
    }
    return {
        "schema": "dsi.retrieval-support-calibration.v1", "gate": dict(GATE), "held_out": held_out, "answered_correctly_at_gate_recall": best,
        "curves": {name: [{"setting": s, **p} for s, p in zip(CURVE, points, strict=True)] for name, points in curves.items()}, "allows_a_default": False,
    }
