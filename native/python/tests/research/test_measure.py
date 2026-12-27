"""The measurement does its work at both sizes. Times are no part of a test, because they belong to a machine."""

from __future__ import annotations

import pytest
from legacy import legacy, needs_legacy
from research.measure import compare, measure

PARTS = {"intake": "files", "release": "records", "graph": "relations", "memory": "entries", "research": "sources"}


@pytest.fixture(scope="module")
def small():
    return measure(size=0.02, runs=1)


def test_the_measurement_does_its_work_at_both_sizes_a_revoked_record_is_gone_and_a_replay_leaves_the_answer_out(small) -> None:
    same = measure(size=0.02, runs=1)
    for part, count in PARTS.items():
        a, b = small[part]
        assert b[count] > a[count], part
        assert [[x["input"], x["output"]] for x in small[part]] == [[x["input"], x["output"]] for x in same[part]], part
    assert [x["still_served"] for x in small["release"]] == [0, 0] and [x["left_out"] for x in small["memory"]] == [1, 1]
    assert all(x["expanded_mb"] > x["stored_mb"] or x["expanded_mb_per_s"] > 0 for x in small["intake"])


@needs_legacy
def test_both_implementations_measure_the_same_work(small) -> None:
    [r] = legacy([("test/research/measure.mjs", "measure", [{"size": 0.02, "runs": 1}])])
    for part, count in PARTS.items():
        # The two compress a workbook differently, so only the passages of an import can be compared.
        keys = (count, "output") if part == "intake" else (count, "input", "output")
        assert [[x[k] for k in keys] for x in r["ok"][part]] == [[x[k] for k in keys] for x in small[part]], part


@needs_legacy
def test_the_comparison_runs_every_part_in_both_at_both_sizes() -> None:
    rows = compare(size=0.02, runs=2)
    assert [(r["part"], r["in"]) for r in rows] == [(p, i) for p in ("memory", "research") for _ in range(2) for i in ("reference", "port")]
    assert all(r["peak_mb"] > 0 for r in rows)
