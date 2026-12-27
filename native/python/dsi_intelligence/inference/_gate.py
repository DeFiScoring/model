"""Decides whether a pinned upstream file may be used. Reading it for analysis is never gated here.

A private copy of the rule in the legacy `compat` module, which stays outside this package. Only upstream.py uses it.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ..core.canonical import digest
from ..core.contracts import decision_allows


def review_subject(path: str, sha256: str, licence: str) -> dict[str, str]:
    """The exact object a person approves. Changing the file, its path or the licence result changes the digest."""
    return {"schema": "dsi.compat-review-subject.v1", "path": path, "sha256": sha256, "licence": licence}


def import_gate(lock: dict[str, Any], reviews: dict[str, Any], path: str, *, at: str, drifted_paths: Sequence[str] | None = None) -> dict[str, Any]:
    """drifted_paths: paths known to differ at the revision in use. Without the list nobody compared the revisions, so nothing is allowed."""

    def refuse(reason: str) -> dict[str, Any]:
        return {"path": path, "allowed": False, "reason": reason}

    a = lock["artifacts"].get(path)
    if a is None:
        return refuse("not_in_lock")
    if a.get("presence") != "present":
        return refuse(f"artifact_{a.get('presence')}")
    if path in (drifted_paths or ()):
        return refuse("upstream_drift")
    rows = [r for r in reviews["reviews"] if r.get("path") == path]
    if not rows:
        return refuse("review_missing")
    rows = [r for r in rows if r.get("sha256") == a["sha256"]]
    if not rows:
        return refuse("review_is_for_other_bytes")
    reason = "review_missing"
    for r in rows:
        if r.get("licence") != "cleared":
            reason = "licence_not_cleared"
            continue
        subject = review_subject(path, a["sha256"], r["licence"])
        ok, reason = decision_allows(r.get("decision"), kind="human-approval", subject_kind="contract", subject=subject, at=at)
        if ok:
            return refuse("drift_not_checked") if drifted_paths is None else {"path": path, "allowed": True, "reason": "approved", "review_digest": digest(r)}
    return refuse(reason)
