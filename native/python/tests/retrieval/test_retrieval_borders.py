"""The runtime stays apart from the bench, the numbers keep their last digit, and known answers of the legacy reference hold without Node."""

from __future__ import annotations

import ast
import base64
import json
import random
import subprocess
import sys
from pathlib import Path

import pytest
from retrieval.retrieval_support import index_job, search_job

import dsi_intelligence
from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.retrieval.bench.corpus import CASES, document_of, load_cases
from dsi_intelligence.retrieval.code_pool import code_pool
from dsi_intelligence.retrieval.numbers import add_up, fixed, log
from dsi_intelligence.retrieval.rank import build_index, dot, unit

ROOT, FIXTURES = Path(dsi_intelligence.__file__).parent, Path(__file__).parent / "fixtures"
RUNTIME = """
import asyncio, sys
opened = []
sys.addaudithook(lambda event, args: opened.append(str(args[0])) if event == "open" else None)
from types import SimpleNamespace
from dsi_intelligence.core.canonical import sha256
from dsi_intelligence.entrypoints.cli import load_commands
from dsi_intelligence.knowledge.release.exclusion import exclusion_list
from dsi_intelligence.retrieval.retriever import create_retriever
assert "retrieval" in load_commands()
text = "The reserve factor is a share."
c = {"kind": "git", "repo": "example/synthetic", "commit": "a" * 40, "path": "src/a.mjs"}
code = SimpleNamespace(revision="a" * 40, chunks=lambda: [{"id": "x", "text": text, "digest": sha256(text), "citation": c}])
r = asyncio.run(create_retriever(code=code, exclusion=exclusion_list(version="x")).search(query="reserve factor", as_of="2026-01-01T00:00:00Z", revision="a" * 40))
assert r["status"] == "ok", r
bad = [f for f in opened if "/bench/" in f or "/tests/" in f] + [m for m in sys.modules if m.startswith("dsi_intelligence.retrieval.bench")]
print(bad)
"""


def test_a_search_and_the_start_of_every_command_read_no_file_of_the_bench() -> None:
    r = subprocess.run([sys.executable, "-c", RUNTIME], capture_output=True, text=True, check=False)
    assert (r.returncode, r.stdout, r.stderr) == (0, "[]\n", "")


def test_only_the_retrieval_command_imports_the_bench_and_the_cases_are_no_part_of_the_package() -> None:
    users = set()
    for f in ROOT.rglob("*.py"):
        for node in ast.walk(ast.parse(f.read_text("utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or "", *(a.name for a in node.names)] if isinstance(node, ast.ImportFrom) else []
            if any("bench" in n.split(".") for n in names):
                users.add(f.relative_to(ROOT).as_posix())
    assert users == {"retrieval/command.py"}
    cases = {f.name for f in CASES.iterdir()}
    assert {"dev.v1.json", "independent.v1.json", "scenarios.v1.json"} <= cases and ROOT not in CASES.parents
    assert not cases & {f.name for f in ROOT.rglob("*.json")}


def test_an_installation_without_the_cases_says_so() -> None:
    with pytest.raises(DsiError) as e:
        load_cases("none.v1.json")
    assert (e.value.kind, e.value.code) == ("unavailable", "bench_cases_missing")


def test_an_installed_package_finds_the_cases_of_the_checkout_around_the_working_directory(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from dsi_intelligence.retrieval.bench import corpus

    monkeypatch.setattr(corpus, "CASES", tmp_path / "installed" / "fixtures")
    monkeypatch.chdir(ROOT / "retrieval")
    assert load_cases("dev.v1.json") == corpus.DEV
    monkeypatch.chdir(tmp_path)
    with pytest.raises(DsiError, match="bench_cases_missing"):
        load_cases("dev.v1.json")


def test_the_cases_are_those_of_the_legacy_bench() -> None:
    """The digest of each file as `retrieval bench`, `scenarios` and `independent` of the legacy reference print it."""
    known = json.loads((FIXTURES / "known_answers.v1.json").read_text("utf-8"))["datasets"]
    assert {n: digest(json.loads((CASES / n).read_text("utf-8"))) for n in known} == known


def test_known_answers_of_the_legacy_reference() -> None:
    known = json.loads((FIXTURES / "known_answers.v1.json").read_text("utf-8"))
    plain = lambda x: json.loads(json.dumps(x), parse_float=float)
    for case in known["index"]:
        assert plain(index_job(**case["job"])) == case["result"]
    for case in known["search"]:
        assert plain(search_job(**case["job"])) == case["result"]
    for case in known["pool"]:
        files = {p: base64.b64decode(b) for p, b in case["job"]["files"].items()}
        p = code_pool(index=case["job"]["index"], read=lambda paths, files=files: {f: files[f] for f in paths}, max_bytes=case["job"]["max_bytes"])
        assert {"chunks": p.chunks(), "skipped": p.skipped, "digest": p.index_digest, "revision": p.revision} == case["result"]
    assert {x: log(float(x)) for x in known["log"]} == known["log"]


def test_sums_and_rounding_follow_the_plain_rules() -> None:
    xs = [0.1] * 10
    assert add_up(xs) == dot(xs, [1.0] * 10) == 0.9999999999999999 != sum(xs)
    assert [fixed(x, 6) for x in (0.0078125, 0.0234375, -0.0078125, 1 / 3, 0)] == [0.007813, 0.023438, -0.007813, 0.333333, 0]
    assert unit([0.0, 0.0]) == [0.0, 0.0] and unit([3, 4]) == [0.6, 0.8]


def test_offsets_count_utf16_units() -> None:
    d = document_of({"id": "doc.x", "title": "x", "text": "a\U0001f600b"})
    assert d["citation"]["locator"] == {"start_char": 0, "end_char": 4}


def test_a_large_pool_is_indexed_and_asked_without_a_quadratic_step() -> None:
    """Four times the passages must not take ten times the work. Counted in lines run, because time on a shared machine is no measure."""
    r = random.Random(1)

    def steps(n: int) -> int:
        docs = [document_of({"id": f"d{i}", "title": "n", "text": " ".join(f"w{r.randrange(300)}" for _ in range(30))}) for i in range(n)]
        count = 0

        def trace(_frame: object, event: str, _arg: object) -> object:
            nonlocal count
            count += event == "line"
            return trace

        sys.settrace(trace)
        try:
            build_index(docs).lexical("w1 w2 w3")
        finally:
            sys.settrace(None)
        return count

    assert steps(400) < 8 * steps(100)
