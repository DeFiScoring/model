from __future__ import annotations

import json
from pathlib import Path

import pytest
from retrieval.retrieval_support import NONE, ids, run

from dsi_intelligence.core.canonical import digest, sha256
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.kit import evaluation_path
from dsi_intelligence.retrieval.code_pool import CodePool, code_pool
from dsi_intelligence.retrieval.retriever import create_retriever

REV = "a" * 40
FILE = '// Größe: umlauts move bytes.\nimport x from "x";\n\n/** Multiplies safely. */\nexport function mulDiv(a, b) {\n  function inner() { return a; }\n  return inner() * b;\n}\n\nexport const LIMIT = 5;\n'
FN = FILE[FILE.index("function mulDiv") : FILE.index("}\n\nexport") + 1]
Names = dict[str, list[tuple[str, str]]]


def index_of(files: dict[str, str], names: Names | None = None) -> dict:
    symbols = []
    for path, found in (names or {}).items():
        for name, text in found:
            start = files[path].encode().index(text.encode())
            symbols.append({"path": path, "name": name, "kind": "function", "exported": True, "span": {"start": start, "end": start + len(text.encode())}})
    listed = {p: {"blob": sha256(t)[:40], "bytes": len(t.encode())} for p, t in files.items()}
    return {"schema": "dsi.code-index.v1", "repo": "example/synthetic", "commit": REV, "files": listed, "symbols": symbols}


def make(files: dict[str, str], names: Names | None = None, **o) -> CodePool:
    return code_pool(index=index_of(files, names), read=lambda paths: {p: files[p].encode() for p in paths}, **o)


def test_passages_follow_outer_definitions_and_citations_match_bytes_and_lines() -> None:
    c = make({"src/a.mjs": FILE}, {"src/a.mjs": [("mulDiv", FN), ("inner", "function inner() { return a; }"), ("LIMIT", "LIMIT = 5")]}).chunks()
    assert len(c) == 2 and c[0]["title"].endswith("mulDiv inner") and c[0]["symbols"] == ["mulDiv", "inner"]
    for x in c:
        at = x["citation"]
        b = FILE.encode()[at["start_byte"] : at["end_byte"]]
        assert b.decode() == x["text"] and sha256(b) == at["span_sha256"]
        assert "\n".join(FILE.split("\n")[at["start_line"] - 1 : at["end_line"]]) + "\n" == x["text"]
    assert "".join(x["text"] for x in c) == FILE


def test_a_long_file_is_split_at_lines_and_nothing_is_lost() -> None:
    text = "\n".join(f"line {i} é" for i in range(500))
    c = make({"a.md": text}, max_bytes=300).chunks()
    assert len(c) > 10 and all(len(x["text"].encode()) <= 300 for x in c)
    assert "".join(x["text"] for x in c) == text


def test_binary_files_and_secret_like_passages_are_left_out_with_a_reason() -> None:
    p = make({"a.bin": "a\0b", "k.mjs": f'const k = "{"AKIA"}{"B" * 16}";\n'})
    assert p.chunks() == [] and [s["reason"] for s in p.skipped] == ["not_text", "secret_like_value"]
    index = index_of({"b.bin": "abc"})
    assert code_pool(index=index, read=lambda _: {"b.bin": b"a\xffb"}).skipped == [{"path": "b.bin", "reason": "not_text"}]


def refusal(**o) -> tuple[str, str]:
    with pytest.raises(DsiError) as e:
        code_pool(**o)
    return e.value.kind, e.value.code


def test_bytes_that_do_not_belong_to_the_index_are_refused() -> None:
    index = index_of({"a.mjs": "one\n"})
    assert refusal(index=index, read=lambda _: {"a.mjs": b"other\n"}) == ("drift", "code_blob_changed")
    assert refusal(index=index, read=lambda _: {}) == ("drift", "code_blob_missing")
    for bad in ({"schema": "x"}, None, {**index, "commit": "A" * 40}, {**index, "commit": REV + "\n"}):
        assert refusal(index=bad, read=lambda _: {}) == ("usage", "code_index_malformed")
    # A symbol that ends after the file belongs to other bytes, and a citation with a malformed name never leaves.
    late = {**index, "symbols": [{"path": "a.mjs", "name": "x", "span": {"start": 0, "end": 5}}]}
    assert refusal(index=late, read=lambda _: {"a.mjs": b"one\n"}) == ("drift", "code_blob_changed")
    assert refusal(index={**index, "repo": "not a repo"}, read=lambda _: {"a.mjs": b"one\n"}) == ("usage", "invalid_citation")


def test_the_retriever_finds_an_indexed_function_resolves_it_and_leaves_out_evaluation_files() -> None:
    r = create_retriever(code=make({"src/a.mjs": FILE, "x/heldout/a.mjs": FILE}, {"src/a.mjs": [("mulDiv", FN)]}), exclusion=NONE)
    x = run(r.search(query="mulDiv", revision=REV, as_of="2026-01-01T00:00:00Z"))
    assert x["status"] == "ok" and ids(x) and all(p["source"]["path"] == "src/a.mjs" for p in x["passages"])
    assert r.resolve(x["passages"][0]["source"])["ok"] is True
    assert any(e["reason"] == "evaluation_material" for e in x["excluded"])


def test_both_evaluation_directories_of_this_repository_are_evaluation_material() -> None:
    for p in ("evaluation/protocol/x.json", "test/evaluation/a.test.mjs", "evaluation/protocol/eval-answers/a.json", "Evaluation/protocol/x.md", "Test/Evaluation/case.md",
              "Tools/Intel/bench/a.json", "pkg/evaluation/a.md", "holdouts/a.md", "a/evals/b.md", "evaluations/a.md", "a/held_out/b.md", "docs/evaluation/blind/a.md"):
        assert evaluation_path(p) is True, p
    for p in ("src/evaluation.mjs", "docs/evaluation/readme.md", "src/validation/a.mjs"):
        assert evaluation_path(p) is False, p


def test_the_shared_list_of_evaluation_paths_holds() -> None:
    cases = json.loads((Path(__file__).resolve().parents[1] / "fixtures" / "evaluation-paths.v1.json").read_text())
    assert [p for p in cases["held"] if not evaluation_path(p)] == [] and [p for p in cases["open"] if evaluation_path(p)] == []
    assert len(cases["held"]) >= 94 and len(cases["open"]) >= 28


def test_folders_and_files_with_evaluation_sets_are_evaluation_material() -> None:
    for p in ("evaluation-set/a.md", "x/evaluation-data/a.md", "eval_sets/a.json", "x/Eval-Datasets/a.md", "evals-cases/a.md", "evaluation_tasks.jsonl", "x/eval-set.csv"):
        assert evaluation_path(p) is True, p
    for p in ("src/evaluation_settings/a.mjs", "src/eval-set.mjs", "src/medieval-data/a.md", "src/evaluation-dataset-view/a.mjs"):
        assert evaluation_path(p) is False, p


def test_only_included_files_are_read_and_the_digest_is_that_of_the_index() -> None:
    files, read = {"a.mjs": "one\n", "b.mjs": "two\n"}, []
    p = code_pool(index=index_of(files), read=lambda ps: read.extend(ps) or {x: files[x].encode() for x in ps}, include=lambda path, file: path == "b.mjs" and file["bytes"] == 4)
    assert read == ["b.mjs"] and [c["text"] for c in p.chunks()] == ["two\n"] and p.revision == REV
    assert p.index_digest == digest(index_of(files))
