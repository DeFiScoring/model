"""Known answers of the legacy reference, committed so that every run checks them, also without the reference."""

from __future__ import annotations

import base64
import json
import random
from pathlib import Path
from typing import Any

from knowledge.release_scenarios import by_legacy, by_port, files_of, job, random_scenario
from knowledge.test_corpus import MEMBERS as LEAKED
from knowledge.test_corpus import SECRET
from knowledge.test_prepare_parity import _SCAN, authority_admissions, open_log
from legacy import needs_legacy

from dsi_intelligence.core.canonical import digest, sha256
from dsi_intelligence.knowledge.release.corpus import corpus_manifest, corpus_report, exclusion_from
from dsi_intelligence.knowledge.release.gate import unproven_admissions

FILE = Path(__file__).parent / "fixtures" / "release.v1.json"
SEEDS = (11, 12, 13)


def _facts(run: dict[str, Any], base: Path) -> dict[str, Any]:
    files = files_of(base)
    first = next(k for k in files if k.endswith("envelope.json"))
    return {
        "records": [digest(r) for r in run["records"]], "answers": [digest(x) for x in run["out"]], "files": {k: sha256(v) for k, v in files.items()},
        "envelope": files[first].decode(),
    }


def _log_files(base: Path) -> dict[str, str]:
    """The admission log and its watermark as the legacy wrote them."""
    found = [f for d in ("research/admissions", "watermarks") for f in sorted((base / d).rglob("*"))]
    return {str(f.relative_to(base)): base64.b64encode(f.read_bytes()).decode() for f in found if f.is_file() and f.suffix != ".lockdb"}


def made_by_legacy(tmp_path: Path) -> dict[str, Any]:
    from knowledge.knowledge_support import USE, Channel, node

    scenarios = [random_scenario(random.Random(s)) for s in SEEDS]
    runs = by_legacy([job(tmp_path / f"s{i}", s, s["steps"]) for i, s in enumerate(scenarios)])
    admitted = authority_admissions(tmp_path / "log")
    view = Channel(tmp_path / "scan").ready(LEAKED)[0].view(**USE)
    scanned = node(_SCAN, {"view": view, "chunks": [], "secret": SECRET})
    return {
        "note": "Synthetic. Written by the JavaScript reference with a key that is derived from a fixed text.",
        "histories": [{"scenario": s, **_facts(r, tmp_path / f"s{i}")} for i, (s, r) in enumerate(zip(scenarios, runs, strict=True))],
        "log": {"files": _log_files(tmp_path / "log"), "entries": digest(admitted["entries"]), "requests": sorted(admitted["requests"])},
        "corpus": {
            "scan": scanned["scan"], "parameters": scanned["parameters"], "manifest": scanned["manifest"]["digest"], "report": scanned["report"],
            "list": scanned["list"], "exclusion": scanned["digest"],
        },
    }


def test_the_histories_give_the_committed_bytes(tmp_path: Path) -> None:
    for i, want in enumerate(json.loads(FILE.read_text("utf-8"))["histories"]):
        run = by_port(job(tmp_path / f"s{i}", want["scenario"], want["scenario"]["steps"]))
        assert _facts(run, tmp_path / f"s{i}") == {k: v for k, v in want.items() if k != "scenario"}


def test_a_log_that_the_legacy_wrote_opens_and_asks_the_ledger_the_same(tmp_path: Path) -> None:
    want = json.loads(FILE.read_text("utf-8"))["log"]
    for name, data in want["files"].items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(base64.b64decode(data))
    log, asked = open_log(tmp_path), []
    assert digest(log.entries()) == want["entries"]
    assert unproven_admissions(log.records(), standing=lambda r: asked.append(digest(r)), admission_of=log.port()) == []
    assert sorted(asked) == want["requests"]


def test_a_real_scan_gives_the_committed_report_and_exclusion(tmp_path: Path) -> None:
    from knowledge.knowledge_support import USE, Channel

    want = json.loads(FILE.read_text("utf-8"))["corpus"]
    m = corpus_manifest(view=Channel(tmp_path).ready(LEAKED)[0].view(**USE))
    assert m["digest"] == want["manifest"]
    report = corpus_report(want["scan"], m, parameters=want["parameters"], case_ids=["case.one"])
    out = exclusion_from(report, m, version="after", previous={"version": "b", "ids": ["old"], "digests": [], "families": []})
    assert report == want["report"] and out["list"] == want["list"] and out["port"].digest == want["exclusion"]


@needs_legacy
def test_the_committed_answers_are_those_of_the_legacy(tmp_path: Path) -> None:
    now, committed = made_by_legacy(tmp_path), json.loads(FILE.read_text("utf-8"))
    # The authority makes new test keys in every run, and a decision names them. The questions to the ledger stay the same.
    assert now.pop("log")["requests"] == committed.pop("log")["requests"]
    assert now == committed
