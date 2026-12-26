"""Finds research that should not be relied on any more, and gives it to find_gaps() as findings.

A finding holds IDs and digests only, never text or a value from a source. A finding means "look at this" and not "this is
wrong". A detector without its input is listed under not_checked, so that silence is never taken for health.
"""

from __future__ import annotations

import math
import re
from collections.abc import Iterable, Mapping, Sequence
from types import MappingProxyType
from typing import Any

from ..core.canonical import digest, u16
from ..core.errors import refuse
from ..core.jsre import js
from ..core.times import is_utc, utc_ms
from ..knowledge.release.record import grant_allows
from ..protocols.graph_view import as_of_graph, audit_scope, parts_of
from ..retrieval.contradictions import possible_conflicts

_DAY = 86_400_000
#: topic: more passages than this in one topic are not compared with each other. The result says so.
LIMITS: Mapping[str, float] = MappingProxyType({"topic": 150, "observed_days": 45})
_PAST = ("rejected", "superseded")
_NUMBER = js(
    r"(?<![\p{L}\p{N}_-])\d[\d,.]*\s?(?:%|percent|basis points|bps|usd|eur|eth|seconds|minutes|hours|days|x\b)|[$€]\s?\d", "iu",
)
#: What an entity of this kind has to state before anyone can follow its dependencies.
_REQUIRED: Mapping[str, tuple[str, ...]] = {
    "deployment": ("deployed_on",), "lending_market": ("priced_by", "accepts_collateral"), "liquidity_pool": ("holds",),
    "vault": ("allocates_to",), "oracle": ("reads_from",), "bridge": ("connects",), "protocol": ("governed_by",), "audit": ("covers",),
}
_PLAIN = re.compile(r"[\w.:/@-]{1,200}", re.ASCII)
_PLACES = ("deployment_of", "deployed_on", "implemented_by", "part_of")
Finding = dict[str, Any]
Rows = Sequence[Mapping[str, Any]]


def _unique(ids: Iterable[str | None]) -> list[str]:
    return sorted({i for i in ids if i}, key=u16)


def _finding(type: str, subject: str, evidence: Iterable[Any], **o: Any) -> Finding:
    found = {"type": type, "subject": subject, "evidence": sorted(map(digest, evidence)), "source_ids": [], "record_ids": [], "affected": [], "age_days": 0}
    return {**found, **o}


def _plain(s: str) -> str:
    """A path or a name can hold any character. In a subject it becomes a digest when it is not a plain ID."""
    return s if _PLAIN.fullmatch(s) else f"id-{digest(s)[:16]}"


def _age(then: str, at: str) -> float:
    return max(0, ((utc_ms(at) or 0) - (utc_ms(then) or 0)) / _DAY)


def _cited(relations: Rows) -> dict[str, list[str]]:
    sources = [s for r in relations for s in r["sources"]]
    return {"source_ids": _unique(s["source_id"] for s in sources), "record_ids": _unique(s["record_id"] for s in sources)}


class _Graph:
    """The detectors that read the protocol graph at one time."""

    def __init__(self, graph: Mapping[str, Any], at: str, withdrawn: Sequence[str], limits: Mapping[str, float]) -> None:
        self.view = as_of_graph(graph, at=at, known_at=at, withdrawn=withdrawn)
        self.at, self.withdrawn, self.limits = at, frozenset(withdrawn), limits
        self.first_known = {s["id"]: utc_ms(s["first_known_at"]) or 0 for s in graph["sources"]}
        self.entities = list(self.view["entities"].values())

    def findings(self) -> list[Finding]:
        return [*self._outdated_documentation(), *self._audits(), *self._conflicts(), *self._missing_relations(), *self._observations(), *self._numbers()]

    def networks(self) -> set[str]:
        return {e["network"] for e in self.entities if e["kind"] == "deployment"}

    def _from(self, id: str) -> Rows:
        return self.view["from"].get(id, [])

    def _outdated_documentation(self) -> Iterable[Finding]:
        """A document that is older than a change of the deployment or version that it describes."""
        by_subject: dict[str, list[Any]] = {}
        for x in self.view["excluded"]:
            if x["predicate"] == "implemented_by" and x["reason"] in ("ended", "replaced"):
                by_subject.setdefault(x["subject"], []).append(x["object"])
        for e in self.entities:
            if e["kind"] not in ("deployment", "protocol_version"):
                continue
            parts = set(parts_of(self.view, e["id"]))
            own = [r for r in self.view["relations"] if r["subject"] in parts]
            changes = [r for r in self.view["to"].get(e["id"], []) if r["predicate"] == "supersedes"]
            if e["kind"] == "deployment":
                changes += [r for r in own if r["predicate"] == "implemented_by" and any(o != r["object"] for o in by_subject.get(r["subject"], ()))]
            if not changes:
                continue
            last = max(changes, key=lambda r: utc_ms(r["effective"]["from"]) or 0)
            since = utc_ms(last["effective"]["from"]) or 0
            old = [
                r for r in own
                if r["evidence_status"] in ("documented", "reported") and all(self.first_known[s["source_id"]] < since for s in r["sources"])
            ]
            if old:
                evidence = [last["id"], *_unique(s["digest"] for r in old for s in r["sources"])]
                yield _finding(
                    "documentation_outdated", e["id"], evidence, **_cited(old), affected=[r["id"] for r in old],
                    age_days=_age(last["effective"]["from"], self.at),
                )

    def _audits(self) -> Iterable[Finding]:
        v = self.view
        behind_a_proxy = {r["object"] for r in (*v["relations"], *v["excluded"]) if r["predicate"] == "implemented_by"}
        for e in self.entities:
            if e["kind"] != "contract":
                continue
            scope = audit_scope(v, e["id"])
            if scope.get("code") == "implementation_unknown":
                yield _finding("dependency_unresolved", f"{e['id']} implemented_by", [[e["id"], "implemented_by"]], affected=[e["id"]])
            # Code behind a proxy is judged through the proxy. Code that nothing runs any more needs no new audit.
            if e["id"] not in behind_a_proxy and scope["status"] == "ok" and scope["coverage"] == "outdated":
                audits = [a["relation_id"] for a in scope["audits"]]
                cited = _cited([r for r in v["relations"] if r["id"] in audits])
                yield _finding("audit_superseded", e["id"], [scope["code"], *audits], **cited, affected=audits)

    def _conflicts(self) -> Iterable[Finding]:
        for c in self.view["conflicts"]:
            cited = _cited([r for r in self.view["relations"] if r["id"] in c["relation_ids"]])
            yield _finding("claims_contradict", c["slot"], c["relation_ids"], **cited, affected=c["relation_ids"])

    def _missing_relations(self) -> Iterable[Finding]:
        for e in self.entities:
            stated = self._from(e["id"])
            for p in _REQUIRED.get(e["kind"], ()):
                if not any(r["predicate"] == p for r in stated):
                    yield _finding("dependency_unresolved", f"{e['id']} {p}", [[e["id"], p]], affected=[r["id"] for r in stated])

    def _observations(self) -> Iterable[Finding]:
        # Code behind a proxy can change at any time, so an old observation is no evidence about today.
        for r in self.view["relations"]:
            age = _age(r["known_at"], self.at)
            if r["predicate"] == "implemented_by" and age > self.limits["observed_days"]:
                yield _finding("deployment_stale", f"{r['subject']} {r['predicate']}", [r["id"]], **_cited([r]), affected=[r["id"]], age_days=age)
        for x in self.view["excluded"]:
            if x["reason"] != "review_expired" or x["predicate"] not in _PLACES or any(r["predicate"] == x["predicate"] for r in self._from(x["subject"])):
                continue
            live = [s for s in x["source_ids"] if s not in self.withdrawn]
            yield _finding("deployment_stale", f"{x['subject']} {x['predicate']}", [x["relation_id"]], source_ids=live, affected=[x["relation_id"]])

    def _numbers(self) -> Iterable[Finding]:
        for r in self.view["relations"]:
            value = (r["detail"] or {}).get("value")
            if isinstance(value, int | float) and not isinstance(value, bool) and r["evidence_status"] != "observed" and len(r["independent_groups"]) < 2:
                yield _finding("number_unverified", r["id"], [r["id"]], **_cited([r]), affected=[r["id"]])


def _about(records: Rows) -> dict[str, list[str]]:
    ids = _unique(r["id"] for r in records)
    return {"record_ids": ids, "source_ids": _unique((r.get("citation") or {}).get("source_id") for r in records), "affected": ids}


def _denied(record: Mapping[str, Any], use: Mapping[str, Any], now: int) -> str | None:
    if not isinstance(record.get("grant"), dict):
        return "no_grant"
    return grant_allows(record["grant"], use=use.get("use"), purpose=use.get("purpose"), audience=use.get("audience"), at=now)


def _grouped(records: Rows, key: str) -> dict[str, list[Mapping[str, Any]]]:
    out: dict[str, list[Mapping[str, Any]]] = {}
    for r in records:
        out.setdefault(r.get(key) or "", []).append(r)
    return out


def _record_findings(records: Rows, *, at: str, uses: Rows, limits: Mapping[str, float]) -> tuple[list[Finding], list[dict[str, Any]]]:
    """records: passages of a release view with their grant, see view() in the release store."""
    out: list[Finding] = []
    not_checked: list[dict[str, Any]] = []
    by_id, now = {r["id"]: r for r in records}, utc_ms(at) or 0
    current = [r for r in records if r.get("source_state") not in _PAST]
    for r in records:
        for u in uses:
            if why := _denied(r, u, now):
                out.append(_finding("content_unlicensed", f"{r['id']} {u['use']}", [r["digest"], u["use"], why], **_about([r])))
    for r in current:
        for d in r.get("depends_on") or ():
            if d not in by_id or by_id[d].get("source_state") in _PAST:
                out.append(_finding("dependency_unresolved", f"{r['id']} {d}", [r["digest"], d], **_about([r])))
    # One origin cannot confirm its own number, whatever state the source gives itself.
    for r in current:
        if (r.get("source_state") != "verified" or r.get("confidence") == "low") and _NUMBER.search(r["text"]):
            out.append(_finding("number_unverified", r["id"], [r["digest"]], **_about([r])))
    for topic, rs in _grouped(current, "topic").items():
        if len(rs) > limits["topic"]:
            not_checked.append({
                "check": "claims_contradict", "reason": "too_many_records_in_a_topic", "topic_digest": digest(topic), "records": len(rs),
            })
            continue
        for c in possible_conflicts(rs):
            pair = [by_id[i] for i in c["ids"]]
            out.append(_finding("claims_contradict", " ".join(c["ids"]), [c["kind"], *(p["digest"] for p in pair)], **_about(pair)))
    for claim, rs in _grouped(current, "claim").items():
        if claim and len({r.get("stance") for r in rs}) > 1:
            out.append(_finding("claims_contradict", claim, [r["digest"] for r in rs], **_about(rs)))
    return out, not_checked


def _network_findings(coverage: Any, chain_ids: Mapping[str, str] | None, drawn: set[str] | None) -> list[Finding]:
    """coverage: the evidence matrix of evaluation/network-coverage. chain_ids: slug -> CAIP-2 ID, to compare it with the graph.

    A dimension without a finding or a source is a gap. A low confidence is one too, because someone has to look again.
    """
    core, dimensions, networks = (coverage.get(k) if isinstance(coverage, dict) else None for k in ("core", "dimensions", "networks"))
    if not isinstance(core, list) or not isinstance(dimensions, list) or not isinstance(networks, dict):
        refuse("reliability_input_malformed", "coverage")
    out = []
    for n in core:
        for d in dimensions:
            x = (networks.get(n) or {}).get(d) or {}
            if not x.get("finding") or not x.get("sources") or x.get("confidence") == "low":
                out.append(_finding("network_uncovered", f"{_plain(n)} {_plain(d)}", [n, d, x.get("confidence")]))
        if drawn is not None and chain_ids is not None and chain_ids.get(n) not in drawn:
            out.append(_finding("network_uncovered", f"{_plain(n)} deployments", [n, "deployments"]))
    return out


def _implementation_findings(implementations: Rows, records: Rows, withdrawn: Iterable[str]) -> list[Finding]:
    """implementations: [{id, revision, current, cites: [{record_id, digest}]}]. current is False for code that a later version replaced.

    Code that still follows old research is a problem, and so is research that only old code uses.
    """
    by_id, gone = {r["id"]: r for r in records}, set(withdrawn)
    followed = {c["record_id"] for i in implementations if i["current"] for c in i["cites"]}

    def why(current: bool, c: Mapping[str, Any]) -> str | None:
        r = by_id.get(c["record_id"])
        if not current:
            return "only_old_code" if r and c["record_id"] not in followed else None
        if c["record_id"] in gone:
            return "withdrawn"
        if r is None:
            return "not_released"
        if r.get("source_state") in _PAST:
            return "superseded"
        return "other_version" if c["digest"] is not None and r["digest"] != c["digest"] else None

    out = []
    for i in implementations:
        for c in i["cites"]:
            if reason := why(i["current"], c):
                lost = c["record_id"] in gone
                out.append(_finding(
                    "implementation_outdated", f"{_plain(i['id'])} {_plain(c['record_id'])}", [i["revision"], c["digest"], reason],
                    record_ids=[] if lost else [c["record_id"]], withdrawn_ids=[c["record_id"]] if lost else [], affected=[i["id"]],
                ))
    return out


def citations_in_code(chunks: Iterable[Mapping[str, Any]], record_ids: Iterable[str], digests: Mapping[str, str] | None = None) -> list[dict[str, Any]]:
    """Which of these records a code pool names by ID. Only a literal mention counts.

    digests: record ID -> digest that the code was written for.
    """
    named = [(id, re.compile(rf"(?<![\w.-]){re.escape(id)}(?![\w-])", re.ASCII)) for id in record_ids]
    files: dict[str, dict[str, Any]] = {}
    for c in chunks:
        for id, pattern in named:
            if id in c["text"] and pattern.search(c["text"]):
                key = f"{c['citation']['repo']}:{c['citation']['path']}"
                files.setdefault(key, {"id": key, "revision": c["citation"]["commit"], "cites": set()})["cites"].add(id)
    known = digests or {}
    return [{**f, "cites": [{"record_id": id, "digest": known.get(id)} for id in sorted(f["cites"], key=u16)]} for f in files.values()]


def _limits(given: Mapping[str, Any]) -> dict[str, float]:
    for k, n in given.items():
        if k not in LIMITS or isinstance(n, bool) or not isinstance(n, int | float) or not math.isfinite(n) or n < 0:
            refuse("reliability_input_malformed", "limits")
    return {**LIMITS, **given}


def reliability_findings(
    *, graph: Any = None, records: Any = None, uses: Any = None, coverage: Any = None, chain_ids: Any = None, implementations: Any = None,
    withdrawn: Sequence[str] = (), at: str, limits: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Runs every detector that has its input. uses: [{use, purpose, audience}] says what the records are used for."""
    if not is_utc(at):
        refuse("as_of_required")
    bounds, gone = _limits(limits or {}), set(withdrawn)
    out: list[Finding] = []
    not_checked: list[dict[str, Any]] = []
    skip = lambda check, reason: not_checked.append({"check": check, "reason": reason})
    lineage = lambda r: (r["id"], (r.get("citation") or {}).get("source_id"), *(r.get("lineage") or ()))
    live = [r for r in records if gone.isdisjoint(lineage(r))] if records is not None else []
    drawn = None
    if graph is not None:
        g = _Graph(graph, at, withdrawn, bounds)
        drawn = g.networks()
        out += g.findings()
    else:
        for c in ("documentation_outdated", "audit_superseded", "deployment_stale"):
            skip(c, "no_graph")
    if records is not None:
        found, skipped = _record_findings(live, at=at, uses=uses or [], limits=bounds)
        out += found
        not_checked += skipped
    if records is None or not uses:
        skip("content_unlicensed", "no_records" if records is None else "no_uses")
    # Each of these looks at the graph and at the records. One of the two alone is half a check.
    for missing, reason in ((records is None, "no_records"), (graph is None, "no_graph")):
        if missing:
            for c in ("claims_contradict", "dependency_unresolved", "number_unverified"):
                skip(c, reason)
    if coverage is not None:
        out += _network_findings(coverage, chain_ids, drawn)
        if drawn is None or chain_ids is None:
            skip("network_uncovered", "deployments_not_compared")
    else:
        skip("network_uncovered", "no_coverage")
    if implementations is not None and records is not None:
        out += _implementation_findings(implementations, live, withdrawn)
    else:
        skip("implementation_outdated", "no_implementations" if implementations is None else "no_records")
    unknown = sum(c["digest"] is None for i in implementations or () for c in i["cites"])
    if unknown:
        not_checked.append({"check": "implementation_outdated", "reason": "cited_version_unknown", "citations": unknown})
    return {"findings": sorted(out, key=lambda f: (u16(f["type"]), u16(f["subject"]))), "not_checked": not_checked}
