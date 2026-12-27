"""Known answers of the JavaScript reference. They need no Node, so every run checks the bytes of a stored memory.

fixtures/memory.v1.json: {ops, answers, files}. The answers and files came out of the reference for exactly these operations.
"""

from __future__ import annotations

import json
from pathlib import Path

from legacy import needs_legacy
from memory.legacy_memory import in_legacy, in_python, stored

KNOWN = json.loads((Path(__file__).parent / "fixtures" / "memory.v1.json").read_text("utf-8"))
READS = ("lookup", "entries", "attempts", "advice", "checkPlan")


def test_the_port_gives_the_recorded_answers_and_writes_the_recorded_bytes(tmp_path: Path) -> None:
    for op, got, want in zip(KNOWN["ops"], in_python(tmp_path, KNOWN["ops"]), KNOWN["answers"], strict=True):
        assert got == want, op
    assert {n: b.decode() for n, b in stored(tmp_path).items()} == KNOWN["files"]


def test_the_port_opens_a_store_that_the_reference_wrote(tmp_path: Path) -> None:
    for name, text in KNOWN["files"].items():
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_bytes(text.encode())
    last = [i for i, op in enumerate(KNOWN["ops"]) if op[0] in READS][-len(READS):]
    # What was asked after the last change has the same answer when only the files are left.
    settings = {op[0]: op for op in KNOWN["ops"] if op[0] in ("state", "exclusion")}
    got = in_python(tmp_path, [*settings.values(), *(KNOWN["ops"][i] for i in last)])
    assert got[len(settings):] == [KNOWN["answers"][i] for i in last]


@needs_legacy
def test_the_recorded_answers_are_those_of_the_reference(tmp_path: Path) -> None:
    assert in_legacy(tmp_path, KNOWN["ops"]) == KNOWN["answers"]
    assert {n: b.decode() for n, b in stored(tmp_path).items()} == KNOWN["files"]
