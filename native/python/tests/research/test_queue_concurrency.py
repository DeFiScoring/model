"""Several processes use one queue. Each gap is stored once, one process closes it, and nothing that was confirmed is lost."""

from __future__ import annotations

import json
import subprocess
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from legacy import ROOT, needs_legacy
from research.research_support import ALL, AT, closing, queue

from dsi_intelligence.core.journal import Journal
from dsi_intelligence.research.gaps import find_gaps

TESTS = Path(__file__).parents[1]
# A refusal because of the lock is no answer. The process asks again, as a caller has to.
_PYTHON = """
import json, sys, time
sys.path[:0] = [sys.argv[1]]
from pathlib import Path
from research.research_support import queue
from dsi_intelligence.core.errors import DsiError
q, (own, shared, closing) = queue(Path(sys.argv[2])).q, json.loads(sys.argv[3])
def ask(name, call):
    while True:
        try:
            return print(json.dumps([name, call()]))
        except DsiError as e:
            if e.code != "store_locked":
                return print(json.dumps([name, e.code]))
            time.sleep(0.001)
# One gap in each call: a lock that is met after the first of two gaps would hide that the first one was added.
for g in [g for pair in zip(own, shared) for g in pair]:
    ask("submit", lambda: q.submit([g], at="2026-02-01T00:00:00Z"))
ask("close", lambda: q.close(**closing))
"""
_NODE = """
import { openQueue } from "ROOT/src/research/queue.mjs";
const [base, given] = process.argv.slice(1), [own, shared, closing] = JSON.parse(given);
const q = openQueue({ dir: `${base}/queue`, watermark: `${base}/marks/q.json`, withdrawn: () => [], released: () => true, simulated: true });
const ask = async (name, call) => { for (;;) { try { console.log(JSON.stringify([name, call() ?? null])); return; } catch (e) { if (e.code !== "store_locked") { console.log(JSON.stringify([name, e.code])); return; } await new Promise((r) => setTimeout(r, 1)); } } };
for (let i = 0; i < own.length; i++) await ask("submit", () => q.submit([own[i], shared[i]], { at: "2026-02-01T00:00:00Z" }));
await ask("close", () => q.close(closing));
"""


def gaps(who: str, n: int) -> list[dict[str, Any]]:
    events = [
        {"claim_id": f"claim.{who}{i}", "cause": "x", "effective_at": AT, "affected_dossier_ids": ["d"], "source_ids": []} for i in range(n)
    ]
    return find_gaps(invalidations=events, answered=ALL, at=AT)


def python(base: Path, given: str) -> list[str]:
    return [sys.executable, "-c", _PYTHON, str(TESTS), str(base), given]


def node(base: Path, given: str) -> list[str]:
    return ["node", "--no-warnings", "--input-type=module", "-e", _NODE.replace("ROOT", str(ROOT)), str(base), given]


def compete(base: Path, kinds: list[Any], n: int = 6) -> tuple[list[Any], list[Any]]:
    """Every process submits gaps of its own and the same shared ones, and then closes the first shared gap."""
    shared = gaps("same", n)
    first = shared[0]
    queue(base).q.submit([first], at=AT)
    given = [json.dumps([gaps(f"w{i}x", n), shared, closing(first, ["doc.new"])]) for i in range(len(kinds))]
    running = [subprocess.Popen(k(base, g), stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=TESTS.parent) for k, g in zip(kinds, given, strict=True)]
    told = []
    for p in running:
        out, err = p.communicate(timeout=60)
        assert p.returncode == 0, err.decode()
        told += [json.loads(line) for line in out.splitlines()]
    q = queue(base).q
    stored = {i["gap"]["id"] for s in ("open", "closed") for i in q.list(at=AT, status=s)}
    assert stored == {g["id"] for g in shared} | {g["id"] for i in range(len(kinds)) for g in gaps(f"w{i}x", n)}
    return told, Journal(dir=base / "queue", watermark=base / "marks" / "q.json").entries()


def test_processes_that_submit_and_close_at_once_store_each_gap_once_and_close_it_once(tmp_path) -> None:
    told, events = compete(tmp_path, [python] * 4)
    stored = Counter(e["gap"]["id"] for e in events if e["type"] == "gap")
    assert set(stored.values()) == {1} and sum(r["added"] for name, r in told if name == "submit") == len(stored) - 1
    assert Counter(str(r) for name, r in told if name == "close") == {"None": 1, "gap_not_open": 3}


@needs_legacy
def test_processes_of_both_implementations_share_one_queue_and_lose_nothing(tmp_path) -> None:
    """The reference checks before it takes the lock, so it can store a gap or a closure twice. That loses nothing."""
    told, events = compete(tmp_path, [python, node, python, node])
    assert {str(r) for name, r in told if name == "close"} <= {"None", "gap_not_open"} and any(e["type"] == "close" for e in events)
