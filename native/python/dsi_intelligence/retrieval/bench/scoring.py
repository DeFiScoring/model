"""Scores one retriever on a query set. Every arm gets the same queries, pools and filters."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from time import perf_counter
from typing import Any

from ...core.canonical import digest, sha256
from ..numbers import add_up, fixed
from ..pack import pack_context

Row = dict[str, Any]


def _rate(a: float, b: float) -> float | None:
    return fixed(a / b, 4) if b else None


def _percentile(xs: Sequence[float], p: float) -> float | None:
    return fixed(sorted(xs)[min(len(xs) - 1, int(p * len(xs)))], 2) if xs else None


def _ids_of(p: Mapping[str, Any]) -> list[str]:
    return [p["id"], *(c["id"] for c in p.get("copies", ()))]


def _row(q: Mapping[str, Any], r: Mapping[str, Any], packed: list[str]) -> Row:
    expected, passages, answered = q["expected"], r["passages"], r["status"] == "ok"
    ids = [p["id"] for p in passages] if answered else r.get("unsupported", [])
    reached = {*ids, *(i for p in passages for i in _ids_of(p))}
    in_pack = {i for p in passages if p["id"] in packed for i in _ids_of(p)} | set(packed)
    first = next((n for n, i in enumerate(ids, 1) if i in expected), None)
    dispute = None
    if q.get("disputed") or q.get("conflict"):
        marked = any(p.get("disputed") for p in passages) if q.get("disputed") else bool(r.get("possible_conflicts"))
        dispute = answered and marked
    hits = sum(any(i in expected for i in _ids_of(p)) for p in passages)
    return {
        "id": q["id"], "kind": q["kind"], "answered": answered, "recall": sum(e in reached for e in expected) / len(expected) if expected else None,
        "first_rank": first, "top": ids[0] if ids else None, "precision": hits / len(passages) if expected and answered else None,
        "packed": sum(e in in_pack for e in expected) / len(expected) if expected else None, "dispute": dispute,
    }


def _score(rows: Sequence[Row]) -> dict[str, Any]:
    yes, no = [r for r in rows if r["recall"] is not None], [r for r in rows if r["recall"] is None]

    def mean(f: Callable[[Row], float]) -> float | None:
        return _rate(add_up(map(f, yes)), len(yes))

    precise = [r["precision"] for r in yes if r["precision"] is not None]
    return {
        "queries": len(rows), "recall": mean(lambda r: r["recall"]), "answered_recall": mean(lambda r: r["recall"] if r["answered"] else 0),
        "precision": _rate(add_up(precise), len(precise)), "budget_recall": mean(lambda r: r["packed"]),
        "mrr": mean(lambda r: 1 / r["first_rank"] if r["first_rank"] else 0), "wrong_abstentions": sum(not r["answered"] for r in yes),
        "answerable": len(yes), "correct_abstentions": sum(not r["answered"] for r in no), "unanswerable": len(no),
        "abstention_accuracy": _rate(sum(r["answered"] == (r["recall"] is not None) for r in rows), len(rows)),
        "disputes_marked": sum(r["dispute"] is True for r in rows), "disputes": sum(r["dispute"] is not None for r in rows),
    }


async def evaluate(
    retriever: Any, *, queries: Sequence[Mapping[str, Any]], revision: str, as_of: str | None = None, k: int = 5, budget_tokens: int = 600,
) -> dict[str, Any]:
    """A query can set its own as_of and filters.

    recall: expected passages found in the top k, averaged over answerable queries, even when the retriever abstained.
    answered_recall: the same, but an abstention counts as nothing found. This is what a user gets.
    precision: expected passages among the returned ones, averaged over the answered queries that have an answer. A copy of
    an expected passage counts as that passage.
    budget_recall: expected passages that fit into one context of budget_tokens. Every setting gets the same budget, so
    returning more text is no advantage.
    disputes: queries about a source conflict, and how many of them were answered with the conflict marked.
    invalid_citations: returned citations that do not resolve to the returned text.
    """
    rows, ms, cited, invalid = [], [], 0, 0
    for q in queries:
        when, filters = q.get("as_of") or as_of, {"filters": q["filters"]} if q.get("filters") else {}
        started = perf_counter()
        r = await retriever.search(query=q["query"], revision=revision, as_of=when, k=k, **filters)
        ms.append((perf_counter() - started) * 1000)
        pack = pack_context(query=q["query"], result=r, budget_tokens=budget_tokens)
        for p in r["passages"]:
            cited += 1
            x = retriever.resolve(p["source"], as_of=when)
            invalid += not x["ok"] or x["text"] != p["text"] or sha256(x["text"]) != p["digest"]
        rows.append(_row(q, r, [c["id"] for c in pack["citations"]] if pack["ok"] else []))
    kinds = dict.fromkeys(q["kind"] for q in queries)
    return {
        "k": k, "budget_tokens": budget_tokens, "query_digest": digest(queries), **_score(rows), "citations": cited, "invalid_citations": invalid,
        "latency_ms": {"p50": _percentile(ms, 0.5), "p95": _percentile(ms, 0.95)},
        "by_kind": {kind: _score([r for r in rows if r["kind"] == kind]) for kind in kinds}, "rows": rows,
    }
