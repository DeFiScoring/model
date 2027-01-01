"""Independent review of the claims that the fixed rules could not settle.

A person can accept a claim, when their decision is authenticated. A model can only object: two models can share the same
mistake, so its agreement is counted and changes nothing. One objection from anybody withholds the claim.
"""

from __future__ import annotations

import unicodedata
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from ..core.canonical import digest, sha256
from ..core.contracts import assert_contract
from ..core.errors import fail
from ..core.kit import decision_from, trim
from ..core.times import utc_ms
from .ask import answer_receipt

Json = dict[str, Any]
_REFERENCES = ("calculation", "verification")


def _subject_of(a: Json, c: Json) -> str:
    return digest({
        "schema": "dsi.claim-review-subject.v1", "question": a["question"], "repo": a["repo"], "revision": a["revision"], "release": a["release"],
        "text": c["text"], "quote": c["quote"], "evidence": c["evidence"],
        **{k: c[k] for k in _REFERENCES if k in c},
    })


def review_packet(answer: Json) -> Json:
    """What a reviewer gets: the claim, its quote and where to read it. It does not say what the author or another reviewer thought."""
    cited = {e["id"]: e["citations"] for e in answer["evidence"]}
    return {
        "schema": "dsi.claim-review-packet.v1", "question": answer["question"], "repo": answer["repo"], "revision": answer["revision"],
        "release": answer["release"],
        "items": [
            {
                "subject": _subject_of(answer, c), "claim": c["text"], "quote": c["quote"], "citations": [x for id in c["evidence"] for x in cited.get(id, [])],
                "look_for": c["questions"], "ask": "Do the cited lines, read in full, say this? Answer allow, deny or abstain.",
                **{k: c[k] for k in _REFERENCES if k in c},
            }
            for c in answer["claims"] if c["support"] == "needs_review"
        ],
    }


def _spelling(name: str) -> str:
    """Without signatures a name proves nothing, and a claim cannot become "reviewed". Then only the spelling is compared."""
    return trim(unicodedata.normalize("NFKC", name)).lower()


class _Reader:
    """Reads one decision after the other and keeps what counts, by claim and by person."""

    def __init__(self, open_claims: set[str], authenticate: Any, who: Callable[[str], str | None], author_ids: Sequence[str], at: str) -> None:
        self.refused: list[Json] = []
        self.by: dict[str, dict[str, Json]] = {}
        self._open, self._authenticate, self._who, self._at = open_claims, authenticate, who, at
        self._authors, self._now = [who(x) for x in author_ids], utc_ms(at)

    def read(self, n: int, given: Any) -> None:
        subject, envelope = None, given
        if self._authenticate is not None:
            subject, envelope = (given.get("subject"), given.get("envelope")) if isinstance(given, Mapping) else (None, None)
            if not isinstance(subject, str) or subject not in self._open:
                self.refused.append({"n": n, "reason": "other_subject"})
                return
        try:
            d = assert_contract("decision", decision_from(self._authenticate, envelope, {"purpose": "claim-review", "subject": subject, "at": self._at}))
        except Exception:
            # Whatever the check of a signature raises, the decision does not count.
            self.refused.append({"n": n, "reason": "decision_not_valid"})
            return
        if why := self._problem(d, subject):
            self.refused.append({"n": n, "reason": why})
            return
        said, person = self.by.setdefault(d["subject"]["digest"], {}), self._who(d["decided_by"]["id"])
        # A reviewer who said both things has not decided. The objection stands.
        if person is not None and (person not in said or d["outcome"] == "deny"):
            said[person] = d

    def _problem(self, d: Json, subject: str | None) -> str | None:
        about, person = d["subject"]["digest"], self._who(d["decided_by"]["id"])
        if d["kind"] != "review":
            return "not_a_review"
        if about not in self._open or (subject is not None and about != subject):
            return "other_subject"
        if None in self._authors:
            return "author_unknown"
        if person is None:
            return "reviewer_unknown"
        if person in self._authors:
            return "reviewer_is_author"
        start, end = utc_ms(d["decided_at"]), utc_ms(d["expires_at"])
        inside = self._now is not None and start is not None and end is not None and start <= self._now < end
        return None if inside else "outside_its_time"


def apply_reviews(
    answer: Json, decisions: Sequence[Any], *, authenticate: Any = None, identity_of: Callable[[str], str | None] | None = None,
    author_ids: Sequence[str] = ("model.local",), at: str, query: Mapping[str, Any], ctx: Mapping[str, Any], redact_notes: bool = False,
) -> Json:
    """decisions: Decision v1 objects of kind "review". With authenticate: {subject, envelope}, where subject is the one of the
    packet item that was reviewed. authenticate(envelope, {purpose, subject, at}) returns the decision or raises.

    author_ids: the actors that wrote the answer. They cannot review it under any name.
    identity_of(name): who is behind a name, or None when it is not registered, as in the trust policy. It is required with
    authenticate, because two names can belong to one person.
    """
    if authenticate is not None and not callable(identity_of):
        fail("usage", "identities_required")
    subjects = {_subject_of(answer, c) for c in answer["claims"] if c["support"] == "needs_review"}
    reader = _Reader(subjects, authenticate, identity_of or _spelling, author_ids, at)
    for n, given in enumerate(decisions):
        reader.read(n, given)
    kept, rejected = [], list(answer["rejected_claims"])
    for c in answer["claims"]:
        said = list(reader.by.get(_subject_of(answer, c), {}).values())
        if not said:
            kept.append(c)
        elif any(d["outcome"] == "deny" for d in said):
            rejected.append({"claim_digest": sha256(c["text"]), "reason": "reviewer_objected"})
        else:
            by = {kind: sum(d["outcome"] == "allow" and d["decided_by"]["kind"] == kind for d in said) for kind in ("human", "model")}
            review = {
                "accepted_by_people": by["human"], "accepted_by_models": by["model"], "authenticated": authenticate is not None,
                "decisions": sorted(map(digest, said)),
            }
            kept.append({**c, "support": "reviewed" if by["human"] and authenticate is not None else "needs_review", "review": review})
    old = {k: v for k, v in answer.items() if k != "receipt"}
    waiting = sum(c["support"] == "needs_review" for c in kept)
    body = {**old, "claims": kept, "claims_to_review": waiting, "rejected_claims": rejected, "refused_reviews": reader.refused}
    if redact_notes and len(rejected) > len(answer["rejected_claims"]):
        notes = answer["unchecked_model_notes"]
        body["unchecked_model_notes"] = {k: [] for k in notes}
        body["notes_withheld"] += sum(map(len, notes.values()))
    if not kept and not old["facts"]:
        body |= {"status": "abstained", "abstention_reason": old["abstention_reason"] or "no_claim_was_supported", "answered_by": None}
    receipt = answer["receipt"]
    return {**body, "receipt": answer_receipt(body, query=query, input_digests=receipt["input_digests"], ctx=ctx, role=receipt["author"]["role"])}
