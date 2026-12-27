"""Several processes write to one memory. One wins at a time, and nothing that was confirmed is lost."""

from __future__ import annotations

import json
import subprocess
import sys
from collections import Counter
from pathlib import Path

from legacy import ROOT, needs_legacy
from memory.memory_support import FP, attempt, ids, setup

from dsi_intelligence.core.journal import Journal

TESTS = Path(__file__).parents[1]
# A refusal because of the lock is no answer. The writer asks again, as a caller has to.
_PYTHON = """
import json, sys, time
from pathlib import Path
from memory.memory_support import attempt, setup
from dsi_intelligence.core.errors import DsiError
base, who, n = Path(sys.argv[1]), sys.argv[2], int(sys.argv[3])
m, busy = setup(base).m, 0
for i in range(n):
    for x in (attempt(f"attempt.{who}n{i}"), attempt(f"attempt.same{i}")):
        while True:
            try:
                print(json.dumps([x["id"], m.record_attempt(x)["status"]]))
                break
            except DsiError as e:
                if e.code != "store_locked": raise
                busy += 1
                time.sleep(0.001)
"""
_NODE = """
import { openMemory } from "ROOT/src/memory/store.mjs";
import { createImpactMap } from "ROOT/src/knowledge/release/impact.mjs";
import { exclusionList } from "ROOT/src/knowledge/release/exclusion.mjs";
const [base, who, n, sample] = process.argv.slice(1), a = JSON.parse(sample);
const m = openMemory({ attempts: `${base}/attempts`, verified: `${base}/verified`, watermarks: `${base}/marks`, impact: createImpactMap(),
  revocations: () => ({ sequence: 1, withdrawn: [] }), exclusion: exclusionList({ version: "none" }), now: () => Date.parse("2026-01-02T00:00:00Z") });
for (let i = 0; i < Number(n); i++) for (const id of [`attempt.${who}n${i}`, `attempt.same${i}`]) for (;;) {
  try { console.log(JSON.stringify([id, m.recordAttempt({ ...a, id }).status])); break; } catch (e) { if (e.code !== "store_locked") throw e; await new Promise((r) => setTimeout(r, 1)); }
}
"""


def compete(base: Path, commands: list[list[str]]) -> list[tuple[str, str]]:
    running = [subprocess.Popen(c, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=TESTS.parent) for c in commands]
    out = []
    for p in running:
        text, err = p.communicate(timeout=60)
        assert p.returncode == 0, err.decode()
        out += [tuple(json.loads(line)) for line in text.splitlines()]
    return out


def check(base: Path, writers: int, n: int, told: list[tuple[str, str]]) -> None:
    recorded = Counter(id for id, status in told if status == "recorded")
    assert len(told) == writers * n * 2 and set(recorded.values()) == {1}, "every entry is confirmed to exactly one writer"
    stored = [e["attempt"]["id"] for e in Journal(dir=base / "attempts", watermark=base / "marks" / "attempts.json").entries()]
    assert sorted(stored) == sorted(recorded) and len(stored) == (writers + 1) * n
    assert len(ids(setup(base).m.attempts(fingerprint=FP, as_of="2026-02-01T00:00:00Z"))) == len(stored)


def python(base: Path, who: str, n: int) -> list[str]:
    return [sys.executable, "-c", f"import sys; sys.path[:0] = [{str(TESTS)!r}]\n{_PYTHON}", str(base), who, str(n)]


def test_processes_that_write_at_once_lose_nothing(tmp_path: Path) -> None:
    check(tmp_path, 4, 10, compete(tmp_path, [python(tmp_path, f"w{i}", 10) for i in range(4)]))


@needs_legacy
def test_writers_of_both_implementations_share_one_store(tmp_path: Path) -> None:
    node = lambda who: ["node", "--no-warnings", "--input-type=module", "-e", _NODE.replace("ROOT", str(ROOT)), str(tmp_path), who, "10", json.dumps(attempt())]
    check(tmp_path, 4, 10, compete(tmp_path, [python(tmp_path, "p0", 10), node("n0"), python(tmp_path, "p1", 10), node("n1")]))
