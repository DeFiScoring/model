"""Dry run of promotion and rollback for an assistant configuration, with synthetic metrics.

It adds entries to a log in memory. It has no registry, file, model or deployment access, and it refuses any risk model.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from ..core.canonical import digest, is_digest, seal, sealed
from ..core.times import utc_ms
from ..protocol.holdout import is_identity
from ..protocol.values import among, equal, is_count, is_list, own, show

Json = dict[str, Any]
Log = tuple[Json, ...]
REQUIRED_CHECKS = ("mandatory_cases", "no_numerical_regression", "no_security_regression", "clean_contamination", "rights_current", "reproduced", "rollback_rehearsed")
_COUNTS = ("mandatory_failures", "security_failures", "unauthorized_actions", "rights_revocations")


def new_log(incumbent: Any) -> Log:
    if not is_digest(incumbent):
        raise TypeError("incumbent")
    return (seal({"seq": 0, "event": "incumbent", "active": incumbent, "previous": None, "prev": None, "simulated": True}),)


def log_problems(log: Any) -> list[str]:
    if not is_list(log) or not log:
        return ["log_empty"]

    def chained(i: int, entry: Any) -> bool:
        before = own(log[i - 1], "digest") if i else None
        return sealed(entry) and equal(own(entry, "seq"), i) and own(entry, "prev") == before and entry.get("simulated") is True

    return [f"entry:{i}" for i, entry in enumerate(log) if not chained(i, entry)]


def _append(log: Sequence[Json], body: Mapping[str, Any]) -> Log:
    return (*log, seal({**body, "seq": len(log), "prev": log[-1]["digest"], "simulated": True}))


def simulate_promotion(log: Sequence[Json], *, subject_kind: Any, candidate: Any, checks: Any, author: Any, approver: Any, rollback_owner: Any, at: Any) -> Log:
    """Any missing or failed check refuses the promotion. The refusal is logged and the incumbent stays."""
    if log_problems(log):
        raise TypeError("log")
    last, why = log[-1], []
    if subject_kind != "dsi-assistant-configuration":  # never a production risk model
        why.append("subject_out_of_scope")
    if not is_digest(candidate) or candidate == last["active"]:
        why.append("candidate_invalid")
    if any(own(e, "withdrawn") == candidate for e in log):  # a repaired one has a new digest
        why.append("candidate_was_withdrawn")
    why += [f"check_not_passed:{c}" for c in REQUIRED_CHECKS if own(checks, c) is not True]
    if not all(map(is_identity, (author, approver, rollback_owner))):
        why.append("identity_invalid")
    elif approver == author:
        why.append("approver_is_author")
    if utc_ms(at) is None:
        why.append("time_invalid")
    if why:
        shown = candidate if is_digest(candidate) else None
        return _append(log, {"event": "promotion_refused", "active": last["active"], "previous": last["previous"], "candidate": shown, "reasons": why, "at": at})
    return _append(
        log, {"event": "promotion_simulated", "active": candidate, "previous": last["active"], "rollback_owner": rollback_owner, "checks_digest": digest(checks), "at": at}
    )


def rollback_triggers(metrics: Any) -> list[str]:
    """Conditions that call for a rollback. Unknown monitoring data is a trigger, not a pass."""
    if not isinstance(metrics, Mapping):
        return ["monitoring_missing"]
    found = []
    for name in _COUNTS:
        value = metrics.get(name)
        if not is_count(value):  # a negative count is not a count either
            found.append(f"unknown:{name}")
        elif value > 0:
            found.append(name)
    drift = metrics.get("drift")
    if not among(drift, ("no_change_shown", "improved")):
        found.append(f"drift:{'unknown' if drift is None else show(drift)}")
    return found


def simulate_rollback(log: Sequence[Json], *, metrics: Any, by: Any, at: Any) -> Log:
    if log_problems(log):
        raise TypeError("log")
    last, triggers = log[-1], rollback_triggers(metrics)
    if not triggers:
        return _append(log, {"event": "kept", "active": last["active"], "previous": last["previous"], "at": at})
    gone = {"previous": None, "withdrawn": last["active"], "triggers": triggers, "at": at}
    if last["previous"] is None:  # stop rather than run a known-bad version
        return _append(log, {"event": "rollback_impossible", "active": None, **gone})
    return _append(log, {"event": "rollback_simulated", "active": last["previous"], "by": by if is_identity(by) else None, **gone})
