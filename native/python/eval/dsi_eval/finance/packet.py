"""Conclusions and the governance packet.

A packet informs an independent validator. It carries no promotion, approval or lifecycle action, and nothing in this
package can write to a model registry.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from typing import Any

from ..core.canonical import digest, order, seal, sealed
from ..core.exact import NotExact, exact
from ..core.times import utc_ms
from .point_in_time import observation_digest
from .values import MISSING, get, keys, known, whole

ACCEPTED = "ready_for_independent_validator"


def _value_equals(evidence: Mapping[str, Any], c: Mapping[str, Any]) -> bool:
    entity, metric = c["entity"], c["metric"]
    v = get(evidence["replay"], "results", entity, metric) if isinstance(entity, str) and isinstance(metric, str) else MISSING
    if v is MISSING or v is None:
        return False
    if type(v) is type(c["value"]) and v == c["value"]:
        return True
    try:
        return exact(v) == exact(c["value"])
    except (NotExact, ZeroDivisionError):
        return False


def _withheld(evidence: Mapping[str, Any], c: Mapping[str, Any]) -> bool:
    return isinstance(c["entity"], str) and get(evidence["replay"], "results", c["entity"], "state") == "withheld"


# The only things that a replay can support: the fields that a claim must have, and the check that decides it.
CLAIMS: dict[str, tuple[frozenset[str], Callable[[Mapping[str, Any], Mapping[str, Any]], bool]]] = {
    "reproduced": (frozenset(), lambda e, _: get(e["replay"], "status") == "reproduced"),
    "value_equals": (frozenset({"entity", "metric", "value"}), _value_equals),
    "withheld": (frozenset({"entity"}), _withheld),
    "mutants_detected": (frozenset(), lambda e, _: get(e["mutation"], "ok") is True),
    "stable_within_limits": (frozenset(), lambda e, _: get(e["stability"], "status") == "within_limits"),
}


def _some(r: Any, *names: str) -> bool:
    return all(whole(known(r, n), 1) for n in names)


# Schema, where the report names its model, and whether it did some work.
REPORTS: dict[str, tuple[str, str, Callable[[Any], bool]]] = {
    "mutation": ("dsi.mutation-report/1", "subject", lambda r: _some(r, "cases", "mutants")),
    "sensitivity": ("dsi.sensitivity-report/1", "subject", lambda r: _some(r, "cases", "trials")),
    "stability": ("dsi.version-stability/1", "to", lambda r: _some(r, "entities")),
    "walkForward": ("dsi.walk-forward/1", "subject", lambda r: _some(known(r, "overall"), "rows") and "candidate" in (known(r, "predictors") or [])),
}


def _report_finding(name: str, r: Any, manifest: Any) -> str | None:
    """A supporting report counts only when it is whole, is about this model and did some work."""
    schema, subject, worked = REPORTS[name]
    if r is None:
        return f"not_run:{name}"
    if not sealed(r) or r.get("schema") != schema:
        return f"report_invalid:{name}"
    if r.get("status") in ("blocked", "no_usable_fold"):
        return f"{name}:{r['status']}"
    if get(r, subject, "model") != get(manifest, "model", "id") or get(r, subject, "params_digest") != get(manifest, "model", "params_digest"):
        return f"report_for_other_model:{name}"
    return None if worked(r) else f"report_empty:{name}"


def provenance_problems(report: Mapping[str, Any], observations: Sequence[Mapping[str, Any]], manifest: Mapping[str, Any]) -> list[str]:
    """Every used input must exist in the supplied observations, with the same digest, subject and cutoffs."""
    used, by_id, out = known(report, "provenance"), {o["id"]: o for o in observations}, []
    if not used:
        return ["provenance_missing"]
    known_by, as_of = utc_ms(manifest["known_by"]) or 0, utc_ms(manifest["as_of"]) or 0
    for entity in keys(used):
        for field in keys(used[entity]):
            ref, where = used[entity][field], f"{entity}.{field}"
            o = by_id.get(ref["observation"])
            if o is None:
                out.append(f"unknown_observation:{where}")
            elif observation_digest(o) != ref["digest"]:
                out.append(f"observation_changed:{where}")
            elif o["entity"] != entity or o["field"] != field:
                out.append(f"observation_for_other_subject:{where}")
            elif (utc_ms(o["known_at"]) or 0) > known_by or (utc_ms(o["as_of"]) or 0) > as_of:
                out.append(f"future_information:{where}")
            elif (utc_ms(o["known_at"]) or 0) > as_of:
                out.append(f"known_after_as_of:{where}")
    return out


def _outside_cohort(replay: Mapping[str, Any], observations: Sequence[Mapping[str, Any]]) -> list[str]:
    """Entities that were observed but are neither rated nor explained by the dates of the cohort. Leaving out failures flatters a model."""
    explained = {*(known(replay, "results") or {}), *(known(replay, "not_eligible") or [])}
    return [f"observed_entity_not_in_cohort:{e}" for e in sorted({o["entity"] for o in observations} - explained, key=order)]


def _outcomes(w: Mapping[str, Any]) -> dict[str, Any]:
    """The results of the study as they are, good or bad. Whether a poor one blocks is the decision of the policy owner."""
    metrics = w["overall"]["metrics"]
    mine = known(metrics, "candidate")
    worse = None if mine is None else [k for k in keys(metrics) if k != "candidate" and exact(mine["brier"]) >= exact(metrics[k]["brier"])]
    counts = {"unusable_folds": sum(not f["usable"] for f in w["folds"]), "unlabelled_rows": sum(f["unlabelled"] for f in w["folds"])}
    return {"overall": w["overall"], "windows": w["windows"], **counts, "candidate_not_better_than": worse}


def _replay_findings(manifest: Any, replay: Any, observations: Any) -> list[str]:
    if not sealed(replay) or replay.get("schema") != "dsi.replay-report/1":
        return ["replay_digest_mismatch"]
    out = []
    if digest(observations) != known(manifest, "artifacts", "observations"):
        out.append("other_observations")
    if replay["manifest_digest"] != manifest["digest"]:
        out.append("replay_for_other_manifest")
    out += [f"replay:{b}" for b in replay["blocked"]]
    if replay["status"] == "reproduced":
        late = replay.get("hindsight")
        out += provenance_problems(replay, observations, manifest)
        out += [f"known_after_as_of:{x}" for x in late] if isinstance(late, list) else ["hindsight_not_checked"]
        out += _outside_cohort(replay, observations)
    elif not replay["blocked"]:
        out.append("replay_not_reproduced")
    return list(dict.fromkeys(out))


def _report_findings(good: Mapping[str, Any], manifest: Any) -> list[str]:
    out = []
    mutation, stability, sensitivity, study = (good.get(k) for k in REPORTS_ORDER)
    if mutation and not mutation["ok"]:
        out += [f"undetected_mutant:{m}" for m in mutation["unexplained"]] + [f"stale_exemption:{m}" for m in mutation["stale_exemptions"]] + ["mutation:not_ok"]
    if stability and stability["status"] != "within_limits":
        out.append(f"stability:{stability['status']}")
    if sensitivity and sensitivity["monotonicity_violations"]:
        out.append(f"monotonicity_violations:{len(sensitivity['monotonicity_violations'])}")
    if study and (study["status"] != "completed" or study["overall"]["status"] != "measured"):
        out.append(f"walkForward:{study['overall']['status']}")
    # Both must describe one population. A study without the failed entities would otherwise look complete.
    if study and study["cohort_digest"] != known(manifest, "artifacts", "cohort"):
        out.append("walkForward:other_cohort")
    return out


REPORTS_ORDER = ("mutation", "stability", "sensitivity", "walkForward")


def _disclosures(manifest: Any, replay: Any, good: Mapping[str, Any]) -> dict[str, Any] | None:
    """Gaps are allowed, but the validator sees them."""
    n = known(replay, "counts")
    if not n:
        return None
    metrics = manifest["metrics"]
    tolerances = [{"metric": k, "unit": metrics[k]["unit"], "abs": metrics[k]["abs"], "rel": metrics[k]["rel"]} for k in keys(metrics) if metrics[k]["kind"] == "ratio"]
    return {
        "as_of": manifest["as_of"],
        "known_by": manifest["known_by"],
        "tolerances": tolerances,
        "not_eligible": known(replay, "not_eligible") or [],
        "unreferenced": known(replay, "unreferenced") or [],
        "entities": n["entities"],
        "withheld": n["withheld"],
        "with_gaps": n["with_gaps"],
        "with_unchecked_adjustments": n["with_unchecked"],
        "overrides": len(replay["overrides"]),
        "sampled_cases": known(good, "mutation", "cases"),
        "walk_forward": _outcomes(good["walkForward"]) if "walkForward" in good else None,
    }


def _checked(c: Any, evidence: Mapping[str, Any]) -> dict[str, Any]:
    """Only known fields are kept: free text beside a true claim would borrow its support."""
    name = get(c, "claim")
    if not isinstance(name, str) or name not in CLAIMS:
        return {"claim": "unknown_claim", "supported": False}  # the text of an unknown claim could hold anything
    fields, holds = CLAIMS[name]
    if {*c} - {"claim"} != fields:
        return {"claim": name, "supported": False}
    return {**c, "supported": holds(evidence, c)}


def _packet(q: Mapping[str, Any]) -> dict[str, Any]:
    manifest, replay, observations = q["manifest"], known(q, "replay"), known(q, "observations")
    findings = [] if sealed(manifest) else ["manifest_digest_mismatch"]
    findings += _replay_findings(manifest, replay, observations)
    reports, good = {name: known(q, name) for name in REPORTS}, {}
    for name, r in reports.items():
        if finding := _report_finding(name, r, manifest):
            findings.append(finding)
        else:
            good[name] = r
    findings += _report_findings(good, manifest)
    disclosures = _disclosures(manifest, replay, good)
    if disclosures and disclosures["withheld"] == disclosures["entities"]:
        findings.append("no_entity_rated")
    evidence = {"replay": replay or {}, "mutation": good.get("mutation"), "stability": good.get("stability")}
    conclusions = [_checked(c, evidence) for c in q.get("conclusions", [])]
    findings += [f"unsupported_conclusion:{c['claim']}" for c in conclusions if not c["supported"]]
    if not known(q, "author_role"):
        findings.append("author_role_missing")
    digests = {"mutation": "mutation", "sensitivity": "sensitivity", "stability": "stability", "walk_forward": "walkForward"}
    return seal(
        {
            "schema": "dsi.governance-packet/1",
            "model": known(manifest, "model", "id"),
            "manifest_digest": known(manifest, "digest"),
            "replay_digest": known(replay, "digest"),
            "evidence_digests": {k: known(reports[v], "digest") for k, v in digests.items()},
            "recommendation": "blocked" if findings else ACCEPTED,
            "findings": findings,
            "disclosures": disclosures,
            "conclusions": conclusions,
            "author_role": known(q, "author_role"),
            "validator": None,
            "authority": "none",
            "lifecycle_action": None,
            "statement": "Technical evidence for an independent validator. Not a validation, approval, promotion or statement about real-world outcomes.",
        }
    )


_NOTHING: dict[str, Any] = {
    "schema": "dsi.governance-packet/1",
    "model": None,
    "manifest_digest": None,
    "replay_digest": None,
    "evidence_digests": {},
    "recommendation": "blocked",
    "findings": ["input_malformed"],
    "disclosures": None,
    "conclusions": [],
    "author_role": None,
    "validator": None,
    "authority": "none",
    "lifecycle_action": None,
    "statement": "Nothing was assessed.",
}


def governance_packet(q: Any) -> dict[str, Any]:
    """q: {manifest, replay, observations, mutation, sensitivity, stability, walkForward, conclusions, author_role}.

    Input that cannot be read gives a blocked packet, not an exception.
    """
    try:
        return _packet(q)
    except (TypeError, KeyError, ValueError, AttributeError, IndexError, ArithmeticError):
        return seal(_NOTHING)
