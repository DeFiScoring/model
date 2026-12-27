"""The aggregate receipt of one arm: what may leave the evaluator, for the registry (#210) and the readiness report (#235).

It holds digests, counts, intervals and dates. It never holds a case, a family, a prompt or an answer. The registry reads
`profile`, `synthetic`, `identity` and `result`, and counts a receipt only when all four say that a known model really ran.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from ..core.canonical import digest, is_digest, seal, sealed
from ..core.times import utc_ms
from ..protocol.values import among, get
from .freshness import cases_digest

Json = dict[str, Any]
SCHEMA = "dsi.portfolio-receipt/1"
#: Only the program that hashed the files of the model may say `verified`.
IDENTITY = ("verified", "unverified")


def _gate(g: Json) -> Json:
    m = g.get("measured") or {}
    kept = ("families", "families_passed", "cases", "events", "unobserved", "rate", "ci95")
    return {"metric": g["metric"], "status": g["status"], "target": g["target"], "measured": {k: m[k] for k in kept if k in m}}


def _contamination(scan: Any) -> str:
    if not sealed(scan):
        return "not_scanned"
    return "no_overlap_found" if get(scan, "clean") is True and get(scan, "findings") == [] else "overlap_found"


def receipt(plan: Json, report: Json, verdict: Json, arm: str, *, profile: str, identity: str, scan: Any, register: Json) -> Json:
    """`profile` is the digest of the profile document in the registry."""
    if not is_digest(profile) or not among(identity, IDENTITY):
        raise TypeError("receipt")
    if not all(map(sealed, (plan, report, verdict))) or report["plan_digest"] != plan["digest"] or verdict["report_digest"] != report["digest"]:
        raise TypeError("receipt_parts")
    row = next(a for a in report["arms"] if a["arm"] == arm)
    judged = next(a for a in verdict["arms"] if a["arm"] == arm)
    artifact = next(a["identity"] for a in plan["arms"] if a["id"] == arm)
    measured = utc_ms(row["measured_at"])
    expires = None if measured is None else (datetime.fromtimestamp(measured / 1000, UTC) + timedelta(days=register["max_age_days"])).strftime("%Y-%m-%dT%H:%M:%SZ")
    return seal(
        {
            "schema": SCHEMA,
            "profile": profile,
            "synthetic": row["evidence"] != "measured",
            "identity": identity,
            "result": row["status"],
            "capability": plan["capability"],
            "candidate": digest(artifact),
            "parts": {k: v.get("digest") for k, v in artifact.items()},
            "cohort": {
                "digest": cases_digest(plan["cases"]),
                "split": plan["split"],
                "cases": len(plan["cases"]),
                "families": len({c["family"] for c in plan["cases"]}),
                "repeats": plan["repeats"],
            },
            "budget": plan["budget"],
            "gates": [_gate(g) for g in row["gates"]],
            "comparisons": [c for c in report["comparisons"] if c["arm"] == arm],
            "contamination": _contamination(scan),
            "use": row["use"],
            "measured_at": row["measured_at"],
            "expires_at": expires,
            "evidence": {"plan": plan["digest"], "report": report["digest"], "verdict": verdict["digest"], "run": row["run_digest"], "criteria": plan["register_digest"]},
            "verdict": judged["verdict"],
            "open": judged["missing"],
            "against": judged["against"],
            "qualified": False,
        }
    )
