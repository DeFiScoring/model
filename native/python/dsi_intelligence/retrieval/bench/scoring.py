"""Scores one retriever on a query set. Every arm gets the same queries, pools and filters."""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from math import log2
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


def _rank_metrics(expected: set[str], ranking: Sequence[Sequence[str]], k: int, cited: set[str]) -> Row:
    """Binary relevance at the primary rank depth. Aliases may cover expected IDs but earn one gain per rank."""
    found: set[str] = set()
    discounted, first = 0.0, 0
    for rank, group in enumerate(ranking[:k], 1):
        newly_found = (expected & set(group)) - found
        if newly_found:
            found.update(newly_found)
            discounted += 1 / log2(rank + 1)
            first = first or rank
    ideal = sum(1 / log2(rank + 1) for rank in range(1, min(k, len(expected)) + 1))
    return {
        "recall_at_k": len(found) / len(expected), "mrr_at_k": 1 / first if first else 0,
        "ndcg_at_k": discounted / ideal, "citation_recall": len(expected & cited) / len(expected),
    }


def _quality_at_k(rows: Sequence[Row]) -> Row:
    measured = [r["ranking_metrics"] for r in rows if r["ranking_metrics"] is not None]
    fields = ("recall_at_k", "mrr_at_k", "ndcg_at_k", "citation_recall")
    correct = sum(not r["answered"] and r["recall"] is None for r in rows)
    return {
        **{k: _rate(add_up(r[k] for r in measured), len(measured)) for k in fields},
        "false_answers": len(rows) - len(measured) - correct,
        "abstention_precision": _rate(correct, sum(not r["answered"] for r in rows)),
        "abstention_recall": _rate(correct, len(rows) - len(measured)),
    }


async def evaluate(
    retriever: Any, *, queries: Sequence[Mapping[str, Any]], revision: str, as_of: str | None = None, k: int = 5, budget_tokens: int = 600,
    metrics: bool = False,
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
    With metrics=True, primary ranks exclude supplemental disputes. Citation recall counts only packed citations that
    resolve to the exact expected passage and digest. These are additional metrics alongside the historical report.
    """
    rows, ms, cited, invalid = [], [], 0, 0
    detail = {"include_ranking": True} if metrics else {}
    for q in queries:
        when, filters = q.get("as_of") or as_of, {"filters": q["filters"]} if q.get("filters") else {}
        started = perf_counter()
        r = await retriever.search(query=q["query"], revision=revision, as_of=when, k=k, **filters, **detail)
        ms.append((perf_counter() - started) * 1000)
        pack = pack_context(query=q["query"], result=r, budget_tokens=budget_tokens)
        packed = [c["id"] for c in pack["citations"]] if pack["ok"] else []
        valid_ids = set()
        for p in r["passages"]:
            cited += 1
            x = retriever.resolve(p["source"], as_of=when)
            valid = x["ok"] and x["text"] == p["text"] and sha256(x["text"]) == p["digest"]
            invalid += not valid
            if valid and metrics and x.get("id") == p["id"] and x.get("digest") == p["digest"]:
                valid_ids.add(p["id"])
        row = _row(q, r, packed)
        if metrics:
            expected = set(q["expected"])
            row["ranking_metrics"] = _rank_metrics(expected, r.get("ranking", ()), k, valid_ids.intersection(packed)) if expected else None
        rows.append(row)
    kinds = dict.fromkeys(q["kind"] for q in queries)

    def report(group: list[Row]) -> Row:
        return {**_score(group), **(_quality_at_k(group) if metrics else {})}

    return {
        "k": k, "budget_tokens": budget_tokens, "query_digest": digest(queries), **report(rows), "citations": cited, "invalid_citations": invalid,
        "latency_ms": {"p50": _percentile(ms, 0.5), "p95": _percentile(ms, 0.95)},
        "by_kind": {kind: report([r for r in rows if r["kind"] == kind]) for kind in kinds}, "rows": rows,
    }
