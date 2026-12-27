"""Synthetic attempts, repairs, receipts and decisions for the tests of engineering memory."""

from __future__ import annotations

import signal
import subprocess
import sys
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from samples import sample

from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.times import utc_ms
from dsi_intelligence.knowledge.release.exclusion import exclusion_list
from dsi_intelligence.knowledge.release.impact import create_impact_map
from dsi_intelligence.memory.admission import experience_subject
from dsi_intelligence.memory.fingerprint import fingerprint
from dsi_intelligence.memory.store import Memory, open_memory

REPO, ENV = "example/synthetic", {"runtime": "node 22"}
NOW, LATER = "2026-02-01T00:00:00Z", "2026-01-30T00:00:00Z"
NONE = exclusion_list(version="none")
FP = fingerprint(
    test="limiter resets", error="AssertionError", message="expected 3 but got 0 after 120ms", frames=[{"file": "/w/src/limiter.mjs", "name": "reset"}],
)["id"]
TEST = {"check_id": "check.limiter", "argv": ["node", "--test", "test/limiter.test.mjs"]}


def hexa(seed: str, n: int = 64) -> str:
    return digest(seed)[:n]


def refused(code: str, fn: Any, *a: Any, **k: Any) -> DsiError:
    with pytest.raises(DsiError) as e:
        fn(*a, **k)
    assert e.value.code == code
    return e.value


def attempt(id: str = "attempt.timeout", **o: Any) -> dict[str, Any]:
    return {
        "schema": "dsi.attempt.v1", "id": id, "task_id": "task.limiter", "fingerprint": FP, "hypothesis": "The timeout is too short.",
        "outcome": "failed", "why": "The test still failed with a longer timeout.", "repo": REPO, "pre_fix_sha": hexa("pre", 40), "patch_digest": None,
        "receipt_digest": None, "environment": ENV, "produced_by": {"id": "actor.model", "role": "typescript-cloudflare-engineer", "kind": "model"},
        "recorded_at": "2026-01-02T00:00:00Z", "parents": [], **o,
    }


def repair(id: str = "exp.clock", body: dict[str, Any] | None = None, **o: Any) -> dict[str, Any]:
    return {
        "schema": "dsi.experience.v1", "id": id, "kind": "repair", "task_id": "task.limiter", "repo": REPO, "proposed_by": {"id": "actor.model"},
        "scope": ["src/limiter.mjs"], "counterevidence": ["Not relevant when the limiter uses block time."], "valid_from": "2026-01-03T00:00:00Z",
        "review_expires_at": "2027-01-01T00:00:00Z", "supersedes": None, "parents": ["doc.input"], **o,
        "body": {
            "fingerprint": FP, "cause": {"id": "cause.wall-clock", "text": "The limiter reads the wall clock."}, "failed_attempts": [],
            "pre_fix_sha": hexa(f"pre {id}", 40), "post_fix_sha": hexa(f"post {id}", 40), "patch_digest": hexa(f"patch {id}"), "test": TEST,
            "environment": ENV, "fixture_digest": hexa(f"fixture {id}"), **(body or {}),
        },
    }


def receipt(x: dict[str, Any], subject: dict[str, str], outcome: str, **o: Any) -> dict[str, Any]:
    r = sample("receipt")
    check = {**r["checks"][0], "id": TEST["check_id"], "argv": TEST["argv"], "outcome": outcome, "exit_code": 0 if outcome == "passed" else 1}
    counts = {"passed": 0, "failed": 0, "skipped": 0, "not_run": 0, outcome: 1}
    return {**r, "subject": subject, "repo": x["repo"], "base_sha": x["body"]["pre_fix_sha"], "checks": [check], "counts": counts, "result": outcome, **o}


def receipts_for(x: dict[str, Any]) -> list[dict[str, Any]]:
    return [
        receipt(x, {"kind": "task", "digest": hexa("before")}, "failed"), receipt(x, {"kind": "patch", "digest": x["body"]["patch_digest"]}, "passed"),
        receipt(x, {"kind": "replay", "digest": x["body"]["fixture_digest"]}, "passed"),
    ]


def submission(
    x: dict[str, Any], *, at: str = "2026-01-10T00:00:00Z", receipts: list[dict[str, Any]] | None = None, decision: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """The arguments of admit(), with a decision that names a person and exactly this subject."""
    if receipts is None:
        receipts = receipts_for(x) if x["kind"] == "repair" else []
    d = sample(
        "decision", subject={"kind": "evidence", "digest": digest(experience_subject(x, receipts))}, decided_at="2026-01-05T00:00:00Z",
        expires_at="2027-01-01T00:00:00Z",
    )
    return {"experience": deepcopy(x), "receipts": receipts, "at": at, "decision": {**d, **(decision or {})}}


def setup(base: Path, state: dict[str, Any] | None = None, impact: Any = None, **o: Any) -> SimpleNamespace:
    """A memory on synthetic stores. open() opens the same stores again, with other settings where given."""
    state = state or {"sequence": 1, "withdrawn": []}
    impact = impact or create_impact_map()

    def open_(**p: Any) -> Memory:
        return open_memory(**{
            "simulated": True, "attempts": base / "attempts", "verified": base / "verified", "watermarks": base / "marks", "impact": impact,
            "revocations": lambda: state, "exclusion": NONE, "now": lambda: utc_ms("2026-01-02T00:00:00Z"), **o, **p,
        })

    return SimpleNamespace(base=base, state=state, impact=impact, open=open_, m=open_())


def ask(m: Any, **o: Any) -> dict[str, Any]:
    return m.lookup(**{"fingerprint": FP, "as_of": NOW, **o})


def tries(m: Any, as_of: str = NOW) -> list[str]:
    return [a["id"] for a in m.attempts(fingerprint=FP, as_of=as_of)]


def ids(rows: list[dict[str, Any]]) -> list[str]:
    return [r["id"] for r in rows]


def killed_writer(file: Path) -> None:
    """A process that is killed while it holds a store lock."""
    code = f"import os,signal\nfrom dsi_intelligence.core.lock import store_lock\nwith store_lock({str(file)!r}):\n os.kill(os.getpid(), signal.SIGKILL)"
    assert subprocess.run([sys.executable, "-c", code], check=False).returncode == -signal.SIGKILL
