"""What an attempt and a verified experience must contain, and what it takes to turn work into experience."""

from __future__ import annotations

import re
from collections.abc import Callable, Sequence
from functools import wraps
from typing import Any

from ..core.canonical import digest, u16len
from ..core.contracts import assert_contract, decision_allows, problems
from ..core.errors import DsiError, refuse
from ..core.kit import Authenticate, decision_from, has_exactly, is_digest, same_identity, secret_kind, trim
from ..core.times import is_utc, utc_ms
from ..knowledge.release.exclusion import excluded

KINDS = ("repair", "decision", "review_finding")
OUTCOMES = ("failed", "rejected", "unverified")
_ID = re.compile(r"[a-z][a-z0-9]*(?:[._:-][A-Za-z0-9]+)*")
_SHA = re.compile(r"[0-9a-f]{40}")
#: Names that only appear in evaluation or reviewer material. Such an entry is refused as a whole.
_BLIND = frozenset((
    "blind_prompt", "expected_answer", "answer_key", "gold", "holdout", "rubric", "reviewer_notes", "reviewer_secret", "system_prompt",
    "raw_prompt", "transcript",
))

_ATTEMPT = (
    "schema", "id", "task_id", "fingerprint", "hypothesis", "outcome", "why", "repo", "pre_fix_sha", "patch_digest", "receipt_digest",
    "environment", "produced_by", "recorded_at", "parents",
)
_COMMON = (
    "schema", "id", "kind", "task_id", "repo", "proposed_by", "scope", "counterevidence", "valid_from", "review_expires_at", "supersedes",
    "parents", "body",
)
_BODY = {
    "repair": ("fingerprint", "cause", "failed_attempts", "pre_fix_sha", "post_fix_sha", "patch_digest", "test", "environment", "fixture_digest"),
    "decision": ("statement", "rationale", "rejected_options", "citations"),
    "review_finding": ("statement", "subject_digest", "severity", "resolution", "citations"),
}


def _require(ok: bool, what: str) -> None:
    if not ok:
        refuse("memory_malformed", what)


def is_id(x: object) -> bool:
    return isinstance(x, str) and _ID.fullmatch(x) is not None


def is_sha(x: object) -> bool:
    return isinstance(x, str) and _SHA.fullmatch(x) is not None


def _is_text(x: object, longest: int = 2000) -> bool:
    return isinstance(x, str) and trim(x) != "" and u16len(x) <= longest


def _is_link(x: object) -> bool:
    return _is_text(x, 128)


def _is_list(x: object, ok: Callable[[Any], bool]) -> bool:
    return isinstance(x, list) and len(x) <= 64 and all(ok(e) for e in x)


def _malformed_when_unreadable[**P, T](check: Callable[P, T]) -> Callable[P, T]:
    """A value of an unexpected shape is a refusal like any other, and never an internal error."""

    @wraps(check)
    def run(*args: P.args, **kwargs: P.kwargs) -> T:
        try:
            return check(*args, **kwargs)
        except DsiError:
            raise
        except Exception as e:
            raise DsiError("refused", "memory_malformed") from e

    return run


def _no_secret_or_blind_name(v: Any) -> None:
    if isinstance(v, str):
        if secret_kind(v):
            refuse("secret_like_value")
    elif isinstance(v, dict):
        for k, x in v.items():
            if k.isascii() and k.lower() in _BLIND:
                refuse("evaluation_material")
            _no_secret_or_blind_name(x)
    elif isinstance(v, list | tuple):
        for x in v:
            _no_secret_or_blind_name(x)


def _no_private_material(value: Any, exclusion: Any) -> None:
    _no_secret_or_blind_name(value)
    _require(value is not None, "fields")
    record = value if isinstance(value, dict) else {}
    body = record.get("body")
    citations = body.get("citations") if isinstance(body, dict) else None
    parents = record.get("parents")
    _require(isinstance(citations, list | None) and isinstance(parents, list | None), "lists")
    if any(excluded(exclusion, {"citation": c}) for c in citations or []):
        refuse("evaluation_material")
    if excluded(exclusion, {**record, "original_ids": [record.get("id"), record.get("task_id"), *(parents or [])]}):
        refuse("evaluation_material")


def now_excluded(value: Any, exclusion: Any) -> bool:
    """True when current exclusions no longer allow a stored attempt or experience. The list can grow after the entry was written."""
    try:
        _no_private_material(value, exclusion)
    except Exception:
        return True
    return False


def node_of(id: str) -> str:
    """The name of an entry in the impact map. Every other input keeps its own ID.

    An ID starts with "exp." or "attempt.", so it can never be taken for a record or for the other kind.
    """
    return f"memory:{id}" if id.startswith("exp.") else f"attempt:{id}" if id.startswith("attempt.") else id


@_malformed_when_unreadable
def check_attempt(a: Any, exclusion: Any) -> dict[str, Any]:
    """Any actor can record an attempt, a model included. It stays unverified for ever."""
    _no_private_material(a, exclusion)
    _require(has_exactly(a, _ATTEMPT) and a["schema"] == "dsi.attempt.v1", "attempt fields")
    produced_by = a["produced_by"]
    _require(
        is_id(a["id"]) and a["id"].startswith("attempt.") and is_id(a["task_id"]) and is_digest(a["fingerprint"])
        and _is_text(a["hypothesis"]) and a["outcome"] in OUTCOMES and _is_text(a["why"]) and is_sha(a["pre_fix_sha"])
        and isinstance(a["environment"], dict), "attempt",
    )
    _require(
        all(x is None or is_digest(x) for x in (a["patch_digest"], a["receipt_digest"])) and is_utc(a["recorded_at"])
        and _is_list(a["parents"], _is_link) and isinstance(produced_by, dict) and produced_by.get("kind") in ("human", "model", "tool"), "attempt",
    )
    return a


def _check_repair(b: dict[str, Any]) -> None:
    cause, test = b["cause"], b["test"]
    _require(
        is_digest(b["fingerprint"]) and has_exactly(cause, ("id", "text")) and is_id(cause["id"]) and _is_text(cause["text"])
        and _is_list(b["failed_attempts"], is_id), "repair",
    )
    _require(
        is_sha(b["pre_fix_sha"]) and is_sha(b["post_fix_sha"]) and b["pre_fix_sha"] != b["post_fix_sha"] and is_digest(b["patch_digest"])
        and is_digest(b["fixture_digest"]) and isinstance(b["environment"], dict) and has_exactly(test, ("check_id", "argv"))
        and is_id(test["check_id"]) and _is_list(test["argv"], lambda s: isinstance(s, str)), "repair",
    )


def _is_rejected_option(o: Any) -> bool:
    return has_exactly(o, ("option", "reason")) and _is_text(o["option"]) and _is_text(o["reason"])


def _check_statement(kind: str, b: dict[str, Any], parents: list[str]) -> None:
    cited = _is_text(b["statement"]) and _is_list(b["citations"], lambda c: not problems("citation", c)) and b["citations"]
    _require(bool(cited), "a finding or decision needs a citation")
    # A released record names what can be revoked. The citation alone does not.
    _require(bool(parents) or all(c["kind"] != "document" for c in b["citations"]), "a document citation needs its record in parents")
    if kind == "decision":
        _require(_is_text(b["rationale"]) and _is_list(b["rejected_options"], _is_rejected_option), "decision")
    else:
        _require(
            is_digest(b["subject_digest"]) and b["severity"] in ("high", "medium", "low")
            and b["resolution"] in ("fixed", "accepted_risk", "not_a_defect"), "review finding",
        )


@_malformed_when_unreadable
def check_experience(x: Any, exclusion: Any) -> dict[str, Any]:
    _no_private_material(x, exclusion)
    _require(
        has_exactly(x, _COMMON) and x["schema"] == "dsi.experience.v1" and x["kind"] in KINDS and has_exactly(x["body"], _BODY[x["kind"]]), "fields",
    )
    proposer = x["proposed_by"]
    _require(
        is_id(x["id"]) and x["id"].startswith("exp.") and is_id(x["task_id"]) and _is_text(x["repo"], 140)
        and isinstance(proposer, dict) and is_id(proposer.get("id")) and _is_list(x["scope"], lambda s: _is_text(s, 512)) and len(x["scope"]) > 0
        and _is_list(x["counterevidence"], _is_text), "header",
    )
    starts, ends, replaces = utc_ms(x["valid_from"]), utc_ms(x["review_expires_at"]), x["supersedes"]
    _require(
        starts is not None and ends is not None and ends > starts and (replaces is None or (is_id(replaces) and replaces != x["id"]))
        and _is_list(x["parents"], _is_link), "dates or links",
    )
    if x["kind"] == "repair":
        _check_repair(x["body"])
    else:
        _check_statement(x["kind"], x["body"], x["parents"])
    return x


def experience_subject(x: dict[str, Any], receipts: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """What the human approves: the whole entry and the exact receipts behind it."""
    return {"schema": "dsi.experience-subject.v1", "experience": digest(x), "receipts": [digest(r) for r in receipts]}


def _outcome_of(receipt: dict[str, Any], test: dict[str, Any]) -> str | None:
    return next((c["outcome"] for c in receipt["checks"] if c["id"] == test["check_id"] and c["argv"] == test["argv"]), None)


def assert_reproduced(x: dict[str, Any], receipts: Sequence[dict[str, Any]], at: str) -> None:
    """Raises unless the receipts prove the repair. Three receipts, in this order:

    before   the test on the unfixed commit. It must fail there.
    after    the patch on the same commit, run by an independent verifier. Everything must pass.
    fixture  the regression fixture with its negative example. Everything must pass.
    """

    def need(ok: bool, why: str) -> None:
        if not ok:
            refuse("not_reproduced", why)

    for r in receipts:
        assert_contract("receipt", r)
    b = x["body"]
    need(len(receipts) == 3, "three receipts are required")
    before, after, fixture = receipts
    need(all(r["repo"] == x["repo"] and r["base_sha"] == b["pre_fix_sha"] for r in receipts), "a receipt is for another commit")
    need(_outcome_of(before, b["test"]) == "failed", "the test did not fail before the fix")
    need(
        after["subject"] == {"kind": "patch", "digest": b["patch_digest"]} and after["result"] == "passed" and _outcome_of(after, b["test"]) == "passed",
        "the fix did not pass",
    )
    need(fixture["subject"] == {"kind": "replay", "digest": b["fixture_digest"]} and fixture["result"] == "passed", "the regression fixture did not pass")
    # Who wrote the patch cannot verify it, and cannot verify the fixture for it either, whoever wrote that one.
    for r in (after, fixture):
        writers = (r["author"]["id"], after["author"]["id"], x["proposed_by"]["id"])
        if not r["independent"] or r["verifier"]["kind"] == "model" or any(same_identity(r["verifier"]["id"], w) for w in writers):
            refuse("not_independent")
    now = utc_ms(at)
    ends = [utc_ms(r["finished_at"]) for r in receipts]
    need(now is not None and all(e is not None and e <= now for e in ends), "a receipt is from the future")


def assert_independently_reviewed(x: dict[str, Any], receipts: Sequence[dict[str, Any]], at: str) -> None:
    """A signed admission is separate from the independent check of a decision or review finding."""
    now = utc_ms(at)
    wanted = {("packet", digest(x))} if x["kind"] == "decision" else {("patch", x["body"]["subject_digest"]), ("packet", digest(x))}
    revisions = {c["commit"] for c in x["body"]["citations"] if c["kind"] != "document" and c["repo"] == x["repo"]}
    for r in receipts:
        assert_contract("receipt", r)
        finished = utc_ms(r["finished_at"])
        if (
            r["repo"] == x["repo"] and (not revisions or r["base_sha"] in revisions) and (r["subject"]["kind"], r["subject"]["digest"]) in wanted
            and r["result"] == "passed" and r["independent"] is True and now is not None and finished is not None and finished <= now
            and r["verifier"]["kind"] != "model"
            and not any(same_identity(r["verifier"]["id"], who) for who in (x["proposed_by"]["id"], r["author"]["id"]))
        ):
            return
    refuse("independent_review_required")


def admit_experience(
    *, experience: Any, receipts: Sequence[dict[str, Any]] = (), decision: Any, exclusion: Any, authenticate: Authenticate | None = None,
    simulated: bool = False, at: str,
) -> dict[str, Any]:
    """authenticate: see decision_from() in core/kit.py. Without it nothing is admitted, except with simulated=True, which is for tests."""
    x = check_experience(experience, exclusion)
    if authenticate is None and simulated is not True:
        refuse("authentication_required")
    if x["kind"] == "repair":
        assert_reproduced(x, receipts, at)
    elif authenticate is not None:
        assert_independently_reviewed(x, receipts, at)
    else:
        for r in receipts:
            assert_contract("receipt", r)
    subject = experience_subject(x, receipts)
    decision = decision_from(authenticate, decision, {"purpose": "experience_admit", "subject": subject, "at": at})
    ok, reason = decision_allows(decision, kind="human-approval", subject_kind="evidence", subject=subject, at=at)
    if not ok:
        refuse("not_admitted", reason)
    prior = [x["proposed_by"]["id"], *(r["author"]["id"] for r in receipts)]
    if authenticate is not None:
        prior.extend(r["verifier"]["id"] for r in receipts if r["independent"] is True)
    if any(same_identity(decision["decided_by"]["id"], who) for who in prior):
        refuse("self_review")
    return {
        "experience": x, "receipt_digests": [digest(r) for r in receipts], "decision_digest": digest(decision),
        "authenticated": authenticate is not None,
    }
