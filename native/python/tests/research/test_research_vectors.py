"""Known answers of the JavaScript reference. They need no Node, so every run checks digests, refusals and stored bytes.

fixtures/research.v1.json: {ops, answers, files}. The answers and files came out of the reference for exactly these calls.
A long answer is recorded as its digest.
"""

from __future__ import annotations

import json
from pathlib import Path

from legacy import needs_legacy
from research.legacy_research import in_legacy, in_python
from research.maintenance_support import tree

from dsi_intelligence.core.canonical import digest

SHORT = ("submit", "close", "withdrawn", "list", "gone", "served")
KNOWN = json.loads((Path(__file__).parent / "fixtures" / "research.v1.json").read_text("utf-8"))


def files(base: Path) -> dict[str, str]:
    kept = {k: v for k, v in (tree(base) or {}).items() if k.endswith((".json", ".jsonl"))}
    return {k: v.decode() for k, v in kept.items() if v is not None}


def test_the_port_gives_the_recorded_answers_and_writes_the_recorded_queue(tmp_path) -> None:
    for op, got, want in zip(KNOWN["ops"], in_python(tmp_path, KNOWN["ops"]), KNOWN["answers"], strict=True):
        assert got == want if op[0] in SHORT else digest(got) == want, op
    assert files(tmp_path) == KNOWN["files"]


def test_the_port_opens_a_queue_that_the_reference_wrote(tmp_path) -> None:
    for name, text in KNOWN["files"].items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(text.encode())
    i = max(i for i, op in enumerate(KNOWN["ops"]) if op[0] == "list")
    told = {op[0]: op for op in KNOWN["ops"] if op[0] in ("gone", "served")}
    assert in_python(tmp_path, [*told.values(), KNOWN["ops"][i]])[-1] == KNOWN["answers"][i]


@needs_legacy
def test_the_recorded_answers_are_those_of_the_reference(tmp_path) -> None:
    got = in_legacy(tmp_path, KNOWN["ops"])
    assert [g if op[0] in SHORT else digest(g) for op, g in zip(KNOWN["ops"], got, strict=True)] == KNOWN["answers"]
    assert files(tmp_path) == KNOWN["files"]
