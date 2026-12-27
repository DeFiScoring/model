"""Admission: one candidate passage + a use grant + a human decision -> one knowledge record.

The record has the wire shape of intel.knowledge-record v1. The document citation travels inside `data`, so a document
keeps its own locator and never gets an invented Git path, commit or line.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any, NoReturn

from ...core.canonical import canonical, digest, sha256, u16, u16len
from ...core.contracts import assert_contract, decision_allows
from ...core.errors import refuse
from ...core.jsre import js
from ...core.kit import SOURCE_KEY, Authenticate, decision_from, has_exactly, is_digest, is_int, same_identity, secret_kind, trim
from ...core.times import is_utc
from ._values import SHA, matches, ms, one, parse_json
from .exclusion import excluded

#: embedding is a separate right: permission to quote a passage does not permit a vector of it.
USES = ("storage", "indexing", "rag", "embedding", "training", "redistribution")
CONFIDENCE = ("high", "medium", "low", "unrated")
RECORD_ID = js(r"^[a-z][a-z0-9_.:-]{2,127}$")
_TOKEN = js(r"^[a-z][a-z0-9_-]{0,63}$")
_KIND = js(r"^[a-z][a-z0-9-]{0,63}$")
_CANDIDATE = js(r"^cnd_[A-Za-z0-9_-]{4,60}$")
_RECORD_FIELDS = ("class", "data", "depends_on", "evidence", "kind", "provenance", "record_id", "schema", "title", "version")
_DATA_FIELDS = (
    "access_class", "citation", "claim", "confidence", "decision_checked", "decision_digest", "family", "grant", "injection_suspect", "lineage",
    "original_ids", "passage_digest", "review_expires_at", "source_state", "stance", "supersedes", "text", "valid_from",
)
_GRANT_FIELDS = (
    "schema", "grant_id", "source_id", "licence", "rights", "purposes", "audience", "granted_by", "reviewer", "issued_at", "expires_at",
)
_ACCESS = ("programme-internal", "restricted", "public")
_STATES = ("proposed", "verified", "rejected", "superseded", "unclassified")
_NO_LICENCE = ("unknown", "none", "n/a", "unlicensed", "tbd")


def _named(value: object) -> bool:
    return isinstance(value, str) and trim(value) != ""


def check_grant(g: Any) -> dict[str, Any]:
    if not has_exactly(g, _GRANT_FIELDS) or g["schema"] != "dsi.grant.v1":
        refuse("grant_malformed", "fields")
    if not matches(_TOKEN, g["grant_id"]) or not matches(SOURCE_KEY, g["source_id"]):
        refuse("grant_malformed", "ids")
    if not _named(g["licence"]) or (trim(g["licence"]).isascii() and trim(g["licence"]).lower() in _NO_LICENCE):
        refuse("licence_missing")
    rights = g["rights"]
    if not has_exactly(rights, USES) or not all(isinstance(v, bool) for v in rights.values()):
        refuse("grant_malformed", "rights")
    if rights["rag"] and not (rights["storage"] and rights["indexing"]):
        refuse("grant_malformed", "rag needs storage and indexing")
    if rights["embedding"] and not rights["indexing"]:
        refuse("grant_malformed", "embedding needs indexing")
    for names in (g["purposes"], g["audience"]):
        if not isinstance(names, list) or not 1 <= len(names) <= 16 or not all(matches(_TOKEN, x) for x in names):
            refuse("grant_malformed", "purpose or audience")
    if not _named(g["granted_by"]) or not _named(g["reviewer"]):
        refuse("grant_malformed", "people")
    if same_identity(g["granted_by"], g["reviewer"]):
        refuse("self_review", "the grant")
    if not ms(g["issued_at"]) < ms(g["expires_at"]):
        refuse("grant_malformed", "dates")
    return g


def grant_in_force(g: dict[str, Any], at: float) -> bool:
    return ms(g["issued_at"]) <= at < ms(g["expires_at"])


def grant_allows(g: dict[str, Any], *, use: str, purpose: str, audience: str, at: float) -> str | None:
    """None when a grant permits this exact use now, else the reason. Anything unstated is a denial. at is in ms."""
    if use not in USES or g["rights"].get(use) is not True:
        return "right_not_granted"
    if purpose not in g["purposes"]:
        return "purpose_not_granted"
    if audience not in g["audience"]:
        return "audience_not_granted"
    return None if grant_in_force(g, at) else "grant_expired"


_NEEDED_FRAMING = ("kind", "title", "depends_on", "confidence", "valid_from", "review_expires_at")
_FRAMING = frozenset({*_NEEDED_FRAMING, "supersedes", "claim", "stance"})


def _or(value: Any, default: Any) -> Any:
    return default if value is None else value


def _framed(f: Any) -> dict[str, Any]:
    """One form for one framing, so that the subject can be computed again from the record. A field that no record holds is refused."""
    if not isinstance(f, dict) or not _FRAMING.issuperset(f) or not all(k in f for k in _NEEDED_FRAMING):
        refuse("framing_malformed")
    if not isinstance(f["depends_on"], list | tuple) or not all(isinstance(d, str) for d in f["depends_on"]):
        refuse("framing_malformed")
    return {
        **{k: f[k] for k in _NEEDED_FRAMING}, "depends_on": sorted(f["depends_on"], key=u16),
        "supersedes": _or(f.get("supersedes"), []), "claim": _or(f.get("claim"), ""), "stance": _or(f.get("stance"), ""),
    }


def admission_subject(*, candidate: Mapping[str, Any], grant: Any, framing: Any) -> dict[str, Any]:
    """What the reviewer approves. Any change to the passage, its citation, the grant or the framing needs a new decision."""
    c = candidate
    return {
        "schema": "dsi.admission-subject.v2",
        **{k: c[k] for k in ("candidate_id", "citation", "passage_digest", "source_state", "access_class", "lineage")},
        "family": _or(c.get("family"), ""), "original_ids": _or(c.get("original_ids"), []),
        "injection_suspect": c.get("injection_suspect") is True, "grant": digest(grant), "framing": _framed(framing),
    }


def _head(s: str, units: int) -> str:
    """The first UTF-16 units of a text, without half of a character at the end."""
    cut = s if len(s) * 2 <= units else s.encode("utf-16-le", "surrogatepass")[: units * 2].decode("utf-16-le", "surrogatepass")
    return cut[:-1] if cut and "\ud800" <= cut[-1] <= "\udbff" else cut


def _evidence_of(citation: Mapping[str, Any], text: str) -> list[dict[str, str]]:
    of = _or(citation.get("text_digest"), citation.get("span_sha256"))
    return [{"digest": f"sha256:{of}", "quote": _head(text, 200)}]


def record_id(candidate: Mapping[str, Any]) -> str:
    """One cited passage has one ID, in every generation."""
    return _record_id(candidate["citation"], candidate["passage_digest"])


def _record_id(citation: Any, passage: str) -> str:
    return f"doc.{digest({'citation': citation, 'passage': passage})[:40]}"


def admit(
    *, candidate: dict[str, Any], grant: Any, framing: Any, decision: Any, decision_id: int, exclusion: Any,
    resolve: Callable[[Any], str | None], current: Callable[[Any], Any], at: str,
    authenticate: Authenticate | None = None, simulated: bool = False, principal: Callable[[str], str | None] | None = None,
) -> dict[str, Any]:
    """One record, or a refusal.

    framing: {kind, title, depends_on, confidence, valid_from, review_expires_at, supersedes, claim?, stance?}.
    decision_id is the position of the decision in the private admission log. resolve(citation) returns the cited text
    from the source store, and current(candidate) returns the candidate as the store has it now. Both come from the
    intake module: resolve_citation() and current_candidate().

    authenticate: see kit.decision_from(). Without it nothing is admitted, except with simulated=True, which is for
    tests. The release signature does not replace it, because it signs what is already admitted. The record says in
    decision_checked whether it was there. That is a note for the reader and no proof: gate.py asks the ledger.
    principal(name) returns the registered ID of a person, or None. Without it, the self-review check compares spellings.
    """
    c = candidate

    def who(name: str) -> str:
        if principal is None:
            return name
        known = principal(name)
        return refuse("person_not_registered") if known is None else known

    check_grant(grant)
    if excluded(exclusion, c):
        refuse("evaluation_material")
    if c["access_class"] == "withheld":
        refuse("access_class_withheld")
    if sha256(c["text"]) != c["passage_digest"]:
        refuse("passage_digest_mismatch")
    if secret_kind(c["text"]):
        refuse("secret_like_value")
    assert_contract("citation", c["citation"])
    # A candidate can be corrected or withheld after it was listed. Its labels also have to be the store's own.
    if digest(current(c)) != digest(c):
        refuse("candidate_not_current")
    # The citation must lead back to exactly this text. This catches a swapped object, text or passage digest.
    if resolve(c["citation"]) != c["text"]:
        refuse("citation_does_not_resolve")
    if grant["source_id"] not in (c["citation"].get("source_id"), c.get("parent_source_id")):
        refuse("grant_for_other_source")
    if not grant["rights"]["storage"] or not grant_in_force(grant, ms(at)):
        refuse("grant_not_in_force")
    if authenticate is None and simulated is not True:
        refuse("authentication_required")
    subject = admission_subject(candidate=c, grant=grant, framing=framing)
    decision = decision_from(authenticate, decision, {"purpose": "knowledge_admit", "subject": subject, "at": at})
    allowed, reason = decision_allows(decision, kind="human-approval", subject_kind="evidence", subject=subject, at=at)
    if not allowed:
        refuse("not_admitted", reason)
    if any(same_identity(who(decision["decided_by"]["id"]), who(name)) for name in (c.get("exported_by"), grant["granted_by"])):
        refuse("self_review", "the admission")
    # Who exported a source cannot be the one who checked its rights.
    if same_identity(who(grant["reviewer"]), who(c.get("exported_by"))):
        refuse("self_review", "the rights review")
    f = subject["framing"]
    return check_record({
        "schema": "intel.knowledge-record", "version": 1, "class": "admitted-knowledge", "kind": f["kind"], "title": f["title"],
        "record_id": record_id(c), "depends_on": f["depends_on"], "evidence": _evidence_of(c["citation"], c["text"]),
        "provenance": {"candidate_id": c["candidate_id"], "decision_id": decision_id},
        "data": {
            "text": c["text"], "passage_digest": c["passage_digest"], "citation": canonical(c["citation"]), "grant": canonical(grant),
            "decision_digest": digest(decision), "decision_checked": authenticate is not None,
            "source_state": c["source_state"], "access_class": c["access_class"], "lineage": canonical(c["lineage"]),
            "original_ids": canonical(subject["original_ids"]), "family": subject["family"], "claim": f["claim"], "stance": f["stance"],
            "confidence": f["confidence"], "valid_from": f["valid_from"], "review_expires_at": f["review_expires_at"],
            "supersedes": canonical(f["supersedes"]), "injection_suspect": subject["injection_suspect"],
        },
    })


def subject_of_record(r: Any) -> dict[str, Any]:
    """The subject that the reviewer of this record must have approved. The release gate asks the authority for it.

    Fields that follow from others are calculated again here, because the reviewer did not sign them separately.
    """
    d = check_record(r)["data"]
    citation = parse_json(d["citation"])
    if r["record_id"] != _record_id(citation, d["passage_digest"]) or digest(r["evidence"]) != digest(_evidence_of(citation, d["text"])):
        refuse("record_malformed", "derived fields")
    candidate = {
        "candidate_id": r["provenance"]["candidate_id"], "citation": citation, "lineage": parse_json(d["lineage"]),
        "original_ids": parse_json(d["original_ids"]),
        **{k: d[k] for k in ("passage_digest", "source_state", "access_class", "family", "injection_suspect")},
    }
    framing = {
        "kind": r["kind"], "title": r["title"], "depends_on": r["depends_on"], "supersedes": parse_json(d["supersedes"]),
        **{k: d[k] for k in ("confidence", "valid_from", "review_expires_at", "claim", "stance")},
    }
    return admission_subject(candidate=candidate, grant=parse_json(d["grant"]), framing=framing)


def _embedded(s: object) -> Any:
    """A value that is stored as canonical JSON text, or None."""
    if not isinstance(s, str):
        return None
    try:
        value = parse_json(s)
        return value if canonical(value) == s else None
    except (ValueError, TypeError, RecursionError):
        return None


def _bad(what: str) -> NoReturn:
    refuse("record_malformed", what)


def _all_match(pattern: Any, values: Iterable[object]) -> bool:
    return all(matches(pattern, x) for x in values)


def check_record(r: Any) -> dict[str, Any]:
    """Complete shape check of a record, whether it was built here or read from a signed release."""
    if (
        not has_exactly(r, _RECORD_FIELDS) or r["schema"] != "intel.knowledge-record" or not one(r["version"])
        or r["class"] != "admitted-knowledge"
    ):
        _bad("fields")
    title, depends_on, evidence = r["title"], r["depends_on"], r["evidence"]
    if not matches(RECORD_ID, r["record_id"]) or not matches(_KIND, r["kind"]) or not isinstance(title, str) or not 1 <= u16len(title) <= 200:
        _bad("identity")
    if not isinstance(depends_on, list) or len(depends_on) > 64 or not _all_match(RECORD_ID, depends_on) or r["record_id"] in depends_on:
        _bad("depends_on")
    if not isinstance(evidence, list) or len(evidence) > 32 or not all(_is_evidence(e) for e in evidence):
        _bad("evidence")
    p = r["provenance"]
    if not has_exactly(p, ["candidate_id", "decision_id"]) or not matches(_CANDIDATE, p["candidate_id"]) or not is_int(p["decision_id"], 1):
        _bad("provenance")
    _check_data(r["data"])
    return r


def _is_evidence(e: Any) -> bool:
    return has_exactly(e, ["digest", "quote"]) and matches(SHA, e["digest"]) and isinstance(e["quote"], str) and u16len(e["quote"]) <= 2000


def _check_data(d: Any) -> None:
    if not has_exactly(d, _DATA_FIELDS) or any(isinstance(v, str) and u16len(v) > 4000 for v in d.values()):
        _bad("data")
    if not _named(d["text"]) or sha256(d["text"]) != d["passage_digest"]:
        _bad("passage")
    citation, grant, original_ids, supersedes, lineage = (_embedded(d[k]) for k in ("citation", "grant", "original_ids", "supersedes", "lineage"))
    if (
        not isinstance(citation, dict) or not isinstance(grant, dict) or not isinstance(original_ids, list)
        or not isinstance(supersedes, list) or not _all_match(RECORD_ID, supersedes)
    ):
        _bad("embedded JSON")
    assert_contract("citation", citation)
    check_grant(grant)
    if not isinstance(lineage, list) or not _covers(lineage, (citation.get("source_id"), grant["source_id"])):
        _bad("lineage")
    if d["access_class"] not in _ACCESS:
        _bad("access class")
    if (
        not is_digest(d["decision_digest"]) or d["source_state"] not in _STATES or d["confidence"] not in CONFIDENCE
        or not isinstance(d["family"], str) or not isinstance(d["injection_suspect"], bool) or not isinstance(d["decision_checked"], bool)
    ):
        _bad("labels")
    # A claim links passages about one question, so that a disagreement is shown and not ranked away.
    claim, stances = d["claim"], ("supports", "disputes") if d["claim"] else ("",)
    if not isinstance(claim, str) or (claim and not matches(RECORD_ID, claim)) or d["stance"] not in stances:
        _bad("claim")
    if not is_utc(d["valid_from"]) or not is_utc(d["review_expires_at"]):
        _bad("dates")


def _covers(lineage: Sequence[Any], sources: Iterable[Any]) -> bool:
    return bool(lineage) and _all_match(SOURCE_KEY, lineage) and all(s in lineage for s in sources)


def passage_of(r: dict[str, Any]) -> dict[str, Any]:
    """The record as retrieval sees it."""
    d = r["data"]
    return {
        "id": r["record_id"], "kind": "doc", "topic": r["kind"], "title": r["title"], "text": d["text"], "digest": d["passage_digest"],
        "citation": parse_json(d["citation"]), "candidate_id": r["provenance"]["candidate_id"], "lineage": parse_json(d["lineage"]),
        "access_class": d["access_class"], "grant": parse_json(d["grant"]), "source_state": d["source_state"], "confidence": d["confidence"],
        **({"family": d["family"]} if d["family"] else {}), **({"claim": d["claim"], "stance": d["stance"]} if d["claim"] else {}),
        "original_ids": parse_json(d["original_ids"]), "supersedes": parse_json(d["supersedes"]), "valid_from": d["valid_from"],
        "review_expires_at": d["review_expires_at"], "injection_suspect": d["injection_suspect"], "decision_checked": d["decision_checked"],
        "depends_on": r["depends_on"],
    }
