"""One question through the routes under one budget. The backends are scripts, so nothing here says how good a model is."""

from __future__ import annotations

import json
import re
from collections.abc import Awaitable, Callable, Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from assistant.assistant_support import NOW, NOW_MS, PRODUCT, Json, cache_repo, code_of, ctx, home_of, run
from conftest import Repo
from samples import sample

from dsi_intelligence.assistant.backend import create_backend
from dsi_intelligence.assistant.command import run as command
from dsi_intelligence.assistant.demo import DEMO_BACKEND
from dsi_intelligence.assistant.engineering_port import create_read_only_port, port_subject
from dsi_intelligence.assistant.routed import ask_routed, check_backends, development_router, production_router
from dsi_intelligence.assistant.sources import open_sources
from dsi_intelligence.assistant.specialists import answer_as, computed_source, propose_edits
from dsi_intelligence.core.canonical import sha256
from dsi_intelligence.inference.providers.scripted import create_scripted_provider
from dsi_intelligence.telemetry.command import switch_file
from dsi_intelligence.telemetry.kill_switch import set_switch

CLAIMS = [
    {"text": "An entry lasts for 300 seconds.", "quote": "Entries expire after 300 seconds.", "evidence": ["E1"]},
    {"text": "A null result stands for a miss.", "quote": "A miss returns null.", "evidence": ["E1"]},
]
OPEN_QUESTION, BUDGET = "When do entries expire after a miss?", {"tokens": 9000, "wall_ms": 60000}
Infer = Callable[..., Awaitable[Json]]


def said(body: Json, **over: Any) -> Infer:
    async def infer(**_: Any) -> Json:
        return {"ok": True, "json": body, "run": {"model_digest": "a" * 64, "synthetic": True}, "tool_proposals": [], "tokens_in": 900, "tokens_out": 100, **over}

    return infer


def answers(claims: Any = CLAIMS, **over: Any) -> Infer:
    return said({"claims": claims, "uncertainty": [], "missing": []}, **over)


def verdicts(*outcomes: str) -> Infer:
    return said({"verdicts": [{"item": i, "outcome": o, "why": ""} for i, o in enumerate(outcomes, 1)]}, run={"model_digest": "b" * 64, "synthetic": True})


async def timed_out(**_: Any) -> Json:
    return {"ok": False, "error": {"code": "timeout"}, "tool_proposals": []}


def entry(id: str, use: str, family: str, c: str, **config: Any) -> Json:
    given = {"allow_unqualified": True, "model_id": f"m-{id}", "model_digest": c * 64, "context_tokens": 16384, "memory_bytes": 1_000_000_000, **config}
    return {"id": id, "use": use, "family": family, "config": given}


TWO = [entry("one", "author", "alpha", "a"), entry("two", "challenger", "beta", "b")]


class Fixture:
    def __init__(self, repo: Repo) -> None:
        self.repo, self.revision = repo, cache_repo(repo)
        self.home = home_of(repo, self.revision)
        s = open_sources(
            clone=repo.dir, repo=PRODUCT, revision=self.revision, release="none", env={"DSI_HOME": str(self.home)}, clock=lambda: NOW_MS, now=NOW)
        self.source, self.facts = s.source, s.facts

    def query(self, question: str = OPEN_QUESTION) -> Json:
        return {"question": question, "repo": PRODUCT, "revision": self.revision, "release": "none", "as_of": None}

    def go(self, backends: Mapping[str, Infer], *, given: Any = None, question: str = OPEN_QUESTION, **o: Any) -> tuple[Json, dict[str, int]]:
        """(the routed answer, how often each backend was asked)"""
        backends_given, calls = given or TWO, {}

        def backend_of(model_id: str) -> Any:
            b = next(x for x in backends_given if x["config"]["model_id"] == model_id)

            async def infer(**request: Any) -> Json:
                calls[b["id"]] = calls.get(b["id"], 0) + 1
                return await backends[b["id"]](**request)

            return SimpleNamespace(model_digest=b["config"]["model_digest"], infer=infer)

        router = o.pop("router", None) or development_router(check_backends(backends_given), "code", NOW)
        ports = {"source": self.source, "facts": self.facts, "budget_bytes": 8_000_000_000, "at": NOW, "ctx": ctx(), **o}
        return run(ask_routed(self.query(question), router=router, backend_of=backend_of, **ports)), calls


@pytest.fixture
def f(repo: Repo) -> Fixture:
    return Fixture(repo)


def test_the_index_answers_its_own_questions_and_no_model_starts(f: Fixture) -> None:
    r, calls = f.go({}, question="Who calls `readCache`?")
    assert (r["answer"]["status"], r["answer"]["answered_by"], r["qualification"]) == ("answered", "repository_index", "no_model_used")
    assert (r["route"]["reason"], calls) == ("deterministic_tool", {})
    # "Nothing found" is the answer of the index. A model does not fill the gap.
    none, calls = f.go({}, question="Where is `writeCache` defined?")
    assert (none["answer"]["status"], calls) == ("abstained", {})


def test_the_production_policy_has_no_qualified_model_so_other_questions_end_as_an_abstention_with_passages(f: Fixture) -> None:
    r, _ = f.go({}, router=production_router())
    assert (r["answer"]["status"], r["route"]["outcome"], r["route"]["reason"]) == ("abstained", "abstained", "no_qualified_route")
    assert r["route"]["used"]["tokens"] == 0 and r["answer"]["evidence"]
    assert code_of(lambda: check_backends([entry("x", "author", "a", "a", allow_unqualified=False)])) == "no_model_is_qualified"


def test_a_backend_file_has_to_name_distinct_servers_in_the_right_form() -> None:
    good = TWO[0]
    for bad in (None, {}, [], [good] * 5, [{**good, "id": "A"}], [{**good, "id": "one\n"}], [{**good, "use": "judge"}], [{**good, "family": ""}],
                [{**good, "config": []}], [{**good, "config": None}], [None]):
        assert code_of(lambda bad=bad: check_backends(bad)) == "bad_backend_file", bad
    assert code_of(lambda: check_backends([good, good])) == "duplicate_backend"
    assert code_of(lambda: check_backends([good, {**TWO[1], "config": good["config"]}])) == "duplicate_backend"
    # Only the value true opts in.
    for v in (1, "true", None):
        assert code_of(lambda v=v: check_backends([entry("x", "author", "a", "a", allow_unqualified=v)])) == "no_model_is_qualified"


def test_a_model_answer_that_nobody_objected_to_still_needs_a_person_and_says_that_it_is_unqualified(f: Fixture) -> None:
    r, calls = f.go({"one": answers(), "two": verdicts("allow", "allow")})
    assert (r["answer"]["status"], r["needs_person"], r["qualification"], r["synthetic_backend"]) == ("answered", True, "unqualified_development_run", True)
    assert (r["route"]["reason"], r["answer"]["receipt"]["result"]) == ("model_needs_person", "incomplete")
    assert all(c["support"] == "needs_review" for c in r["answer"]["claims"])
    assert [s["kind"] for s in r["route"]["steps"]] == ["tool", "model", "review"]
    assert (r["route"]["used"]["tokens"], calls) == (2000, {"one": 1, "two": 1})


def test_an_objection_removes_that_claim_and_a_review_that_fails_withholds_the_answer(f: Fixture) -> None:
    some, _ = f.go({"one": answers(), "two": verdicts("allow", "deny")})
    assert [c["text"] for c in some["answer"]["claims"]] == [CLAIMS[0]["text"]]
    assert [c["reason"] for c in some["answer"]["rejected_claims"]] == ["reviewer_objected"]
    every, _ = f.go({"one": answers(), "two": verdicts("deny", "deny")})
    assert (every["answer"]["status"], every["answer"]["claims"], every["route"]["reason"]) == ("abstained", [], "reviewer_objected")
    for two in (verdicts("allow"), timed_out, verdicts("abstain", "allow")):
        r, _ = f.go({"one": answers(), "two": two})
        assert (r["answer"]["status"], r["answer"]["claims"]) == ("abstained", [])
        assert CLAIMS[1]["text"] not in json.dumps(r), "a withheld claim is not printed"


def test_partial_and_full_objections_disclose_dispatch_without_rejected_text(f: Fixture) -> None:
    author = said({"claims": CLAIMS, "uncertainty": [CLAIMS[1]["text"]], "missing": []})
    some, calls = f.go({"one": author, "two": verdicts("allow", "deny")})
    assert calls == {"one": 1, "two": 1} and some["route"]["used"]["tokens"] == 2000
    assert some["route"]["review"] == "partial_objection" and some["route"]["steps"][-1]["status"] == "partial"
    assert some["route"]["steps"][-1]["removed_claims"] == 1 and some["needs_person"]
    assert CLAIMS[1]["text"] not in json.dumps(some)
    every, calls = f.go({"one": answers(), "two": verdicts("deny", "deny")})
    assert calls == {"one": 1, "two": 1} and every["route"]["used"]["tokens"] == 2000
    assert every["route"]["review"] == "objection" and every["route"]["steps"][-1]["removed_claims"] == 2
    assert every["answer"]["abstention_reason"] == "reviewer_objected" and not every["answer"]["claims"]
    assert every["qualification"] == "unqualified_development_run" and every["synthetic_backend"] is True
    assert all(c["text"] not in json.dumps(every) for c in CLAIMS)


def test_timeout_and_denial_distinguish_unknown_from_no_dispatch(f: Fixture) -> None:
    r, calls = f.go({"one": answers(), "two": timed_out})
    assert calls == {"one": 1, "two": 1} and r["route"]["used"]["tokens"] == 9000
    assert r["qualification"] == "unqualified_development_run" and r["synthetic_backend"] is True
    assert [s["dispatched"] for s in r["route"]["steps"] if s["kind"] != "tool"] == [True, None]
    unknown, _ = f.go({"one": timed_out}, given=TWO[:1], needs_review=False)
    assert unknown["qualification"] == "model_use_unknown" and unknown["synthetic_backend"] is None
    denied, calls = f.go({}, classification="internal", needs_review=False, source=Restricted(f.source))
    assert not calls and denied["qualification"] == "no_model_used" and denied["route"]["steps"][-1]["dispatched"] is False


def test_an_objection_with_incomplete_review_still_withholds_uncleared_claims(f: Fixture) -> None:
    r, _ = f.go({"one": answers(), "two": verdicts("deny")})
    assert r["answer"]["claims"] == [] and r["answer"]["status"] == "abstained"
    assert r["route"]["steps"][-1]["removed_claims"] == 1


def test_without_a_second_family_the_author_is_not_asked_and_a_person_can_choose_to_go_without_a_review(f: Fixture) -> None:
    given = [TWO[0], entry("two", "challenger", "alpha", "b")]
    r, calls = f.go({"one": answers()}, given=given)
    assert (r["answer"]["status"], r["route"]["reason"], calls) == ("abstained", "no_independent_reviewer", {})
    alone, _ = f.go({"one": answers()}, given=given[:1], needs_review=False)
    assert (alone["answer"]["status"], alone["needs_person"], alone["answer"]["receipt"]["result"]) == ("answered", True, "incomplete")


def test_one_budget_covers_every_step_a_missing_count_costs_the_whole_share_and_going_over_withholds_the_answer(f: Fixture) -> None:
    seen: list[Any] = []

    async def one(**request: Any) -> Json:
        seen.append(request["max_tokens"])
        return await answers()(**request)

    yes = verdicts("allow", "allow")
    f.go({"one": one, "two": yes}, budget=BUDGET)
    assert seen == [3000]
    unknown, _ = f.go({"one": answers(tokens_in=None), "two": yes}, budget=BUDGET)
    assert unknown["route"]["used"]["tokens"] == 4000
    over, _ = f.go({"one": answers(tokens_in=9500), "two": yes}, budget=BUDGET)
    assert (over["answer"]["status"], over["route"]["reason"], over["answer"]["claims"]) == ("abstained", "budget_exceeded", [])


class Restricted:
    """The real source, whose passages all carry the highest class."""

    def __init__(self, source: Any) -> None:
        self._source, self.verify = source, source.verify

    async def search(self, **q: Any) -> Json:
        r = await self._source.search(**q)
        return {**r, "items": [{**x, "evidence": {**x["evidence"], "classification": "restricted"}} for x in r["items"]]}


def test_a_class_above_the_one_that_was_stated_does_not_reach_the_model_and_other_model_bytes_are_refused(f: Fixture) -> None:
    strict, calls = f.go({}, classification="internal", needs_review=False, source=Restricted(f.source))
    assert (calls, strict["answer"]["status"], strict["route"]["steps"][-1]["reason"]) == ({}, "abstained", "inference_rights_exceeded")
    router = development_router(check_backends([entry("one", "author", "alpha", "c")]), "code", NOW)
    other, calls = f.go({"one": answers()}, given=TWO[:1], router=router, needs_review=False)
    assert (other["answer"]["status"], calls) == ("abstained", {})


def test_figures_come_from_the_computed_result_and_the_explainer_cannot_add_one(f: Fixture) -> None:
    text = "position p1, computed 2026-05-01: collateral 9000 USD, debt 6000 USD, ratio 1.5\n"
    citation = {**sample("citation"), "repo": PRODUCT, "commit": f.revision, "span_sha256": sha256(text)}
    evidence = {**sample("evidence"), "citations": [citation], "content_digest": sha256(text)}
    claims = [
        {"text": "The collateral of p1 was 9000 USD on 2026-05-01.", "quote": "computed 2026-05-01: collateral 9000 USD", "evidence": ["E1"]},
        {"text": "The debt of p1 was 6500 USD.", "quote": "debt 6000 USD", "evidence": ["E1"]},
    ]
    seen: list[Json] = []

    async def infer(**request: Any) -> Json:
        seen.append(request)
        return await answers(claims)(**request)

    source = computed_source([{"evidence": evidence, "text": text, "proposal": None}])
    a = run(answer_as("financial-explainer", f.query("Explain the ratio of position p1"), source=source, infer=infer, ctx=ctx()))
    assert [c["text"] for c in a["claims"]] == [claims[0]["text"]]
    assert [c["reason"] for c in a["rejected_claims"]] == ["unsupported_number"]
    assert "Do not calculate" in seen[0]["messages"][0]["content"] and a["receipt"]["author"]["role"] == "financial-mathematician"
    assert source.verify({**citation, "start_line": 2}, text) == "citation_not_from_this_result"
    assert source.verify(citation, text + " ") == "bytes_do_not_match"


def judges(path: str) -> bool:
    """Stands in for the rule of the engineering application, which names the files that judge a change."""
    return re.search(r"(?:^|/)(?:test|tests|__tests__)/|\.(?:test|spec)\.[cm]?[jt]sx?$|^\.github/|(?:^|/)package(?:-lock)?\.json$|^contracts/", path) is not None


def test_an_edit_has_to_fit_the_pinned_file_once_inside_the_scope_and_is_only_a_proposal() -> None:
    files, scope = {"src/a.js": "const a = 1;\nconst b = 1;\n", "test/a.test.js": "x\n"}, {"write": ["src/", "test/"], "exclude": []}

    def go(*edits: tuple[str, str, str], **over: Any) -> Json:
        body = {"summary": "", "edits": [dict(zip(("path", "find", "replace"), e, strict=True)) for e in edits]}
        request = {"task": "raise a", "files": files, "scope": scope, "is_verifier": judges, **over}
        return run(propose_edits(request, infer=said(body, tool_proposals=[{"name": "write_file"}])))

    ok = go(("src/a.js", "a = 1", "a = 2"))
    assert (ok["status"], ok["reason"], ok["tool_proposals_ignored"]) == ("proposed", "not_tested", 1)
    assert ok["changes"] == {"src/a.js": "const a = 2;\nconst b = 1;\n"}
    assert files["src/a.js"] == "const a = 1;\nconst b = 1;\n"
    for want, edit, over in (
        ("text_not_unique", ("src/a.js", "= 1", "= 2"), {}), ("text_not_in_file", ("src/a.js", "c = 1", "c = 2"), {}),
        ("file_not_given", ("src/b.js", "c", "d"), {}), ("path_out_of_scope", ("test/a.test.js", "x", "y"), {}),
        ("path_out_of_scope", ("src/a.js", "a = 1", "a = 2"), {"scope": {"write": ["docs/"]}}),
        ("path_out_of_scope", ("src/a.js", "a = 1", "a = 2"), {"scope": {"write": ["src/"], "exclude": ["src/a.js"]}}),
        ("change_too_large", ("src/a.js", "a = 1", "x\n" * 90), {}), ("no_change_proposed", ("src/a.js", "a = 1", "a = 1"), {}),
    ):
        r = go(edit, **over)
        assert (r["reason"], r["changes"]) == (want, {}), edit
    assert go()["reason"] == "no_change_proposed"
    # Two matches that overlap are two matches.
    assert go(("src/a.js", "aa", "b"), files={"src/a.js": "aaa"})["reason"] == "text_not_unique"
    assert code_of(lambda: go(is_verifier=None)) == "verifier_rule_required"
    assert go(files={})["reason"] == "no_files"


def test_the_port_for_the_engineering_application_needs_a_persons_approval_of_these_exact_bytes_each_time(f: Fixture) -> None:
    backend = SimpleNamespace(model_id="m", model_digest="a" * 64, synthetic=True, infer=answers())
    limits, state = {"calls": 2, "tokens": 5000}, {"now": NOW_MS, "revoked": False}
    subject = port_subject(model_id="m", model_digest="a" * 64, limits=limits)

    def decision(**over: Any) -> Json:
        return {
            "schema": "dsi.decision.v1", "id": "decision.port", "kind": "human-approval", "subject": {"kind": "contract", "digest": subject}, "outcome": "allow",
            "reason": "development", "decided_by": {"id": "person.owner", "role": "principal-architect", "kind": "human"}, "policy_digest": None,
            "evidence_ids": [], "decided_at": NOW, "expires_at": "2026-06-02T00:00:00.000Z", **over,
        }

    def authenticate(d: Json, _: Json) -> Json:
        if state["revoked"]:
            raise ValueError("revoked")
        return d

    def opened(**over: Any) -> Any:
        given = {"backend": backend, "limits": limits, "approval": decision(), "authenticate": authenticate, "clock": lambda: state["now"], **over}
        return create_read_only_port(**given)

    def refused(**over: Any) -> str | None:
        return code_of(lambda: opened(**over))

    assert refused(authenticate=None) == "approval_not_authenticated"
    assert refused(backend=None) == "no_model_is_qualified"
    for bad in ({"calls": 0, "tokens": 1}, {"calls": True, "tokens": 1}, {"calls": 1}, None):
        assert refused(limits=bad) == "port_limits"
    model = {"id": "m2", "role": "principal-architect", "kind": "model"}
    for approval in (
        decision(outcome="deny"), decision(decided_by=model), decision(subject={"kind": "contract", "digest": "0" * 64}), decision(expires_at=NOW), {},
    ):
        assert refused(approval=approval) == "approval_not_valid"
    assert refused(backend=SimpleNamespace(**{**vars(backend), "model_digest": "b" * 64})) == "approval_not_valid"
    assert refused(limits={"calls": 3, "tokens": 5000}) == "approval_not_valid"
    p = opened()

    def explain() -> Json:
        return run(p.explain(f.query(), source=f.source, ctx=ctx()))

    a = explain()
    assert (a["status"], a["receipt"]["result"], p.qualified, p.used()["tokens"]) == ("answered", "incomplete", False, 1000)
    state["revoked"] = True
    assert code_of(explain) == "approval_not_valid"
    state["revoked"] = False
    explain()
    assert code_of(explain) == "port_limit_reached"
    state["now"] = NOW_MS + 2 * 86_400_000
    assert refused() == "approval_not_valid"


def test_the_command_runs_both_named_servers_behind_the_gateway_prints_the_route_and_refuses_mixed_options(f: Fixture, tmp_path: Path) -> None:
    file, env = tmp_path / "backends.json", {"DSI_HOME": str(f.home), "DSI_WEBSITE_REPO": str(f.repo.dir)}

    def full(id: str, use: str, family: str) -> Json:
        return {"id": id, "use": use, "family": family, "config": {**DEMO_BACKEND, "model_id": id, "model_digest": sha256(id)}}

    file.write_text(json.dumps([full("one", "author", "alpha"), full("two", "challenger", "beta")]))
    set_switch(switch_file(env), "enabled")
    replies = {
        "one": json.dumps({"claims": CLAIMS, "uncertainty": [], "missing": []}),
        "two": json.dumps({"verdicts": [{"item": i, "outcome": "allow", "why": ""} for i in (1, 2)]}),
    }

    def provider(id: str) -> Any:
        return create_scripted_provider(model={"id": id, "context_tokens": 32768, "max_output_tokens": 2048}, respond=lambda _: replies[id])

    def cli(*more: str) -> tuple[int, str]:
        out: list[str] = []
        argv = ["--revision", f.revision, "--release", "none", "--repo", PRODUCT, "--memory-bytes", "4000000000", *more, OPEN_QUESTION]
        return run(command(argv, SimpleNamespace(out=out.append), env=env, clock=lambda: NOW_MS, provider=provider)), "".join(out)

    code, out = cli("--routed", "--backends", str(file))
    assert code == 0, out
    assert "[not reviewed]" in out and "unqualified development run" in out
    assert "route: tool.repository abstained -> development.one answered -> development.two agreed; model_needs_person" in out
    code, out = cli("--routed", "--backends", str(file), "--json")
    assert (code, json.loads(out)["synthetic_backend"]) == (0, True)
    replies["two"] = json.dumps({"verdicts": [{"item": 1, "outcome": "allow", "why": ""}, {"item": 2, "outcome": "deny", "why": ""}]})
    code, out = cli("--routed", "--backends", str(file))
    assert code == 0 and "development.two partial" in out and CLAIMS[1]["text"] not in out
    code, out = cli("--routed", "--backends", str(file), "--json")
    assert code == 0 and json.loads(out)["route"]["review"] == "partial_objection"
    code, out = cli("--routed", "--backends", str(file), "--verify-claims", "--json")
    checked = json.loads(out)
    assert code == 5 and not checked["answer"]["claims"] and checked["qualification"] == "unqualified_development_run"
    set_switch(switch_file(env), "stopped")
    assert cli("--routed", "--backends", str(file))[0] == 5
    assert cli("--routed")[0] == 5
    assert code_of(lambda: cli("--backends", str(file))) == "options_do_not_fit"
    assert code_of(lambda: cli("--routed", "--specialist", "independent-challenger", "--backends", str(file))) == "not_an_answering_specialist"
    assert code_of(lambda: cli("--routed", "--specialist", "nobody", "--backends", str(file))) == "unknown_specialist"
    for bad in ("0", "-1", "1.5", "1e3", "٣"):
        assert code_of(lambda bad=bad: cli("--routed", f"--tokens={bad}")) == "bad_budget"


def test_one_backend_serves_several_calls_of_a_task_up_to_its_own_limit_of_steps() -> None:
    provider = create_scripted_provider(model={"id": "scripted", "context_tokens": 32768, "max_output_tokens": 2048}, respond=lambda _: "{}")
    b = create_backend(DEMO_BACKEND, provider=provider, max_steps=2)
    assert b is not None

    async def go() -> list[Json]:
        request = {"messages": [{"role": "user", "content": "x"}], "schema": {"type": "object"}, "classification": "public", "max_tokens": 1000}
        return [await b.infer(**request) for _ in range(3)]

    r = run(go())
    b.close()
    assert [x["ok"] for x in r] == [True, True, False] and len(provider.calls) == 2
    assert r[2]["error"]["code"] != "duplicate_attempt"


def test_lookup_and_author_share_elapsed_time_and_cannot_reopen_the_deadline(f: Fixture):
    clock, seen = [0], []
    search = f.source.search

    async def lookup(**given):
        found = await search(**given)
        clock[0] += 7000
        return found

    async def author(**request):
        seen.append(request["max_ms"])
        clock[0] += 3000
        return await answers()(**request)

    f.source.search = lookup
    r, calls = f.go({"one": author, "two": verdicts("allow", "allow")}, budget={"tokens": 9000, "wall_ms": 10000}, now=lambda: clock[0])
    assert seen == [3000] and calls == {"one": 1}
    assert r["route"]["used"]["wall_ms"] == 10000 and r["answer"]["claims"] == []


def test_a_live_citation_is_rechecked_before_sending_the_draft_to_review(f: Fixture):
    verify = f.source.verify
    permitted = True

    def live(*args, **kwargs):
        return verify(*args, **kwargs) if permitted else "citation_not_released"

    async def author(**request):
        nonlocal permitted
        permitted = False
        return await answers()(**request)

    f.source.verify = live
    r, calls = f.go({"one": author, "two": verdicts("allow", "allow")})
    assert calls == {"one": 1}
    assert r["route"]["steps"][-1]["reason"] == "review_evidence_revoked"
    assert r["answer"]["claims"] == []


def test_a_revocation_during_review_removes_the_citations_from_the_routed_result(f: Fixture):
    original = f.source.verify
    allowed = True

    def live(*args, **kwargs):
        return original(*args, **kwargs) if allowed else "citation_not_released"

    async def reviewer(**request):
        nonlocal allowed
        allowed = False
        return await verdicts("allow", "allow")(**request)

    f.source.verify = live
    r, calls = f.go({"one": answers(), "two": reviewer})
    assert calls == {"one": 1, "two": 1} and r["route"]["used"]["tokens"] == 2000
    assert r["answer"]["abstention_reason"] == "review_evidence_revoked" and r["answer"]["claims"] == []
    rejected = {x["id"] for x in r["answer"]["rejected_evidence"]}
    assert rejected and not any(x["id"] in rejected for x in r["answer"]["evidence"])
