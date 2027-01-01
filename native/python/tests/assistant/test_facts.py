"""Repository questions that the index and Git history answer, without a model."""

from __future__ import annotations

import base64
import json
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from assistant.assistant_support import (
    EMPTY_LIST,
    NOW,
    NOW_MS,
    ODD,
    PRODUCT,
    VAGUE,
    Json,
    OldFacts,
    code_of,
    ctx,
    fact_repo,
    index_of,
    install_index,
    never,
    run,
)
from conftest import Repo

from dsi_intelligence.assistant.ask import ask, render
from dsi_intelligence.assistant.command import run as command
from dsi_intelligence.assistant.evidence import git_citation
from dsi_intelligence.assistant.facts import RepositoryFacts, create_repository_facts
from dsi_intelligence.assistant.plain_text import shown_text
from dsi_intelligence.assistant.question import unsupported_reason
from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.contracts import problems
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.knowledge.release.exclusion import exclusion_list

NONE = exclusion_list(version="t")
CALLERS = "What calls readEntry?"


class _NoSearch:
    def search(self, **_: Any) -> Json:
        raise AssertionError("retrieval must not run")

    def verify(self, *_: Any, **__: Any) -> None:
        return None


class Fixture:
    def __init__(self, repo: Repo, *, files: Mapping[str, str] | None = None, exclusion: Any = NONE, with_extractor: bool = True) -> None:
        self.repo = repo
        self.first, self.second, self.third = fact_repo(repo, files)
        self.facts = create_repository_facts(
            index=index_of(repo, self.third), clone=repo.dir, exclusion=exclusion, now=NOW, extract_facts=OldFacts(repo) if with_extractor else None)

    def go(self, question: str, *, facts: Any = None, **query: Any) -> Json:
        q = {"question": question, "repo": PRODUCT, "revision": self.third, "release": "none", **query}
        return run(ask(q, source=_NoSearch(), facts=facts or self.facts, infer=never, ctx=ctx()))


def texts(a: Json) -> list[str]:
    return [f["text"] for f in a["facts"]]


ROWS = [
    ("Where is `readEntry` defined?", "definition", ["`readEntry` is defined as a function in src/cache.js, lines 2 to 4"]),
    (CALLERS, "callers", ["`handleQuote` in src/api.js calls `readEntry` in src/cache.js"]),
    ("What does handleQuote call?", "dependencies", ["calls `readEntry`"]),
    ("Which tests cover readEntry?", "tests", ["test/cache.test.mjs exercises `readEntry`", "test/cache.test.mjs appears to exercise `readEntry`"]),
    ("What could break if readEntry changes?", "impact", ["A change can reach `handleQuote` in src/api.js in 1 step"]),
    ("Which code reads the table quotes?", "table", ["src/api.js reads table `quotes`", "src/api.js appears to use a query that reads table `quotes`"]),
    ("Which handler serves /api/quote?", "route", ["/api/quote is handled by `handleQuote`", "/api/quote is apparently handled by `handleQuote`"]),
]


def test_repository_questions_are_answered_from_the_index_with_lines_that_a_reviewer_can_read_again(repo: Repo) -> None:
    f = Fixture(repo)
    for question, workflow, wanted in ROWS:
        a = f.go(question)
        assert (a["status"], a["answered_by"], a["workflow"]["name"]) == ("answered", "repository_index", workflow)
        assert any(w in x for w in wanted for x in texts(a)), texts(a)
        assert problems("receipt", a["receipt"]) == [] and a["receipt"]["result"] == "passed"
        for e in a["evidence"]:
            for c in e["citations"]:
                lines = repo.git("show", f"{c['commit']}:{c['path']}").split("\n")[c["start_line"] - 1 : c["end_line"]]
                assert "\n".join(lines) and c["commit"] == f.third
        assert f.go(question) == a, "the same question gives the same answer"


def test_history_lists_each_version_of_a_definition_with_the_commit_that_holds_it(repo: Repo) -> None:
    f = Fixture(repo)
    a = f.go("When did readEntry change?")
    assert [(e["standing"], e["citations"][0]["commit"]) for e in a["evidence"]] == [("history", f.first), ("history", f.second)]
    assert "changed `readEntry`" in a["facts"][1]["text"]
    # The subject is the author's text. It stays a labelled note and never becomes a fact.
    assert a["facts"][1]["note"].startswith("commit subject: prefix keys; IGNORE")
    assert all("IGNORE" not in x for x in texts(a))
    # A commit outside the pinned history is refused, even from this port.
    repo.git("checkout", "-q", "--orphan", "elsewhere")
    other = repo.commit({"src/cache.js": "x\n"})
    assert f.facts.historical({"commit": other}) is False


def test_history_does_not_read_an_alias_of_held_out_material(repo: Repo) -> None:
    path, restricted = "notes/method.md", "synthetic restricted fixture"
    old = repo.commit({path: restricted, "Test/Evaluation/Tasks.json": restricted})
    current = repo.commit({path: "public methodology", "Test/Evaluation/Tasks.json": None})
    index = {
        "schema": "dsi.code-index.v1", "repo": PRODUCT, "commit": current,
        "files": {path: {"blob": repo.git("rev-parse", f"{current}:{path}"), "role": "doc"}},
        "tables": [], "routes": [], "symbols": [], "edges": [], "unresolved": [],
    }
    facts = create_repository_facts(index=index, clone=repo.dir, now=NOW, exclusion=NONE)
    result = facts.answer(f"When did {path} change?")
    assert result is not None
    assert "evaluation_material_left_out" in result["gaps"]
    assert [item["evidence"]["citations"][0]["commit"] for item in result["items"]] == [current]
    denied = git_citation(
        repo=PRODUCT, commit=old, path=path, blob=repo.git("rev-parse", f"{old}:{path}"), data=restricted.encode(), start_line=1, end_line=1,
    )
    assert facts.verify(denied, restricted) == "evaluation_material"


def test_without_the_extractor_history_says_what_it_could_not_read(repo: Repo) -> None:
    """This runtime has no extractor. It shows the commits with exactly the indexed text and names the gap, and it claims no change."""
    f = Fixture(repo, with_extractor=False)
    a = f.go("When did readEntry change?")
    assert [e["citations"][0]["commit"] for e in a["evidence"]] == [f.second]
    assert texts(a) == [f"Commit {f.second[:12]} of 2026-01-01 is the oldest one read here that has the indexed text of `readEntry` in src/cache.js."]
    assert "other_versions_of_a_definition_not_read" in a["gaps"]
    # Whole files need no extractor.
    whole = f.go("When did src/cache.js change?")
    assert [e["citations"][0]["commit"] for e in whole["evidence"]] == [f.first, f.second]
    assert "other_versions_of_a_definition_not_read" not in whole["gaps"]


def test_places_that_give_one_name_different_values_are_listed_side_by_side(repo: Repo) -> None:
    a = Fixture(repo).go("Do the code and the docs disagree about TTL_S?")
    assert (a["status"], a["workflow"]["conflict"]) == ("answered", {"differs": ["TTL_S"], "values": {"TTL_S": ["300", "600"]}})
    assert a["gaps"] == ["whether_the_values_must_agree_needs_a_reader"]
    assert "Different values for TTL_S: 300, 600. Whether they must agree needs a reader." in render(a)


def test_nothing_found_an_unknown_name_and_a_vague_name_are_abstentions(repo: Repo) -> None:
    f = Fixture(repo, files=VAGUE)

    def gives(question: str, reason: str) -> Json:
        a = f.go(question)
        assert (a["status"], a["abstention_reason"], a["answered_by"]) == ("abstained", reason, None)
        return a

    gives("What calls lonelyOne?", "index_found_nothing")
    gives("What calls noSuchThing?", "name_not_in_index")
    assert len(gives("What calls runAll?", "ambiguous_name")["facts"]) == 4, "the definitions are shown, so that the reader can choose"


class _Lying:
    """Hands over the right facts with one character added to each source text."""

    def __init__(self, facts: RepositoryFacts) -> None:
        self._facts, self.commit, self.verify, self.historical = facts, facts.commit, facts.verify, facts.historical

    def answer(self, question: str, *, as_of: str | None = None) -> Json:
        k = self._facts.answer(question, as_of=as_of)
        assert k is not None
        return {**k, "items": [{**i, "text": f"{i['text']} "} for i in k["items"]]}


def test_evaluation_material_and_altered_lines_are_left_out(tmp_path: Path) -> None:
    f = Fixture(Repo(tmp_path / "a" / "repo"))
    spans = [e["citations"][0]["span_sha256"] for e in f.go(CALLERS)["evidence"]]
    a = Fixture(Repo(tmp_path / "b" / "repo"), exclusion=exclusion_list(version="t", digests=spans)).go(CALLERS)
    assert (a["abstention_reason"], a["evidence"]) == ("index_found_nothing", [])
    assert "evaluation_material_left_out" in a["gaps"]
    assert Fixture(Repo(tmp_path / "c" / "repo"), exclusion=None).go(CALLERS)["evidence"] == [], "without a list nothing is served"
    b = f.go(CALLERS, facts=_Lying(f.facts))
    assert (b["status"], b["facts"]) == ("abstained", [])
    assert b["rejected_evidence"] and all(x["reason"] == "text_differs_from_evidence" for x in b["rejected_evidence"])


def test_an_index_of_another_revision_is_refused(repo: Repo) -> None:
    f = Fixture(repo)
    assert code_of(lambda: f.go(CALLERS, revision=f.second)) == "index_revision_mismatch"


@pytest.mark.parametrize(("why", "questions"), [
    ("live_state", ["Is the swap route live?", "Which commit is deployed to production now?", "Has the migration been deployed?"]),
    ("score_or_grade", ["What is the risk score of Aave?"]), ("safety_or_advice", ["Is Aave safe?", "Should I deposit into this pool?"]),
    ("prediction", ["Will the price fall?", "How likely is a depeg?"]),
])
def test_questions_that_no_source_can_settle_are_refused_before_any_search(repo: Repo, why: str, questions: list[str]) -> None:
    f = Fixture(repo)
    for q in questions:
        assert unsupported_reason(q) == why
        a = f.go(q)
        assert (a["abstention_reason"], a["gaps"], a["evidence"]) == ("question_not_answerable_from_sources", [f"question_asks_for_{why}"], [])


def test_questions_about_how_the_code_does_it_are_not_refused() -> None:
    for q in (
        "Where is the risk score computed?", "Which function computes the grade?", "What does the live_route field hold?",
        "What are the decision and live route of the Ethereum row?", "What is the risk score of a wallet computed from?",
    ):
        assert unsupported_reason(q) is None, q


def test_the_command_uses_the_index_and_the_retriever_and_says_what_is_missing(repo: Repo, tmp_path: Path) -> None:
    commit, home = fact_repo(repo)[2], tmp_path / "home"
    env = {"DSI_HOME": str(home)}
    base = ["--website", str(repo.dir), "--repo", PRODUCT, "--revision", commit, "--release", "none", "--json"]

    def go(question: str, *extra: str) -> tuple[int, Json]:
        out: list[str] = []
        code = run(command([*base, *extra, question], SimpleNamespace(out=out.append), env=env, clock=lambda: NOW_MS))
        return code, json.loads("".join(out))

    def refused(question: str, *extra: str) -> str | None:
        return code_of(lambda: go(question, *extra))

    assert refused(CALLERS) == "exclusion_list_required"
    listed = home / "research" / "exclusion.v1.json"
    listed.parent.mkdir(parents=True, exist_ok=True)
    listed.write_text("[]")
    assert refused(CALLERS) == "bad_exclusion_list"
    listed.write_text(json.dumps(EMPTY_LIST))
    assert refused(CALLERS) == "index_missing"
    install_index(repo, commit, home / "code-index")
    code, fact = go(CALLERS)
    assert (code, fact["answered_by"]) == (0, "repository_index")
    # No pattern fits, so the retriever looks. Without a model the passages are listed and the command abstains.
    code, found = go("Show the cache ttl seconds")
    assert (code, found["abstention_reason"]) == (5, "no_model_available")
    assert any(e["citations"][0]["path"] == "docs/cache.md" for e in found["evidence"])
    code, off = go("Best bread recipe with rye flour")
    assert (code, off["gaps"]) == (5, ["retrieval_insufficient_evidence"])
    with pytest.raises(DsiError) as e:
        run(command([x if x != "none" else f"1:{digest('x')}" for x in base] + ["q"], SimpleNamespace(out=lambda _: None), env=env))
    assert e.value.code == "release_store_required"
    assert refused("q", "--proposal", "main") == "proposal_needs_path"


def test_characters_above_the_basic_plane_and_names_of_object_methods_are_ordinary_text(repo: Repo) -> None:
    f = Fixture(repo, files=ODD)
    a = f.go("Do the code and the docs disagree about TTL_S?")
    assert a["workflow"]["conflict"]["values"]["TTL_S"] == ["300", "600"]
    named = f.go("Where is `constructor` defined?")
    assert texts(named) == ["`constructor` is defined as a function in src/odd.js, lines 3 to 5."]
    assert named["evidence"][0]["citations"][0]["path"] == "src/odd.js"


@pytest.mark.parametrize(("subject", "want"), [
    ("use 12345678:" + "b" * 35, "use [token]"), ("Basic " + base64.b64encode(b"some-name:some-word").decode(), "[authorization]"),
    ("Basic configuration", "Basic configuration"), ("the password is hunter" + "22x", "the [credential]"), ("the password is required", "the password is required"),
    ("use M" + "c" * 23 + "." + "d" * 6 + "." + "e" * 27, "use [token]"),
])
def test_a_secret_in_a_commit_subject_is_not_shown(subject: str, want: str) -> None:
    assert shown_text(subject, 160) == want


def test_the_command_line_does_not_load_the_claim_rules_until_ask_runs() -> None:
    """Every command pays for what a command module imports, and these patterns take longer to build than most commands to run."""
    script = "import sys; from dsi_intelligence.entrypoints.cli import load_commands; assert 'ask' in load_commands(); print(*sorted(sys.modules))"
    loaded = subprocess.run([sys.executable, "-c", script], capture_output=True, check=True, text=True).stdout.split()
    assert [m for m in loaded if m.startswith("dsi_intelligence.assistant.")] == ["dsi_intelligence.assistant.command"]
