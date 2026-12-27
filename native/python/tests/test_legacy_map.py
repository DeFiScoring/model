"""Every legacy file and test of issues 117 to 119 has a named Python counterpart that exists, or a written reason."""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest
from legacy import ROOT, needs_legacy

HERE = Path(__file__).parent
REPO = HERE.parents[2]
ISSUES = (117, 118, 119)
REASON = re.compile(r"not ported: \S.{20,}")
MAPS = {f.parent.name: json.loads(f.read_text("utf-8")) for f in sorted(HERE.glob("*/legacy_map.json"))}
# The foundation: these files serve every area.
CORE = {"src/intake/kit.mjs": "core/kit.py", "src/intake/lock.mjs": "core/lock.py", "src/memory/journal.mjs": "core/journal.py"}


def inventory() -> set[str]:
    d = json.loads((REPO / "migration/legacy-inventory.v1.json").read_text("utf-8"))
    at = {name: i for i, name in enumerate(d["columns"])}
    found = {r[at["path"]] for r in d["files"] if r[at["migration_issue"]] in ISSUES}
    return found | {c["path"] for c in d["pending_candidates"] if c["issue"] in ISSUES}


def merged(kind: str) -> dict[str, object]:
    out: dict[str, object] = {}
    for m in MAPS.values():
        for k, v in m[kind].items():
            assert k not in out, f"{k} is mapped twice"
            out[k] = v
    return out


def functions(file: Path) -> set[str]:
    return {n.name for n in ast.walk(ast.parse(file.read_text("utf-8"))) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)}


def test_every_source_file_of_the_inventory_is_mapped_to_a_file_that_exists() -> None:
    sources = merged("sources")
    want = {p for p in inventory() if not p.startswith("test/")} - set(CORE)
    assert sorted(want - set(sources)) == []
    for legacy, target in sources.items():
        if isinstance(target, str):
            assert REASON.fullmatch(target), legacy
            continue
        assert target and all((HERE.parent / t).is_file() for t in target), (legacy, target)
    assert all((HERE.parent / "dsi_intelligence" / t).is_file() for t in CORE.values())


def test_every_mapped_test_exists() -> None:
    known: dict[str, set[str]] = {}
    for file, titles in merged("tests").items():
        assert isinstance(titles, dict) and titles, file
        for title, target in titles.items():
            if isinstance(target, str):
                assert REASON.fullmatch(target), (file, title)
                continue
            assert target, (file, title)
            for t in target:
                path, _, name = t.partition("::")
                assert name.split("[")[0] in known.setdefault(path, functions(HERE.parent / path)), t


@needs_legacy
def test_every_test_title_of_the_legacy_reference_is_mapped() -> None:
    """Titles come from the real test files. A title that is built at run time is mapped with its source text."""
    tests, missing = merged("tests"), []
    for folder in ("catalog", "intake", "knowledge", "domain/protocols", "retrieval", "memory", "research", "inference", "routing", "assistant", "telemetry"):
        files = sorted((Path(str(ROOT)) / "test" / folder).glob("*.test.mjs"))
        assert files, folder
        for f in files:
            name = f"test/{folder}/{f.name}"
            titles = re.findall(r"""^\s*(?:await )?(?:test|it)\((["'`])((?:\\.|(?!\1).)*)\1""", f.read_text("utf-8"), re.M)
            given = tests.get(name, {})
            missing += [(name, t) for _, t in titles if re.sub(r"\\(.)", r"\1", t) not in given and t not in given]
    assert missing == []


@pytest.mark.parametrize("package", ["dsi_intelligence"])
def test_the_runtime_never_imports_the_evaluators(package: str) -> None:
    for f in (HERE.parent / package).rglob("*.py"):
        for node in ast.walk(ast.parse(f.read_text("utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) else []
            assert not any(n.split(".")[0] == "eval" or ".eval" in n for n in names), f


def test_the_parity_claims_name_the_files_of_the_maps() -> None:
    """migration/ledger.py checks the claims themselves. This only keeps the two lists together."""
    claims = [c for i in ISSUES for c in json.loads((REPO / f"migration/parity/{i}.json").read_text("utf-8"))["claims"]]
    claimed = [f for c in claims for f in c["legacy"]]
    mapped = {f for f in (*merged("sources"), *merged("tests")) if f.endswith(".mjs")} | set(CORE)
    assert len(claimed) == len(set(claimed)) and mapped <= set(claimed)
    # Helpers of the legacy tests are claimed too, and they need no map.
    assert all(f.startswith("test/") and not f.endswith(".test.mjs") for f in set(claimed) - mapped)
    assert [f for c in claims if c["state"] == "retired" for f in c["legacy"]] == [f for f, t in merged("sources").items() if isinstance(t, str)]
