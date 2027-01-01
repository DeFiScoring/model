"""Judge the public synthetic drill through the independent evaluator. No runtime is imported."""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

FIXTURE = {
    "supported": {"status": "answered", "facts": {"amount_out": {"value": "90", "unit": "raw_token_units"},
                                                 "runbook": {"value": "second_source", "unit": ""}}, "missing": [], "reasons": []},
    "missing_source": {"status": "partial", "facts": {"amount_out": {"value": "90", "unit": "raw_token_units"}},
                       "missing": ["runbook"], "reasons": []},
}


def evaluate(at: str, observed: str, arms: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "native/python/eval"))
    from dsi_eval.portfolio.observe import observe

    return [
        {"arm": row["arm"], "case": row["case"], **observe(
            {"as_of": at, "expected": FIXTURE[row["case"]], "evidence": [
                {"id": row["source"], "observed_at": observed, "states": {"runbook": {"value": "second_source", "unit": ""}}},
            ] if row["source"] else []},
            row["answer"], receipts=row["receipts"], usage=row["usage"],
        )}
        for row in arms
    ]


if __name__ == "__main__":
    print(json.dumps(evaluate(**json.load(sys.stdin))))
