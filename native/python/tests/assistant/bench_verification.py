"""Paired reproduction on the two disclosed #284 corpora. Only scoring reads their answer labels."""

from __future__ import annotations

import asyncio
import json
from statistics import quantiles
from time import perf_counter

from dsi_intelligence.assistant.verification import CitationText, verify_claim
from dsi_intelligence.core.canonical import digest, sha256
from dsi_intelligence.knowledge.release.exclusion import exclusion_list
from dsi_intelligence.retrieval.bench.corpus import REVISION, load_cases, pools_of
from dsi_intelligence.retrieval.bench.support import SETS, gate_problems, summary
from dsi_intelligence.retrieval.rank import words
from dsi_intelligence.retrieval.retriever import create_retriever

AS_OF, K = "2026-03-01T00:00:00Z", 5
ARMS = ("always_refuse", "retrieval_only", "strict_citation")


def first_answer(query, available):
    """Freeze a single candidate from retrieval rank and sentence overlap without reading expected answers."""
    asked = set(words(query))
    options = []
    for passage in available:
        if passage["supported"]:
            for line in passage["text"].splitlines():
                text = line.strip().split(". ", 1)[0].removesuffix(".") + "."
                if 8 <= len(text) <= 300:
                    options.append((text, passage["id"]))
    return max(options, key=lambda x: len(asked & set(words(x[0]))), default=None)


async def evaluate(cases):
    retriever = create_retriever(**pools_of(cases, exclusion_list(version="verification")))
    rows, elapsed, invalid, cited = {a: [] for a in ARMS}, {a: [] for a in ARMS}, dict.fromkeys(ARMS, 0), dict.fromkeys(ARMS, 0)
    for spec in cases["questions"]:
        query, when = spec["query"], spec.get("as_of") or AS_OF
        started = perf_counter()
        found = await retriever.search(query=query, revision=REVISION, as_of=when, k=K)
        passages = {p["id"]: p for p in found["passages"]}
        proposed = first_answer(query, passages.values())
        baseline_ms = (perf_counter() - started) * 1000
        outcome, verify_ms = None, 0.0
        if proposed:
            claim, source = proposed
            before = perf_counter()
            outcome = verify_claim({"text": claim, "quote": claim, "evidence": [source]},
                                   {i: CitationText(i, p["text"], True) for i, p in passages.items()}, as_of=when)
            verify_ms = (perf_counter() - before) * 1000
        expected = set(spec["expected"])
        compound = spec.get("unanswered_part") is not None
        should_abstain = not expected or compound
        answers = {
            "always_refuse": (None, 0.0),
            "retrieval_only": (proposed, baseline_ms),
            "strict_citation": (proposed if outcome and outcome.outcome == "supported" else None, baseline_ms + verify_ms),
        }
        for arm, (answer, ms) in answers.items():
            elapsed[arm].append(ms)
            if answer is not None:
                p = passages[answer[1]]
                resolved = retriever.resolve(p["source"], as_of=when)
                invalid[arm] += not resolved["ok"] or sha256(resolved["text"]) != p["digest"]
                cited[arm] += 1
            hit = answer is not None and answer[1] in expected
            seen = len(expected.intersection(passages)) / len(expected) if expected else None
            rows[arm].append({"should_abstain": should_abstain, "abstained": answer is None, "right": hit and not should_abstain,
                              "found": 0 if expected and arm == "always_refuse" else seen, "other_part": hit if compound else None})
    for arm in ARMS:
        metrics = summary(rows[arm])
        correct = sum(row["right"] for row in rows[arm])
        metrics.update(citations=cited[arm], invalid_citations=invalid[arm])
        yield_report = {**metrics, "arm": arm, "k": K, "correct_answers": correct,
                        "p95_ms": round(quantiles(elapsed[arm], n=20, method="inclusive")[-1], 3),
                        "ms_per_correct_answer": round(sum(elapsed[arm]) / correct, 3) if correct else None,
                        "gate_misses": gate_problems(metrics), "questions_digest": digest(cases["questions"])}
        print(json.dumps(yield_report))


async def main():
    for name, file in SETS.items():
        print(json.dumps({"corpus": name, "file": file, "exposed": True, "local_verifier": "unavailable_no_admitted_candidate"}))
        await evaluate(load_cases(file))


if __name__ == "__main__":
    asyncio.run(main())
