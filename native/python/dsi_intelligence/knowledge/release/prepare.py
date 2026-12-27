"""Prepares a release for the people who decide.

What each source permits, what each passage still needs, and what an admitted record lost since. It decides nothing,
admits nothing and signs nothing.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable, Mapping, Sequence
from typing import Any

from ...core.canonical import canonical, digest, u16
from ...core.errors import DsiError, refuse
from ...core.kit import same_identity
from ...core.times import is_utc
from ._values import ms, parse_json
from .admissions import AdmissionLog, decision_version
from .exclusion import excluded
from .record import USES, admission_subject, check_grant, grant_allows, grant_in_force, record_id, subject_of_record


def _code_of(check: Callable[[], Any]) -> str | None:
    try:
        check()
        return None
    except DsiError as e:
        return e.code


def _grants_for(c: Mapping[str, Any], grants: Iterable[Any]) -> list[Any]:
    sources = {s for s in (c["citation"].get("source_id"), c.get("parent_source_id")) if s}
    return [g for g in grants if isinstance(g, Mapping) and isinstance(g.get("source_id"), str) and g["source_id"] in sources]


def rights_report(*, candidates: Iterable[Mapping[str, Any]], grants: Sequence[Any], purpose: str, audience: str, at: str) -> dict[str, Any]:
    """One line for each source with a state for every use.

    "unknown" means that nobody recorded a permission. That the file could be read, or that it states a licence, changes
    nothing about it.
    """
    if not is_utc(at):
        refuse("as_of_required")
    sources = {c["citation"]["source_id"]: c for c in candidates}
    lines = [
        _rights_line(i, c, _grants_for(c, grants), {"purpose": purpose, "audience": audience, "at": ms(at)})
        for i, c in sorted(sources.items(), key=lambda x: u16(x[0]))
    ]
    totals = {u: dict(Counter(line["uses"][u] for line in lines)) for u in USES}
    return {"schema": "dsi.rights-report.v1", "purpose": purpose, "audience": audience, "at": at, "lines": lines, "totals": totals}


def _rights_line(source_id: str, c: Mapping[str, Any], own: Sequence[Any], ask: dict[str, Any]) -> dict[str, Any]:
    valid = [g for g in own if _code_of(lambda g=g: check_grant(g)) is None]
    uses = {}
    for use in USES:
        why = [grant_allows(g, use=use, **ask) for g in valid]
        uses[use] = "unknown" if not valid else "granted" if None in why else "expired" if "grant_expired" in why else "refused"
    licence = (c.get("attribution") or {}).get("licence")
    return {"source_id": source_id, "readable": True, "stated_licence": licence, "invalid_grants": len(own) - len(valid), "uses": uses}


def _grant_problem(g: Any, at: float) -> str | None:
    problem = _code_of(lambda: check_grant(g))
    if problem:
        return problem
    if not grant_in_force(g, at):
        return "grant_not_in_force"
    return None if g["rights"]["storage"] else "storage_not_granted"


def prepare_release(
    *, candidates: Iterable[dict[str, Any]], grants: Sequence[Any], framings: Mapping[str, Any], exclusion: Any, at: str,
    log: AdmissionLog | None = None, decisions: Sequence[Any] = (),
) -> dict[str, Any]:
    """One line for each current passage, and one for each admitted record whose passage is gone.

    grants: dsi.grant.v1 objects. framings: {record_id: framing}, written by a person. log: from open_admission_log(), or
    None. decisions: decisions that already exist, to find the ones that were made for the old subject.
    """
    if not is_utc(at):
        refuse("as_of_required")
    candidates = list(candidates)
    logged: dict[str, list[dict[str, Any]]] = {}
    for e in log.entries() if log else ():
        logged.setdefault(e["record"]["record_id"], []).append(e["record"])
    texts: dict[str, set[str]] = {}
    for c in candidates:
        texts.setdefault(c["passage_digest"], set()).add(record_id(c))
    lines = []
    for c in candidates:
        i = record_id(c)
        lines.append(_line(
            c, i, grants=_grants_for(c, grants), framing=framings.get(i), exclusion=exclusion, at=ms(at), decisions=decisions, logged=logged.get(i, []),
            copied=len(texts[c["passage_digest"]]) > 1,
        ))
    now = {line["record_id"] for line in lines}
    withdraw = [_withdrawal(records[-1], "passage_not_current") for i, records in logged.items() if i not in now]
    # Closed because of a grant, a label or an exclusion that changed after the admission.
    withdraw += [_withdrawal(logged[x["record_id"]][-1], x["blockers"][0]) for x in lines if x["status"] == "blocked" and x["record_id"] in logged]
    body = {
        "schema": "dsi.release-worklist.v1", "at": at, "counts": dict(Counter(x["status"] for x in lines)),
        "blockers": dict(Counter(b for x in lines for b in x["blockers"])), "lines": sorted(lines, key=lambda x: u16(x["record_id"])),
        "propose_withdrawal": sorted(withdraw, key=lambda x: u16(x["record_id"])),
    }
    # The digest is over the canonical text as one string. The legacy worklist has the same.
    return {**body, "digest": digest(canonical(body))}


def _withdrawal(record: Mapping[str, Any], reason: str) -> dict[str, str]:
    return {"record_id": record["record_id"], "source_id": parse_json(record["data"]["citation"])["source_id"], "reason": reason}


def _warnings(c: Mapping[str, Any], copied: bool) -> list[str]:
    out = ["contains_instruction_like_text"] if c.get("injection_suspect") else []
    if copied:
        out.append("same_text_elsewhere")
    if c["source_state"] in ("rejected", "superseded"):
        out.append(f"source_{c['source_state']}")
    return out


def _line(
    c: dict[str, Any], i: str, *, grants: Sequence[Any], framing: Any, exclusion: Any, at: float, decisions: Sequence[Any],
    logged: Sequence[dict[str, Any]], copied: bool,
) -> dict[str, Any]:
    # Nothing else is said about evaluation material.
    if excluded(exclusion, c):
        return {"record_id": i, "candidate_id": c["candidate_id"], "status": "blocked", "blockers": ["evaluation_material"]}
    problems = [_grant_problem(g, at) for g in grants]
    usable = [g for g, problem in zip(grants, problems, strict=True) if problem is None]
    given = {"candidate": c, "grant": usable[0] if usable else None, "framing": framing}
    blockers = _blockers(given, usable, problems, at)

    def line(status: str, **more: Any) -> dict[str, Any]:
        return {
            "record_id": i, "candidate_id": c["candidate_id"], "source_id": c["citation"]["source_id"], "status": status, "blockers": blockers,
            "warnings": _warnings(c, copied), **more,
        }

    if blockers:
        return line("blocked", **({"admitted_before": True} if logged else {}))
    subject = digest(admission_subject(**given))
    # The source can return to a state that was admitted before. That decision was made for exactly this subject.
    match = next((r for r in reversed(logged) if digest(subject_of_record(r)) == subject), None)
    if match:
        return line("admitted", subject_digest=subject, decision_digest=match["data"]["decision_digest"])
    reason = {}
    if logged:
        reason = {"reason": "changed_since_admission"}
    elif any(decision_version(d, given) == "v1" for d in decisions):
        reason = {"reason": "decision_for_old_subject"}
    return line("needs_decision", subject_digest=subject, **reason)


def _blockers(given: Mapping[str, Any], usable: Sequence[Any], problems: Sequence[str | None], at: float) -> list[str]:
    c, framing = given["candidate"], given["framing"]
    out = ["access_class_withheld"] if c["access_class"] == "withheld" else []
    if not usable:
        out.append(str(problems[0]) if problems else "no_grant")
    # Which of two grants applies is a decision, so it is not made here.
    if len(usable) > 1:
        out.append("several_grants")
    if len(usable) == 1 and same_identity(usable[0]["reviewer"], c.get("exported_by")):
        out.append("exporter_reviewed_rights")
    if framing is None:
        out.append("no_framing")
    elif usable:
        why = _code_of(lambda: admission_subject(**given))
        if why:
            out.append(why)
    if isinstance(framing, Mapping) and isinstance(framing.get("review_expires_at"), str) and ms(framing["review_expires_at"]) <= at:
        out.append("review_expired")
    return out


def releasable(worklist: Mapping[str, Any], log: AdmissionLog) -> list[dict[str, Any]]:
    """The records that a release can contain now: admitted, and still current and permitted."""
    ok = {x["record_id"]: x["decision_digest"] for x in worklist["lines"] if x["status"] == "admitted"}
    records = (e["record"] for e in log.entries())
    return list({r["record_id"]: r for r in records if ok.get(r["record_id"]) == r["data"]["decision_digest"]}.values())
