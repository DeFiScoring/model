"""Who has to have rows: a history without its failed entities must not pass as a whole one. All data is made up."""

from __future__ import annotations

from copy import deepcopy
from functools import cache
from types import SimpleNamespace
from typing import Any

import pytest

from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.times import iso
from dsi_intelligence.specialists.quant_lab import command
from dsi_intelligence.specialists.quant_lab.cohort import compare, read_cohort
from dsi_intelligence.specialists.quant_lab.experiment import run_experiment
from dsi_intelligence.specialists.quant_lab.features import Example
from dsi_intelligence.specialists.quant_lab.synthetic import DAY, ENDS, LISTED, START, dataset, survivors_only
from dsi_intelligence.specialists.quant_lab.tool import lab_tool

Json = dict[str, Any]


def day(n: float) -> str:
    return iso(START + int(n * DAY))


def member(entity: str, start: float = 0, end: float | None = None, *, listed: float | None = None, known: float | None = None) -> Json:
    late = end if known is None else known
    return {
        "entity": entity, "eligible_from": day(start), "eligible_known_at": day(start if listed is None else listed), "ended_at": None if end is None else day(end),
        "ended_known_at": None if late is None else day(late), "end_reason": None if end is None else "wound_down"}


def cohort(*members: Json, gaps: tuple[Json, ...] = ()) -> Json:
    return {"schema": "dsi.lab-cohort.v1", "members": list(members), "gaps": list(gaps)}


def on(n: float, *members: Json) -> set[str]:
    return read_cohort(cohort(*members)).at(START + int(n * DAY))


def example(entity: str, n: float) -> Example:
    at = START + int(n * DAY)
    return Example(entity, at, "g", {"a": 1.0}, "normal", at + 1, (), at)


def check(c: Json, have: dict[str, list[int]], dates: range, *, until: float = 100, entities: set[str] | None = None) -> tuple[list[tuple[str, int]], Json]:
    examples = [example(e, n) for e, days in have.items() for n in days]
    times = [START + n * DAY for n in dates]
    kept, report = compare(read_cohort(c), examples, entities or set(have), times, span=3 * DAY, until=START + int(until * DAY))
    return [(e.entity, (e.at - START) // DAY) for e in kept], report


def code_of(work: Any) -> tuple[str, str] | None:
    try:
        work()
    except DsiError as e:
        return e.kind, e.code
    return None


@cache
def _whole() -> Json:
    return dataset("wind-down")


@cache
def result() -> Json:
    return run_experiment(_whole())


def whole() -> Json:
    return deepcopy(_whole())


# --- who was in at a date -------------------------------------------------------------------------------------------------


def test_a_date_uses_only_what_was_known_then() -> None:
    late_listing, late_end = member("a", 10, listed=20), member("b", 0, 30, known=35)
    assert [on(n, late_listing) for n in (9, 10, 19.9, 20)] == [set(), set(), set(), {"a"}]
    assert [on(n, late_end) for n in (0, 29.9, 30, 34.9, 35)] == [{"b"}, {"b"}, {"b"}, {"b"}, set()]
    # An end that was announced early does not remove anybody before it happens.
    assert [on(n, member("c", 0, 30, known=5)) for n in (6, 29.9, 30)] == [{"c"}, {"c"}, set()]


def test_an_entity_that_returns_and_two_changes_on_one_boundary() -> None:
    twice = (member("a", 0, 20), member("a", 40))
    assert [on(n, *twice) for n in (19.9, 20, 39.9, 40)] == [{"a"}, set(), set(), {"a"}]
    both = (member("a", 0, 20), member("a", 20), member("b", 0, 20), member("c", 20))
    assert [on(n, *both) for n in (19.9, 20)] == [{"a", "b"}, {"a", "c"}]
    c = read_cohort(cohort(*twice, member("b", 0, 20)))
    assert c.ended(START + 100 * DAY) == {"b"} and c.ended(START + 19 * DAY) == set()


def test_future_return_does_not_change_the_ended_count_as_of_an_earlier_date() -> None:
    c = read_cohort(cohort(member("a", 0, 20, known=22), member("a", 40, listed=45)))
    assert c.ended(START + 21 * DAY) == set()
    assert c.ended(START + 44 * DAY) == {"a"}
    assert c.ended(START + 45 * DAY) == set()


def test_future_disclosure_cannot_excuse_an_earlier_missing_observation() -> None:
    days = [10, 11, 12, 13]
    available = {"a": days, "b": days[:-1]}
    late_end = cohort(member("a"), member("b", 0, 15, known=17))
    assert code_of(lambda: check(late_end, available, days, until=16)) == ("refused", "cohort_entity_without_rows")
    assert check(late_end, available, days, until=17)[1]["gaps"] == [{"entity": "b", "reason": "ended", "dates": 1}]
    gap = {"entity": "b", "from": day(13), "to": day(14), "known_at": day(17), "reason": "late_notice"}
    late_gap = cohort(member("a"), member("b"), gaps=(gap,))
    assert code_of(lambda: check(late_gap, available, days, until=16)) == ("refused", "cohort_entity_without_rows")
    assert check(late_gap, available, days, until=17)[1]["gaps"] == [{"entity": "b", "reason": "late_notice", "dates": 1}]


@pytest.mark.parametrize(("c", "want"), [
    (cohort(member("a"), member("a")), ("refused", "cohort_member_twice")),
    (cohort(member("a", 0, 20), member("a", 19)), ("refused", "cohort_member_twice")),
    (cohort(member("a", 20, 20)), ("refused", "cohort_end_before_start")),
    (cohort(), ("usage", "bad_cohort")),
    ({**cohort(member("a")), "more": 1}, ("usage", "bad_cohort")),
    (cohort({**member("a", 0, 20), "end_reason": None}), ("usage", "bad_cohort_member")),
    (cohort({**member("a", 0, 20), "ended_known_at": None}), ("usage", "bad_cohort_member")),
    (cohort({**member("a", 0, 20), "end_reason": "Gone away"}), ("usage", "bad_cohort_member")),
    (cohort(member("A b")), ("usage", "bad_cohort_member")),
    (cohort({**member("a"), "eligible_from": "yesterday"}), ("usage", "bad_cohort_time")),
    (cohort(member("a"), gaps=({"entity": "b", "from": day(1), "to": day(2), "reason": "outage"},)), ("usage", "bad_cohort_gap")),
    (cohort(member("a"), gaps=({"entity": "a", "from": day(2), "to": day(2), "reason": "outage"},)), ("usage", "bad_cohort_gap")),
    (cohort(member("a"), gaps=({"entity": "a", "from": day(1), "to": day(2), "reason": ""},)), ("usage", "bad_cohort_gap")),
])
def test_a_cohort_that_cannot_be_right_is_refused(c: Json, want: tuple[str, str]) -> None:
    assert code_of(lambda: read_cohort(c)) == want


# --- who has examples -----------------------------------------------------------------------------------------------------


def test_every_missing_date_has_a_recorded_reason_or_there_is_no_result() -> None:
    dates, all_days = range(10, 20), list(range(10, 20))
    c = cohort(member("a"), member("b"))
    assert check(c, {"a": all_days, "b": all_days}, dates)[1]["gaps"] == []
    without = {"a": all_days, "b": [n for n in all_days if n != 14]}
    with pytest.raises(DsiError, match=r"cohort_entity_without_rows: b$"):
        check(c, without, dates)

    def outage(a: float, b: float) -> Json:
        return cohort(member("a"), member("b"), gaps=({"entity": "b", "from": day(a), "to": day(b), "reason": "source_outage"},))

    assert check(outage(14, 15), without, dates)[1]["gaps"] == [{"entity": "b", "reason": "source_outage", "dates": 1}]
    # The reason holds for its own dates only, and its end is not one of them.
    assert code_of(lambda: check(outage(13, 14), without, dates)) == code_of(lambda: check(outage(15, 16), without, dates)) == ("refused", "cohort_entity_without_rows")


def test_an_entity_without_a_single_row_and_one_that_nobody_listed() -> None:
    days = list(range(10, 20))
    assert code_of(lambda: check(cohort(member("a"), member("b")), {"a": days}, range(10, 20))) == ("refused", "cohort_entity_without_rows")
    assert code_of(lambda: check(cohort(member("a")), {"a": days, "b": days}, range(10, 20))) == ("refused", "entity_outside_the_cohort")
    # It is enough that the rows name it, also when no example came of them.
    assert code_of(lambda: check(cohort(member("a")), {"a": days}, range(10, 20), entities={"a", "b"})) == ("refused", "entity_outside_the_cohort")


def test_an_end_explains_only_the_dates_whose_horizon_passes_it() -> None:
    c, days = cohort(member("a"), member("b", 0, 15, known=17)), list(range(10, 20))
    kept, r = check(c, {"a": days, "b": [10, 11, 12, 13]}, range(10, 20))
    # Day 12 ends exactly with the entity. Days 13 to 16 reach past the end, and day 13 has a label from the days before it.
    assert r["gaps"] == [{"entity": "b", "reason": "ended", "dates": 3}] and r["label_cut_short_by_an_end"] == 1
    assert (r["expected"], r["with_example"], r["ended"], ("b", 13) in kept) == (17, 14, 1, True)
    assert code_of(lambda: check(c, {"a": days, "b": [10, 11]}, range(10, 20))) == ("refused", "cohort_entity_without_rows")
    # An entity that is back within the horizon has a label again.
    back = cohort(member("a"), member("b", 0, 15, known=17), member("b", 16))
    assert code_of(lambda: check(back, {"a": days, "b": [10, 11, 12]}, range(10, 20))) == ("refused", "cohort_entity_without_rows")


def test_rows_from_before_the_listing_are_not_used_and_unfinished_dates_are_not_asked_for() -> None:
    days = list(range(10, 20))
    kept, r = check(cohort(member("a", 0, listed=15)), {"a": days}, range(10, 20))
    assert kept == [("a", n) for n in range(15, 20)] and r["not_eligible_then"] == 5
    _, r = check(cohort(member("a")), {"a": days[:5]}, range(10, 20), until=17)
    assert (r["dates"], r["expected"]) == (5, 5)


# --- the experiment -------------------------------------------------------------------------------------------------------


def test_leaving_out_the_ended_entities_makes_the_candidate_look_better() -> None:
    clean = run_experiment(survivors_only(whole()))
    a, b = result()["models"]["logistic"], clean["models"]["logistic"]
    assert b["brier"] < a["brier"] - 0.05
    # Survivors also improve the registered prior-rate baseline. The candidate's apparent edge is smaller.
    assert b["gain_over_reference"]["mean"] < a["gain_over_reference"]["mean"] - 0.01
    sides = a["ended_and_living"]
    assert sides["ended"]["error"] > 2 * sides["living"]["error"] and b["ended_and_living"]["ended"] == {"n": 0, "error": None}
    # On the entities that both runs test, the cleaned history helps nothing.
    assert sides["living"]["n"] == b["ended_and_living"]["living"]["n"] and sides["living"]["error"] < b["brier"]
    assert sides["ended"]["n"] + sides["living"]["n"] == a["n"]
    total = sides["ended"]["n"] * sides["ended"]["error"] + sides["living"]["n"] * sides["living"]["error"]
    assert total / a["n"] == pytest.approx(a["brier"], abs=1e-5)


@pytest.mark.parametrize("n", ENDS)
def test_removing_the_rows_of_an_ended_entity_ends_the_run(n: int) -> None:
    d = whole()
    d["rows"] = [r for r in d["rows"] if r["entity"] != f"entity-{n}"]
    with pytest.raises(DsiError, match=f"cohort_entity_without_rows: entity-{n}$"):
        run_experiment(d)


def test_the_made_up_history_has_the_ends_that_it_says() -> None:
    r = result()["survivorship"]
    assert (r["status"], r["entities"], r["ended"], r["expected"] - r["with_example"]) == ("checked", 13, len(ENDS), sum(g["dates"] for g in r["gaps"]))
    assert {g["entity"] for g in r["gaps"]} == {f"entity-{n}" for n in ENDS} and {g["reason"] for g in r["gaps"]} == {"ended"}
    # Decisions start at noon of day 14, and the listing came at midnight.
    assert r["not_eligible_then"] == sum(day_listed - 14 for day_listed in LISTED.values())


def test_the_digest_covers_the_cohort() -> None:
    d = whole()
    d["cohort"]["members"][0]["eligible_from"] = day(1)
    other = run_experiment(d)
    assert other["models"] == result()["models"] and other["digest"] != result()["digest"]


def test_a_run_without_a_cohort_says_so_everywhere() -> None:
    d = whole()
    del d["cohort"]
    r = run_experiment(d)
    assert r["survivorship"]["status"] == r["model_card"]["survivorship"] == "survivorship_unchecked"
    assert all(m["ended_and_living"] is None for m in r["models"].values())
    assert result()["model_card"]["survivorship"] == "checked"

    def receipt(e: Json) -> Json:
        return lab_tool([e])({"method": "lab.experiment.summary", "inputs": {"experiment": e["digest"], "model": "logistic"}})

    assert (receipt(r)["status"], receipt(r)["reason"], receipt(r)["output"]["survivorship"]) == ("partial", "survivorship_unchecked", "survivorship_unchecked")
    assert (receipt(result())["status"], receipt(result())["reason"]) == ("ok", None)


def test_the_command_shows_both_numbers() -> None:
    out: list[str] = []
    assert command.run(["survivorship"], SimpleNamespace(out=out.append)) == 0
    text = "".join(out)
    clean = run_experiment(survivors_only(whole()))
    assert text.startswith("Research only.") and "which is the mistake" in text
    assert all(f"brier {r['models']['logistic']['brier']}" in text for r in (result(), clean))
