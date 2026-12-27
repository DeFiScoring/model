"""Turns an accepted patch into a draft experience record.

A merge proves that someone accepted a change. It proves neither the cause nor that the change fixed anything. So a draft
needs a stated diagnosis and three receipts, and what is missing is listed instead of guessed. Commit messages and pull
request texts are not read at all.

The draft is no experience yet. A person approves it through admit(), see admission.py and core/authority.py.
"""

from __future__ import annotations

from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ..core.canonical import u16
from ..core.errors import DsiError, fail, refuse
from ..core.git import changed_paths, is_ancestor, list_tree, resolve_commit
from ..core.kit import has_exactly, is_digest, is_int, trim
from ..core.times import iso, utc_ms
from .admission import assert_reproduced, check_experience
from .fingerprint import fingerprint
from .history import files_of, read_reverts, revert_of, revision_id

_DAY = 86_400_000
_CHANGE = ("schema", "repo", "pre_fix_sha", "post_fix_sha", "accepted_at_head", "paths", "files")


def accepted_change(*, clone: str | Path, repo: str, before: str, after: str, branch: str) -> dict[str, Any]:
    """The facts about an accepted change that Git can prove. before and after are commits, and after has to be on the accepted branch."""
    pre, post, head = (resolve_commit(clone, rev) for rev in (before, after, branch))
    if pre == post or not is_ancestor(clone, pre, post):
        refuse("change_malformed", "the first commit is not an ancestor of the second")
    if not is_ancestor(clone, post, head):
        refuse("change_not_accepted", "the commit is not on the accepted branch")
    if revert_of(clone, read_reverts(clone=clone, branch=head)["reverts"], pre=pre, post=post):
        refuse("change_reverted")
    return {
        "schema": "dsi.accepted-change.v1", "repo": repo, "pre_fix_sha": pre, "post_fix_sha": post, "accepted_at_head": head,
        "paths": [path for _, path in changed_paths(clone, pre, post)], "files": [e.path for e in list_tree(clone, post)],
    }


def _dict(x: Any) -> dict[str, Any]:
    return x if isinstance(x, dict) else {}


def _filled(x: Any) -> bool:
    return isinstance(x, str) and trim(x) != ""


def _some(x: Any) -> bool:
    return isinstance(x, list) and len(x) > 0


def _missing(change: dict[str, Any], diagnosis: dict[str, Any], failure: Any, verification: dict[str, Any], receipts: Sequence[Any]) -> list[str]:
    cause, test = _dict(diagnosis.get("cause")), verification.get("test")
    argv = _dict(test).get("argv")
    named = files_of(argv) if _some(argv) else []
    proven = {
        "root_cause": _filled(cause.get("id")) and _filled(cause.get("text")) and _filled(_dict(diagnosis.get("stated_by")).get("id")),
        "applicable_context": _some(diagnosis.get("applies_to")),
        # Where a lesson stops is part of the lesson. "None known" has to be written down as well.
        "contraindications": _some(diagnosis.get("contraindications")),
        "failure_signature": isinstance(failure, dict),
        "regression_test": _some(argv),
        "regression_test_in_source": test in (None, False, 0, "") or (len(named) > 0 and all(f in change["files"] for f in named)),
        "verification": is_digest(verification.get("patch_digest")) and is_digest(verification.get("fixture_digest"))
        and isinstance(verification.get("environment"), dict),
        "receipts": len(receipts) == 3,
    }
    return sorted((what for what, ok in proven.items() if not ok), key=u16)


def draft_from_accepted(
    *, change: Any, id: str, task_id: str, diagnosis: Any = None, failure: Any = None, verification: Any = None, receipts: Sequence[Any] = (),
    sources: Sequence[str] = (), supersedes: str | None = None, at: str, review_days: int = 180, exclusion: Any,
) -> dict[str, Any]:
    """Returns {status: "draft", experience} or {status: "insufficient", missing: [...]}.

    diagnosis: written by a person or a model that is named in stated_by, and never derived here:
      {stated_by: {id}, cause: {id, text}, applies_to: [scope], contraindications: [text], failed_attempts: [attempt ID]}
    failure: {test, error, message, frames}. verification: {test: {check_id, argv}, environment, patch_digest, fixture_digest}.
    sources: IDs of released records behind it, such as an incident report. Their revocation ends the entry.
    """
    now = utc_ms(at)
    if now is None or not is_int(review_days, 1) or review_days > 365:
        fail("usage", "invalid_arguments", "time")
    if not has_exactly(change, _CHANGE) or change["schema"] != "dsi.accepted-change.v1":
        refuse("change_malformed")
    d, v = _dict(diagnosis), _dict(verification)
    if missing := _missing(change, d, failure, v, receipts):
        return {"status": "insufficient", "missing": missing}
    symptom = fingerprint(**{k: failure.get(k) for k in ("test", "error", "message")}, frames=failure.get("frames", []))
    tries = d.get("failed_attempts")
    experience = {
        "schema": "dsi.experience.v1", "id": id, "kind": "repair", "task_id": task_id, "repo": change["repo"],
        "proposed_by": {"id": d["stated_by"]["id"]}, "scope": d["applies_to"], "counterevidence": d["contraindications"], "valid_from": at,
        "review_expires_at": iso(now + review_days * _DAY), "supersedes": supersedes,
        "parents": sorted({revision_id(change["repo"], change["post_fix_sha"]), *sources}, key=u16),
        "body": {
            "fingerprint": symptom["id"], "cause": {k: d["cause"][k] for k in ("id", "text")}, "failed_attempts": [] if tries is None else tries,
            "pre_fix_sha": change["pre_fix_sha"], "post_fix_sha": change["post_fix_sha"], "patch_digest": v["patch_digest"], "test": v["test"],
            "environment": v["environment"], "fixture_digest": v["fixture_digest"],
        },
    }
    check_experience(experience, exclusion)
    # Receipts that do not prove the repair are missing evidence. Every other refusal stays a refusal.
    try:
        assert_reproduced(experience, receipts, at)
    except DsiError as e:
        if e.code in ("not_reproduced", "not_independent"):
            return {"status": "insufficient", "missing": [e.code]}
        raise
    return {"status": "draft", "experience": experience}
