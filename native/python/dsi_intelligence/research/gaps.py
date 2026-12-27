"""Turns questions, source changes and dossier problems into research gaps.

A gap contains IDs, digests and fixed wording. Text from a source is never copied into it, so an instruction hidden in a
source cannot reach the person or model that works on the gap.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from types import MappingProxyType
from typing import Any

from ..core.canonical import canonical, digest, u16, u16len
from ..core.errors import refuse
from ..core.kit import injection_suspect, is_digest, short_id
from ..core.times import is_utc, iso, utc_ms
from .questions import QUESTIONS, is_question
from .snapshot import rights_at

_DAY = 86_400_000


def _type(role: str, *, risk: int, verifiability: int, days: int, test: str, closes: str, refutes: str) -> Mapping[str, Any]:
    return MappingProxyType({
        "role": role, "risk": risk, "verifiability": verifiability, "days": days, "test": test, "closes": closes, "refutes": refutes,
    })


#: role: who is accountable. risk and verifiability: 0 to 3, a judgment that a person can change here.
#: days: when the gap itself has to be looked at again.
GAP_TYPES: Mapping[str, Mapping[str, Any]] = MappingProxyType({
    "open_question": _type(
        "lead-orchestrator", risk=1, verifiability=1, days=90,
        test="Write down one measurable statement that would answer the question, and one that would refute it.",
        closes="A released record answers the question with a citation.",
        refutes="No released record cites evidence for an answer.",
    ),
    "source_changed": _type(
        "defi-researcher", risk=2, verifiability=3, days=30,
        test="Compare both versions and check every affected claim against the new one.",
        closes="Each affected claim is confirmed or replaced by a released record that cites the new digest.",
        refutes="One affected claim still cites only the old digest.",
    ),
    "source_added": _type(
        "defi-researcher", risk=1, verifiability=3, days=60,
        test="Take the source through intake and check its rights and its upstream group.",
        closes="The source is admitted or rejected with a reason.",
        refutes="The source has no admission decision.",
    ),
    "source_missing": _type(
        "documentation-evidence-editor", risk=2, verifiability=2, days=30,
        test="Look for the source at its first-party location in an approved export.",
        closes="The source is found again with its digest, or its claims have other evidence.",
        refutes="A claim rests only on the missing source.",
    ),
    "identity_changed": _type(
        "protocol-specialist", risk=2, verifiability=2, days=30,
        test="Compare contract identity and first-party statements, and not names.",
        closes="A released record states that both identities are one, or that they are two.",
        refutes="The only evidence for one identity is a similar name.",
    ),
    "source_conflict": _type(
        "independent-code-reviewer", risk=3, verifiability=2, days=14,
        test="A reviewer who wrote none of the sources checks each value at its origin.",
        closes="A released record names the correct value, its origin and why the other one differs.",
        refutes="Two sources still differ without an explanation.",
    ),
    "dossier_conflict": _type(
        "protocol-specialist", risk=3, verifiability=3, days=14,
        test="Check the disputed fact at one stated block.",
        closes="One claim is replaced by a claim that cites evidence at that block.",
        refutes="The dossier still has two current claims for the fact.",
    ),
    "review_expired": _type(
        "protocol-specialist", risk=2, verifiability=3, days=30,
        test="Repeat the check that supported the claim.",
        closes="A new claim replaces the expired one with a later review date.",
        refutes="The claim is still past its review date.",
    ),
    "evidence_withdrawn": _type(
        "data-integrity-analyst", risk=3, verifiability=2, days=14,
        test="Look for evidence from another upstream group.",
        closes="Every affected claim has live evidence or is withdrawn.",
        refutes="An affected claim has no live evidence.",
    ),
    "rights_changed": _type(
        "human-owner", risk=3, verifiability=3, days=14,
        test="Read the new terms and list every record that uses the source.",
        closes="A signed grant covers the use, or the records are revoked.",
        refutes="A released record still uses the source without a grant.",
    ),
    "provenance_changed": _type(
        "data-integrity-analyst", risk=2, verifiability=2, days=30,
        test="Check the origin and the publication date at the first-party location.",
        closes="A released record states the right origin and date.",
        refutes="The origin or date differs from the first-party statement.",
    ),
    "rights_expired": _type(
        "human-owner", risk=2, verifiability=3, days=14,
        test="Read the current licence terms for the intended use.",
        closes="A signed grant covers the use, or the source is removed.",
        refutes="The source is in use without a current grant.",
    ),
    "documentation_outdated": _type(
        "protocol-specialist", risk=2, verifiability=3, days=30,
        test="Read the current first-party documentation and compare it with the change.",
        closes="A released record cites documentation from after the change.",
        refutes="The newest cited documentation is older than the change.",
    ),
    "audit_superseded": _type(
        "protocol-specialist", risk=3, verifiability=3, days=14,
        test="Look for an audit that names the implementation in use now.",
        closes="A released record cites an audit of the current implementation, or states that none exists.",
        refutes="Every cited audit covers earlier code or was superseded.",
    ),
    "claims_contradict": _type(
        "independent-code-reviewer", risk=3, verifiability=2, days=14,
        test="A reviewer who wrote neither source checks both statements at their origin.",
        closes="A released record explains the difference, or says that both statements are right.",
        refutes="Both statements are still current without an explanation.",
    ),
    "content_unlicensed": _type(
        "human-owner", risk=3, verifiability=3, days=14,
        test="Read the terms of the source for this exact use.",
        closes="A signed grant covers the use, or the record is revoked.",
        refutes="The record is in use without a grant that covers it.",
    ),
    "dependency_unresolved": _type(
        "protocol-specialist", risk=2, verifiability=2, days=30,
        test="Look for first-party or on-chain evidence of the missing dependency.",
        closes="A released record names the dependency, or states that there is none.",
        refutes="The dependency is still missing or rests on withdrawn evidence.",
    ),
    "network_uncovered": _type(
        "defi-researcher", risk=1, verifiability=2, days=90,
        test="Collect the missing evidence for this network from a source with clear terms.",
        closes="The coverage matrix has a finding with a source for this entry.",
        refutes="The entry has no finding, no source or a low confidence.",
    ),
    "deployment_stale": _type(
        "protocol-specialist", risk=2, verifiability=3, days=14,
        test="Read the deployment again at one stated block.",
        closes="A new observation confirms or replaces the old one.",
        refutes="The newest observation is still older than the limit.",
    ),
    "number_unverified": _type(
        "data-integrity-analyst", risk=2, verifiability=2, days=30,
        test="Calculate the number again from its inputs, or find it at an independent origin.",
        closes="A second independent origin or a repeated calculation confirms the number.",
        refutes="The number rests on one unverified origin.",
    ),
    "implementation_outdated": _type(
        "lead-orchestrator", risk=3, verifiability=3, days=14,
        test="Compare the code with the current version of the research that it cites.",
        closes="The code cites the current record, or the citation is removed.",
        refutes="The code and the released research still differ in version.",
    ),
})

#: Types that reliability.py reports.
RELIABILITY_TYPES = (
    "documentation_outdated", "audit_superseded", "claims_contradict", "content_unlicensed", "dependency_unresolved", "network_uncovered",
    "deployment_stale", "number_unverified", "implementation_outdated",
)
_UNCERTAINTY = {
    "documentation_outdated": 1, "audit_superseded": 2, "claims_contradict": 3, "content_unlicensed": 2, "dependency_unresolved": 2,
    "network_uncovered": 2, "deployment_stale": 2, "number_unverified": 2, "implementation_outdated": 1, "open_question": 3,
    "source_conflict": 3, "dossier_conflict": 3, "evidence_withdrawn": 3, "identity_changed": 2, "source_missing": 2, "source_changed": 2,
    "review_expired": 1, "source_added": 1, "rights_expired": 1, "rights_changed": 2, "provenance_changed": 2,
}
_TYPE_OF_CHANGE = {
    "changed": "source_changed", "added": "source_added", "missing": "source_missing", "renamed": "identity_changed",
    "possible_rename": "identity_changed", "rights_changed": "rights_changed", "provenance_changed": "provenance_changed",
}
_LISTS = ("affected", "source_ids", "record_ids", "withdrawn_ids", "flags")
_SUBJECT = re.compile(r"[\w.:/@-]+(?: [\w.:/@-]+)?", re.ASCII)


def _unique(ids: Iterable[str | None]) -> list[str]:
    return sorted({i for i in ids if i}, key=u16)


def _band(n: int) -> int:
    return 0 if n == 0 else 1 if n < 3 else 2 if n < 10 else 3


def _freshness(age_days: float) -> int:
    return sum(age_days > limit for limit in (30, 90, 180))


def _gap(type: str, subject: str, evidence: list[str], o: Mapping[str, Any]) -> dict[str, Any]:
    """The key names the problem. The revision names its current evidence. Text from sources is part of neither."""
    t, claims, withdrawn = GAP_TYPES[type], sorted(set(o.get("affected", ())), key=u16), o.get("withdrawn_ids", ())
    factors = {
        "affected": _band(len(claims)), "uncertainty": _UNCERTAINTY[type], "freshness": _freshness(o.get("age_days", 0)), "risk": t["risk"],
        "verifiability": t["verifiability"],
    }
    rests_on: dict[str, Any] = {"source_ids": _unique(o.get("source_ids", ())), "record_ids": _unique(o.get("record_ids", ())), "digests": evidence}
    if withdrawn:
        rests_on["withdrawn_ids"] = _unique(withdrawn)
    return {
        "schema": "dsi.research-gap.v1", "id": short_id("gap", {"type": type, "subject": subject}),
        "revision": digest({"type": type, "subject": subject, "evidence": evidence}), "type": type, "subject": subject,
        "protocol_id": o.get("protocol_id"), "question": o.get("question"), "accountable_role": t["role"], "evidence": rests_on,
        "flags": _unique(o.get("flags", ())), "suggested_test": t["test"], "closure": {"closes_when": t["closes"], "stays_open_when": t["refutes"]},
        "invalidation_scope": claims, "proposed_expiry": iso((utc_ms(o["at"]) or 0) + t["days"] * _DAY), "factors": factors,
        # Risk and affected claims count double. The number orders the queue and has no other meaning.
        "priority": 2 * factors["risk"] + 2 * factors["affected"] + factors["uncertainty"] + factors["freshness"] + factors["verifiability"],
    }


def by_priority(gap: Mapping[str, Any]) -> tuple[int, bytes]:
    """Sort key: most urgent first, and one fixed order between equals."""
    return -gap["priority"], u16(gap["id"])


class _Found:
    """Problems by type and subject. Two events can concern one problem. They become one gap with the evidence of both."""

    def __init__(self) -> None:
        self._all: dict[tuple[str, str], tuple[list[str], dict[str, Any]]] = {}

    def add(self, type: str, subject: str, evidence: Sequence[str], **o: Any) -> None:
        old = self._all.get((type, subject))
        if old is None:
            self._all[(type, subject)] = (list(evidence), o)
            return
        known, first = old
        joined = {k: [*first.get(k, ()), *o.get(k, ())] for k in _LISTS}
        age = max(first.get("age_days", 0), o.get("age_days", 0))
        self._all[(type, subject)] = (sorted({*known, *evidence}, key=u16), {**first, **joined, "age_days": age})

    def gaps(self) -> list[dict[str, Any]]:
        return sorted((_gap(type, subject, evidence, o) for (type, subject), (evidence, o) in self._all.items()), key=by_priority)


def _shown(value: Any) -> str:
    """A fact as one line of text, for the check on instructions only."""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return ",".join("" if v is None else _shown(v) for v in value)
    return canonical(value)


class _Sources:
    """The live sources of a snapshot, and the claims of the dossiers that cite them."""

    def __init__(self, snapshot: Mapping[str, Any] | None, views: Sequence[Mapping[str, Any]], gone: set[str], at: str) -> None:
        listed = (snapshot or {}).get("sources") or ()
        self.by_id = {s["id"]: s for s in listed if s["id"] not in gone and s["record_id"] not in gone}
        self._now = utc_ms(at) or 0
        self._groups: dict[str, list[str]] = {}
        for s in self.by_id.values():
            self._groups.setdefault(s["upstream_group"], []).append(s["id"])
        # Records link snapshot and dossier, and equal IDs do too.
        self._claims: dict[str, set[str]] = {}
        for c in (c for v in views for c in v["claims"]):
            for name in {x for s in c["sources"] for x in (s["id"], s.get("record_id")) if x}:
                self._claims.setdefault(name, set()).add(c["id"])

    def in_group(self, group: str) -> list[str]:
        return self._groups.get(group, [])

    def records_of(self, ids: Iterable[str]) -> list[str | None]:
        return [self.by_id[i]["record_id"] if i in self.by_id else None for i in ids]

    def citing(self, ids: Sequence[str]) -> set[str]:
        """Claims in the dossiers that cite one of these sources."""
        return set().union(*(self._claims.get(name, ()) for name in (*ids, *self.records_of(ids)) if name))

    def _age(self, s: Mapping[str, Any]) -> float:
        looked = next(t for t in (s["last_verified_at"], s["published_at"], s["retrieved_at"]) if t is not None)
        return (self._now - (utc_ms(looked) or 0)) / _DAY

    def _has_orders(self, id: str) -> bool:
        s = self.by_id.get(id)
        return s is not None and injection_suspect("\n".join([s["title"], s["version"], *(_shown(f["value"]) for f in s["facts"])]))

    def flags_of(self, ids: Iterable[str]) -> list[str]:
        return ["contains_instruction_like_text"] if any(map(self._has_orders, ids)) else []

    def about(self, ids: Sequence[str]) -> dict[str, Any]:
        return {
            "source_ids": list(ids), "record_ids": self.records_of(ids), "affected": self.citing(ids),
            "age_days": max([0, *(self._age(self.by_id[i]) for i in ids if i in self.by_id)]), "flags": self.flags_of(ids),
        }


def _from_diff(found: _Found, diff: Mapping[str, Any], sources: _Sources, at: str) -> None:
    for c in diff["changes"]:
        before = c.get("from")
        ids = list(dict.fromkeys([*c["source_ids"], *([before["source_id"]] if before and before.get("source_id") else [])]))
        # The first-party source names the gap, so that a mirror which joins later does not open a second one.
        main = sorted(c["source_ids"], key=u16)
        first = next((i for i in main if i in sources.by_id and sources.by_id[i]["first_party"]), main[0])
        # Claims that cite another copy from the same upstream are affected too.
        affected = sources.citing([*ids, *sources.in_group(c["upstream_group"])])
        found.add(
            _TYPE_OF_CHANGE[c["kind"]], f"{c['upstream_group']} {first}", [c["to"]["digest"], digest(before)], at=at,
            **{**sources.about(ids), "protocol_id": c["protocol_id"], "affected": affected},
        )
    for c in diff["conflicts"]:
        about = sources.about(c["source_ids"])
        flags = [*about["flags"], *(["copies_of_one_origin"] if len(c["independent_groups"]) < 2 else [])]
        found.add("source_conflict", f"{c['subject']} {c['name']}", [c["values_digest"]], at=at, **{**about, "protocol_id": c["protocol_id"], "flags": flags})


class _Roots:
    """The sources under a claim, and which of them are left. While one is left, a gap stays and names only that one."""

    def __init__(self, source_ids: Sequence[str], record_ids: Sequence[str], gone: set[str]) -> None:
        paired = len(source_ids) == len(record_ids)
        pairs = zip(source_ids, record_ids if paired else [None] * len(source_ids), strict=True)
        left = [(s, r) for s, r in pairs if s not in gone and r not in gone]
        self.lost = len(source_ids) > 0 and not left
        self.source_ids = [s for s, _ in left]
        self.record_ids = [r for _, r in left] if paired else [r for r in record_ids if r not in gone]


def _from_view(found: _Found, v: Mapping[str, Any], gone: set[str], at: str) -> None:
    def add(type: str, slot: str, evidence: Any, affected: Sequence[str], roots: _Roots) -> None:
        found.add(
            type, f"{v['dossier_id']} {slot}", [digest(evidence)], at=at, protocol_id=v["protocol_id"], affected=affected,
            source_ids=roots.source_ids, record_ids=roots.record_ids,
        )

    for c in v["conflicts"]:
        sides = [x for x in v["claims"] if x["id"] in c["claim_ids"]]
        if not any(_Roots(x["root_source_ids"], x["root_record_ids"], gone).lost for x in sides):
            under = _Roots([s for x in sides for s in x["root_source_ids"]], [r for x in sides for r in x["root_record_ids"]], gone)
            add("dossier_conflict", c["slot"], c["claim_ids"], c["claim_ids"], under)
    for e in v["excluded"]:
        if e["reason"] == "review_expired" and not (roots := _Roots(e["source_ids"], e["record_ids"], gone)).lost:
            add("review_expired", e["claim_id"], e["claim_id"], [e["claim_id"]], roots)


def _is_finding(f: Mapping[str, Any]) -> bool:
    """A subject is made of IDs. Anything that looks like a sentence is refused, so no source text gets in this way."""
    return (
        f["type"] in RELIABILITY_TYPES and isinstance(f["subject"], str) and _SUBJECT.fullmatch(f["subject"]) is not None
        and all(map(is_digest, f["evidence"]))
        and all(isinstance(a, str) and u16len(a) <= 300 and "\n" not in a and "\r" not in a for a in f["affected"])
    )


def _from_finding(found: _Found, f: Mapping[str, Any], gone: set[str], at: str) -> None:
    if not _is_finding(f):
        refuse("finding_malformed")
    source_ids, record_ids = ([i for i in f[k] if i not in gone] for k in ("source_ids", "record_ids"))
    # Everything that this finding rests on was withdrawn. The withdrawal has its own gap.
    if (f["source_ids"] or f["record_ids"]) and not source_ids and not record_ids:
        return
    found.add(
        f["type"], f["subject"], f["evidence"], at=at, source_ids=source_ids, record_ids=record_ids, withdrawn_ids=f.get("withdrawn_ids") or [],
        affected=f["affected"], age_days=f["age_days"],
    )


def find_gaps(
    *, diff: Mapping[str, Any] | None = None, snapshot: Mapping[str, Any] | None = None, views: Sequence[Mapping[str, Any]] = (),
    invalidations: Sequence[Mapping[str, Any]] = (), findings: Sequence[Mapping[str, Any]] = (), answered: Iterable[str] = (),
    withdrawn: Iterable[str] = (), at: str,
) -> list[dict[str, Any]]:
    """diff and snapshot come from snapshot.py. views: dossier views from protocols/asof.py.

    findings: from reliability_findings(). invalidations: events from the invalidate() of a registry.
    answered: question IDs that a released record already answers.
    """
    if not is_utc(at):
        refuse("as_of_required")
    answered, gone = list(answered), set(withdrawn)
    if not all(map(is_question, answered)):
        refuse("unknown_question")
    found, sources = _Found(), _Sources(snapshot, views, gone, at)
    for q in QUESTIONS:
        if q["id"] not in answered:
            found.add("open_question", str(q["id"]), [digest(dict(q))], at=at, question=q["id"])
    if diff:
        _from_diff(found, diff, sources, at)
    for s in sources.by_id.values():
        if rights_at(s, at) == "expired":
            found.add("rights_expired", s["id"], [s["digest"], s["rights"]["expires_at"]], at=at, protocol_id=s["protocol_id"], **sources.about([s["id"]]))
    for v in views:
        _from_view(found, v, gone, at)
    for e in invalidations:
        for d in e["affected_dossier_ids"]:
            evidence = [digest([e["cause"], e["effective_at"]])]
            found.add("evidence_withdrawn", f"{d} {e['claim_id']}", evidence, at=at, affected=[e["claim_id"]], withdrawn_ids=e.get("source_ids") or [])
    for f in findings:
        _from_finding(found, f, gone, at)
    return found.gaps()
