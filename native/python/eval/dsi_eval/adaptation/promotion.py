"""Prepares what a person may sign for the registry, and rehearses the rollback on a copy. It signs and registers nothing."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from ..core.canonical import canonical, digest, is_digest, loads, seal, sealed
from ..core.times import utc_ms
from ..learning.options import WEIGHT_CHANGING
from ..protocol.holdout import is_identity
from ..protocol.values import exactly, get, is_count, is_list
from .decision import BOUND_DECISION, DECISION, decide
from .lineage import RECEIPT, comparison_problems, evidence_links
from .state import STATEMENT, State, Trust, scope_within, statement_problems

Json = dict[str, Any]
REGISTRY_STATEMENT = "dsi.model-qualification.v2"
LEGACY_RECEIPT = "dsi.portfolio-receipt/1"
VerifyEvidence = Callable[[Json], bool]
REHEARSAL = "dsi.adaptation-rehearsal/3"
_STEPS = ("put_in_place", "candidate_in_place", "withdrawal_after_restart", "rolled_back", "after_restart", "withdrawal_after_rollback_restart", "original_unchanged")


def receipt_problems(r: Any, statement: Json, now: str) -> list[str]:
    """The four fields that the registry reads, and what the evaluator says about the run behind them."""
    if not sealed(r) or r.get("schema") not in (RECEIPT, LEGACY_RECEIPT):
        return ["receipt_not_sealed"]
    at, end = utc_ms(now), utc_ms(r.get("expires_at"))
    verdict = r.get("verdict")
    verdict_code = f"evaluator_said_{verdict}" if verdict in ("defer", "stop") else "evaluator_verdict_invalid"
    checks = (
        (r.get("profile") == statement["profile"], "receipt_of_other_profile"),
        (r.get("synthetic") is False, "receipt_is_synthetic"),
        (r.get("identity") == "verified", "receipt_without_identity"),
        (r.get("result") == "completed", "receipt_not_completed"),
        (verdict == "go", verdict_code),
        (r.get("against") == [], "regression_or_failed_gate"),
        (is_list(r.get("gates")) and bool(r["gates"]) and all(get(g, "status") == "pass" for g in r["gates"]), "gate_not_passed"),
        (r.get("contamination") == "no_overlap_found", "contamination_not_excluded"),
        (at is not None and end is not None and at < end, "receipt_expired"),
    )
    return [code for ok, code in checks if not ok]


def _simulation_statement(statement: Json) -> Json:
    """The copy uses its own profile digest and historical statement format."""
    return {**{k: v for k, v in statement.items() if k != "binding"}, "schema": STATEMENT}


def _copy_digest(folder: Path) -> str:
    entries = sorted(folder.rglob("*"))
    if folder.is_symlink() or any(p.is_symlink() for p in entries):
        raise TypeError("rehearsal_links")
    return digest({p.relative_to(folder).as_posix(): p.read_bytes().hex() for p in entries if p.is_file()})


def rehearse(
    folder: Path,
    state_name: str,
    statement: Json,
    profile: Json,
    *,
    task_kind: str,
    scope: Mapping[str, str],
    trust: Trust,
    now: str,
    comparison: Json | None = None,
) -> Json:
    """Puts the candidate in place on a copy, rolls back to the version before, restarts and asks again.

    The two decisions of the rehearsal are stand-ins. They are valid in the copy only, and the copy is deleted. The verifier
    of the caller is still asked about every earlier decision, so a rollback to a version without a valid one fails here.
    """
    if not state_name or state_name in (".", "..") or "/" in state_name or "\\" in state_name:
        raise TypeError("rehearsal_state_name")
    before = _copy_digest(folder)
    steps: Json = {}
    mine: set[str] = set()  # exactly the decisions that this rehearsal made up

    invented = Trust(trust.authors, lambda d: digest(d) in mine, lambda name: name)

    class RehearsalTrust(Trust):
        def refusal(self, decision: Any, subject: Json, now: str) -> str | None:
            checked = invented if digest(decision) in mine else trust
            return checked.refusal(decision, subject, now)

    stand_in = RehearsalTrust(trust.authors)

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
        shutil.copytree(folder, copy, symlinks=True)
        if _copy_digest(copy) != before:
            raise TypeError("rehearsal_state_changed")
        state = State.load(copy / state_name)
        old = state._active(task_kind)
        initial_head = state.head
        simulated_profile = digest(profile)
        sources = get(profile, "sources")
        withdrawn = simulated_profile
        if comparison is not None and (
            comparison_problems(comparison)
            or comparison["profile"] != statement["profile"]
            or comparison["rehearsal_profile"] != simulated_profile
            or comparison["rollback_profile"] != old
            or not is_list(sources)
            or comparison["corpus"] not in sources
            or comparison["task_kind"] != task_kind
            or statement["task_kind"] != task_kind
            or not scope_within(statement["scope"], comparison["scope"])
            or not scope_within(scope, statement["scope"])
        ):
            steps["put_in_place"] = "rehearsal_comparison_mismatch"
        else:
            simulated = {**_simulation_statement(statement), "profile": simulated_profile} if comparison is not None else statement
            if comparison is not None:
                withdrawn = comparison["corpus"]
            steps["put_in_place"] = state.qualify(simulated, profile, signed(simulated, "rehearsal-1"), trust=stand_in, now=now)
        if old is None:
            steps["rolled_back"] = "no_earlier_version"
        elif steps["put_in_place"] is None:
            active = state.answer(profile, task_kind=task_kind, scope=scope, context_tokens=statement["max_context_tokens"], trust=stand_in, now=now)
            steps["candidate_in_place"] = None if active["active"] else "candidate_not_active"
            state.withdraw(withdrawn, reason="rehearsal withdrawal", now=now)
            state = State.load(copy / state_name, at_least=len(state.events), known_head=state.head)
            revoked = state.answer(profile, task_kind=task_kind, scope=scope, context_tokens=statement["max_context_tokens"], trust=stand_in, now=now)
            steps["withdrawal_after_restart"] = None if revoked["reason"] == "withdrawn" and not revoked["active"] else "candidate_still_available"
            request = state.rollback_request(task_kind, old)
            steps["rolled_back"] = state.roll_back(request, signed(request, "rehearsal-2"), trust=stand_in, now=now)
        else:
            steps["rolled_back"] = "not_tried"
        again = State.load(copy / state_name, at_least=len(state.events), known_head=state.head)
        event = again._newest(old, task_kind) if old else None
        found = (
            again.answer(event["profile"], task_kind=task_kind, scope=scope, context_tokens=statement["max_context_tokens"], trust=stand_in, now=now)
            if event
            else {"reason": "no_earlier_version"}
        )
        steps["after_restart"] = None if found.get("active") else found["reason"] or "other_version_in_place"
        if steps["rolled_back"] is None:
            revoked = again.answer(profile, task_kind=task_kind, scope=scope, context_tokens=statement["max_context_tokens"], trust=stand_in, now=now)
            steps["withdrawal_after_rollback_restart"] = None if revoked["reason"] == "withdrawn" and not revoked["active"] else "candidate_still_available"
        final_head = again.head
    steps["original_unchanged"] = None if _copy_digest(folder) == before else "original_changed"
    return seal(
        {
            "schema": REHEARSAL,
            "statement": digest(statement),
            "comparison": get(comparison, "digest"),
            "rehearsal_profile": simulated_profile,
            "state": before,
            "initial_head": initial_head,
            "final_head": final_head,
            "withdrawn": withdrawn,
            "rolls_back_to": old,
            "steps": steps,
            "passed": all(why is None for why in steps.values()),
            "approvals": "stand-in",
            "rehearsed_at": now,
        }
    )


def _selection(decision: Any, measurements: Sequence[Json]) -> tuple[Json | None, str | None]:
    if not sealed(decision) or decision.get("schema") not in (DECISION, BOUND_DECISION) or not decision.get("next"):
        return None, "no_go_decision"
    if decision["schema"] != BOUND_DECISION or not measurements:
        return None, "comparison_unresolved"
    if decision["next"] in WEIGHT_CHANGING:
        return None, "experiment_proposal_only"
    try:
        rebuilt = decide(measurements, control=decision.get("control"), corpus=decision.get("corpus"), now=decision.get("decided_at"))
    except (KeyError, TypeError, ValueError):
        return None, "decision_inputs_invalid"
    if rebuilt != decision:
        return None, "decision_of_other_experiment"
    selected = next((m for m in measurements if m["result"]["option"] == rebuilt["next"]), None)
    return (selected, None) if selected else (None, "comparison_unresolved")


def _verified(verifier: VerifyEvidence | None, subject: Json) -> bool:
    if verifier is None:
        return False
    try:
        return verifier(loads(canonical(subject))) is True
    except Exception:
        return False


def registry_check(
    review: Json,
    *,
    executable: Path,
    catalogue: Path,
    context: Mapping[str, Any],
    min_version: int = 1,
) -> bool:
    """Ask the installed registry to construct the unsigned request from the exact review inputs."""
    if not executable.is_absolute() or not catalogue.is_absolute() or not is_count(min_version, 1):
        return False
    statement = review["statement"]
    inputs = {k: review[k] for k in ("statement", "receipts", "authors")}
    with tempfile.TemporaryDirectory(prefix="dsi-adaptation-request-") as folder:
        path = Path(folder) / "request.json"
        path.write_text(canonical({**inputs, "context": context}), encoding="utf-8")
        result = subprocess.run(
            [str(executable), "models", "request", "qualification", str(path), "--catalogue", str(catalogue), "--min-version", str(min_version), "--at", review["as_of"]],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=30,
            check=False,
        )
        if result.returncode != 0:
            return False
        request = loads(result.stdout)
    return (
        get(request, "operation") == "model_qualify"
        and get(request, "audience") == "models"
        and get(request, "subject", "digest") == digest(statement)
        and get(request, "authors") == review["authors"]
    )


def _bound_problems(statement: Json, selected: Json, decision: Json, receipts: Sequence[Any], rehearsal: Any, now: str) -> list[str]:
    comparison = selected["comparison"]
    binding = get(statement, "binding")
    found = []
    if (
        statement["profile"] != comparison["profile"]
        or get(binding, "candidate") != comparison["candidate"]
        or digest(get(binding, "parts")) != comparison["configuration"]
        or statement["task_kind"] != comparison["task_kind"]
        or not scope_within(statement["scope"], comparison["scope"])
        or statement["max_context_tokens"] > comparison["context_tokens"]
    ):
        found.append("statement_for_other_comparison")
    issued, decided, prepared, valid, ends = [
        utc_ms(v)
        for v in (
            statement["issued_at"],
            decision["decided_at"],
            now,
            selected["valid_until"],
            statement["expires_at"],
        )
    ]
    if issued is None or decided is None or prepared is None or valid is None or ends is None or not decided <= issued <= prepared < ends <= valid:
        found.append("comparison_no_longer_valid")
    matches = [r for r in receipts if sealed(r) and digest(r) == selected["evidence"]]
    if len(matches) != 1:
        found.append("receipt_of_other_experiment")
    else:
        [receipt] = matches
        found.extend(evidence_links(receipt, comparison, selected["result"], decided_at=decision["decided_at"]))
        if receipt.get("measured_at") != selected["measured_at"] or receipt.get("expires_at") != selected["valid_until"]:
            found.append("receipt_measurement_changed")
        if receipt.get("open") != []:
            found.append("evaluation_open")
    if (
        get(rehearsal, "schema") != REHEARSAL
        or get(rehearsal, "comparison") != comparison["digest"]
        or get(rehearsal, "rehearsal_profile") != comparison["rehearsal_profile"]
        or get(rehearsal, "rolls_back_to") != comparison["rollback_profile"]
        or get(rehearsal, "approvals") != "stand-in"
        or get(rehearsal, "withdrawn") != comparison["corpus"]
        or any(not is_digest(get(rehearsal, k)) for k in ("state", "initial_head", "final_head"))
        or get(rehearsal, "initial_head") == get(rehearsal, "final_head")
    ):
        found.append("rehearsal_of_other_experiment")
    steps = get(rehearsal, "steps")
    if not exactly(steps, _STEPS) or any(steps[key] is not None for key in _STEPS):
        found.append("rollback_not_rehearsed")
    rehearsed = utc_ms(get(rehearsal, "rehearsed_at"))
    if rehearsed is None or decided is None or prepared is None or not decided <= rehearsed <= prepared:
        found.append("rehearsal_outside_review_window")
    return found


def package(
    statement: Json,
    *,
    receipts: Sequence[Any],
    decision: Any,
    rehearsal: Any,
    authors: Sequence[str],
    rollback_owner: Any,
    allowed_scope: Mapping[str, str],
    now: str,
    measurements: Sequence[Json] = (),
    verify_evidence: VerifyEvidence | None = None,
    verify_rehearsal: VerifyEvidence | None = None,
    verify_registry: VerifyEvidence | None = None,
) -> Json:
    """Everything that a person needs to decide. `ready_for_signature` is the strongest status, and it qualifies nothing."""
    if statement.get("schema") == REGISTRY_STATEMENT:
        found = statement_problems(_simulation_statement(statement))
    else:
        found = [*statement_problems(statement), "registry_binding_required"]
    valid_statement = not found
    if valid_statement:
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
    selected, problem = _selection(decision, measurements)
    if problem:
        found.append(problem)
    elif selected is not None and valid_statement:
        found.extend(_bound_problems(statement, selected, decision, receipts, rehearsal, now))
        evidence = {"measurements": list(measurements), "receipts": list(receipts), "decision": decision}
        if not found and not _verified(verify_evidence, evidence):
            found.append("evaluation_unverified")
        if not found and not _verified(verify_rehearsal, rehearsal):
            found.append("rollback_unverified")
        if not found and not _verified(verify_registry, {"statement": statement, "receipts": list(receipts), "authors": list(authors), "as_of": now}):
            found.append("registry_validation_required")
    if not authors or not all(map(is_identity, authors)) or not is_identity(rollback_owner):
        found.append("responsible_people_unknown")
    found = list(dict.fromkeys(found))
    return seal(
        {
            "schema": "dsi.adaptation-package/2",
            "status": "blocked" if found else "ready_for_signature",
            "problems": found,
            "statement": statement,
            "statement_digest": digest(statement),
            "evidence": {
                "decision": get(decision, "digest"),
                "rehearsal": get(rehearsal, "digest"),
                "measurement": get(selected, "digest"),
                "comparison": get(selected, "comparison", "digest"),
                "receipt": get(selected, "evidence"),
            },
            "rolls_back_to": get(rehearsal, "rolls_back_to"),
            "authors": list(authors),
            "rollback_owner": rollback_owner,
            "prepared_at": now,
            "signed": False,
            "qualified": False,
        }
    )
