"""Prepares what a person may sign for the registry, and rehearses the rollback on a copy. It signs and registers nothing."""

from __future__ import annotations

import shutil
import tempfile
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from ..core.canonical import digest, is_digest, seal, sealed
from ..core.times import utc_ms
from ..protocol.holdout import is_identity
from ..protocol.values import get, is_list
from .state import State, Trust, scope_within, statement_problems

Json = dict[str, Any]
RECEIPT = "dsi.portfolio-receipt/1"  # made by dsi_eval.portfolio (#220)


def receipt_problems(r: Any, statement: Json, now: str) -> list[str]:
    """The four fields that the registry reads, and what the evaluator says about the run behind them."""
    if not sealed(r) or r.get("schema") != RECEIPT:
        return ["receipt_not_sealed"]
    at, end = utc_ms(now), utc_ms(r.get("expires_at"))
    checks = (
        (r.get("profile") == statement["profile"], "receipt_of_other_profile"),
        (r.get("synthetic") is False, "receipt_is_synthetic"),
        (r.get("identity") == "verified", "receipt_without_identity"),
        (r.get("result") == "completed", "receipt_not_completed"),
        (r.get("verdict") == "go", f"evaluator_said_{r.get('verdict')}"),
        (r.get("against") == [], "regression_or_failed_gate"),
        (is_list(r.get("gates")) and bool(r["gates"]) and all(get(g, "status") == "pass" for g in r["gates"]), "gate_not_passed"),
        (r.get("contamination") == "no_overlap_found", "contamination_not_excluded"),
        (at is not None and end is not None and at < end, "receipt_expired"),
    )
    return [code for ok, code in checks if not ok]


def _copy_digest(folder: Path) -> str:
    return digest({p.relative_to(folder).as_posix(): p.read_bytes().hex() for p in sorted(folder.rglob("*")) if p.is_file()})


def rehearse(folder: Path, state_name: str, statement: Json, profile: Json, *, task_kind: str, scope: Mapping[str, str], trust: Trust, now: str) -> Json:
    """Puts the candidate in place on a copy, rolls back to the version before, restarts and asks again.

    The two decisions of the rehearsal are stand-ins. They are valid in the copy only, and the copy is deleted. The verifier
    of the caller is still asked about every earlier decision, so a rollback to a version without a valid one fails here.
    """
    before = _copy_digest(folder)
    steps: Json = {}
    mine: set[str] = set()  # exactly the decisions that this rehearsal made up

    def verify(d: Any) -> bool:
        return digest(d) in mine or (trust.verify is not None and trust.verify(d) is True)

    stand_in = Trust(trust.authors, verify, lambda name: name)

    def signed(subject: Json, name: str) -> Json:
        end = subject.get("expires_at") or statement["expires_at"]
        made_up = {
            "schema": "dsi.decision.v1", "id": f"decision.{name}", "kind": "human-approval", "subject": {"kind": "evidence", "digest": digest(subject)}, "outcome": "allow",
            "reason": "rehearsal", "decided_by": {"id": "rehearsal", "role": "human-owner", "kind": "human"}, "policy_digest": None, "evidence_ids": [],
            "decided_at": now, "expires_at": end,
        }  # fmt: skip
        mine.add(digest(made_up))
        return made_up

    with tempfile.TemporaryDirectory(prefix="dsi-rehearsal-") as made:
        copy = Path(made) / "copy"
        shutil.copytree(folder, copy)
        state = State.load(copy / state_name)
        old = state._active(task_kind)
        steps["put_in_place"] = state.qualify(statement, profile, signed(statement, "rehearsal-1"), trust=stand_in, now=now)
        if old is None:
            steps["rolled_back"] = "no_earlier_version"
        elif steps["put_in_place"] is None:
            request = state.rollback_request(task_kind, old)
            steps["rolled_back"] = state.roll_back(request, signed(request, "rehearsal-2"), trust=stand_in, now=now)
        else:
            steps["rolled_back"] = "not_tried"
        again = State.load(copy / state_name, at_least=len(state.events))
        event = again._newest(old, task_kind) if old else None
        found = again.answer(event["profile"], task_kind=task_kind, scope=scope, context_tokens=1, trust=stand_in, now=now) if event else {"reason": "no_earlier_version"}
        steps["after_restart"] = None if found.get("active") else found["reason"] or "other_version_in_place"
    steps["original_unchanged"] = None if _copy_digest(folder) == before else "original_changed"
    return seal(
        {
            "schema": "dsi.adaptation-rehearsal/1",
            "statement": digest(statement),
            "state": before,
            "rolls_back_to": old,
            "steps": steps,
            "passed": all(why is None for why in steps.values()),
            "approvals": "stand-in",
            "rehearsed_at": now,
        }
    )


def package(
    statement: Json, *, receipts: Sequence[Any], decision: Any, rehearsal: Any, authors: Sequence[str], rollback_owner: Any, allowed_scope: Mapping[str, str], now: str
) -> Json:
    """Everything that a person needs to decide. `ready_for_signature` is the strongest status, and it qualifies nothing."""
    found = statement_problems(statement)
    if not found:
        if {digest(r) for r in receipts} != set(statement["evidence"]):  # the registry names a receipt by all of its bytes, seal included
            found.append("evidence_incomplete")
        found += [p for r in receipts for p in receipt_problems(r, statement, now)]
        if not scope_within(statement["scope"], allowed_scope):
            found.append("scope_wider_than_evaluated")
        at, end = utc_ms(now), utc_ms(statement["expires_at"])
        limits = [utc_ms(get(r, "expires_at")) for r in receipts]
        if at is None or end is None or at >= end:
            found.append("statement_expired")
        elif any(x is None or end > x for x in limits):
            found.append("statement_outlives_its_evidence")
        if not sealed(rehearsal) or rehearsal.get("statement") != digest(statement) or rehearsal.get("passed") is not True:
            found.append("rollback_not_rehearsed")
    if not sealed(decision) or decision.get("schema") != "dsi.adaptation-decision/1" or not is_digest(decision.get("input_digest")) or not decision.get("next"):
        found.append("no_go_decision")
    if not authors or not all(map(is_identity, authors)) or not is_identity(rollback_owner):
        found.append("responsible_people_unknown")
    found = list(dict.fromkeys(found))
    return seal(
        {
            "schema": "dsi.adaptation-package/1",
            "status": "blocked" if found else "ready_for_signature",
            "problems": found,
            "statement": statement,
            "statement_digest": digest(statement),
            "evidence": {"decision": get(decision, "digest"), "rehearsal": get(rehearsal, "digest")},
            "rolls_back_to": get(rehearsal, "rolls_back_to"),
            "authors": list(authors),
            "rollback_owner": rollback_owner,
            "prepared_at": now,
            "signed": False,
            "qualified": False,
        }
    )
