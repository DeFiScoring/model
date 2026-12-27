"""The last check before a release is signed: was each record admitted through the authority?

A record states a decision digest, but that proves nothing. Only the ledger knows which decisions were used, and which
of them still stand.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from ...core.canonical import digest
from ...core.errors import DsiError, refuse
from ._values import text_order
from .record import subject_of_record
from .wire import assemble_release

Standing = Callable[[dict[str, Any]], str | None]
AdmissionOf = Callable[[Any], Mapping[str, Any] | None]


def _why_unproven(r: Any, standing: Standing, admission_of: AdmissionOf) -> str | None:
    try:
        subject = digest(subject_of_record(r))
    except DsiError:
        return "record_malformed"
    log = admission_of(r)
    context = log.get("context") if log else None
    if not log or not context:
        return "no_admission_context"
    if log.get("decision_digest") != r["data"]["decision_digest"] or log.get("decision_id") != r["provenance"]["decision_id"]:
        return "other_decision"
    why = standing({
        "operation": "knowledge_admit", "audience": "knowledge", **context, "input_digest": subject, "patch_digest": None,
        "subject": {"kind": "evidence", "digest": subject},
    })
    # Only None is a yes. Any other answer is a no.
    return None if why is None else f"admission_{why if isinstance(why, str) else 'unknown'}"


def unproven_admissions(records: Sequence[Any], *, standing: Standing | None = None, admission_of: AdmissionOf | None = None) -> list[dict[str, str]]:
    """[{record_id, reason}] for each record without a proven admission.

    standing(request) is the question to the ledger of the authority: None while the decision is recorded and nobody has
    withdrawn it, its reviewer or the key, else the reason. The outcome of a decision is not enough, because it stays
    "done" after a withdrawal. A port that has no answer must raise or give a reason, and must never return None.
    admission_of(record) reads the private admission log. It returns {context, decision_digest, decision_id}, or None.
    context is what the admission ran under: {purpose, actor, task_id, issue, repo, revision, authors}.
    """
    if not callable(standing) or not callable(admission_of):
        refuse("authority_missing")
    found = [(r, _why_unproven(r, standing, admission_of)) for r in records]
    bad = [{"record_id": _id_of(r), "reason": why} for r, why in found if why]
    return sorted(bad, key=lambda x: text_order(x["record_id"]))


def _id_of(r: Any) -> str:
    i = r.get("record_id") if isinstance(r, Mapping) else None
    return i if isinstance(i, str) else "undefined"


def build_proven_release(*, standing: Standing | None = None, admission_of: AdmissionOf | None = None, **release: Any) -> dict[str, Any]:
    """A release of records whose admissions the authority confirms. One record without proof stops the release."""
    bad = unproven_admissions(release["records"], standing=standing, admission_of=admission_of)
    if bad:
        refuse("admission_not_proven", f"{len(bad)} of {len(release['records'])} records")
    return assemble_release(**release)
