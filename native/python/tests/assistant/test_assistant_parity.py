"""The same input to this port and to the pinned legacy reference, with the same result. Needs DSI_LEGACY_REPO.

The switch for literal claims is off here, because it is the one deliberate difference. test_support.py covers it.
"""

from __future__ import annotations

import base64
import os
import random
from collections.abc import Mapping, Sequence
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from assistant import claim_mutations
from assistant.assistant_drivers import Ours, compare, node, plain
from assistant.assistant_support import (
    INDEXES,
    MADE,
    NOW,
    NOW_MS,
    ODD,
    PRODUCT,
    RECORDED,
    VAGUE,
    Json,
    cache_repo,
    fact_repo,
    heron_repo,
    home_of,
    index_of,
    legacy_answers,
    legacy_build,
    many_repo,
    recorded_index,
    run,
)
from conftest import Repo
from knowledge.knowledge_support import USE, Channel, iso
from legacy import legacy, needs_legacy

from dsi_intelligence.assistant.claims import Passage, note_allowed
from dsi_intelligence.assistant.code_index import impact
from dsi_intelligence.assistant.command import run as command
from dsi_intelligence.assistant.engineering_port import port_subject
from dsi_intelligence.assistant.evidence import held_out_path
from dsi_intelligence.assistant.plain_text import shown_text
from dsi_intelligence.assistant.question import unsupported_reason
from dsi_intelligence.assistant.retrieval import release_id
from dsi_intelligence.assistant.specialists import propose_edits
from dsi_intelligence.assistant.support import judge_support
from dsi_intelligence.assistant.values import normal_value, stated_values
from dsi_intelligence.core.cancel import CancelToken
from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.kit import evaluation_path

pytestmark = needs_legacy
#: Another number gives other generated input. The runs of every day use 0, so that a failure can be repeated.
SEED = int(os.environ.get("DSI_PARITY_SEED", "0"))


# --- recorded indexes -----------------------------------------------------------------------------------------------------


def test_the_recorded_indexes_are_what_the_legacy_builds_and_none_is_left_over(tmp_path: Path) -> None:
    commits = set()
    for name, build in RECORDED.items():
        repo = Repo(tmp_path / name / "repo")
        commit = build(repo)
        commits.add(f"{commit}.json.gz")
        legacy_build(repo.dir, commit, tmp_path / name / "out")
        [made] = (tmp_path / name / "out").glob("*/*.json")
        assert made.read_bytes() == recorded_index(repo, commit), name
    assert {f.name for f in INDEXES.iterdir()} == commits


# --- claims ---------------------------------------------------------------------------------------------------------------

_JUDGE = """
import { readFileSync } from "node:fs";
const { root, cases } = JSON.parse(readFileSync(0, "utf8")), { judgeSupport } = await import(`${root}/src/assistant/support.mjs`);
const of = (c) => judgeSupport(c.claim, new Map(Object.entries(c.evidence).map(([k, v]) => [k, { ...v }])));
process.stdout.write(JSON.stringify(cases.map((c) => { try { return of(c); } catch (e) { return { error: e.name }; } })));
"""


@pytest.mark.parametrize("make", [
    pytest.param(claim_mutations.cases, id="cases"), pytest.param(lambda: claim_mutations.mutations(6000, 101 + SEED), id="mutations"),
    pytest.param(lambda: claim_mutations.amount_pairs(6000, 102 + SEED), id="amounts"),
])
def test_every_claim_gets_the_same_verdict_reason_and_questions(make: Any) -> None:
    cases = list(make())
    ours = [judge_support(c["claim"], {k: Passage(**v) for k, v in c["evidence"].items()}, literal_needs_reader=False) for c in cases]
    for c, a, b in zip(cases, ours, node(_JUDGE, {"cases": cases}), strict=True):
        if "error" in b:
            # The legacy raises on an amount in look-alike letters. This port withholds the claim.
            assert a["verdict"] == "withheld", c
        else:
            assert a == b, c


# --- small rules ----------------------------------------------------------------------------------------------------------

_LETTERS = [*"abz09._-/`'\"=: \t\n\r#*<>&;@[]()", "\u2028", "\u200b", "\u202e", "\ufeff", "é", "ﬁ", "😀", "𝒜", "\u0130", "ß", "\ud800", "K", "1e3", "0x1F", "24*60", "300"]


def _same(file: str, name: str, ours: Any, args: Sequence[Sequence[Any]]) -> None:
    for a, got in zip(args, legacy([(f"src/assistant/{file}.mjs", name, list(a)) for a in args]), strict=True):
        assert plain(ours(*a)) == got.get("ok"), (name, a, got)


def _strings(seed: int, n: int, parts: Sequence[str], most: int) -> list[str]:
    r = random.Random(seed + SEED)
    return ["".join(r.choice(parts) for _ in range(r.randint(0, most))) for _ in range(n)]


def test_paths_that_may_hold_evaluation_material_are_the_same() -> None:
    words = [
        "eval", "evaluation", "golden", "heldout", "held-out", "holdout", "test", "tests", "fixtures", "answers", "tasks", "comprehension", "a", "src", "docs", "Eval",
        "/", "/", "/", "-", "_", ".", ".json", ".md", ".mjs", "s", "set", "ſet", "K", "\n", "x",
    ]
    paths = _strings(1, 4000, words, 9)
    # Folders and files of answers are held out here and not in the legacy version. Every other path has the same result.
    stricter = {p for p in paths if evaluation_path(p)}
    assert len(stricter) < len(paths) / 2 and all(held_out_path(p) for p in stricter)
    _same("evidence", "heldOutPath", held_out_path, [[p] for p in paths if p not in stricter])


def test_questions_that_no_source_can_settle_are_the_same() -> None:
    words = [
        "Is", "the", "swap", "route", "live", "now", "deployed", "to", "production", "What", "is", "risk", "score", "of", "Aave", "safe", "Should", "I", "deposit",
        "Will", "price", "fall", "How", "likely", "a", "depeg", "Where", "computed", "function", "`live_route`", "field", "grade", "currently", "?", "which", "commit",
        "does", "computes", "rating", "tomorrow", "in", "code", "hold", "wallet", "from", "ſcore", "LIVE", "İs", "invest", "recommend", "2027",
    ]
    r = random.Random(2 + SEED)
    _same("question", "unsupportedReason", unsupported_reason, [[" ".join(r.choices(words, k=r.randint(1, 9)))] for _ in range(4000)])


def test_notes_and_values_are_the_same() -> None:
    words = ["The", "route", "is", "live", "not", "About", "87", "model", "unsure", "score", "grade", "A", "deployed", "safe", ".", "missing", "three", "`x_y`", "no", "ſafe"]
    r = random.Random(3 + SEED)
    _same("claims", "noteAllowed", note_allowed, [[" ".join(r.choices(words, k=r.randint(0, 7)))] for _ in range(2000)])
    numbers = [*"0123456789", "_", ".", "*", "e", "n", "x", "0x", "+", "-", " ", "1e3", "300", "'", '"', "true", "null", "٣"]
    _same("values", "normalValue", normal_value, [[s] for s in _strings(4, 3000, numbers, 7)])


def test_stated_values_are_the_same() -> None:
    parts = ["ttl_s", "ttl_s", "`ttl_s`", '"ttl_s"', "'ttl_s'", " = ", ": ", " is ", "300", "0x10", '"a b"', "true", ";", ",", "\n", "\r\n", "\u2028", "// ", "const ", " + 1",
             "x.", "other_", "24*60", "😀", " and", "| ", "\t", "1_000", "-5", "```", "\xa0"]
    texts = _strings(5, 3000, parts, 12)
    script = (
        'import { readFileSync } from "node:fs"; const { root, texts } = JSON.parse(readFileSync(0, "utf8"));'
        "const { statedValues } = await import(`${root}/src/assistant/values.mjs`);"
        'process.stdout.write(JSON.stringify(texts.map((t) => statedValues(Buffer.from(t), "ttl_s"))));')
    for t, want in zip(texts, node(script, {"texts": texts}), strict=True):
        assert plain(stated_values(t.encode("utf-8", "replace"), "ttl_s")) == want, t


def test_a_commit_subject_is_shown_the_same() -> None:
    script = (
        'import { readFileSync } from "node:fs"; const { root, texts } = JSON.parse(readFileSync(0, "utf8"));'
        "const { sanitize } = await import(`${root}/src/connectors/github/sanitize.mjs`);"
        "process.stdout.write(JSON.stringify(texts.map((t) => sanitize(t, 160).text)));")
    parts = [*_LETTERS, "<!-- ", " -->", "&#60;", "&lt;", "![x](http://e.invalid)", "[a](b)", "\x1b[31m", "<script>", "ghp_" + "a" * 36, "word " * 9, "\U000e0041"]
    # Made up. Each is put together here, so that no whole one stands in this file.
    pair = base64.b64encode(b"some-name:some-word").decode()
    parts += ["12345678:" + "b" * 35, "M" + "c" * 23 + "." + "d" * 6 + "." + "e" * 27, f"Basic {pair}", f"basic\t{pair.rstrip('=')}", "Basic configuration",
              "Basic " + "QUJD" * 3 + "R", " password is ", "The secret was: '", "hunter22x", "required", "api key is abc123x "]
    texts = _strings(6, 12000, [p for p in parts if p != "\ud800"], 14)
    for t, want in zip(texts, node(script, {"texts": texts}), strict=True):
        assert shown_text(t, 160) == want, t


# --- answers --------------------------------------------------------------------------------------------------------------


_NAMES = [
    "readEntry", "`readEntry`", "handleQuote", "TTL_S", "`TTL_S`", "src/cache.js", "src/api.js", "/api/quote", "GET /api/quote", "quotes", "table quotes", "runAll",
    "lonelyOne", "constructor", "`toString`", "__proto__", "LIMIT_ﬁ", "noSuchThing", "docs/cache.md", "test/cache.test.mjs", "readentry", "😀", "src/odd.js",
]
_FORMS = [
    "Where is {} defined?", "What calls {}?", "Who uses {}?", "What does {} call?", "What does {} depend on?", "Which tests cover {}?", "Is {} tested?",
    "What could break if {} changes?", "What is the impact of {}?", "Which code reads the table {}?", "What writes {}?", "Which handler serves {}?",
    "When did {} change?", "What is the history of {}?", "Do the code and the docs disagree about {}?", "What is the value of {}?", "What is {}?", "{}",
    "Compare {} and {}", "Which commit changed {} and {}?", "where are {} and {} defined", "What does the file {} import?", "HOW IS {} HANDLED?",
]


def _questions(seed: int, n: int) -> list[str]:
    r = random.Random(seed + SEED)
    forms = (r.choice(_FORMS) for _ in range(n))
    return [f.format(*r.choices(_NAMES, k=2)) for f in forms]


@pytest.mark.parametrize("files", [pytest.param({}, id="plain"), pytest.param(VAGUE, id="vague"), pytest.param(ODD, id="odd")])
def test_repository_facts_are_the_same_for_generated_questions(repo: Repo, files: Mapping[str, str]) -> None:
    commit = fact_repo(repo, files)[2]
    jobs = [{"do": "facts", "question": q} for q in dict.fromkeys(_questions(len(files), 700))]
    jobs += [{"do": "facts", "question": "When did readEntry change?", "as_of": at} for at in ("2025-12-31T00:00:00Z", MADE)]
    got = [x["ok"] for x in compare(repo, home_of(repo, commit), commit, jobs)]
    assert {x["workflow"] for x in got if x} >= {"definition", "callers", "dependencies", "tests", "impact", "route", "history", "values"}


def test_the_reach_of_a_change_is_the_same(repo: Repo) -> None:
    commit = fact_repo(repo, VAGUE)[2]
    index = index_of(repo, commit)
    starts = [[p] for p in index["files"]] + [[f"{s['path']}#{s['name']}"] for s in index["symbols"]] + [["src/none.js"], ["src/api.js#none"]]
    results = legacy([("src/index/query.mjs", "impact", [index, s]) for s in starts])
    for start, want in zip(starts, results, strict=True):
        if "error" in want:
            with pytest.raises(DsiError, match=want["error"]):
                impact(index, start)
        else:
            assert plain(impact(index, start)) == plain(want["ok"]["reached"])


def test_passages_and_their_order_are_the_same_with_and_without_the_word_index(repo: Repo) -> None:
    commit = many_repo(repo)
    from assistant.test_search_cache import QUESTIONS

    words = "cache reserve oracle price stale limit borrow supply market index error miss read ledger `cache_id` borrow_LIMIT_2 \"read error\" ﬁle 𝒜 is_a".split(" ")
    r = random.Random(8 + SEED)
    asked = [*QUESTIONS, *(" ".join(r.choices(words, k=r.randint(1, 6))) for _ in range(140))]
    jobs = [{"do": "search", "question": q, "use_cache": c} for q in asked for c in (True, False)]
    got = compare(repo, home_of(repo, commit), commit, jobs)
    assert sum(len(x["ok"]["items"]) for x in got) > 200


def _reply(claims: Sequence[Json], *notes: str, **over: Any) -> Json:
    body = {"claims": list(claims), "uncertainty": list(notes[:1]), "missing": list(notes[1:])}
    return {"ok": True, "json": body, "run": {"schema": "x"}, "tool_proposals": [], "tokens_in": 900, "tokens_out": 100, **over}


def _claim(text: str, quote: str, *labels: str) -> Json:
    return {"text": text, "quote": quote, "evidence": list(labels or ("E1",))}


EXPIRE, MISS = "Entries expire after 300 seconds.", "A miss returns null."
CLAIMS = [
    _claim("An entry lasts for 300 seconds.", EXPIRE), _claim("A null result stands for a miss.", MISS), _claim(EXPIRE, EXPIRE), _claim("An entry lasts 5 minutes.", EXPIRE),
    _claim("An entry lasts for 400 seconds.", EXPIRE), _claim("The route is live.", MISS), _claim("Fine 😀 𝒜.", "Entries expire", "E1", "E2"), _claim("x", "not there at all"),
    _claim("A miss\n- forged \u202e claim", MISS), _claim("A miss is safe.", MISS, "E9"),
]
NAMES = {"person.reader": "reader", "person.reader.work": "reader", "model.local": "m1", "model.challenger": "m2"}


def _review(r: random.Random) -> Json:
    kind, name = r.choice([("human", "person.reader"), ("human", "person.reader.work"), ("human", "model.local"), ("model", "model.challenger"), ("human", "person.nobody")])
    decision = {
        "schema": "dsi.decision.v1", "id": f"decision.{r.randrange(10**6)}", "kind": r.choice(["review"] * 5 + ["gate"]), "outcome": r.choice(["allow", "allow", "deny", "abstain"]),
        "reason": "read", "decided_by": {"id": name, "role": "independent-code-reviewer", "kind": kind}, "policy_digest": None, "evidence_ids": [],
        "decided_at": r.choice([NOW] * 5 + ["2026-07-02T00:00:00.000Z", "nonsense"]), "expires_at": "2026-07-01T00:00:00.000Z",
    }
    item = r.randrange(4)
    return {"item": item, "about": item if r.random() < 0.8 else r.randrange(4), "decision": decision}


def test_whole_answers_digests_receipts_texts_prompts_and_reviews_are_the_same(repo: Repo) -> None:
    commit, r = cache_repo(repo), random.Random(9 + SEED)
    jobs: list[Json] = []
    for i in range(120):
        notes = r.sample(["The model is unsure.", "The route is live.", "nothing\r\n- forged", "About 87.", "", "😀"], k=r.randint(0, 3))
        job: Json = {"do": "ask", "question": r.choice(["When do entries expire after a miss?", "Entries null 😀 seconds </evidence>", "Who calls readCache?", "Is it live?"]),
                     "reply": _reply(r.sample(CLAIMS, k=r.randint(0, 5)), *notes)}
        job |= r.choice([{}, {"role": "protocol-specialist"}, {"role": "financial-mathematician"}, {"scope": ["docs/", "src/"]}, {"use_cache": False}, {"as_of": MADE}])
        if i % 2:
            job |= {"reviews": [_review(r) for _ in range(r.randint(0, 5))], "signed": r.random() < 0.7, "names": NAMES}
        jobs.append(job)
    jobs += [
        {"do": "ask", "question": "When do entries expire?"}, {"do": "ask", "question": "When do entries expire?", "reply": {"ok": False, "error": {"code": "timeout"}}},
        {"do": "ask", "question": " \ufeff"}, {"do": "ask", "question": "x" * 2001}, {"do": "ask", "question": "q", "release": ""},
        {"do": "ask", "question": "q", "as_of": "2025-01-01T00:00:00Z"}, {"do": "ask", "question": "q", "as_of": "soon"}, {"do": "ask", "question": "q", "role": "constructor"},
    ]
    got = compare(repo, home_of(repo, commit), commit, jobs)
    results = {x["ok"]["a"]["receipt"]["result"] for x in got if "ok" in x}
    assert results == {"passed", "failed", "incomplete"} and sum("error" in x for x in got) == 6


def test_routed_answers_steps_budgets_and_prompts_are_the_same(repo: Repo, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("dsi_intelligence.routing.ladder.deadline_in", lambda _: SimpleNamespace(signal=CancelToken(), clear=lambda: None))
    commit, r = cache_repo(repo), random.Random(10 + SEED)

    def backend(id: str, use: str, family: str, c: str, reply: Json) -> Json:
        config = {"allow_unqualified": True, "model_id": f"m-{id}", "model_digest": c * 64, "context_tokens": 16384, "memory_bytes": 10**9}
        return {"id": id, "use": use, "family": family, "config": config, "reply": reply}

    def author() -> Json:
        if r.random() < 0.15:
            return {"ok": False, "error": {"code": "timeout"}, "tool_proposals": [{}]}
        return _reply(r.sample(CLAIMS, k=r.randint(0, 4)), **r.choice([{}, {"tokens_in": None}, {"tokens_in": 9500}, {"run": {"model_digest": "a" * 64, "synthetic": True}}]))

    def verdicts() -> Json:
        if r.random() < 0.15:
            return {"ok": False, "error": {"code": "cancelled"}, "tool_proposals": []}
        said = [{"item": r.randint(1, 5), "outcome": r.choice(["allow", "allow", "allow", "deny", "abstain"]), "why": ""} for _ in range(r.randint(0, 6))]
        said = r.choice([said, *([{"item": i, "outcome": o, "why": ""} for i in range(1, 6)] for o in ("allow", "deny"))])
        return {"ok": True, "json": {"verdicts": said}, "run": {"model_digest": "b" * 64, "synthetic": False}, "tool_proposals": [], "tokens_in": 500, "tokens_out": 7}

    jobs = []
    for _ in range(150):
        backends = [backend("one", "author", "alpha", "a", author()), backend("three", "author", "gamma", "c", author()),
                    backend("two", "challenger", r.choice(["beta", "beta", "alpha"]), "b", verdicts())]
        options: Json = r.choice([{}, {}, {"needs_review": False}, {"classification": "public"}, {"budget": {"tokens": 9000, "wall_ms": 60000}}, {"budget": {"tokens": 2000, "wall_ms": 5}}])
        specialist = r.choice(["repository-analyst", "repository-analyst", "protocol-researcher", "financial-explainer"])
        kind = {"repository-analyst": "code", "protocol-researcher": "research", "financial-explainer": "reasoning"}[specialist]
        question = r.choice(["When do entries expire after a miss?"] * 5 + ["Who calls readCache?", "Is it safe?", "Best bread recipe"])
        jobs.append({"do": "routed", "question": question, "kind": kind, "options": {**options, "specialist": specialist}, "backends": backends[r.randint(0, 1) :]})
    jobs += [{"do": "routed", "question": "When do entries expire after a miss?", "options": o} for o in (
        {}, {"specialist": "coding-engineer"}, {"specialist": "nobody"}, {"classification": "secret"})]
    home = home_of(repo, commit)
    got = Ours(repo, home, commit).answers(jobs)
    for job, actual, baseline in zip(jobs, got, legacy_answers(repo, home, commit, jobs), strict=True):
        expected = plain(baseline)
        if "ok" not in actual:
            assert actual == expected, job
            continue
        projected = _legacy_report_projection(actual["ok"])
        if projected != expected["ok"]:
            legacy = expected["ok"]
            if projected["r"]["route"]["reason"] == "reviewer_objected" and legacy["r"]["route"]["review"] == "no_objection":
                # A denial with a missing or abstaining verdict used to release unreviewed survivors.
                assert legacy["r"]["route"]["steps"][-1]["reason"] == "claims_removed_after_objection", job
                assert not projected["r"]["answer"]["claims"] and not projected["r"]["needs_person"], job
                assert projected["r"]["route"]["used"] == legacy["r"]["route"]["used"] and projected["seen"] == legacy["seen"], job
            else:
                _assert_routed_budget_change(job, projected, legacy)
    assert {x["ok"]["r"]["route"]["reason"] for x in got if "ok" in x} >= {
        "model_needs_person", "reviewer_objected", "budget_exceeded", "no_qualified_route",
    }


def _legacy_report_projection(actual: Json) -> Json:
    result = actual["r"]
    report, a, route = result["report"], result["answer"], result["route"]
    steps = [dict(step) for step in route["steps"]]
    model_steps = [step for step in steps if step["kind"] in ("model", "review")]
    assert len(report["attempts"]) == len(model_steps)
    for attempt, step in zip(report["attempts"], model_steps, strict=True):
        assert all(attempt[k] == step[k] for k in ("kind", "model_id", "route", "tokens", "wall_ms", "status"))
    assert report["review"]["retained_claims"] == len(a["claims"])
    legacy_route = {**route, "steps": steps}
    if route.get("review") == "partial_objection":
        legacy_route["review"] = "no_objection"
        steps[-1].update(status="agreed", reason="claims_removed_after_objection")
    elif route.get("review") in ("interrupted", "incomplete", "objected", "predispatch_denied"):
        legacy_route["review"] = None
    run = a["model_run"]
    body = {k: v for k, v in result.items() if k != "report"}
    body.update(route=legacy_route, synthetic_backend=None if run is None else run.get("synthetic") is True,
                qualification="unqualified_development_run" if a["answered_by"] == "model" else "no_model_used")
    return {"r": body, "seen": actual["seen"]}


def _assert_routed_budget_change(job: Json, actual: Json, legacy: Json) -> None:
    result, old = actual["r"], legacy["r"]
    route, previous = result["route"], old["route"]
    limit = route["budget"]["tokens"] // (2 if job["options"].get("needs_review") is False else 3)
    assert any(step["tokens"] > limit for step in previous["steps"] if step["kind"] == "model"), job
    assert (route["reason"], route["outcome"], result["answer"]["claims"]) == ("budget_exceeded", "abstained", []), job
    assert [(s["kind"], s["route"]) for s in route["steps"]] == [(s["kind"], s["route"]) for s in previous["steps"][:len(route["steps"])]], job
    assert route["steps"][-1]["kind"] == "model", job
    assert sum(s["tokens"] for s in route["steps"]) == route["used"]["tokens"], job
    for backend, prompts in actual["seen"].items():
        assert prompts == legacy["seen"][backend][:len(prompts)], job
    answer = result["answer"]
    assert answer["evidence"] == old["answer"]["evidence"], job
    assert answer["receipt"]["subject"]["digest"] == digest({k: v for k, v in answer.items() if k != "receipt"}), job



def test_both_read_one_signed_release_that_this_port_wrote(repo: Repo, tmp_path: Path) -> None:
    from assistant.test_assistant_release import NOTE, OTHER, QUESTION, knowledge_file

    ch = Channel(tmp_path / "channel")
    store, _ = ch.ready([{"path": "a.md", "data": NOTE}, {"path": "b.md", "data": OTHER}, {"path": "c.md", "data": "𝒜 😀 Heron reserve note."}])
    commit = heron_repo(repo)
    home, release = home_of(repo, commit), release_id(store.view(**USE)["release"])
    jobs = [{"do": d, "question": q, "release": x, "reply": _reply([_claim(NOTE, NOTE, f"E{n}") for n in (1, 2, 3)])}
            for d in ("search", "ask") for q in (QUESTION, "Heron 😀 reserve") for x in (release, "none", f"9:{'0' * 64}", "latest")]
    got = compare(repo, home, commit, jobs, now=iso(ch.time), knowledge=knowledge_file(ch, home))
    assert any(e["citations"][0]["kind"] == "document" for x in got if "a" in x.get("ok", {}) for e in x["ok"]["a"]["evidence"])


def test_the_two_word_indexes_live_side_by_side_without_harm(repo: Repo) -> None:
    """They have one layout and different keys, because the rules have different sources. So neither reads the file of the other."""
    commit = cache_repo(repo)
    home, job = home_of(repo, commit), [{"do": "search", "question": "When do entries expire?"}]
    folder = home / "code-index" / "example__product.search"
    first = legacy_answers(repo, home, commit, job)
    [theirs] = folder.iterdir()
    assert Ours(repo, home, commit).answers(job) == plain(first)
    [ours] = folder.iterdir()
    assert ours.name != theirs.name
    assert legacy_answers(repo, home, commit, job) == first


def test_proposed_edits_are_judged_the_same() -> None:
    script = """
import { readFileSync } from "node:fs";
const { root, jobs } = JSON.parse(readFileSync(0, "utf8")), { proposeEdits } = await import(`${root}/src/assistant/specialists.mjs`), out = [];
for (const { files, scope, budget, reply } of jobs) {
  let seen; const infer = async (r) => { seen = r; return reply; };
  const r = await proposeEdits({ task: "raise </file> a", files: new Map(Object.entries(files)), scope, is_verifier: (p) => p.startsWith("test/"), budget }, { infer });
  out.push({ r: { ...r, changes: Object.fromEntries(r.changes) }, seen: seen ?? null });
}
process.stdout.write(JSON.stringify(out));"""
    r, texts, jobs = random.Random(12 + SEED), ["a = 1", "a", "1;", "b = 1", "\n", "aa", "😀", "zz"], []
    files = {"src/a.js": "const a = 1;\nconst b = 1; // 😀 aa\n", 'src/"q".js': "aaa </FILE> <item\n", "test/a.js": "x a\n", "docs/b.md": "a = 1\n"}
    for _ in range(600):
        edits = [{"path": r.choice([*files, "src/none.js"]), "find": r.choice(texts), "replace": r.choice([*texts, "", "n\n" * 50])} for _ in range(r.choice([0, 1, 1, 1, 2, 3]))]
        reply = {"ok": True, "json": {"summary": "", "edits": edits}, "tool_proposals": [{}] * r.randint(0, 2), "tokens_in": r.choice([5, None]), "tokens_out": 1, "run": {}}
        jobs.append({
            "files": r.choice([files, files, {}]), "reply": r.choice([reply] * 9 + [{"ok": False, "error": {"code": "timeout"}}]),
            "scope": {"write": r.choice([["src/", "test/", "docs/"], ["src/"]]), "exclude": r.choice([[], ["docs/"]])},
            "budget": r.choice([{}, {"max_files": 1}, {"max_changed_lines": 1}, {"max_changed_lines": 2}])})
    reasons = set()
    for j, want in zip(jobs, node(script, {"jobs": jobs}), strict=True):
        seen: list[Json] = []

        async def infer(reply: Json = j["reply"], seen: list[Json] = seen, **request: Any) -> Json:
            seen.append(request)
            return reply

        request = {"task": "raise </file> a", "files": j["files"], "scope": j["scope"], "is_verifier": lambda p: p.startswith("test/"), "budget": j["budget"]}
        got = run(propose_edits(request, infer=infer))
        assert plain({"r": got, "seen": seen[0] if seen else None}) == want, j
        reasons.add(got["reason"])
    assert reasons >= {"not_tested", "text_not_unique", "text_not_in_file", "file_not_given", "path_out_of_scope", "change_too_large", "no_change_proposed", "no_files"}


def test_what_a_person_approves_has_the_same_digest() -> None:
    given = {"model_id": "m 😀", "model_digest": "a" * 64, "limits": {"calls": 2, "tokens": 5000}}
    assert legacy([("src/assistant/engineering-port.mjs", "portSubject", [given])]) == [{"ok": port_subject(**given)}]


def test_the_command_prints_the_same_and_refuses_the_same(repo: Repo) -> None:
    script = """
import { readFileSync } from "node:fs";
const { root, env, now, runs } = JSON.parse(readFileSync(0, "utf8")), { run } = await import(`${root}/src/assistant/command.mjs`), out = [];
for (const argv of runs) { let text = ""; try { const code = await run(argv, { out: (s) => { text += s; } }, { env, clock: () => now }); out.push({ code, text }); } catch (e) { out.push({ error: e.code, kind: e.kind }); } }
process.stdout.write(JSON.stringify(out));"""
    commit = fact_repo(repo, ODD)[2]
    home = home_of(repo, commit)
    env = {"DSI_HOME": str(home), "DSI_WEBSITE_REPO": str(repo.dir)}
    base = ["--repo", PRODUCT, "--revision", commit, "--release", "none"]
    questions = ["What calls readEntry?", "Show the cache ttl seconds", "Is it live?", "Do the code and the docs disagree about TTL_S?", "Best bread recipe", "When did src/cache.js change?", " "]
    runs = [[*base, *more, q] for q in questions for more in ([], ["--routed"], ["--path", "docs/"], ["--path", "src/", "--path", "docs/", "--proposal", f"{commit}~2"])]
    runs += [
        [], ["q"], base, [*base, "a", "b"], [*base, "--tokens", "5", "q"], [*base, "--routed", "--path", "src/", "q"], [*base, "--routed", "--tokens", "0", "q"],
        [*base, "--routed", "--tokens", "2", "Show the cache ttl seconds"], [*base, "--routed", "--seconds", "x", "q"], [*base, "--knowledge", "/none", "--path", "src/", "q"],
        [*base[:-1], f"1:{'0' * 64}", "q"], [*base[:-1], f"1:{'0' * 64}", "--knowledge", "/none", "q"], [*base, "--backend", "/none", "q"],
        [*base, "--routed", "--backends", "/none", "q"], [*base, "--routed", "--specialist", "nobody", "q"], [*base, "--routed", "--classification", "nobody", "q"],
        [*base, "--exclusion", "/none", "q"], [*base, "--as-of", "2025-01-01T00:00:00Z", "What calls readEntry?"], ["--website", "", *base, "q"],
        ["--revision", commit[:12], "--release", "none", "q"], ["--revision", commit, "--release", "", "q"], [*base, "--repo", "a/b", "q"], [*base, "--repo", "../x", "q"],
    ]
    for argv, want in zip(runs, node(script, {"env": env, "now": NOW_MS, "runs": runs}), strict=True):
        out: list[str] = []
        try:
            got: Json = {"code": run(command(argv, SimpleNamespace(out=out.append), env=env, clock=lambda: NOW_MS)), "text": "".join(out)}
        except DsiError as e:
            got = {"error": e.code, "kind": e.kind}
        assert got == want, argv
