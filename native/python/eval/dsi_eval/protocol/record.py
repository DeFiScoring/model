"""Qualification records.

Four scales use similar names for different things, so a record names its track, and a result on one track never
answers for another:

  autonomy-stage  what an agent may do unattended (epic #1, stages.v1.json)
  tracker-level   L0-L5 of the DSI tracker: research intelligence to continuously improving
  website-level   L0-L5 of the website contract: registered to sustained
  role            one specialist role with its own cases
  capability      one named component or calculation
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from ..core.canonical import canonical, digest, is_digest, loads, same, seal, sealed
from ..core.contracts import decision_allows
from ..core.times import utc_ms
from .holdout import is_identity
from .values import get, in_order, is_list, own, text

SCHEMA = "dsi.qualification-record/1"
_LEVEL, _SLUG = re.compile("L[0-5]"), re.compile("[a-z][a-z0-9-]{2,60}")
TRACKS: Mapping[str, re.Pattern[str]] = {"autonomy-stage": re.compile("S[1-5]"), "tracker-level": _LEVEL, "website-level": _LEVEL, "role": _SLUG, "capability": _SLUG}
STATUSES = ("qualified", "provisional", "failed", "blocked", "unrun")
# What was measured, exactly. A part that does not exist is {"none": "why"}, never left out.
PARTS = ("model", "corpus", "policy", "runtime", "methodology", "evaluation")
# Changes that do not end a qualification must be listed here, with a reason. There are none yet.
IMMATERIAL: Mapping[str, str] = {}
_VAGUE = re.compile("latest|main|head|default", re.IGNORECASE)

IdentityOf = Callable[[str], Any]
VerifyDecision = Callable[[Any], Any]


def _exact_part(part: Any) -> bool:
    if not isinstance(part, Mapping):
        return False
    if len(part) == 1:
        return text(part.get("none"))
    return len(part) == 2 and text(part.get("id")) and not _VAGUE.fullmatch(part["id"]) and is_digest(part.get("digest"))


def subject_problems(subject: Any) -> list[str]:
    if not isinstance(subject, Mapping):
        return ["missing"]
    found = [f"{k}_missing" for k in PARTS if k not in subject]
    for name, part in subject.items():
        if name not in PARTS:
            found.append(f"{name}_unknown")
        elif not _exact_part(part):
            found.append(f"{name}_not_exact")
    if isinstance(subject.get("evaluation"), Mapping) and "none" in subject["evaluation"]:
        found.append("evaluation_not_exact")
    return found


def record(
    *, track: str, target: str, scope: str, status: str, reasons: Sequence[str], recorded_at: str, subject: Any = None, evidence: Sequence[str] = (), valid_until: str | None = None
) -> dict[str, Any]:
    """A record with any status except `qualified`. That one comes from authorize() only."""
    form, start, end = TRACKS.get(track), utc_ms(recorded_at), utc_ms(valid_until)
    if form is None or not isinstance(target, str) or not form.fullmatch(target):
        raise TypeError("track_or_target")
    if status == "qualified":
        raise TypeError("a record cannot declare itself qualified")
    if status not in STATUSES or not isinstance(scope, str) or not scope.strip() or start is None:
        raise TypeError("record")
    if not is_list(reasons) or not reasons or not all(text(r) for r in reasons):
        raise TypeError("record")
    if not is_list(evidence) or not all(is_digest(e) for e in evidence):
        raise TypeError("evidence digests")
    if status in ("provisional", "failed") and (not evidence or subject_problems(subject)):
        raise TypeError("a measured status needs its evidence and exact subject")
    if status in ("unrun", "blocked") and evidence:
        raise TypeError("nothing was measured")
    if status == "provisional" and (end is None or end <= start):
        raise TypeError("valid_until")
    return seal(
        {
            "schema": SCHEMA,
            "track": track,
            "target": target,
            "scope": scope,
            "status": status,
            "reasons": list(reasons),
            "subject": subject,
            "evidence": list(evidence),
            "recorded_at": recorded_at,
            "valid_until": valid_until,
            "authorized_by": None,
            "decision_digest": None,
        }
    )


def _plain_name(value: Any) -> str:
    """Spelling never makes two people out of one: composed letters, invisible characters, case and spaces do not count."""
    if not isinstance(value, str):
        return ""
    visible = "".join(c for c in unicodedata.normalize("NFKC", value) if unicodedata.category(c) != "Cf")
    return " ".join(visible.split()).lower()


def decider_problem(
    identity_of: IdentityOf | None,
    decider: str,
    others: Sequence[str],
    *,
    distinct_parties: bool = False,
) -> str | None:
    """Is the decider somebody else than all of `others`?

    identity_of(id) gives the registered identity behind a name, or None. Two names of one person have the same
    identity. A name that nobody registered is refused, because it could be a second name.
    """
    if not callable(identity_of):
        return "identities_unchecked"
    try:
        found = [identity_of(name) for name in (decider, *others)]
    except Exception:
        return "identities_unchecked"
    me, *rest = map(_plain_name, found)
    if not me or not all(rest):
        return "identity_unregistered"
    if me in rest:
        return "decider_not_independent"
    if distinct_parties and len(rest) != len(set(rest)):
        return "parties_not_separate"
    return None


def verified(verify_decision: VerifyDecision | None, decision: Any) -> bool:
    """Only an exact True from the caller's verifier counts. It gets a copy."""
    if not callable(verify_decision):
        return False
    try:
        return verify_decision(loads(canonical(decision))) is True
    except Exception:
        return False


def _within(now: Any, start: Any, end: Any) -> bool:
    at, first, last = utc_ms(now), utc_ms(start), utc_ms(end)
    return at is not None and first is not None and last is not None and first <= at < last


def _refusal_to_authorize(r: Any, decision: Any, verify: VerifyDecision | None, identity_of: IdentityOf | None, authors: Any, now: str) -> str | None:
    if not sealed(r) or r.get("schema") != SCHEMA or r.get("status") != "provisional":
        return "record_not_provisional"
    if not _within(now, r.get("recorded_at"), r.get("valid_until")):
        return "record_expired"
    if not is_list(authors) or not authors or not all(is_identity(a) for a in authors):
        return "authors_unknown"
    if not callable(verify):
        return "decision_unverified"
    allowed, why = decision_allows(decision, kind="human-approval", subject_kind="evidence", subject=r, at=now)
    if not allowed:
        return f"decision_{why}"
    by = decision["decided_by"]
    if by["role"] != "human-owner" or by["kind"] != "human":
        return "decision_not_by_owner"
    if by["id"] in authors:
        return "decider_not_independent"
    return decider_problem(identity_of, by["id"], authors) or (None if verified(verify, decision) else "decision_unverified")


def authorize(
    r: Any, *, decision: Any, authors: Any, now: str, verify_decision: VerifyDecision | None = None, identity_of: IdentityOf | None = None
) -> dict[str, Any]:  # fmt: skip
    """A person's decision about exactly this provisional record. authors: everyone who built, ran or evaluated it."""
    refused = _refusal_to_authorize(r, decision, verify_decision, identity_of, authors, now)
    if refused:
        return {"ok": False, "reason": refused, "record": r}
    return {"ok": True, "reason": None, "record": seal({**r, "status": "qualified", "authorized_by": decision["decided_by"]["id"], "decision_digest": digest(decision)})}


def changed(r: Any, subject: Any) -> list[str]:
    """Parts that differ from what was measured. A part that cannot be read counts as changed."""
    if subject_problems(subject):
        return ["subject_unknown"]
    return in_order(k for k in PARTS if not same(get(r, "subject", k), subject[k]) and k not in IMMATERIAL)


def holds(r: Any, *, track: str, target: str, scope: str, subject: Any, now: str) -> dict[str, Any]:
    """Does this record answer the question? Only for the same track, target and scope, while valid and unchanged."""

    def problem() -> str | None:
        if not sealed(r) or r.get("schema") != SCHEMA:
            return "record_not_sealed"
        for name, wanted in (("track", track), ("target", target), ("scope", scope)):
            if own(r, name) != wanted:
                return f"other_{name}"
        if r.get("status") != "qualified":
            return f"status_{r.get('status')}"
        if parts := changed(r, subject):
            return f"invalidated:{','.join(parts)}"
        return None if _within(now, r.get("recorded_at"), r.get("valid_until")) else "record_expired"

    reason = problem()
    return {"ok": reason is None, "reason": reason}
