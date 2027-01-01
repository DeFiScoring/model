"""Replays past tasks with and without memory, as of their original date, and compares the diagnoses."""

from __future__ import annotations

import inspect
import json
import re
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from ..core.canonical import digest
from ..core.errors import fail
from ..core.kit import is_digest

_SHA = re.compile(r"[0-9a-f]{40}")
Diagnose = Callable[[dict[str, Any], dict[str, Any] | None], Awaitable[str | None] | str | None]


async def single_cause(_task: dict[str, Any], found: dict[str, Any] | None) -> str | None:
    """The simplest use of memory: name a cause only when exactly one current cause fits. A model can take this place."""
    if not found or found["ambiguous"] or not found["hits"]:
        return None
    return found["hits"][0]["body"]["cause"]["id"]


def _is_sha(x: object) -> bool:
    return isinstance(x, str) and _SHA.fullmatch(x) is not None


def _check_task(t: Any) -> None:
    """Without these fields the answer cannot be left out or recognised, and the run would only look valid."""
    named = isinstance(t, dict) and all(isinstance(t.get(k), str) and t[k] for k in ("id", "task_id", "repo", "as_of", "true_cause"))
    answer = t.get("answer") if named else None
    if not isinstance(answer, dict) or not _is_sha(t.get("base_sha")) or not is_digest(answer.get("patch_digest")) or not _is_sha(answer.get("post_fix_sha")):
        fail("usage", "replay_task_malformed")


def _verdict(cause: str | None, true_cause: str) -> str:
    return "none" if cause is None else "right" if cause == true_cause else "wrong"


async def replay_tasks(*, memory: Any, tasks: Sequence[dict[str, Any]], diagnose: Diagnose = single_cause) -> dict[str, Any]:
    """tasks: [{id, task_id, fingerprint, as_of, repo, base_sha, true_cause, answer: {patch_digest, post_fix_sha}}].

    diagnose(task, found) returns a cause ID or None. It never receives true_cause or answer.
    """
    for t in tasks:
        _check_task(t)

    async def ask(task: dict[str, Any], found: dict[str, Any] | None) -> str | None:
        cause = diagnose(task, found)
        return await cause if inspect.isawaitable(cause) else cause

    rows = []
    for t in tasks:
        task = {k: t[k] for k in ("id", "task_id", "fingerprint", "as_of", "repo", "base_sha") if k in t}
        found = memory.lookup(
            fingerprint=task.get("fingerprint"), as_of=task["as_of"], repo=task["repo"],
            replay={"task_id": task["task_id"], "base_sha": task["base_sha"]},
        )
        expected = [t["answer"][k] for k in ("patch_digest", "post_fix_sha")]
        question = json.dumps(task, ensure_ascii=False)
        task_leaks = any(marker in question for marker in expected)
        shown = json.dumps(found, ensure_ascii=False)
        leaked = task_leaks or any(marker in shown for marker in expected)
        before = None if task_leaks else await ask(task, None)
        # A detected answer is counted in the audit but never sent to the diagnoser.
        after = None if leaked else await ask(task, found)
        rows.append({
            "id": t["id"], "leaked": leaked, "hits": len(found["hits"]),
            "before": _verdict(before, t["true_cause"]), "after": _verdict(after, t["true_cause"]),
        })

    def sides(k: str) -> dict[str, int]:
        return {v: sum(r[k] == v for r in rows) for v in ("right", "wrong", "none")}

    leaks = sum(r["leaked"] for r in rows)
    better = sum(r["after"] == "right" and r["before"] != "right" for r in rows)
    worse = sum((r["before"] == "right" and r["after"] != "right") or (r["before"] == "none" and r["after"] == "wrong") for r in rows)
    return {
        "schema": "dsi.memory-replay.v1", "tasks": len(rows), "task_digest": digest([t["id"] for t in tasks]),
        "without_memory": sides("before"), "with_memory": sides("after"), "leaks": leaks, "better": better, "worse": worse,
        # A run in which one answer was visible measures nothing.
        "valid": leaks == 0 and len(rows) > 0, "rows": rows,
    }
