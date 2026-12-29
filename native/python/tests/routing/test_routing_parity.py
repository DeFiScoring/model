"""The port against the legacy reference, on generated and on nasty input."""

from __future__ import annotations

import asyncio
import json
import random
from types import SimpleNamespace
from typing import Any

from inference.inference_support import node, outcome
from legacy import legacy, needs_legacy
from routing.routing_support import AT, DEV, LATER, POLICY, Q27, Q35, D, approval, stub, transfer
from routing.test_compare import ARMS, pairs

from dsi_intelligence.core.cancel import CancelToken
from dsi_intelligence.core.canonical import sha256
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.routing.compare import compare_arms, recommend, rollback_reason, sign_test
from dsi_intelligence.routing.hosted import consent_subject, create_hosted, payload_problems
from dsi_intelligence.routing.ladder import climb
from dsi_intelligence.routing.router import create_router

pytestmark = needs_legacy
R = random.Random(118)
KINDS = [*dict.fromkeys(k for r in POLICY["routes"] for k in r["kinds"]), "poetry", ""]
TOOLS = [r["tool"] for r in POLICY["routes"] if r["executor"] == "tool"]
CANDIDATES = [r["candidate"] for r in POLICY["routes"] if r["executor"] == "model"]


def some(good: Any, *odd: Any) -> Any:
    return good if R.random() < 0.8 else R.choice(odd)


def registered(candidate: str, kinds: list[str]) -> dict[str, Any]:
    return {
        "candidate": candidate, "model_id": some(candidate, "other", "ż"), "digest": some(D, None, "x", "A" * 64), "qualification_version": some(2, 1),
        "revoked": some(False, True, None, 0), "max_context_tokens": some(32768, None, 10), "required_bytes": some(R.choice([100, 200]), None, 5000, 1.5, "100", True),
        "qualified": some({k: {"evidence_ref": some("e", None, ""), "expires_at": some(LATER, AT, None, "x", "2026-06-01T00:00:00.001Z")} for k in kinds}, {}, None),
        "cost_per_accepted_micros": R.choice([None, None, 1, 2, 2.5]), "features": some(["json-output"], [], None), "latency_ms_p95": some({k: R.choice([400, 900, None, "4"]) for k in kinds}, None),
    }


def request() -> dict[str, Any]:
    t = {"kind": R.choice(KINDS), "risk": some("low", "medium", "high", "x", None), "classification": some("public", "internal", "confidential", "restricted", "x", None), "context_tokens": some(1000, 99999, 5)}
    for k, vs in {"model_id": [Q27, Q35, "qwen-latest", None], "author_family": ["qwen", "mistral", "", None], "needs": [["json-output"], ["x"], []], "max_latency_ms": [500, 100, None], "exclude": [["local.code"], ["tool.repository"], []]}.items():
        if R.random() < 0.25:
            t[k] = R.choice(vs)
    return t


CHOOSE = """
const { createRouter } = await load("routing/router"); const out = [];
for (const c of data.cases) { try { const r = createRouter({ policy: data.policy, registry: c.registry, tools: c.tools, min_qualification: c.min }); out.push({ ok: r.choose(c.task, { at: c.at, budget_bytes: c.budget }), digest: r.policy_digest }); } catch (e) { out.push({ error: e.code ?? e.name }); } }
say(out);
"""


def test_every_choice_and_its_reasons() -> None:
    cases = []
    for _ in range(6000):
        t = request()
        kinds = list({t["kind"], R.choice(KINDS)})
        cases.append({
            "registry": [registered(c, kinds) for c in R.sample(CANDIDATES, R.randrange(len(CANDIDATES) + 1))], "tools": R.sample(TOOLS, R.randrange(len(TOOLS) + 1)), "min": some({}, {Q27: 3}),
            "task": t, "at": some(AT, "2026-06-01T00:00:00.000Z", "x", None), "budget": some(1000, None, 100, 0),
        })
    differ, routed = [], 0
    for c, w in zip(cases, node(CHOOSE, {"policy": POLICY, "cases": cases}), strict=True):
        got: dict[str, Any]
        try:
            r = create_router(policy=POLICY, registry=c["registry"], tools=c["tools"], min_qualification=c["min"])
            got = {"ok": r.choose(c["task"], at=c["at"], budget_bytes=c["budget"]), "digest": r.policy_digest}
        except DsiError as e:
            got = {"error": e.code}
        routed += w.get("ok", {}).get("decision") == "route"
        if got != w:
            differ.append((c, got, w))
    assert routed > 300
    assert differ == [], f"{len(differ)} differ, first: {differ[:2]}"


CLIMB = """
const { createRouter } = await load("routing/router"); const { climb } = await load("routing/ladder"); const out = [];
for (const c of data.cases) {
  const calls = [], next = (kind, d) => { calls.push(`${kind}:${d.route}`); const s = c.script[(calls.length - 1) % c.script.length]; if (s === "throw") throw new Error("x"); return s; };
  const run = { tool: async (d) => next("tool", d), model: async (d) => next("model", d), review: async (d) => next("review", d) };
  try { const r = await climb({ router: createRouter({ policy: data.policy, registry: c.registry, tools: c.tools }), run, task: c.task, at: data.at, budget_bytes: 1000, now: () => 0, ...c.o }); out.push({ ok: r, calls }); }
  catch (e) { out.push({ error: e.code ?? e.name }); }
}
say(out);
"""


def test_every_ladder_and_what_it_used(monkeypatch) -> None:
    monkeypatch.setattr("dsi_intelligence.routing.ladder.deadline_in", lambda _: SimpleNamespace(signal=CancelToken(), clear=lambda: None))
    good = { "qualification_version": 2, "revoked": False, "max_context_tokens": 32768, "required_bytes": 100}
    cases = []
    for _ in range(2500):
        kind = R.choice(["code", "lookup", "reasoning", "research"])
        q = {"evidence_ref": "e", "expires_at": LATER}
        registry = [{**good, "candidate": c, "model_id": c, "digest": sha256(c), "cost_per_accepted_micros": i, "qualified": {k: q for k in ("code", "reasoning", "research", "independent_review")}} for i, c in enumerate(R.sample([Q27, Q35, DEV], R.randrange(4)))]
        steps: list[Any] = []
        for _ in range(4):
            step = {"status": R.choice(["answered", "answered", "abstained", "failed", "agreed", "objected", "unsure"]), "output": "x", "tokens": some(R.choice([0, 100, 400]), None, -1, 1.5, "1", 5000), "wall_ms": some(10, None, -1, "1", 5000, 0.5)}
            step |= {"final": R.choice([True, 1])} if R.random() < 0.3 else {}
            step |= {"reason": R.choice(["index_found_nothing", ""])} if R.random() < 0.3 else {}
            steps.append("throw" if R.random() < 0.05 else step)
        o = {"budget": some({"tokens": R.choice([600, 1000]), "wall_ms": 1000}, {"tokens": 0, "wall_ms": 1}, {"tokens": 1000, "wall_ms": 10}), "step_tokens": some(400, 1000, 0)}
        if R.random() < 0.4:
            o |= {"needs_review": True, "review_tokens": some(100, 0, 700)}
        if R.random() < 0.2:
            o["max_models"] = R.choice([1, 3])
        cases.append({"registry": registry, "tools": R.sample(TOOLS, R.randrange(len(TOOLS) + 1)), "task": {"kind": kind, "risk": "low", "classification": "public", "context_tokens": 1000}, "script": steps, "o": o})

    async def go(c: dict[str, Any]) -> dict[str, Any]:
        calls: list[str] = []

        def step(kind: str) -> Any:
            def run(d: dict[str, Any], *_: Any) -> Any:
                calls.append(f"{kind}:{d['route']}")
                s = c["script"][(len(calls) - 1) % len(c["script"])]
                if s == "throw":
                    raise RuntimeError("x")
                return s

            return run

        run = SimpleNamespace(tool=step("tool"), model=step("model"), review=step("review"))
        router = create_router(policy=POLICY, registry=c["registry"], tools=c["tools"])
        try:
            r = await climb(router=router, run=run, task=c["task"], at=AT, budget_bytes=1000, now=lambda: 0, **c["o"])
        except DsiError as e:
            return {"error": e.code}
        return {"ok": r, "calls": calls}

    async def every() -> list[Any]:
        return [await go(c) for c in cases]

    def plain(x: dict[str, Any]) -> Any:
        """An absent field and null are one thing here: JSON drops undefined on one side only."""
        if "ok" in x:
            x["ok"]["steps"] = [{k: v for k, v in s.items() if v is not None} for s in x["ok"]["steps"]]
            x["ok"] = {k: v for k, v in x["ok"].items() if v is not None}
        return x

    def with_dispatch_boundaries(w: dict[str, Any], c: dict[str, Any]) -> dict[str, Any]:
        if "ok" not in w:
            return w
        base, limits = w["ok"], c["o"]
        used = {"tokens": 0, "wall_ms": 0}
        review = limits.get("review_tokens", 0) if limits.get("needs_review") else 0
        steps = []

        def stopped(reason: str) -> dict[str, Any]:
            view = None
            if steps and steps[-1]["kind"] == "review":
                view = "objected" if steps[-1]["status"] == "objected" else "interrupted"
            return {"ok": {**base, "outcome": "abstained", "reason": reason, "review": view, "output": None, "used": used, "steps": steps},
                    "calls": w["calls"][:len(steps)]}

        for step in base["steps"]:
            allowed = {"tool": 0, "model": limits["step_tokens"], "review": review}[step["kind"]]
            reserved = allowed + (review if step["kind"] == "model" else 0)
            if used["tokens"] + reserved > base["budget"]["tokens"]:
                return stopped("budget_exhausted")
            steps.append(step)
            for k in used:
                used[k] += step[k]
            if ((step["kind"] != "tool" and step["tokens"] > allowed)
                    or any(used[k] > base["budget"][k] for k in used)):
                return stopped("budget_exceeded")
            if base["budget"]["wall_ms"] - used["wall_ms"] < 1:
                return stopped("budget_exhausted")
        verdict = {"review_failed": "incomplete", "reviewer_objected": "objected"}.get(base["reason"])
        return w if verdict is None else {**w, "ok": {**base, "review": verdict}}

    want = node(CLIMB, {"policy": POLICY, "at": AT, "cases": cases})
    expected = [plain(with_dispatch_boundaries(w, c)) for w, c in zip(want, cases, strict=True)]
    differ = [(c, g, w) for c, g, w in zip(cases, map(plain, asyncio.run(every())), expected, strict=True) if g != w]
    assert differ == [], f"{len(differ)} differ, first: {differ[:2]}"
    assert len({w["ok"]["reason"] for w in want if "ok" in w}) >= 9


def test_comparisons_and_recommendations() -> None:
    f, rows_of = "src/routing/compare.mjs", []
    for _ in range(300):
        a, b = R.random(), R.random()
        rows = pairs(R.randrange(1, 45), lambda _, a=a: R.random() < a, lambda _, b=b: R.random() < b)
        for _ in range(R.randrange(4)):
            r = R.choice(rows)
            # The legacy takes a missing count as within the budget. The port does not, and test_compare.py says so.
            if R.random() < 0.4:
                r[R.choice(["tokens", "wall_ms"])] = R.choice([0, 1.5, 7, 101])
            else:
                r[R.choice(["energy_wh", "review_minutes", "peak_bytes", "reviewer_independent", "evidence", "accepted", "split", "arm"])] = R.choice([None, 0, 1.5, 7, "measured", True, "development"])
        if R.random() < 0.1:
            rows.pop()
        rows_of.append(rows)
    calls = [(f, "compareArms", [rows, list(ARMS), {"expected_cases": len(rows) // 2}]) for rows in rows_of]
    got = [outcome(lambda rows=rows: compare_arms(rows, ARMS, expected_cases=len(rows) // 2)) for rows in rows_of]
    want = legacy(calls)
    assert json.loads(json.dumps(got)) == want
    good = [w["ok"] for w in want if "ok" in w]
    assert len(good) > 100
    o = {"policy": POLICY, "challenger_arm": "team", "version": 3}
    recs = [recommend(c, **o) for c in good]
    assert [{"ok": r} for r in recs] == legacy([(f, "recommend", [c, o]) for c in good])
    windows = [(r, {"accepted": R.randrange(0, 21), "total": R.choice([5, 20, 21]), "events": R.choice([[], ["model_revoked"], ["x"], ["budget_breach", "model_digest_changed"]])}) for r in recs]
    assert [{"ok": rollback_reason(r, **w)} for r, w in windows] == legacy([(f, "rollbackReason", [r, w]) for r, w in windows])
    signs = [(b, c) for b in range(0, 60, 3) for c in range(0, 60, 4)] + [(600, 500), (2000, 1), (0, 1100)]
    assert [{"ok": sign_test(*s)} for s in signs] == legacy([(f, "signTest", list(s)) for s in signs])


PIECES = [
    "-----BEGIN " + "PRIVATE KEY-----", "-----BEGIN RSA " + "PRIVATE KEY-----", "ghp_" + "a" * 20, "ghp_" + "a" * 19, "sk-" + "a" * 16, "xsk-" + "a" * 16, "AKIA" + "A" * 16, "xoxb-" + "1" * 10, "github_pat_" + "a" * 20,
    "api_key=abcdefgh", "API-KEY : 'abcdefgh'", "password: short", "token = abcdefghij", '"secret":"abcdefgh"', "a@b.c", "a@b", "ż@example.com", "0x" + "a" * 40, "0x" + "A" * 39, "x0x" + "a" * 40,
    "/home/x", "/Users/x", "/root/", "C:\\Users\\x", "drive.google" + ".com/x", "docs.google" + ".com/", "10.0.0.1", "127.0.0.1", "192.168.1.1", "172.16.0.1", "172.32.0.1", "110.0.0.1", "10.0.0", "x10.0.0.1",
    "text", "ż", "\n", " ", "_", "-", ".", ":", "=", '"', "é", "\u00a0", "\u2028", "1", "😀", "authorization", "Token",
]


def test_the_scan_of_a_payload() -> None:
    texts = ["".join(R.choice(PIECES) for _ in range(R.randrange(1, 7))) for _ in range(6000)] + PIECES
    want = legacy([("src/routing/hosted.mjs", "payloadProblems", [t]) for t in texts])
    assert [{"ok": payload_problems(t)} for t in texts] == want
    assert sum(1 for w in want if w["ok"]) > 1000


CHANGES: dict[str, list[Any]] = {
    "destination": ["api.example.org", "localhost", "a.b", "API.example.com", "a..b", "-.-", "x" * 250 + ".com", "api.example.com:443", None, 5, "ż.example.com", "api.example.com\n", "10.0.0.1"],
    "model_id": ["latest", "a-latest", "a:latest", "a/latest", "alatest", "a b", "", "ż", "x" * 129, None, "a\n", "latest\n"], "payload": ["", None, 5, "ż😀", "mail a@b.c"],
    "purpose": ["", "Second", "a" * 81, "ab", None, "a\n"], "terms_digest": [None, "2" * 64, "A" * 64, "1" * 63], "token_cap": [0, 1, 1.5, "5", True, None, -1, 2**53],
    "cash_cap_micros": [0, 999, 1000, 1.5, None], "currency": ["usd", "EURO", None, "EUR", "USD\n"], "expires_at": [None, "x", AT, "2026-06-01T00:00:00.001Z", "2026-13-01T00:00:00Z"], "policy_digest": [None, "2" * 64],
}


def test_the_subject_of_a_consent() -> None:
    requests = [transfer(**{k: v}) for k, vs in CHANGES.items() for v in vs] + [{k: v for k, v in transfer().items() if k != gone} for gone in transfer()]
    requests += [transfer(**{k: R.choice(vs) for k, vs in CHANGES.items() if R.random() < 0.15}) for _ in range(1500)]
    want = legacy([("src/routing/hosted.mjs", "consentSubject", [r]) for r in requests])
    assert [outcome(lambda r=r: consent_subject(**r)) for r in requests] == want
    assert sum("ok" in w for w in want) > 200


SEND = """
const { createHosted } = await load("routing/hosted"); const out = [];
for (const c of data) {
  let calls = 0;
  const transport = c.transport === null ? null : { stub: c.transport.stub, send: async (x) => { calls++; return { model_id: x.model_id, tokens: 10, cost_micros: 5, text: "ok", ...c.transport.reply }; } };
  try { const h = createHosted({ enabled: c.enabled, transport, policy_digest: "1".repeat(64) }); out.push({ ok: await h.send(c.request, c.o), again: await h.send(c.request, c.o), calls }); } catch (e) { out.push({ error: e.code ?? e.name, calls }); }
}
say(out);
"""


def test_every_refusal_of_a_hosted_transfer() -> None:
    cases = []
    for _ in range(1200):
        r = transfer(**{k: R.choice(vs) for k, vs in CHANGES.items() if R.random() < 0.04})
        base = r if "ok" in outcome(lambda r=r: consent_subject(**r)) and R.random() < 0.9 else transfer()
        cases.append({
            "request": r, "enabled": some(True, False, 1, "true", None), "transport": some({"stub": True, "reply": some({}, {"tokens": 1001}, {"cost_micros": 5001}, {"model_id": "x"}, {"tokens": None})}, None, {"stub": False}, {"stub": 1}, {"stub": "true"}),
            "o": {"decision": some(approval(base), None, approval(base, outcome="deny"), approval(base, expires_at=AT), approval(base, kind="permission")), "classification": some("public", "internal", None), "price_micros_per_1k_tokens": some(1000, None, 6000, "1", -5), "at": some(AT, "x", "2026-06-02T00:00:00Z"), "timeout_ms": 5000},
        })

    async def go(c: dict[str, Any]) -> dict[str, Any]:
        t = c["transport"]
        transport = None if t is None else stub(t.get("reply"))
        if t is not None:
            transport.stub = t["stub"]
        h = create_hosted(enabled=c["enabled"], transport=transport, policy_digest=D)
        try:
            return {"ok": await h.send(c["request"], **c["o"]), "again": await h.send(c["request"], **c["o"]), "calls": len(transport.calls) if transport else 0}
        except DsiError as e:
            return {"error": e.code, "calls": len(transport.calls) if transport else 0}

    async def every() -> list[Any]:
        return [await go(c) for c in cases]

    want = node(SEND, cases)
    differ = [(c, g, w) for c, g, w in zip(cases, asyncio.run(every()), want, strict=True) if g != w]
    assert differ == [], f"{len(differ)} differ, first: {differ[:2]}"
    codes = {w["ok"]["code"] for w in want if "ok" in w}
    assert {None, "hosted_disabled", "real_transfer_not_authorized", "source_is_not_public", "price_unknown", "cash_cap_too_low", "consent_expired"} <= codes
