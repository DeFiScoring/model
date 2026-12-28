"""One valid synthetic instance of each shared contract. sample() gives a fresh copy."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

_COMMIT = "a" * 40
_WRITER = {"id": "actor.writer", "role": "typescript-cloudflare-engineer", "kind": "model"}
_TOOL = {"id": "actor.runner", "role": "test-simulation-engineer", "kind": "tool"}
_CITATION = {
    "schema": "dsi.citation.v1", "kind": "git", "repo": "example/synthetic", "commit": _COMMIT, "path": "src/a.mjs", "blob": "b" * 40,
    "start_line": 1, "end_line": 2, "start_byte": 0, "end_byte": 20, "span_sha256": "c" * 64,
}
_BUDGET = {"max_steps": 10, "max_wall_ms": 60000, "max_tokens": 0, "max_files": 2, "max_changed_lines": 40}
_T0 = "2026-01-01T00:00:00Z"
_ALL: dict[str, dict[str, Any]] = {
    "citation": _CITATION,
    "evidence": {
        "schema": "dsi.evidence.v1", "id": "evidence.one", "kind": "source-code", "trust": "deterministic", "admission": "admitted",
        "classification": "public", "summary": "Synthetic.", "content_digest": "d" * 64, "citations": [_CITATION], "produced_by": _TOOL,
        "produced_at": _T0, "parents": [],
    },
    "task": {
        "schema": "dsi.task.v1", "id": "task.one", "parent": None, "title": "Synthetic", "goal": "Repair a synthetic defect.",
        "profile": "typescript-cloudflare-engineer", "mode": "write", "state": "scoped",
        "target": {"repo": "example/synthetic", "base_sha": _COMMIT}, "scope": {"read": ["src/"], "write": ["src/a.mjs"], "exclude": []},
        "depends_on": [], "evidence_ids": [], "missing_evidence": [], "budget": _BUDGET, "lease": None, "checkpoint": None,
        "terminal_reason": None, "created_at": _T0, "updated_at": _T0,
    },
    "permission": {
        "schema": "dsi.permission.v1", "id": "permission.one", "actor": _WRITER, "task_id": "task.one", "purpose": "repair_defect",
        "operation": "read_git_object", "tool": {"name": "tool.git", "version": "2.50", "digest": "e" * 64}, "inputs": [], "paths": ["src/"],
        "host": None, "max_bytes": 1024, "budget": _BUDGET, "approval_digest": None, "requested_at": _T0, "expires_at": "2026-01-01T01:00:00Z",
    },
    "decision": {
        "schema": "dsi.decision.v1", "id": "decision.one", "kind": "human-approval", "subject": {"kind": "patch", "digest": "f" * 64},
        "outcome": "allow", "reason": "reviewed", "decided_by": {"id": "actor.owner", "role": "human-owner", "kind": "human"},
        "policy_digest": None, "evidence_ids": [], "decided_at": _T0, "expires_at": "2026-01-08T00:00:00Z",
    },
    "receipt": {
        "schema": "dsi.receipt.v1", "id": "receipt.one", "task_id": "task.one", "subject": {"kind": "patch", "digest": "1" * 64},
        "repo": "example/synthetic", "base_sha": _COMMIT, "author": _WRITER, "verifier": _TOOL, "independent": True,
        "checks": [{"id": "check.unit", "argv": ["node", "--test"], "required": True, "outcome": "passed", "exit_code": 0, "output_digest": "2" * 64}],
        "counts": {"passed": 1, "failed": 0, "skipped": 0, "not_run": 0}, "result": "passed", "input_digests": ["3" * 64], "output_digests": [],
        "environment": {"platform": "linux", "runtime": "node 22", "isolation": "process", "network": "denied"}, "limitations": [],
        "started_at": _T0, "finished_at": "2026-01-01T00:01:00Z",
    },
}


def sample(name: str, **changes: Any) -> dict[str, Any]:
    return {**deepcopy(_ALL[name]), **changes}
