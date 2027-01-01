"""The factor study: a frozen plan, a test that noise does not pass, and refusals. All data is made up."""

from __future__ import annotations

import asyncio
import json
import random
from copy import deepcopy
from functools import cache
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.times import iso, utc_ms
from dsi_intelligence.specialists.profiles.demo import CTX, scripted, task
from dsi_intelligence.specialists.profiles.run import run_specialist
from dsi_intelligence.specialists.quant_lab import command
from dsi_intelligence.specialists.quant_lab.factors import _interval, _orders, _ranks, _Table, _verdict, assess, freeze, holm, run_study
from dsi_intelligence.specialists.quant_lab.features import Example
from dsi_intelligence.specialists.quant_lab.synthetic import DAY, factor_history
from dsi_intelligence.specialists.quant_lab.tool import lab_tool

Json = dict[str, Any]
LOCK = Path(__file__).parent / "scoped-result-lock.v3.json"


@cache
def _history() -> Json:
    return factor_history()


def history() -> tuple[Json, Json]:
    h = deepcopy(_history())
    return h["data"], h["plan"]


def frozen(d: Json, plan: Json) -> Json:
    return freeze(plan, manifest=d["manifest"], cohort=d["cohort"], times=d["times"], until=d["until"])


@cache
def result() -> Json:
    d, plan = history()
    s = frozen(d, plan)
    return run_study(d, s, frozen_digest=s["digest"])


def code_of(work: Any) -> tuple[str, str] | None:
    try:
        work()
    except DsiError as e:
        return e.kind, e.code
    return None


def one(entity: str, at: int, x: Json, y: Any, last: Any = None) -> Example:
    return Example(entity, at, "g", x, y, at + 1, (), at, last_label=last)


def study(*names: str, **over: Any) -> Json:
    factors = [{"name": n, "sign": 1, "why": "test"} for n in names]
    return {"factors": factors, "min_entities": 5, "min_dates": 5, "block_dates": 3, "draws": 199, "seed": "s", "tests": len(names), "regimes": [], **over}


def world(seed: int, *, entities: int = 16, dates: int = 24, ends: bool = False, pull: float = 0.0) -> list[Example]:
    """`fixed` never moves, `slow` hardly does, `quick` always does. The outcome has a level of its own and moves slowly."""
    r, out = random.Random(seed), []
    for i in range(entities):
        fixed, slow, base, away = (r.gauss(0, 1) for _ in range(4))
        for t in range(r.randrange(6, dates) if ends and i % 3 == 0 else dates):
            slow, away, quick = 0.95 * slow + r.gauss(0, 0.31), 0.95 * away + r.gauss(0, 0.31), r.gauss(0, 1)
            out.append(one(f"e{i:02}", t, {"fixed": fixed, "slow": slow, "quick": quick}, base + away + pull * quick, away))
    return out


# --- noise and a planted relation -----------------------------------------------------------------------------------------


@pytest.mark.parametrize("ends", [False, True])
def test_noise_is_no_finding_at_the_stated_error_rate(ends: bool) -> None:
    seeds, wrong, dates_alone = 200, 0, 0
    for seed in range(seeds):
        r = assess(world(seed, ends=ends), study("fixed", "slow", "quick", seed=str(seed)), normal=None)
        wrong += any(f["verdict"] != "no_relation_shown" for f in r.values())
        dates_alone += not r["fixed"]["interval"]["low"] <= 0 <= r["fixed"]["interval"]["high"]
    # At a rate of 5%, 10 are expected, and more than 19 come less than once in 200 such tests. The seeds are fixed, so it cannot flicker.
    assert wrong <= 19
    # Why the histories are swapped: drawing the dates again calls a value that never moves a finding in most worlds.
    assert dates_alone > seeds / 2


def test_a_planted_relation_is_found_and_lost_with_fewer_entities() -> None:
    r = result()["factors"]
    assert (r["pull"]["verdict"], r["echo"]["verdict"]) == ("relation_shown", "relation_shown")
    assert (r["habit"]["verdict"], r["chatter"]["verdict"]) == ("no_relation_shown", "no_relation_shown")
    assert r["pull"]["mean"] > r["echo"]["mean"] > 0.1 and r["pull"]["beyond_the_last_outcome"] > 0.05
    # `echo` is `pull` with noise, and the others say so. Nothing explains the noise.
    assert r["echo"]["explained_by_the_others"] > 0.3 and r["chatter"]["explained_by_the_others"] < 0.05
    assert [s["entities"] for s in r["pull"]["fewer_entities"]["steps"]] == [32, 24, 16, 8]
    h = factor_history("seed-1", strength=0.1)
    s = frozen(h["data"], h["plan"])
    weak = run_study(h["data"], s, frozen_digest=s["digest"], only=["pull"])["factors"]["pull"]
    assert weak["verdict"] == "relation_shown" and weak["mean"] < 0.3 and weak["fewer_entities"]["lost_at"] == 24
    assert [x["shown"] for x in weak["fewer_entities"]["steps"]][:2] == [True, False]
    low, high = r["habit"]["swapped_histories"]["low"], r["habit"]["swapped_histories"]["high"]
    assert low < 0 < high and not low <= r["pull"]["mean"] <= high
    assert [x["name"] for x in r["pull"]["regimes"]] == ["early", "late"] and sum(x["dates"] for x in r["pull"]["regimes"]) == r["pull"]["dates"]


def test_the_expected_sign_and_every_try_count() -> None:
    es = world(1, pull=2.0)
    assert assess(es, study("quick"), normal=None)["quick"]["verdict"] == "relation_shown"
    against = study("quick")
    against["factors"][0]["sign"] = -1
    assert assess(es, against, normal=None)["quick"]["verdict"] == "relation_against_the_expected_sign"
    # A small chance is not enough when the interval of the dates holds zero.
    assert _verdict(0.2, {"low": -0.1, "high": 0.4}, 0.001, 1) == "no_relation_shown"
    # The smallest chance that 199 orders can give is 1/200. After eleven tries it is above 5%.
    r = assess(es, study("quick", tests=11), normal=None)["quick"]
    assert (r["chance"], r["corrected_chance"], r["verdict"]) == (0.005, pytest.approx(0.055), "no_relation_shown")
    assert holm([0.01, 0.04, 0.03], 4) == pytest.approx([0.04, 0.09, 0.09]) and holm([0.5, 0.01], 2) == [0.5, 0.02]


# --- ranks, dates and gaps ------------------------------------------------------------------------------------------------


def test_ranks_by_hand() -> None:
    assert _ranks([3.0, 1.0, 1.0]) == pytest.approx([1 / 1.5**0.5, -0.5 / 1.5**0.5, -0.5 / 1.5**0.5])
    assert _ranks([2.0, None, 9.0]) == pytest.approx([-(0.5**0.5), 0.0, 0.5**0.5])
    assert _ranks([4.0, 4.0]) is None and _ranks([None, None]) is None


def test_swapping_histories_equals_a_plain_second_calculation() -> None:
    es = world(3, ends=True, entities=9)
    days: dict[int, list[Example]] = {}
    for e in es:
        days.setdefault(e.at, []).append(e)
    t = _Table(days, lambda e: e.x["slow"], None, 5)
    orders = _orders(sorted({e.entity for e in es}), 20, "x")
    for order, got in zip(orders, t.swapped(orders), strict=True):
        means = []
        for _, who, x, y in t.rows:
            partner = {}
            for e in who:
                to = order[e]
                while to not in who:
                    to = order[to]
                partner[e] = to
            assert sorted(partner.values()) == sorted(who)
            means.append(sum(x[who.index(e)] * y[who.index(partner[e])] for e in who))
        assert got == pytest.approx(sum(means) / len(means))


def test_dates_that_say_nothing_are_left_out_with_their_reason() -> None:
    es = [one(f"e{i}", t, {"a": float(i)}, float(i)) for t in range(10) for i in range(6)]
    for e in es:
        if e.at == 0 and e.entity > "e3":
            e.x["a"] = None
        if e.at == 1:
            e.x["a"] = 7.0
        if e.at == 2:
            e.y = 1.0
    r = assess(es, study("a"), normal=None)["a"]
    assert r["skipped"] == {"too_few_entities": 1, "factor_equal_or_missing": 1, "outcome_equal": 1} and (r["dates"], r["mean"]) == (7, pytest.approx(1))
    assert assess(es, study("a", min_dates=8), normal=None)["a"]["verdict"] == "too_few_dates"
    es[-1].newest = es[-1].at + 1
    assert code_of(lambda: assess(es, study("a"), normal=None)) == ("refused", "leakage_found")


def test_classes_count_as_something_happened_or_not() -> None:
    es = [one(f"e{i}", t, {"a": float(i)}, "stress" if i > 3 else "normal", "normal") for t in range(10) for i in range(6)]
    r = assess(es, study("a"), normal="normal")["a"]
    assert r["mean"] > 0.8 and r["last_outcome"] is None


def test_overlapping_horizons_do_not_narrow_the_interval() -> None:
    wide, plain = 0.0, 0.0
    for seed in range(30):
        r = random.Random(seed)
        single = [r.gauss(0, 1) for _ in range(30)]
        # Each value stands three times, as when three dates share one outcome.
        copied = [v for v in single for _ in range(3)]

        def width(values: list[float], block: int, seed: int = seed) -> float:
            i = _interval(values, block, str(seed))
            return i["high"] - i["low"]

        wide += width(copied, 3) / width(single, 1)
        plain += width(copied, 1) / width(single, 1)
    # Blocks that start anywhere cut some of the copies in two, so a part of the width is lost. Single dates lose far more.
    assert wide / 30 > 0.8 > 0.65 > plain / 30


# --- the freeze -----------------------------------------------------------------------------------------------------------


def test_the_study_is_frozen_without_any_row() -> None:
    d, plan = history()
    s = frozen(d, plan)
    assert s["tests"] == 5 and "rows" not in json.dumps(s)
    with pytest.raises(TypeError):
        freeze(plan, manifest=d["manifest"], cohort=d["cohort"], times=d["times"], until=d["until"], rows=d["rows"])  # type: ignore[call-arg]


def test_a_factor_outside_the_frozen_study_and_every_later_change_are_refused() -> None:
    d, plan = history()
    s = frozen(d, plan)
    run = lambda data=d, st=s, **k: code_of(lambda: run_study(data, st, frozen_digest=s["digest"], **k))
    assert run(only=["colour"]) == ("refused", "factor_not_in_the_frozen_study")
    changed = ("refused", "study_changed_after_the_freeze")
    assert run(st={**s, "factors": s["factors"][:1]}) == run(st={**s, "seed": "luckier"}) == run(st={**s, "digest": "0" * 64}) == changed
    # A second freeze has another digest than the one that was written down.
    assert run(st=frozen(d, {**plan, "factors": plan["factors"][:3], "dropped": [*plan["dropped"], {"name": "chatter", "reason": "late"}]})) == changed
    other = ("refused", "data_differs_from_the_frozen_study")
    assert run(data={**d, "times": d["times"][:-1]}) == run(data={**d, "until": d["until"] + 1}) == other
    fewer = {**d["cohort"], "members": d["cohort"]["members"][1:]}
    assert run(data={**d, "cohort": fewer}) == other
    manifest = deepcopy(d["manifest"])
    manifest["features"][0]["transform"] = "mean"
    assert run(data={**d, "manifest": manifest}) == other
    assert run(data={**d, "manifest": {**d["manifest"], "synthetic": False}}) == ("refused", "real_data_run_not_authorized")


@pytest.mark.parametrize(("change", "want"), [
    (lambda p: p["factors"].pop(), ("refused", "feature_not_in_the_study")),
    (lambda p: p["factors"].append({"name": "new", "sign": 1, "why": "x"}), ("usage", "factor_without_a_feature")),
    (lambda p: p["dropped"].append({"name": "pull", "reason": "x"}), ("usage", "factor_twice")),
    (lambda p: p["factors"][0].update(sign=0), ("usage", "bad_factor_plan")),
    (lambda p: p["dropped"][0].update(reason=""), ("usage", "bad_factor_plan")),
    (lambda p: p["regimes"].reverse(), ("usage", "bad_factor_plan")),
    (lambda p: p.update(min_entities=4), ("usage", "bad_factor_plan")),
    (lambda p: p.update(more=1), ("usage", "bad_factor_plan")),
    (lambda p: p.update(block_dates=1), ("refused", "block_shorter_than_the_horizon")),
    (lambda p: p.update(draws=99, dropped=[{"name": f"d{i}", "reason": "x"} for i in range(2)]), ("refused", "too_few_draws_for_so_many_tests")),
])
def test_a_plan_that_cannot_hold_is_refused(change: Any, want: tuple[str, str]) -> None:
    d, plan = history()
    change(plan)
    assert code_of(lambda: frozen(d, plan)) == want


def test_a_late_factor_and_a_late_outcome_are_not_used_early(reidentify_rows) -> None:
    d, plan = history()
    s = frozen(d, plan)
    first = d["times"][0]
    for r in d["rows"]:
        if utc_ms(r["event_at"]) <= first:
            r["known_at"] = r["fetched_at"] = iso(first + DAY)
    reidentify_rows(d["rows"])
    late = run_study(d, s, frozen_digest=s["digest"])["factors"]["pull"]
    assert late["skipped"]["too_few_entities"] == 1 and late["each_date"][1:] == result()["factors"]["pull"]["each_date"][2:]
    d, plan = history()
    # The last outcomes arrive after the end of the study, so these dates have none.
    for r in d["rows"]:
        if utc_ms(r["event_at"]) > d["times"][-1]:
            r["known_at"] = r["fetched_at"] = iso(d["until"] + 1)
    updated = run_study(d, s, frozen_digest=s["digest"])
    assert updated["left_out"]["label_missing"] > 0
    assert {g["reason"] for g in updated["survivorship"]["gaps"]} >= {"censored"}


# --- the result and its reader --------------------------------------------------------------------------------------------


def test_a_study_repeats_and_says_what_it_is() -> None:
    r = result()
    assert r["digest"] == json.loads(LOCK.read_text("utf-8"))["factor-study"]
    assert (r["use"], r["qualification"], r["synthetic"], r["tests"], r["survivorship"]["status"]) == ("research_only", "unqualified", True, 5, "checked")
    d, plan = history()
    s = frozen(d, plan)
    part = run_study(d, s, frozen_digest=s["digest"], only=["chatter"])
    # Asking for one factor shows one, and its chance is still that of five tries.
    assert part["factors"] == {"chatter": r["factors"]["chatter"]} and part["tests"] == 5


def test_the_command() -> None:
    def call(*argv: str) -> str:
        out: list[str] = []
        assert command.run(list(argv), SimpleNamespace(out=out.append)) == 0
        return "".join(out)

    assert call("factors").startswith("Research only.") and "5 factors tried, 1 of them dropped" in call("factors")
    assert json.loads(call("factors", "--json"))["digest"] == result()["digest"]


def test_the_specialist_explains_a_factor_and_a_return_is_withheld() -> None:
    r = result()
    mean = f"{r['factors']['pull']['mean']:.6f}"
    quote = [f"mean_relation: {mean}"]
    say = [
        {"type": "scenario_result", "text": f"The research estimate of the mean rank relation is {mean}.", "quotes": quote},
        {"type": "scenario_result", "text": f"The estimate shows a return of {mean}.", "quotes": quote},
        {"type": "scenario_result", "text": f"The estimate is {mean}, so holders should prefer a high pull.", "quotes": quote}]
    t = task("scenario-forecasting", "estimate-explanation", "Explain the estimate and its interval.", ["lab.factor.summary"])
    t["tools"][0]["inputs"] = {"experiment": r["digest"], "factor": "pull"}
    provider = scripted(say)

    async def infer(*, messages: Any, schema: Any, **_: Any) -> Json:
        got = await provider.generate({"messages": messages, "max_output_tokens": 2048, "schema": schema})
        return {"ok": True, "json": json.loads(got["text"]), "run": {}, "tool_proposals": []}

    a = asyncio.run(run_specialist(t, tools=lab_tool([r]), infer=infer, ctx=CTX))
    assert [c["text"] for c in a["claims"]] == [say[0]["text"]]
    assert [c["reason"] for c in a["answer"]["rejected_claims"]] == ["estimate_called_a_return", "financial_advice"]
    assert a["tool_receipts"][0]["output"]["factors_tried"] == 5


def test_a_study_is_no_experiment_for_the_tool() -> None:
    r, tool = result(), lab_tool([result()])
    asked = tool({"method": "lab.experiment.summary", "inputs": {"experiment": r["digest"], "model": "logistic"}})
    assert (asked["status"], asked["reason"]) == ("unknown", "experiment_not_found")
    assert code_of(lambda: tool({"method": "lab.factor.summary", "inputs": {"experiment": r["digest"], "factor": "colour"}})) == ("usage", "no_factor_with_this_name")
