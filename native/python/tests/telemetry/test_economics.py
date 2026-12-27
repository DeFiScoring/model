from __future__ import annotations

from typing import Any

from telemetry.telemetry_support import RATES, reviewed, settled

from dsi_intelligence.telemetry.economics import accepted_tasks, cost_report, percentile, rounded


def picked(r: dict[str, Any], *names: str) -> list[Any]:
    return [r[n] for n in names]


def test_cost_counts_retries_and_rejected_work_and_only_an_independent_review_accepts() -> None:
    events = [
        settled("a", 0, outcome="failed"), settled("a", 1), settled("b", 0), settled("c", 0), reviewed("a", "r1", "accepted"),
        reviewed("b", "r1", "rejected"), reviewed("c", "writer", "accepted"),
    ]
    writers = {k: ["writer"] for k in "abc"}
    assert accepted_tasks(events, writers=writers) == ["a"]
    r = cost_report(events, RATES, writers=writers)
    # 4 h x 0.10 + 0.4 kWh x 0.20 + 1.5 h x 60 = 0.40 + 0.08 + 90
    assert picked(r, "total_micros", "per_accepted_micros") == [90_480_000, 90_480_000]
    assert picked(r, "attempts", "failed_attempts", "accepted", "per_accepted_status") == [4, 1, 1, "known"]
    # Without a list of writers, a self-review looks like an independent one.
    unknown = cost_report([settled("a", 0), reviewed("a", "r1", "accepted")], RATES)
    assert picked(unknown, "accepted", "per_accepted_micros", "per_accepted_status", "missing") == [0, None, "unknown", ["writers"]]


def test_work_that_was_reserved_and_never_settled_makes_the_cost_unknown() -> None:
    events = [
        {"kind": "reserve", "task_id": "a", "attempt": 0, "reservation_id": "a:0"}, settled("a", 1, reservation_id="a:1"),
        reviewed("a", "r", "accepted", attempt=1),
    ]
    r = cost_report(events, RATES, writers={"a": ["w"]})
    assert picked(r, "unsettled_attempts", "total_micros", "per_accepted_status", "missing") == [1, None, "unknown", ["unsettled_attempts"]]
    closed = [*events, settled("a", 0, outcome="orphaned", reservation_id="a:0")]
    assert cost_report(closed, RATES, writers={"a": ["w"]})["per_accepted_status"] == "known"


def test_a_rejected_attempt_that_is_repaired_counts_as_one_accepted_task_with_the_cost_of_both() -> None:
    writers = {"a": ["w"]}

    def at(attempt: int, decision: str, actor: str = "r1") -> dict[str, Any]:
        return reviewed("a", actor, decision, attempt=attempt)

    events = [settled("a", 0), at(0, "rejected"), settled("a", 1), at(1, "accepted")]
    r = cost_report(events, RATES, writers=writers)
    assert picked(r, "attempts", "accepted", "per_accepted_status") == [2, 1, "known"] and r["per_accepted_micros"] == r["total_micros"]
    ran = [settled("a", 0), settled("a", 1)]
    for reviews in (
        [at(0, "accepted"), at(1, "rejected")], [at(1, "accepted"), at(1, "rejected", "r2")], [at(0, "rejected"), at(1, "accepted", "w")],
        [at(1, "accepted"), reviewed("a", "r2", "rejected")],  # a rejection of the whole task stays
    ):
        assert accepted_tasks(reviews, writers=writers) == accepted_tasks([*ran, *reviews], writers=writers) == []
    nobody = cost_report(events, RATES, writers={"a": []})
    assert picked(nobody, "accepted", "per_accepted_status", "missing") == [0, "unknown", ["writers"]]


def test_a_missing_input_makes_cost_unknown_and_zero_acceptances_make_it_undefined() -> None:
    events = [settled("a", 0, energy_wh=None), reviewed("a", "r", "accepted")]
    r = cost_report(events, RATES, writers={"a": ["w"]})
    assert picked(r, "total_micros", "per_accepted_status", "missing") == [None, "unknown", ["energy_wh"]]
    del events[0]["energy_wh"]
    assert cost_report(events, RATES, writers={"a": ["w"]}) == r, "absent and null are both unknown"
    assert "services_micros" in cost_report(events, {})["missing"]
    none = cost_report([settled("a", 0), reviewed("a", "r", "rejected")], RATES)
    assert picked(none, "per_accepted_micros", "per_accepted_status") == [None, "undefined"]
    timeless = settled("a", 0)
    del timeless["wall_ms"]
    assert picked(cost_report([timeless], RATES), "total_micros", "missing") == [None, ["wall_ms"]]


def test_percentiles_use_nearest_rank_and_report_missing_values() -> None:
    assert percentile([], 95) is None
    assert percentile([5, 1, 3], 50) == 3
    assert percentile(range(1, 101), 95) == 95
    assert cost_report([settled("a", 0, ttft_ms=None), settled("b", 0, ttft_ms=4)], RATES)["latency_ms"]["ttft"]["missing"] == 1
    assert [rounded(v) for v in (0.5, 1.5, 2.5, -0.5, -1.5, 0.49999999999999994)] == [1, 2, 3, 0, -1, 0]


def test_an_acceptance_of_work_that_never_ran_or_failed_is_not_counted_and_makes_the_cost_per_task_unknown() -> None:
    def of(task: str, *attempt: int) -> dict[str, Any]:
        return reviewed(task, "r", "accepted", **({"attempt": attempt[0]} if attempt else {}))

    def get(*events: dict[str, Any]) -> list[Any]:
        r = cost_report(events, RATES, writers={"a": ["w"], "b": ["w"]})
        return picked(r, "accepted", "per_accepted_micros", "per_accepted_status", "missing")

    unclear = [None, "unknown", ["accepted_work"]]
    assert get(settled("a", 0), of("a", 0), of("b", 0)) == [1, *unclear]
    assert get(settled("a", 0), of("a", 7)) == [0, *unclear]
    for outcome in ("failed", "orphaned"):
        assert get(settled("a", 0, outcome=outcome), of("a", 0)) == [0, *unclear]
    assert get(settled("a", 0), settled("a", 1, outcome="failed"), of("a")) == [0, *unclear]
    assert get(settled("a", 0, outcome="failed"), settled("a", 1), of("a"))[0] == 1
    assert get(settled("a", 0), {**of("a", 0), "actor": "W"})[0] == 0, "a writer under another spelling is still the writer"
