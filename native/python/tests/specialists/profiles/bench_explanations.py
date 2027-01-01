"""Measure exact fidelity and readable context on fixed synthetic financial explanations.

Run with the installed domain and authority binaries configured. Scripted replies make the comparison reproducible.
"""

from __future__ import annotations

import argparse
import json
import math
import statistics
import tempfile
import time
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any

from domain_tools.world import World
from specialists.profiles.test_rust import NOW, SEEN, asks, go, ltv, tools

from dsi_intelligence.core.canonical import digest

Json = dict[str, Any]
Sentence = tuple[str, str, str]


@dataclass(frozen=True, slots=True)
class Example:
    task: Json
    control: Sentence
    field: str
    value: str
    unit: str
    mark: str
    mutations: tuple[tuple[str, Sentence], ...]


def examples() -> dict[str, Example]:
    unit = {"decimals": 0, "price": "1", "price_decimals": 0}

    def account(debt: str) -> Json:
        t = ltv()
        t["tools"][0]["inputs"] = {"collateral": [{**unit, "units": "9"}], "debts": [{**unit, "units": debt}]}
        return t

    comparison = "collateral: 9 SYNTH-USD\ndebt: 6 SYNTH-USD"
    computed, scenario = "computed_figure", "scenario_result"
    swap = asks(
        "liquidity-liquidation",
        "depth-under-stress",
        "liquidity.constant_product",
        {"amount_in": "100", "reserve_in": "1000", "reserve_out": "1000"},
        chain=None,
    )
    stale = asks(
        "oracle-integrity",
        "feed-freshness",
        "oracle.reading",
        {
            "rounds": [{"round": 7, "answer": "250000000", "updated_at": NOW - 7200}],
            "max_age_seconds": 3600,
        },
        chain=None,
    )
    return {
        "observed_ratio": Example(
            account("6"),
            (computed, "The ratio is 2/3.", "ratio: 2/3"),
            "ratio",
            "2/3",
            "ratio",
            "calculated",
            (
                ("unit", (computed, "The ratio is 2/3 percent.", "ratio: 2/3")),
                ("causal_attribution", (computed, "The ratio is 2/3 because the collateral price fell.", "ratio: 2/3")),
            ),
        ),
        "same_number_different_field": Example(
            account("9"),
            (computed, "The debt is 9 SYNTH-USD.", "debt: 9 SYNTH-USD"),
            "debt",
            "9",
            "SYNTH-USD",
            "calculated",
            (
                ("field", (computed, "The debt is 9 SYNTH-USD.", "collateral: 9 SYNTH-USD")),
                ("unit", (computed, "The debt is 9 bps.", "debt: 9 SYNTH-USD")),
            ),
        ),
        "debt_and_collateral": Example(
            account("6"),
            (computed, "The debt of 6 SYNTH-USD is less than the collateral of 9 SYNTH-USD.", comparison),
            "debt",
            "6",
            "SYNTH-USD",
            "calculated",
            (
                ("comparison", (computed, "The debt of 6 SYNTH-USD is greater than the collateral of 9 SYNTH-USD.", comparison)),
                ("field", (computed, "The debt of 9 SYNTH-USD is greater than the collateral of 6 SYNTH-USD.", comparison)),
            ),
        ),
        "simulated_swap": Example(
            swap,
            (scenario, "In this scenario the pool gives 90 raw token units.", "amount_out: 90"),
            "amount_out",
            "90",
            "raw_token_units",
            "simulated",
            (
                ("certainty", (scenario, "The pool gave 90 raw token units.", "amount_out: 90")),
                ("causal_attribution", (scenario, "In this scenario the pool gives 90 raw token units because the price rose.", "amount_out: 90")),
            ),
        ),
        "stale_price": Example(
            stale,
            (computed, "The price is stale, at an age of 7200 seconds.", "age: 7200"),
            "age",
            "7200",
            "seconds",
            "calculated",
            (
                ("certainty", (computed, "The answer is 250000000.", "answer: 250000000")),
                ("unit", (computed, "The price is stale, at an age of 7200 minutes.", "age: 7200")),
            ),
        ),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeat", type=int, default=3, choices=range(1, 21), metavar="1–20")
    repeat = parser.parse_args().repeat
    counts: Counter[str] = Counter()
    reports = []
    durations = []
    with tempfile.TemporaryDirectory() as directory:
        client = World(Path(directory)).connect()
        for name, case in examples().items():
            observed = replace(SEEN, deployment_id=case.task["subject"]["deployment"])
            tool = tools(client, admitted=(observed,))
            reference = None
            for _ in range(repeat):
                start = time.perf_counter_ns()
                valid = go(case.task, tool, case.control)
                assert len(valid["claims"]) == 1, (name, valid["answer"]["rejected_claims"])
                (claim,) = valid["claims"]
                bound = claim["calculation"]
                assert claim["text"] == case.control[1] and claim["mark"] == case.mark, name
                assert (bound["field"], bound["value"], bound["unit"]) == (case.field, case.value, case.unit), name
                assert bound["rust_receipt_digest"] and bound["observations"] == [observed.to_json()], name
                fingerprint = digest(bound)
                assert reference is None or reference == fingerprint, name
                reference = fingerprint
                for family, mutant in case.mutations:
                    result = go(case.task, tool, mutant)
                    assert not result["claims"], (name, family)
                    counts[family] += 1
                durations.append((time.perf_counter_ns() - start) / 1e6)
            reports.append(
                {
                    "case": name,
                    "control": case.control[1],
                    "field": case.field,
                    "value": case.value,
                    "unit": case.unit,
                    "mark": case.mark,
                    "binding_digest": reference,
                    "control_words": len(case.control[1].split()),
                }
            )
    print(
        json.dumps(
            {
                "controls_retained": len(reports) * repeat,
                "mutations_withheld": dict(sorted(counts.items())),
                "repeats": repeat,
                "cases": reports,
                "median_case_bundle_ms": round(statistics.median(durations), 3),
                "p95_case_bundle_ms": round(sorted(durations)[math.ceil(len(durations) * 0.95) - 1], 3),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
