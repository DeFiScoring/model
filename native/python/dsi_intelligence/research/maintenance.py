"""One bounded maintenance run over inputs that were named beforehand.

It finds stale and contradicting material and carries withdrawals and reverts further. It only writes private state. It
fetches nothing, admits nothing and releases nothing: whatever needs a decision goes into the queue or into the receipt as
a proposal.

Every step is written to a journal when it is done. A run that was interrupted goes on after its last finished step when it
is started again with the same scope, inputs and time. A step that was cut off runs again, which is safe because every step
adds only what is new.
"""

from __future__ import annotations

import asyncio
import re
from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from ..core.cancel import CancelToken
from ..core.canonical import digest, u16len
from ..core.errors import DsiError, fail
from ..core.kit import has_exactly, is_int
from ..core.lock import store_lock
from ..core.times import is_utc
from ..memory.access import open_access
from ..memory.history import sync_history
from ..protocols.graph_view import invalidated
from .gaps import find_gaps
from .questions import QUESTIONS
from .reliability import reliability_findings
from .snapshot import diff_snapshots

INPUTS = ("before", "after", "reliability", "withdrawn", "exclusion", "release", "plans")
_SCOPE_ID = re.compile(r"scope\.[a-z0-9][a-z0-9.-]{0,60}")
Result = dict[str, Any]
Step = tuple[str, Callable[..., Result]]


def _is_text(x: object) -> bool:
    return isinstance(x, str) and 0 < u16len(x) <= 1000


def check_scope(s: Any) -> dict[str, Any]:
    """The scope names every file and repository that a run may read. Nothing is searched for, and nothing has a default."""

    def need(ok: bool, what: str) -> None:
        if not ok:
            fail("usage", "scope_malformed", what)

    need(has_exactly(s, ("schema", "id", "inputs", "history", "limits")) and s["schema"] == "dsi.maintenance-scope.v1", "fields")
    need(isinstance(s["id"], str) and _SCOPE_ID.fullmatch(s["id"]) is not None, "fields")
    inputs, history, limits = s["inputs"], s["history"], s["limits"]
    need(isinstance(inputs, dict) and all(k in INPUTS and _is_text(v) for k, v in inputs.items()), f"inputs: {', '.join(INPUTS)}")
    need(("before" in inputs) == ("after" in inputs), "before and after go together")
    need(history is None or (has_exactly(history, ("clone", "repo", "branch")) and all(map(_is_text, history.values()))), "history")
    need(has_exactly(limits, ("max_gaps", "max_input_bytes")), "limits")
    need(all(is_int(limits[k], 1) and limits[k] <= most for k, most in (("max_gaps", 10_000), ("max_input_bytes", 1 << 30))), "limits")
    need(len(inputs) > 0 or history is not None, "nothing to do")
    return s


def withdrawn_ids(given: Any) -> list[str]:
    """withdrawn is a list of IDs, or {sequence, withdrawn}."""
    ids = [] if given is None else given.get("withdrawn") if isinstance(given, dict) else given
    if not isinstance(ids, list) or not all(isinstance(x, str) for x in ids):
        fail("usage", "invalid_arguments", "withdrawn")
    return ids


def _not_run(reason: str = "not_in_scope") -> Result:
    return {"status": "not_run", "reason": reason}


class _Steps:
    """The steps of a run. last is the result of the step in the last run of the same scope."""

    def __init__(self, *, scope: Mapping[str, Any], inputs: Mapping[str, Any], queue: Any, memory: Any, worklist: Callable[[], Any] | None, at: str) -> None:
        self._scope, self._inputs, self._queue, self._memory, self._worklist, self._at = scope, inputs, queue, memory, worklist, at
        ids = withdrawn_ids(inputs.get("withdrawn"))
        self._gone: list[str] = queue.withdrawn() if queue else list(ids)
        reliability = inputs.get("reliability")
        self._graph = reliability.get("graph") if isinstance(reliability, dict) else None

    def _submit(self, dry_run: bool, **found: Any) -> Result:
        gaps = find_gaps(**found, withdrawn=self._gone, at=self._at)
        # More than the limit is a sign of a wrong scope. A cut list would hide the rest, so nothing is stored.
        if len(gaps) > self._scope["limits"]["max_gaps"]:
            fail("refused", "too_many_gaps", str(len(gaps)))
        empty = {"added": len(gaps), "updated": 0, "unchanged": 0, "covered": 0, "excluded": 0}
        queued = self._queue.submit(gaps, at=self._at, dry_run=dry_run) if self._queue else empty
        return {"gaps": dict(Counter(g["type"] for g in gaps)), "queue": queued}

    def sources(self, *, dry_run: bool, last: Result | None) -> Result:
        after = self._inputs.get("after")
        if after is None:
            return _not_run()
        diff = diff_snapshots(self._inputs.get("before"), after, withdrawn=self._gone)
        return {"status": "done", "from": diff["from"], "to": diff["to"], **self._submit(dry_run, diff=diff, snapshot=after)}

    def reliability(self, *, dry_run: bool, last: Result | None) -> Result:
        given = self._inputs.get("reliability")
        if given is None:
            return _not_run()
        r = reliability_findings(**{**given, "withdrawn": self._gone, "at": self._at})
        return {"status": "done", "not_checked": r["not_checked"], **self._submit(dry_run, findings=r["findings"], answered=_ALL)}

    def withdrawals(self, *, dry_run: bool, last: Result | None) -> Result:
        if self._graph is None:
            return _not_run("no_graph")
        lost = invalidated(self._graph, withdrawn=self._gone, cause="withdrawn", at=self._at)
        # The time of this run is no part of the evidence, or every run would open the same gap again.
        events = [
            {
                "affected_dossier_ids": [self._graph["graph_id"]], "claim_id": r["relation_id"], "cause": r["cause"], "effective_at": None,
                "source_ids": r["source_ids"],
            } for r in lost
        ]
        return {"status": "done", "relations_without_source": [r["relation_id"] for r in lost], **self._submit(dry_run, invalidations=events, answered=_ALL)}

    def history(self, *, dry_run: bool, last: Result | None) -> Result:
        where, memory, at = self._scope["history"], self._memory, self._at
        if not where:
            return _not_run()
        if not memory:
            return _not_run("no_memory")
        known = digest([where, [e["id"] for e in memory.entries(as_of=at)]])
        # Only new commits are read. Everything is read again when an entry was added, when the scope names something else,
        # or when the last run met a commit that it did not know. Otherwise a revert could be missed for ever.
        whole = (
            last is None or last.get("basis") != known or last["unresolved"] or any(c["reason"] == "source_commit_unknown" for c in last["check"])
        )
        since = None if whole or last is None else last["head"]
        r = sync_history(memory, **where, since=since, at=at, dry_run=dry_run)
        ended = [e["id"] for e in memory.entries(as_of=at) if e["repo"] == where["repo"] and e["status"] == "reverted"]
        return {"status": "done", "since": since, "basis": known, **r, "all_reverted": ended}

    def plans(self, *, dry_run: bool, last: Result | None) -> Result:
        plans = self._inputs.get("plans")
        if plans is None:
            return _not_run()
        if not self._memory:
            return _not_run("no_memory")
        # Without the list nobody knows which entries may still be shown, and then every plan would look stale.
        if self._inputs.get("exclusion") is None:
            return _not_run("no_exclusion_list")
        if not isinstance(plans, list) or not all(isinstance(p, dict) for p in plans):
            fail("usage", "plan_malformed")
        access = open_access(self._memory)
        checked = [access.check_plan(plan_id=p.get("plan_id"), memory_ids=p.get("memory_ids"), as_of=self._at) for p in plans]
        return {"status": "done", "checked": len(checked), "stale": [p for p in checked if p["status"] == "stale"]}

    def release(self, *, dry_run: bool, last: Result | None) -> Result:
        if self._inputs.get("release") is None:
            return _not_run()
        if self._worklist is None:
            return _not_run("no_research_store")
        w = self._worklist()
        return {"status": "done", **{k: w[k] for k in ("counts", "blockers", "propose_withdrawal")}}


_ALL = tuple(str(q["id"]) for q in QUESTIONS)


def maintenance_steps(
    *, scope: Mapping[str, Any], inputs: Mapping[str, Any], queue: Any, memory: Any, worklist: Callable[[], Any] | None = None, at: str,
) -> list[Step]:
    """The steps in their order, as (name, step(dry_run=..., last=...)).

    inputs: the parsed files by name. queue and memory: None when the store does not exist yet.
    worklist: () -> the result of prepare_release(), or None.
    """
    s = _Steps(scope=scope, inputs=inputs, queue=queue, memory=memory, worklist=worklist, at=at)
    return [(name, getattr(s, name)) for name in ("sources", "reliability", "withdrawals", "history", "plans", "release")]


def _attempt(step: Callable[..., Result], *, dry_run: bool, last: Result | None) -> Result:
    """A step that cannot run does not stop the others. It is tried again the next time.

    A message could hold text of an input, so only its kind is written down.
    """
    try:
        return step(dry_run=dry_run, last=last)
    except DsiError as e:
        return {"status": "failed", "kind": e.kind, "code": e.code}
    except Exception as e:
        return {"status": "failed", "kind": "internal", "code": "unexpected_error", "error": type(e).__name__}


async def run_maintenance(
    *, scope: Mapping[str, Any], input_digests: Mapping[str, str], steps: Iterable[Step], at: str, journal: Any = None, dir: str | Path | None = None,
    dry_run: bool = False, signal: CancelToken | None = None, past: Sequence[Mapping[str, Any]] = (), recheck_plans: bool = False,
) -> dict[str, Any]:
    """journal: the maintenance log, or None for a dry run, which reads past instead. dir: where the lock file is.

    signal: stops between two steps. input_digests: name -> SHA-256 of the file. Together with scope and time they name the run.
    """
    if not is_utc(at):
        fail("usage", "as_of_required")
    if not dry_run and (journal is None or not dir):
        fail("usage", "journal_required")
    run = f"run_{digest({'scope': scope, 'input_digests': input_digests, 'at': at})[:32]}"
    base = {
        "schema": "dsi.maintenance-receipt.v1", "run": run, "scope": scope["id"], "scope_digest": digest(scope), "at": at,
        "mode": "dry_run" if dry_run else "apply", "inputs": input_digests,
    }
    previous = None

    def receipt(status: str, results: list[Result]) -> dict[str, Any]:
        body = {**base, "status": status, "steps": results}
        return {**body, "digest": digest(body)}

    def perform(name: str, step: Callable[..., Result]) -> Result:
        entries = past if journal is None else journal.entries()
        of_step = [e for e in entries if e["type"] == "step" and e["name"] == name]
        done = next((e["result"] for e in reversed(of_step) if e["run"] == run), None)
        if done and done["status"] != "failed" and not (dry_run or (recheck_plans and name == "plans")):
            return done
        last = next((e["result"] for e in reversed(of_step) if e["scope"] == scope["id"] and e["result"]["status"] == "done"), None)
        result = _attempt(step, dry_run=dry_run, last=last)
        if not dry_run and result != done:
            journal.append({"type": "step", "run": run, "scope": scope["id"], "name": name, "result": result})
        return result

    if not dry_run:
        previous = next((e["receipt"] for e in reversed(journal.entries()) if e["type"] == "finish" and e["receipt"]["run"] == run), None)
        if previous and previous["status"] == "complete" and not recheck_plans:
            return {**previous, "repeated": True}
        journal.append({"type": "start", "run": run, "scope": scope["id"], "at": at}, lambda es: not any(e["type"] == "start" and e["run"] == run for e in es))
    results: list[Result] = []
    for name, step in steps:
        # Gives a stop signal the chance to arrive.
        await asyncio.sleep(0)
        if signal is not None and signal.cancelled:
            return {**receipt("interrupted", results), "repeated": False}
        if dry_run:
            result = perform(name, step)
        else:
            with store_lock(Path(str(dir)) / "run.lockdb"):
                result = perform(name, step)
        results.append({"name": name, **result})
    out = receipt("incomplete" if any(r["status"] == "failed" for r in results) else "complete", results)
    if not dry_run:
        def changed(entries: Sequence[Mapping[str, Any]]) -> bool:
            last = next((e["receipt"] for e in reversed(entries) if e["type"] == "finish" and e["receipt"]["run"] == run), None)
            return last != out

        journal.append({"type": "finish", "receipt": out}, changed)
        if previous == out and out["status"] == "complete":
            return {**out, "repeated": True}
    return {**out, "repeated": False}
