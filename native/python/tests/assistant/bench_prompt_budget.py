"""Fixed synthetic packing comparison with complete prompt and output accounting."""

import json
from statistics import median, quantiles
from time import perf_counter

from dsi_intelligence.assistant.ask import build_messages, output_schema
from dsi_intelligence.assistant.prompt_budget import fit_evidence
from dsi_intelligence.inference.gateway import estimate_context

QUESTION = 'Which value belongs to the primary account, `0x0123456789abcdef`?'
RESERVE = 64
ITEMS = [
    {"evidence": {"id": "primary", "citations": [{"kind": "document"}]}, "proposal": None, "label": "E1",
     "text": 'The primary label is Azure. Tool description: amount 日本語 in USD, value 0.000123456.', "required": True},
    *[{"evidence": {"id": f"other-{n}", "citations": [{"kind": "document"}]}, "proposal": None, "label": f"E{n + 2}",
       "text": '{"synthetic_account":"identifier_' + str(n) + '", "note":"café — 東京"}'} for n in range(8)],
]


def count(items):
    payload = {"template": ["begin-of-dialogue", "assistant-prefill"], "messages": build_messages(QUESTION, items), "schema": output_schema()}
    return len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode()) + RESERVE


def estimate(items):
    return estimate_context(build_messages(QUESTION, items)) + RESERVE


def main():
    for capacity in (count(ITEMS[:1]) - 1, count(ITEMS[:4]), count(ITEMS)):
        for name, sizing in (("estimate", estimate), ("counted", count)):
            elapsed = []
            for _ in range(100):
                started = perf_counter()
                chosen = fit_evidence(ITEMS, lambda kept: sizing(kept) <= capacity)
                elapsed.append((perf_counter() - started) * 1000)
            tokens = count(chosen) if chosen else None
            print(json.dumps({"capacity": capacity, "arm": name, "pinned_completion_tokens": RESERVE,
                              "groups": len(chosen or []), "refused": chosen is None, "overflow": tokens is not None and tokens > capacity,
                              "total_tokens": tokens, "trials": len(elapsed), "p50_ms": round(median(elapsed), 4),
                              "p95_ms": round(quantiles(elapsed, n=20, method="inclusive")[-1], 4),
                              "correct_choice_available": bool(chosen and tokens <= capacity)}))


if __name__ == "__main__":
    main()
