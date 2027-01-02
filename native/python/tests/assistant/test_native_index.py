"""Reads a native index of Go, Python and Rust. The Go tests pin the exact bytes of the index fixture."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from assistant.assistant_support import NOW, ctx, never, run
from conftest import Repo

from dsi_intelligence.assistant.ask import ask
from dsi_intelligence.assistant.code_index import impact, load_index
from dsi_intelligence.assistant.evidence import citation_problem, git_citation
from dsi_intelligence.assistant.facts import create_repository_facts
from dsi_intelligence.core.canonical import sha256
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.git import read_blobs
from dsi_intelligence.knowledge.release.exclusion import exclusion_list
from dsi_intelligence.retrieval.code_pool import code_pool

RECORDED = Path(__file__).resolve().parents[3] / "go/internal/index/testdata/interop.v5.json"
NAME = "example/app"
GATE, RISK = "native/app/app/core/gate.py", "native/rust/crates/dsi-fin/src/risk.rs"
WORKER, WORKER_TEST = "queue/worker.go", "queue/demo_test.go"


class _NoSearch:
    def search(self, **_: Any) -> dict[str, Any]:
        raise AssertionError("retrieval must not run")

    def verify(self, *_: Any, **__: Any) -> None:
        return None


class Revisions:
    """Both recorded revisions in a real repository, each with its stored index."""

    def __init__(self, repo: Repo, dir: Path) -> None:
        self.repo, self.dir, self.commits = repo, dir, []
        for r in json.loads(RECORDED.read_text("utf-8"))["revisions"]:
            assert repo.commit(r["files"]) == r["commit"], "the fixture belongs to these files"
            self.commits.append(r["commit"])
            self.store({"index": r["index"], "facts": r["facts"], "digest": "", "facts_digest": ""})

    def store(self, built: dict[str, Any]) -> None:
        text = json.dumps(built).encode()
        file = self.dir / NAME.replace("/", "__") / f"{built['index']['commit']}.json"
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(sha256(text).encode() + b"\n" + text)

    def index(self, i: int) -> dict[str, Any]:
        return load_index(self.dir, NAME, self.commits[i], clone=self.repo.dir)["index"]

    def ask(self, i: int, question: str) -> dict[str, Any]:
        facts = create_repository_facts(index=self.index(i), clone=self.repo.dir, exclusion=exclusion_list(version="t"), now=NOW)
        q = {"question": question, "repo": NAME, "revision": self.commits[i], "release": "none"}
        a = run(ask(q, source=_NoSearch(), facts=facts, infer=never, ctx=ctx()))
        for e in a["evidence"]:
            for c in e["citations"]:
                data = read_blobs(self.repo.dir, [c["blob"]])[c["blob"]]
                snippet = data[c["start_byte"] : c["end_byte"]]
                assert c["commit"] == self.commits[i] and sha256(snippet) == c["span_sha256"]
                assert citation_problem(self.repo.dir, c, snippet.decode("utf-8")) is None
        return a


@pytest.fixture
def revisions(repo: Repo, tmp_path: Path) -> Revisions:
    return Revisions(repo, tmp_path / "code-index")


def texts(a: dict[str, Any]) -> str:
    return "\n".join(f["text"] for f in a["facts"])


def test_history_leaves_out_a_copy_held_only_in_the_cited_revision(repo: Repo) -> None:
    path = "src/worker.py"
    held = "evaluation/answers.py"
    first = repo.commit({path: "def worker(): return 'synthetic restricted fixture'\n", held: "def worker(): return 'synthetic restricted fixture'\n"})
    current = repo.commit({path: "def worker(): return 'public example'\n", held: None})
    blob = repo.git("rev-parse", f"{current}:{path}")
    index = {"schema": "dsi.code-index.v1", "repo": NAME, "commit": current, "files": {path: {"blob": blob, "language": "python"}},
             "symbols": [], "edges": [], "unresolved": [], "routes": [], "tables": []}
    facts = create_repository_facts(index=index, clone=repo.dir, exclusion=exclusion_list(version="fixture"), now=NOW)
    result = facts.answer(f"When did `{path}` change?")
    assert result and result["workflow"] == "history"
    assert {item["evidence"]["citations"][0]["commit"] for item in result["items"]} == {current}
    assert first not in repr(result) and "synthetic restricted fixture" not in repr(result)
    assert "evaluation_material_left_out" in result["gaps"]


def test_a_symlink_blob_is_not_a_source_citation(repo: Repo) -> None:
    repo.commit({"src/real.py": "pass\n"})
    (repo.dir / "src/link.py").symlink_to("real.py")
    commit = repo.commit({})
    target = b"real.py"
    citation = git_citation(repo=NAME, commit=commit, path="src/link.py", blob=repo.git("rev-parse", f"{commit}:src/link.py"), data=target,
                            start_line=1, end_line=1)
    assert citation_problem(repo.dir, citation, target.decode()) == "blob_not_at_path"


def test_a_python_definition_leads_to_its_tests(revisions: Revisions) -> None:
    where = revisions.ask(0, "Where is `open_gate` defined?")
    assert f"`open_gate` is defined as a function in {GATE}" in texts(where)
    tests = revisions.ask(0, "Which tests cover `open_gate`?")
    assert tests["workflow"]["name"] == "tests" and "native/app/tests/test_gate.py" in texts(tests)


def test_a_rust_finance_symbol_leads_to_its_callers_and_to_the_test_beside_it(revisions: Revisions) -> None:
    callers = texts(revisions.ask(0, "What calls `health`?"))
    assert "`main` in native/rust/crates/dsi-cli/src/start.rs" in callers and "`end_to_end`" in callers
    assert "`tests.is_healthy`" in texts(revisions.ask(0, "Which tests cover `health`?"))
    assert {n["node"]["path"] for n in impact(revisions.index(0), [f"{RISK}#health"])} >= {"native/rust/crates/dsi-cli/src/start.rs"}


def test_a_renamed_symbol_is_known_by_its_own_name_at_each_revision(revisions: Revisions) -> None:
    assert f"in {RISK}" in texts(revisions.ask(0, "Where is `health` defined?"))
    assert f"in {RISK}" in texts(revisions.ask(1, "Where is `healthy` defined?"))
    for i, name in ((0, "healthy"), (1, "health")):
        assert revisions.ask(i, f"Where is `{name}` defined?")["status"] == "abstained"
    # The callers use the old name, which is a new export of the renamed function.
    assert "`main` in native/rust/crates/dsi-cli/src/start.rs" in texts(revisions.ask(1, "What calls `healthy`?"))


def test_go_method_reaches_an_external_test_and_moves_to_its_pinned_path(revisions: Revisions) -> None:
    index = revisions.index(0)
    [symbol] = [s for s in index["symbols"] if s["path"] == WORKER and s["name"] == "Worker.Run"]
    data = read_blobs(revisions.repo.dir, [index["files"][WORKER]["blob"]])[index["files"][WORKER]["blob"]]
    start, end = symbol["span"]["start"], symbol["span"]["end"]
    assert b"Caf\xc3\xa9\r\n" in data and data[start:end] == b"func (*Worker) Run() { finish() }"
    assert WORKER in texts(revisions.ask(0, "Where is `Worker.Run` defined?"))
    ambiguous = revisions.ask(0, "Which tests cover `Worker.Run`?")
    assert ambiguous["status"] == "abstained" and "other/worker.go" in texts(ambiguous)
    tests = revisions.ask(0, f"Which tests cover Worker.Run in `{WORKER}`?")
    assert WORKER_TEST in texts(tests) and "TestWorker" in texts(tests)
    assert {node["node"]["path"] for node in impact(index, [f"{WORKER}#Worker.Run"])} >= {WORKER_TEST}
    assert WORKER not in revisions.index(1)["files"]
    assert "queue/renamed.go" in texts(revisions.ask(1, "Where is `Worker.Run` defined?"))
    assert revisions.ask(1, f"Where is `Worker.Run` defined in `{WORKER}`?")["status"] == "abstained"


def test_passages_of_python_and_rust_are_cut_at_definitions_and_hold_no_evaluation_content(revisions: Revisions) -> None:
    index = revisions.index(0)
    blobs = read_blobs(revisions.repo.dir, [f["blob"] for f in index["files"].values()])
    contents = {p: blobs[f["blob"]] for p, f in index["files"].items()}
    pool = code_pool(index=index, read=lambda paths: {p: contents[p] for p in paths}, max_bytes=200)
    chunks = pool.chunks()
    assert {"Gate", "open_gate"} <= {s for c in chunks if c["citation"]["path"] == GATE for s in c["symbols"]}
    assert "health" in {s for c in chunks if c["citation"]["path"] == RISK for s in c["symbols"]}
    assert "Worker.Run" in {s for c in chunks if c["citation"]["path"] == WORKER for s in c["symbols"]}
    assert not pool.skipped and all(
        "secret_case" not in c["text"] and "HeldOut" not in c["text"] and "/evals/" not in c["citation"]["path"] for c in chunks)
    for c in chunks:
        cited = c["citation"]
        assert sha256(contents[cited["path"]][cited["start_byte"] : cited["end_byte"]]) == cited["span_sha256"]


def test_an_index_of_the_version_before_is_refused(revisions: Revisions) -> None:
    index = revisions.index(0)
    index["extractor"]["version"] = "4"
    revisions.store({"index": index, "facts": {}, "digest": "", "facts_digest": ""})
    with pytest.raises(DsiError) as e:
        revisions.index(0)
    assert e.value.code == "index_not_reusable"
