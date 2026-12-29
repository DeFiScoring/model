"""A synthetic checkout, memory, inputs and scope for the maintenance run."""

from __future__ import annotations

from copy import deepcopy
from pathlib import Path
from typing import Any

from conftest import Repo
from memory.memory_support import NONE, REPO, TEST, submission
from research.research_support import put, run_command
from samples import sample

from dsi_intelligence.approvals.adapters import request_of
from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.times import utc_ms
from dsi_intelligence.knowledge.release.impact import create_impact_map
from dsi_intelligence.memory.accepted import accepted_change, draft_from_accepted
from dsi_intelligence.memory.admission import experience_subject
from dsi_intelligence.memory.store import Memory, open_memory
from dsi_intelligence.protocols.graph_synthetic import synthetic_graph

AT, LATER = "2026-01-19T00:00:00Z", "2026-01-20T00:00:00Z"
OLD = {"src/limiter.mjs": "old"}


def D(s: str) -> str:
    return digest(f"synthetic {s}")


def source(id: str, **o: Any) -> dict[str, Any]:
    return {
        "id": id, "record_id": None, "protocol_id": "p", "title": id, "url": None, "first_party": True, "upstream_group": id, "version": "1",
        "digest": D(id), "published_at": None, "retrieved_at": "2026-01-02T00:00:00Z", "last_verified_at": None,
        "rights": {"status": "cleared", "expires_at": None}, "facts": [], **o,
    }


def snapshot(id: str, taken_at: str, *sources: dict[str, Any]) -> dict[str, Any]:
    return {"schema": "dsi.source-snapshot.v1", "id": id, "taken_at": taken_at, "sources": list(sources)}


def tree(dir: Path) -> dict[str, bytes | None] | None:
    """Every file and directory below dir with its content, or None when dir does not exist."""
    return {str(f.relative_to(dir)): f.read_bytes() if f.is_file() else None for f in sorted(dir.rglob("*"))} if dir.exists() else None


def _receipt(before: str, kind: str, seed: str, outcome: str) -> dict[str, Any]:
    r = sample("receipt")
    check = {**r["checks"][0], "id": TEST["check_id"], "argv": TEST["argv"], "outcome": outcome, "exit_code": 0 if outcome == "passed" else 1}
    counts = {"passed": 0, "failed": 0, "skipped": 0, "not_run": 0, outcome: 1}
    return {
        **r, "subject": {"kind": kind, "digest": D(seed)}, "repo": REPO, "base_sha": before, "checks": [check], "counts": counts, "result": outcome,
        "started_at": "2026-01-02T00:00:00Z", "finished_at": "2026-01-02T00:01:00Z",
    }


class World:
    def __init__(self, base: Path) -> None:
        self.home, self.files, self.git = base / "home", base / "in", Repo(base / "repo")
        before = self.git.commit(OLD, "start")
        self.after = self.git.commit({"src/limiter.mjs": "new", "test/limiter.test.mjs": "test"}, "fix")
        self.state: dict[str, Any] = {"sequence": 1, "withdrawn": []}
        self.receipts = [_receipt(before, *x) for x in (("task", "before", "failed"), ("patch", "patch", "passed"), ("replay", "fixture", "passed"))]
        self.draft = draft_from_accepted(
            change=accepted_change(clone=self.git.dir, repo=REPO, before=before, after=self.after, branch="main"), id="exp.limiter",
            task_id="task.limiter", failure={"test": "limiter resets", "error": "AssertionError", "message": "expected 3 but got 0", "frames": []},
            receipts=self.receipts, sources=["doc.incident"], at="2026-01-10T00:00:00Z", exclusion=NONE,
            diagnosis={
                "stated_by": {"id": "actor.model"}, "cause": {"id": "cause.clock", "text": "The limiter reads the wall clock."},
                "applies_to": ["src/limiter.mjs"], "contraindications": ["Not for block time."],
            },
            verification={"test": TEST, "environment": {"runtime": "node 22"}, "patch_digest": D("patch"), "fixture_digest": D("fixture")},
        )["experience"]

    def open(self, **o: Any) -> Memory:
        return open_memory(**{
            "simulated": True, "attempts": self.home / "attempts", "verified": self.home / "verified", "watermarks": self.home / "watermarks",
            "impact": create_impact_map(), "now": lambda: utc_ms("2026-01-02T00:00:00Z"), "revocations": lambda: self.state, "exclusion": NONE, **o,
        })

    def signed(self) -> Memory:
        return self.open(authenticate=lambda envelope, _context: envelope, standing=lambda _: None)

    def admit(self, memory: Memory | None = None, **changes: Any) -> None:
        experience = {**deepcopy(self.draft), **changes}
        request = request_of("experience_admit", "memory", {}, experience_subject(experience, self.receipts), [])
        (memory or self.open()).admit(**submission(experience, receipts=self.receipts), authority={"request": request, "attempt": 1})

    def undo(self, commit: str | None = None, files: dict[str, str] | None = None) -> str:
        return self.git.commit(files or OLD, f"Revert\n\nThis reverts commit {commit or self.after}.")

    def put(self, name: str, value: Any) -> str:
        """Writes an input file and returns the name for the scope."""
        put(self.files, name, value)
        return f"{name}.json"

    def scope(self, **o: Any) -> dict[str, Any]:
        after = source("docs", version="2", digest=D("docs 2"), retrieved_at="2026-01-14T00:00:00Z")
        inputs = {
            "before": snapshot("s1", "2026-01-05T00:00:00Z", source("docs"), source("old")), "after": snapshot("s2", "2026-01-15T00:00:00Z", after),
            "reliability": {"graph": synthetic_graph()}, "withdrawn": {"sequence": 1, "withdrawn": ["s-swap"]}, "exclusion": {"version": "none"},
            "plans": [{"plan_id": "plan.one", "memory_ids": ["exp.limiter"]}],
        }
        return {
            "schema": "dsi.maintenance-scope.v1", "id": "scope.nightly", "inputs": {k: self.put(k, v) for k, v in inputs.items()},
            "history": {"clone": str(self.git.dir), "repo": REPO, "branch": "main"}, "limits": {"max_gaps": 200, "max_input_bytes": 1_000_000}, **o,
        }

    def run(self, scope: dict[str, Any] | None = None, *, at: str = AT, dry: bool = False, signal: Any = None) -> Any:
        file = self.files / self.put("scope", scope or self.scope())
        r = run_command(["maintain", str(file), "--at", at, *(["--dry-run"] if dry else [])], self.home, signal)
        r.step = lambda name: next(s for s in r.r["steps"] if s["name"] == name)
        return r
