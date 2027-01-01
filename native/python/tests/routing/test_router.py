from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from inference.inference_support import ask, entry, in_loop, rig, task
from routing.routing_support import AT, DEV, LATER, POLICY, Q27, Q35, D, choose, job, model

from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.times import utc_ms
from dsi_intelligence.routing.command import run
from dsi_intelligence.routing.router import create_route_cache, create_router, dispatch


def command(*argv: str, at: str = AT) -> tuple[int, Any]:
    out: list[str] = []
    stamp = utc_ms(at)
    assert stamp is not None
    code = run(argv, SimpleNamespace(out=out.append, err=out.append), clock=lambda: stamp)
    return code, json.loads("".join(out))


def test_today_every_model_route_abstains_and_says_why() -> None:
    for kind in ("triage", "code", "reasoning", "research", "embedding", "reranking"):
        d = choose([], job(kind=kind))
        assert d["decision"] == "abstain"
        assert d["considered"] and all(c["gate"] == "not_registered" for c in d["considered"]), kind
    assert choose([], job(kind="financial_mathematics"))["considered"][0]["gate"] == "tool_not_installed"
    assert choose([], job(kind="poetry"))["reason"] == "unknown_task_kind"
    code, d = command("--kind", "code")
    assert (code, d["reason"]) == (5, "no_qualified_route")


def test_the_command_passes_no_gate_on_a_size_that_is_not_a_number(tmp_path: Path) -> None:
    registry = tmp_path / "registry.json"
    registry.write_text(json.dumps([model(Q27, ["code"])]))
    base = ("--kind", "code", "--registry", str(registry))

    def gate(*more: str) -> str | None:
        return next(c["gate"] for c in command(*base, *more)[1]["considered"] if c["route"] == "local.code")

    assert (gate("--budget-bytes", "1000"), command(*base, "--budget-bytes", "1000")[0]) == (None, 0)
    for bad in ("abc", "nan", "", "1e999x", "١٠٠٠"):
        assert gate("--budget-bytes", bad) == "memory_unknown", bad
    assert gate() == "memory_unknown"
    assert gate("--budget-bytes", "1000", "--context", "abc") == "context"
    code, expired = command(*base, "--budget-bytes", "1000", at=LATER)
    assert code == 5
    assert next(c["gate"] for c in expired["considered"] if c["route"] == "local.code") == "qualification_expired"
    with pytest.raises(DsiError) as e:
        command()
    assert e.value.code == "kind_required"


def test_a_deterministic_tool_wins_over_models_then_the_lowest_measured_cost() -> None:
    p = deepcopy(POLICY)
    next(r for r in p["routes"] if r["id"] == "local.code")["kinds"].append("lookup")
    r = choose([model(Q27, ["lookup"])], job(kind="lookup"), policy=p, tools=["repository-index"])
    assert (r["route"], r["reason"], r["model_id"]) == ("tool.repository", "deterministic_tool", None)

    def cheapest(a: int | None, b: int | None) -> str:
        return choose([
            model(Q27, ["code"], cost_per_accepted_micros=a, required_bytes=200), model(Q35, ["code"], cost_per_accepted_micros=b, required_bytes=300),
        ])["model_id"]

    assert cheapest(20, 10) == Q35
    assert cheapest(20, None) == Q27, "an unmeasured cost does not beat a measured one"
    assert cheapest(None, 20) == Q35
    assert cheapest(None, None) == Q27, "without costs the smaller model wins"


def test_each_gate_stops_a_route_by_itself() -> None:
    def gate(m: dict[str, Any] | None = None, t: dict[str, Any] | None = None, **o: Any) -> str | None:
        d = choose([model(Q27, ["code"], **(m or {}))], job(**(t or {})), **o)
        return next(c["gate"] for c in d["considered"] if c["route"] == "local.code")

    assert gate() is None
    for m, expected in (
        ({"revoked": True}, "revoked"), ({"revoked": None}, "revoked"), ({"digest": None}, "digest_unknown"), ({"qualified": {}}, "not_qualified_for_task"),
        ({"qualified": {"code": {"evidence_ref": "x", "expires_at": AT}}}, "qualification_expired"),
        ({"qualified": {"code": {"evidence_ref": "x"}}}, "qualification_expired"), ({"required_bytes": 1001}, "memory"),
        ({"required_bytes": None}, "memory_unknown"), ({"max_context_tokens": None}, "context"),
        # The legacy turns these into numbers. Here a value that is not a number passes no gate.
        ({"qualification_version": None}, "qualification_downgrade"), ({"max_context_tokens": "32768"}, "context"),
    ):
        assert gate(m) == expected
    assert gate(t={"context_tokens": 99999}) == "context"
    for budget in (None, float("nan"), "1000", True):
        assert gate(budget_bytes=budget) == "memory_unknown", budget
    assert gate(t={"classification": "restricted"}) == "rights"
    assert gate(t={"classification": "secret"}) == "rights"
    assert gate(t={"risk": "high"}) == "risk"
    assert gate(min_qualification={Q27: 3}) == "qualification_downgrade"


def test_an_alias_an_unqualified_named_model_and_an_older_policy_are_refused() -> None:
    registry = [model(Q27, ["code"]), model(Q35, [])]
    assert choose(registry, job(model_id="qwen-latest"))["reason"] == "unapproved_alias"
    assert choose(registry, job(model_id=None))["reason"] == "unapproved_alias"
    assert choose(registry, job(model_id=Q35))["reason"] == "requested_model_not_qualified"
    assert choose(registry, job(model_id=Q27))["model_id"] == Q27
    doubled = {**POLICY, "routes": [POLICY["routes"][0]] * 2}
    for o, code in (({"min_policy_version": POLICY["version"] + 1}, "policy_downgrade"), ({"policy": doubled}, "duplicate_route"), ({"policy": None}, "bad_policy")):
        with pytest.raises(DsiError) as e:
            create_router(**{"policy": POLICY, "registry": [], **o})
        assert e.value.code == code


def test_a_reviewer_comes_from_another_model_family_than_the_author() -> None:
    registry = [model(DEV, ["independent_review"])]
    assert choose(registry, job(kind="independent_review", author_family="qwen"))["model_id"] == DEV
    assert choose(registry, job(kind="independent_review", author_family="mistral"))["decision"] == "abstain"
    assert choose(registry, job(kind="independent_review"))["decision"] == "abstain"


@in_loop
async def test_dispatch_runs_the_chosen_model_or_nothing() -> None:
    p = deepcopy(POLICY)
    next(r for r in p["routes"] if r["id"] == "local.triage")["candidate"] = "tiny"

    async def go(registry: list[Any], **o: Any) -> tuple[Any, int]:
        g = rig(**o)
        out = await dispatch(
            router=create_router(policy=p, registry=registry), gateway=g.gateway, task={**task(), "context_tokens": 10}, request=ask(), at=AT, budget_bytes=1000,
        )
        return out, len(g.provider.calls)

    ok, n = await go([model("tiny", ["triage"])])
    assert (ok["result"]["ok"], ok["result"]["model_id"], n) == (True, "tiny", 1)
    none, n = await go([])
    assert (none["decision"]["decision"], none["result"], n) == ("abstain", None, 0)
    changed, n = await go([model("tiny", ["triage"], digest="2" * 64)])
    assert (changed["result"]["error"]["code"], n) == ("backend_identity_mismatch", 0)
    differs, n = await go([model("tiny", ["triage"])], gateway={"registry": [entry("other")]})
    assert (differs["result"]["error"]["code"], n) == ("no_qualified_route", 0)


def test_a_changed_policy_model_revision_or_payload_misses_the_cache() -> None:
    cache, decision = create_route_cache(), choose([model(Q27, ["code"])])
    k = {"decision": decision, "revision": "a", "payload_digest": D}
    cache.put(k, "x")
    assert (cache.get(k), cache.size()) == ("x", 1)
    newer = choose([model(Q27, ["code"])], policy={**POLICY, "version": POLICY["version"] + 1})
    for other in ({"decision": newer}, {"decision": {**decision, "model_digest": "2" * 64}}, {"revision": "b"}, {"payload_digest": "2" * 64}):
        assert cache.get({**k, **other}) is None
