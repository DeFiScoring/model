from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest
from inference.inference_support import in_loop
from routing.routing_support import AT, DEV, POLICY, Q27, Q35, job, model

from dsi_intelligence.core.canonical import sha256
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.routing.ladder import climb
from dsi_intelligence.routing.router import create_router

GB = 10**9


def sized(id: str, cost: int, *kinds: str, **o: Any) -> dict[str, Any]:
    return model(id, list(kinds), required_bytes=5 * GB, cost_per_accepted_micros=cost, **{"digest": sha256(id), **o})


SMALL, LARGE, OTHER = sized(Q27, 1, "code", "reasoning"), sized(Q35, 2, "code", "reasoning"), sized(DEV, 3, "independent_review", "code")


def setup(registry: list[Any], outcomes: dict[str, Any] | None = None, tools: tuple[str, ...] = ()) -> Any:
    calls: list[str] = []

    def say(kind: str, d: dict[str, Any]) -> dict[str, Any]:
        name = d["model_id"] or d["route"]
        calls.append(f"{kind}:{name}")
        return (outcomes or {}).get(name) or {"status": "answered", "output": "x", "tokens": 100, "wall_ms": 10}

    async def tool(d: Any, _task: Any) -> Any:
        return say("tool", d)

    async def ask_model(d: Any, _task: Any, _budget: Any) -> Any:
        return say("model", d)

    async def review(d: Any, _task: Any, _output: Any, _budget: Any) -> Any:
        say("review", d)
        return {"tokens": 50, "wall_ms": 5, **((outcomes or {}).get("review") or {"status": "agreed"})}

    async def go(**o: Any) -> dict[str, Any]:
        return await climb(**{
            "router": create_router(policy=POLICY, registry=registry, tools=tools), "run": SimpleNamespace(tool=tool, model=ask_model, review=review),
            "task": job(classification="public"), "at": AT, "budget_bytes": 64 * GB, "budget": {"tokens": 1000, "wall_ms": 1000}, "step_tokens": 400, **o,
        })

    return SimpleNamespace(calls=calls, go=go)


@in_loop
async def test_an_installed_tool_answers_before_any_model_and_its_clear_no_is_final() -> None:
    lookup = {"task": job(kind="lookup", classification="public")}
    a = setup([SMALL], {"tool.repository": {"status": "answered", "output": "facts", "wall_ms": 1}}, ("repository-index",))
    r = await a.go(**lookup)
    assert (r["outcome"], r["reason"], a.calls, r["used"]["tokens"]) == ("answered", "deterministic_tool", ["tool:tool.repository"], 0)
    b = setup([SMALL], {"tool.repository": {"status": "abstained", "final": True, "reason": "index_found_nothing"}}, ("repository-index",))
    assert ((await b.go(**lookup))["reason"], len(b.calls)) == ("index_found_nothing", 1)


@in_loop
async def test_a_second_model_is_asked_only_after_the_first_gives_up_inside_one_budget() -> None:
    gives_up = {Q27: {"status": "abstained", "tokens": 300, "wall_ms": 10}}
    s = setup([SMALL, LARGE], gives_up)
    r = await s.go()
    assert (r["outcome"], s.calls, r["used"]["tokens"]) == ("answered", [f"model:{Q27}", f"model:{Q35}"], 400)
    tight = setup([SMALL, LARGE], gives_up)
    t = await tight.go(budget={"tokens": 600, "wall_ms": 1000})
    assert (t["outcome"], t["reason"], len(tight.calls)) == ("abstained", "budget_exhausted", 1)
    silent = setup([SMALL], {Q27: {"status": "answered", "output": "x", "wall_ms": 1}})
    assert (await silent.go())["used"]["tokens"] == 400, "a missing count is charged in full"
    for tokens in (-5, 1.5, "0", True):
        odd = setup([SMALL], {Q27: {"status": "answered", "output": "x", "tokens": tokens, "wall_ms": 1}})
        assert (await odd.go())["used"]["tokens"] == 400
    greedy = setup([SMALL], {Q27: {"status": "answered", "output": "x", "tokens": 5000, "wall_ms": 1}})
    assert (await greedy.go())["reason"] == "budget_exceeded"


@in_loop
async def test_a_required_review_needs_another_family_and_agreement_still_leaves_the_answer_to_a_person() -> None:
    o = {"needs_review": True, "review_tokens": 100}
    s = setup([SMALL, OTHER])
    r = await s.go(**o)
    assert (r["outcome"], r["reason"], r["review"], s.calls) == ("answered", "model_needs_person", "no_objection", [f"model:{Q27}", f"review:{DEV}"])
    alone = setup([SMALL])
    assert ((await alone.go(**o))["reason"], alone.calls) == ("no_independent_reviewer", [])
    assert (await setup([SMALL, OTHER], {"review": {"status": "objected"}}).go(**o))["reason"] == "reviewer_objected"
    assert (await setup([SMALL, OTHER], {"review": {"status": "unsure"}}).go(**o))["reason"] == "review_failed"


@in_loop
async def test_nothing_qualified_means_abstain_and_a_step_that_throws_is_not_an_answer() -> None:
    assert (await setup([]).go())["reason"] == "no_qualified_route"
    assert (await setup([]).go(task=job(kind="poetry")))["reason"] == "unknown_task_kind"

    async def broken(*_: Any) -> None:
        raise RuntimeError("x")

    for run in (SimpleNamespace(model=broken), SimpleNamespace(), SimpleNamespace(model=lambda *_: "text")):
        r = await setup([SMALL]).go(run=run)
        assert (r["outcome"], r["reason"], r["used"]["tokens"]) == ("abstained", "model_failed", 400)
    for o in ({"budget": {"tokens": 0, "wall_ms": 1}}, {"budget": None}, {"step_tokens": True}, {"needs_review": True}):
        with pytest.raises(DsiError) as e:
            await setup([SMALL]).go(**o)
        assert e.value.code == "ladder_budget"


def test_latency_features_and_the_class_of_the_data_are_checked_and_an_unmeasured_value_refuses() -> None:
    def gate(m: dict[str, Any], **t: Any) -> str | None:
        d = create_router(policy=POLICY, registry=[m]).choose(job(**{"classification": "public", **t}), at=AT, budget_bytes=64 * GB)
        return next(c["gate"] for c in d["considered"] if c["route"] == "local.code")

    assert gate(SMALL, max_latency_ms=500) == "latency_unknown"
    assert gate({**SMALL, "latency_ms_p95": {"code": 900}}, max_latency_ms=500) == "latency"
    assert gate({**SMALL, "latency_ms_p95": {"code": 400}}, max_latency_ms=500) is None
    assert gate(SMALL, needs=["json-output"]) == "capability"
    assert gate({**SMALL, "features": ["json-output"]}, needs=["json-output"]) is None
    assert gate(SMALL, classification="confidential") == "rights"
    assert gate(SMALL, classification="secret") == "rights"
