"""A point-in-time market feature table and audit for synthetic research."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping, Sequence
from typing import Any

from ...core.canonical import digest
from ...core.errors import fail
from ...core.kit import is_int
from ...core.times import iso
from ...datasets.facts import SCOPE, observation_id
from .cohort import SCHEMA as COHORT
from .cohort import read_cohort
from .experiment import refuse_real_run
from .features import build, check_manifest, observation_scope, scoped_subject, visible_rows
from .metrics import drift, rounded
from .synthetic import DAY, START

Json = dict[str, Any]
MARKET = (
    ("available_liquidity", "usd", "available_liquidity_usd", "last"),
    ("liquidity_change", "usd", "available_liquidity_usd", "change"),
    ("utilization", "fraction", "utilization_fraction", "last"),
    ("liquidation_pressure", "fraction", "liquidation_pressure_fraction", "last"),
    ("concentration", "fraction", "top_counterparty_fraction", "last"),
    ("oracle_deviation", "basis_points", "oracle_abs_deviation_bps", "last"),
)


def market_manifest(source_digest: str) -> Json:
    """Version the columns, model units, transforms and lookbacks of the example market table."""
    return check_manifest({
        "schema": "dsi.feature-manifest.v2", "id": "synthetic.market-features", "version": "1.0.0",
        "purpose": "research", "synthetic": True, "rights": "synthetic", "source_digests": [source_digest],
        "features": [{"name": name, "unit": unit, "value": value, "transform": how, "window_seconds": 172800, "max_age_seconds": 86400}
                     for name, unit, value, how in MARKET],
        "label": {"value": "market_event", "kind": "class", "horizon_seconds": 86400, "classes": ["normal", "stress"], "unit": "category",
                  "coverage": {"mode": "any_event", "cadence_seconds": 86400, "endpoint_tolerance_seconds": None, "max_delay_seconds": 86400}},
    })


def feature_table(
    manifest: Mapping[str, Any], rows: Sequence[Mapping[str, Any]], cohort_data: Mapping[str, Any],
    times: Sequence[int], *, reference_end: int,
) -> Json:
    """Build eligible decisions and their evidence without attaching follow-up or training a model."""
    manifest = check_manifest(manifest)
    refuse_real_run(manifest)
    if manifest["rights"] != "synthetic":
        fail("refused", "feature_table_requires_synthetic_rights")
    if not is_int(reference_end, 0) or not times or any(not is_int(t, 0) for t in times):
        fail("usage", "bad_feature_calendar")
    dates = sorted(set(times))
    if not dates[0] <= reference_end < dates[-1]:
        fail("usage", "bad_feature_reference")
    cohort = read_cohort(cohort_data, require_scoped=True)
    if any(None in scope for _, scope in cohort.subjects):
        fail("refused", "incomplete_market_scope")
    visible = visible_rows(rows, dates[-1])
    for row in visible:
        entity = row.get("entity")
        scope = observation_scope(entity, row.get("scope"))
        if scoped_subject(entity, scope) not in cohort.spells:
            fail("refused", "entity_outside_the_cohort")

    subjects = {scoped_subject(entity, scope): dict(zip(SCOPE, scope, strict=True)) for entity, scope in cohort.subjects}
    dates_eligible = {at: cohort.at(at) for at in dates}

    def eligible(identity: str, at: int) -> bool:
        return identity in dates_eligible[at]

    examples, _ = build(
        manifest, visible, dates, until=dates[-1], eligible=eligible, declared=cohort.subjects, decisions_only=True, trace_features=True,
    )
    by_id = {r["id"]: r for r in visible}
    decisions = [e for e in examples if eligible(e.identity, e.at)]
    evidence, items, gaps, coverage = {}, [], Counter(), Counter()
    for example in decisions:
        trace = example.feature_trace or {}
        scope = subjects[example.identity]
        period = "reference" if example.at <= reference_end else "current"
        coverage[period, scope["network"]] += 1
        fields = {}
        for definition in manifest["features"]:
            name = definition["name"]
            gap, ids = trace[name]
            for i in ids:
                if i not in evidence:
                    source = by_id[i]
                    evidence[i] = {k: source[k] for k in ("source_id", "source_digest", "event_at", "known_at", "fetched_at", "correction_of")}
                    evidence[i]["observation_digest"] = digest(source)
            if gap:
                gaps[period, scope["network"], name, gap] += 1
            estimate = example.x[name]
            fields[name] = {"estimate": None if estimate is None else repr(estimate), "gap": gap, "observations": list(ids)}
        items.append({"entity": example.entity, "identity": example.identity, "scope": scope, "decision_at": iso(example.at), "features": fields})
    before = [e for e in decisions if e.at <= reference_end]
    after = [e for e in decisions if e.at > reference_end]
    body = {
        "schema": "dsi.lab-feature-table.v1", "use": "research_only", "qualification": "unqualified", "synthetic": True,
        "value_encoding": "binary64_round_trip_text",
        "manifest": manifest, "manifest_digest": digest(manifest), "reference_end": iso(reference_end), "decision_dates": [iso(at) for at in dates],
        "membership_digest": digest([[e.identity, e.at] for e in decisions]), "ended_by_last_decision": len(cohort.ended(dates[-1])),
        "reference_decisions": len(before), "current_decisions": len(after), "rows": items, "evidence": evidence,
        "coverage": [{"period": p, "network": n, "decisions": count} for (p, n), count in sorted(coverage.items())],
        "missingness": [{"period": p, "network": n, "feature": f, "reason": r, "count": c} for (p, n, f, r), c in sorted(gaps.items())],
        "drift": rounded(drift(before, after)) if before and after else None,
    }
    return {**body, "digest": digest(body)}


def synthetic_market_data() -> Json:
    """Invent two scoped markets with one disclosed exit and uneven feature coverage."""
    source = digest("synthetic.market-features.v1")
    rows, members = [], []
    days = [START + i * DAY for i in range(4)]
    for network in ("synthetic.a", "synthetic.b"):
        scope = {"network": network, "protocol": "fixture", "deployment": "pool-demo", "version": "v1", "market": "usd"}
        ended = days[2] if network == "synthetic.b" else None
        members.append({
            "entity": "pool", "scope": scope, "eligible_from": iso(days[0]), "eligible_known_at": iso(days[0]),
            "ended_at": iso(ended) if ended is not None else None, "ended_known_at": iso(ended) if ended is not None else None,
            "end_reason": "inactive" if ended is not None else None,
        })
        for i, day in enumerate(days[:2] if ended is not None else days):
            values = {
                "available_liquidity_usd": str((80 if ended is not None else 110) - i * 10),
                "utilization_fraction": ("0.4", "0.5", "0.6", "0.7")[i], "liquidation_pressure_fraction": "0.05",
                "top_counterparty_fraction": "0.3", "oracle_abs_deviation_bps": None if ended is not None else str(i * 5),
            }
            row = {
                "schema": "dsi.observation.v1", "entity": "pool", "scope": scope, "event_at": iso(day), "known_at": iso(day), "fetched_at": iso(day),
                "values": values, "missing": {k: "source_did_not_report" for k, v in values.items() if v is None},
                "source_id": "src_" + source[:32], "source_digest": source, "correction_of": None, "group": None,
            }
            rows.append({**row, "id": observation_id(row)})
    return {"manifest": market_manifest(source), "rows": rows, "cohort_data": {"schema": COHORT, "members": members, "gaps": []},
            "times": days, "reference_end": days[1]}
