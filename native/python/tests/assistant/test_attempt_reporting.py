"""Attribution and explicit objections are independent of answer survival."""

import json

from assistant.test_routed import BUDGET, CLAIMS, answers, f, timed_out, verdicts  # noqa: F401


def test_a_partly_successful_review_records_the_objection(f):  # noqa: F811
    report, calls = f.go({"one": answers(), "two": verdicts("allow", "deny")})
    assert calls == {"one": 1, "two": 1}
    assert report["route"]["review"] == "partial_objection"
    assert [c["text"] for c in report["answer"]["claims"]] == [CLAIMS[0]["text"]]
    assert CLAIMS[1]["text"] not in json.dumps(report)


def test_two_completed_model_attempts_are_attributed_after_full_withdrawal(f):  # noqa: F811
    report, calls = f.go({"one": answers(), "two": verdicts("deny", "deny")})
    assert calls == {"one": 1, "two": 1} and report["answer"]["claims"] == []
    assert report["qualification"] == "unqualified_development_run"


def test_timeout_keeps_uncertain_dispatch_and_never_promotes_a_draft(f):  # noqa: F811
    report, calls = f.go({"one": answers(), "two": timed_out}, budget=BUDGET)
    assert calls == {"one": 1, "two": 1}
    trace = report["report"]
    assert trace["review"] == {"status": "interrupted", "removed_claims": 0, "retained_claims": 0}
    assert [a["dispatch"] for a in trace["attempts"]] == ["dispatched", "unknown"]
    assert trace["attempts"][1]["accounting"] == "allowance"
    assert sum(a["tokens"] for a in trace["attempts"]) == report["route"]["used"]["tokens"] == 4000
    assert report["synthetic_backend"] is True and not report["needs_person"]


def test_pre_dispatch_rights_denial_and_lookup_have_distinct_traces(f):  # noqa: F811
    from assistant.test_routed import Restricted

    denied, calls = f.go({}, classification="internal", needs_review=False, source=Restricted(f.source))
    assert calls == {} and denied["qualification"] == "no_model_used"
    assert denied["report"]["attempts"][0]["dispatch"] == "predispatch_denied"
    assert denied["route"]["used"]["tokens"] == 0
    lookup, calls = f.go({}, question="Who calls `readCache`?")
    assert calls == {} and lookup["report"]["attempts"] == [] and lookup["report"]["model_use"] == "no_call"


def test_rejected_claim_echo_and_reviewer_explanation_are_absent_in_both_outputs(f):  # noqa: F811
    from assistant.test_routed import said

    from dsi_intelligence.assistant.ask import render
    from dsi_intelligence.assistant.asking import _route_text

    author = said({"claims": CLAIMS, "uncertainty": [CLAIMS[1]["text"]], "missing": []})
    for outcomes in [("allow", "deny"), ("deny", "deny"), ("abstain", "deny")]:
        review = said({"verdicts": [{"item": i, "outcome": v, "why": "private-reviewer-text"} for i, v in enumerate(outcomes, 1)]})
        result, calls = f.go({"one": author, "two": review})
        assert calls == {"one": 1, "two": 1}
        output = render(result["answer"]) + _route_text(result, 9000)
        assert "Review recorded an objection" in output
        for rejected in (CLAIMS[1]["text"], "private-reviewer-text"):
            assert rejected not in output and rejected not in json.dumps(result)
        assert result["report"]["review"]["retained_claims"] == int(outcomes[0] == "allow")


def test_failed_attempt_is_preserved_when_fallback_succeeds(f):  # noqa: F811
    from assistant.test_routed import TWO, entry

    first = entry("first", "author", "alpha", "c")
    report, calls = f.go({"first": timed_out, "one": answers()}, given=[first, TWO[0]], budget=BUDGET, needs_review=False)
    assert calls == {"first": 1, "one": 1}
    attempts = report["report"]["attempts"]
    assert [(a["model_id"], a["status"], a["dispatch"]) for a in attempts] == [
        ("m-first", "failed", "unknown"), ("m-one", "answered", "dispatched"),
    ]
    assert [a["model_digest"] for a in attempts] == ["c" * 64, "a" * 64]
    assert report["route"]["used"]["tokens"] == 5500 and report["needs_person"]


def test_interrupted_review_keeps_the_author_attempt_and_withholds_the_draft(f):  # noqa: F811
    import asyncio

    from dsi_intelligence.core.cancel import CancelToken
    from dsi_intelligence.core.canonical import digest

    token = CancelToken()
    stopped = []

    async def review(**_):
        try:
            token.cancel()
            await asyncio.Event().wait()
        finally:
            stopped.append(True)

    result, calls = f.go({"one": answers(), "two": review}, signal=token, budget=BUDGET)
    assert stopped == [True] and calls == {"one": 1, "two": 1}
    assert [a["dispatch"] for a in result["report"]["attempts"]] == ["dispatched", "unknown"]
    assert result["report"]["review"]["status"] == "interrupted" and result["route"]["reason"] == "cancelled"
    answer = result["answer"]
    assert answer["claims"] == [] and answer["status"] == "abstained"
    assert answer["receipt"]["subject"]["digest"] == digest({k: v for k, v in answer.items() if k != "receipt"})
    assert all(c["text"] not in json.dumps(result) for c in CLAIMS)


def test_cancelled_gateway_call_reports_the_actual_settlement(f):  # noqa: F811
    import asyncio

    from assistant.assistant_support import NOW, ctx, run
    from assistant.test_routed import TWO

    from dsi_intelligence.assistant.backend import create_backend
    from dsi_intelligence.assistant.demo import DEMO_BACKEND
    from dsi_intelligence.assistant.routed import ask_routed, development_router
    from dsi_intelligence.core.cancel import CancelToken
    from dsi_intelligence.inference.providers.scripted import create_scripted_provider

    token = CancelToken()
    config = {**DEMO_BACKEND, **TWO[0]["config"]}
    provider = create_scripted_provider(model={"id": config["model_id"], "context_tokens": 32768, "max_output_tokens": 2048})
    backend = create_backend(config, provider=provider)
    router = development_router(TWO[:1], "code", NOW)

    async def generate(_call, *, signal=None):
        token.cancel()
        await asyncio.Event().wait()

    provider.generate = generate
    try:
        result = run(ask_routed(f.query(), source=f.source, facts=f.facts, router=router, backend_of=lambda _: backend,
                                at=NOW, ctx=ctx(), budget=BUDGET, needs_review=False, budget_bytes=8_000_000_000, signal=token))
        attempt, = result["report"]["attempts"]
        settlement, = [e for e in backend._ledger.events() if e["kind"] == "settle"]
        assert (attempt["dispatch"], attempt["accounting"], attempt["tokens"]) == ("dispatched", "ledger", settlement["tokens_charged"])
        assert result["route"]["used"]["tokens"] == attempt["tokens"] and attempt["tokens"] > 0
        assert result["synthetic_backend"] is True and result["answer"]["claims"] == []
    finally:
        backend.close()
