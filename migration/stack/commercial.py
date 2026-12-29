"""Review public launch decisions and scoped evidence offline. The output cannot activate anything."""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "contracts/clients/python"))
from dsi_wire import DsiError, digest, parse  # noqa: E402

MATRIX = "docs/decisions/launch-matrix.json"
PRO = "docs/decisions/pro-commercial-packet-2026-12-25.md"
REVISION = re.compile(r"[0-9a-f]{40}")
PRO_DECISIONS = tuple(f"R{i}" for i in range(1, 20))
# These are evidence questions for each use, not product release rules.
GATES = {
    "core_portfolio": ("base_calculation", "delivery_controls"),
    "pro_report": ("delivery_controls", "customer_rights", "independent_review"),
    "news_metadata": ("metadata_rights",),
    "news_summary": ("summary_rights",),
    "news_fulltext_in_analysis": ("analysis_rights",),
    "news_quote": ("quotation_rights",),
    "news_redistribution": ("redistribution_rights",),
    "model_route_gpt_oss_20b": ("model_rights", "model_qualification"),
    "model_route_gpt_oss_120b": ("model_rights", "model_qualification"),
    "billing_settlement": ("tariff_approval", "settlement_reconciliation"),
    "scheduled_review": ("scheduler_controls", "customer_consent"),
    "chatgpt": ("connector_contract", "channel_rights"),
    "claude": ("connector_contract", "channel_rights"),
    "local_mcp": ("connector_contract", "channel_rights"),
    "offline_file": ("export_contract", "channel_rights"),
}
FIELDS = {
    "capability", "gate", "audience", "region", "product_revision", "model_revision", "provenance", "test",
    "producer", "reviewer", "issued_at", "expires_at", "withdrawn", "reference",
}
# Fixed labels only. Free text and submitted evidence contents do not enter the report.
PROVENANCE = {"reviewed_main", "draft", "synthetic"}
TESTS = {"passed", "failed", "skipped", "unknown"}
IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._:/#-]{0,119}")


class ReviewError(ValueError):
    """The snapshot or request could not be reviewed."""


def instant(value: Any) -> datetime | None:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", value):
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


def identifier(value: Any) -> bool:
    return isinstance(value, str) and bool(IDENTIFIER.fullmatch(value))


def git_object(repo: Path, revision: str, path: str) -> str:
    """Read one known public Git object without checking it out."""
    if not REVISION.fullmatch(revision):
        raise ReviewError("full_product_revision_required")
    result = subprocess.run(
        ["git", "-C", str(repo), "cat-file", "blob", f"{revision}:{path}"],
        capture_output=True, timeout=30, check=False,
    )
    if result.returncode or len(result.stdout) > 1024 * 1024:
        raise ReviewError("product_object_unavailable")
    return result.stdout.decode("utf-8")


def rows_of(matrix: Any) -> dict[str, dict[str, Any]]:
    rows = matrix.get("rows") if isinstance(matrix, dict) else None
    if not isinstance(rows, list) or not all(isinstance(row, dict) and identifier(row.get("id")) for row in rows):
        raise ReviewError("product_rows_malformed")
    indexed = {row["id"]: row for row in rows}
    if set(indexed) != set(GATES) or len(indexed) != len(rows):
        raise ReviewError("product_rows_require_reconciliation")
    return indexed


def record_problem(record: dict[str, Any], *, product: str, model: str, audience: str, region: str, at: datetime) -> str:
    issued, expires = instant(record["issued_at"]), instant(record["expires_at"])
    if not issued or not expires or expires <= issued or at < issued:
        return "invalid_effective_period"
    if record["product_revision"] != product or record["model_revision"] != model:
        return "wrong_revision"
    if record["audience"] != audience or record["region"] != region:
        return "wrong_scope"
    if record["withdrawn"]:
        return "withdrawn"
    if expires <= at:
        return "expired"
    if record["producer"] == record["reviewer"]:
        return "self_review"
    if record["provenance"] != "reviewed_main":
        return "synthetic_only" if record["provenance"] == "synthetic" else "draft_evidence"
    if record["test"] != "passed":
        return f"test_{record['test']}"
    return "reported_pass"


def record_key(record: Any) -> tuple[str, str] | None:
    if not isinstance(record, dict) or set(record) != FIELDS:
        return None
    if not all(identifier(record[k]) for k in (
        "capability", "gate", "audience", "region", "product_revision", "model_revision",
        "producer", "reviewer", "reference", "provenance", "test",
    )) or type(record["withdrawn"]) is not bool:
        return None
    cap, gate = record["capability"], record["gate"]
    if gate not in GATES.get(cap, ()) or record["provenance"] not in PROVENANCE or record["test"] not in TESTS:
        return None
    return cap, gate


def review(
    matrix: dict[str, Any], pro: tuple[str, ...], records: Any, *,
    product: str, model: str, audience: str, region: str, at: str,
) -> dict[str, Any]:
    rows = rows_of(matrix)
    if pro != PRO_DECISIONS:
        raise ReviewError("pro_register_requires_reconciliation")
    now = instant(at)
    if (not now or not all(REVISION.fullmatch(x) for x in (product, model))
            or not identifier(audience) or not identifier(region)):
        raise ReviewError("review_scope_malformed")
    if not isinstance(records, list) or len(records) > 10_000:
        raise ReviewError("evidence_record_limit")
    by_gate: dict[tuple[str, str], Counter[str]] = {}
    malformed = 0
    for record in records:
        key = record_key(record)
        if key is None:
            malformed += 1
            continue
        reason = record_problem(record, product=product, model=model, audience=audience, region=region, at=now)
        by_gate.setdefault(key, Counter())[reason] += 1
    reconciled = matrix.get("reconciled")
    reconciled_revision = reconciled.get("revision") if isinstance(reconciled, dict) else None
    if not isinstance(reconciled_revision, str) or not REVISION.fullmatch(reconciled_revision):
        raise ReviewError("reconciliation_revision_missing")
    capabilities = []
    for cap, requirements in GATES.items():
        row = rows[cap]
        # Unknown or changed product states need owner reconciliation, never interpretation here.
        pending = row.get("decision") == "pending_owner" and row.get("released") is False and row.get("approved_purpose") is None
        gates = []
        for gate in requirements:
            counted = by_gate.get((cap, gate), Counter())
            why = "missing" if not counted else "multiple_records" if sum(counted.values()) > 1 else next(iter(counted))
            gates.append({"gate": gate, "reason": why, "counts": dict(sorted(counted.items()))})
        capabilities.append({
            "capability": cap, "product_decision": "pending_owner" if pending else "requires_reconciliation",
            "deployment": "unverified", "evidence_state": "needs_human_review" if all(
                g["reason"] == "reported_pass" for g in gates
            ) and not malformed else "blocked",
            "gates": gates,
        })
    body = {
        "schema": "dsi.commercial-rehearsal.v1", "at": at,
        "product_revision": product, "model_revision": model, "audience": audience, "region": region,
        "reconciled_revision": reconciled_revision, "product_snapshot_requires_refresh": reconciled_revision != product,
        "product_pending_owner": sum(r["product_decision"] == "pending_owner" for r in capabilities),
        "pro_proposals": list(pro), "records": len(records), "malformed_records": malformed,
        "capabilities": capabilities, "inferred_authorizations": 0,
    }
    return {**body, "digest": digest(body)}


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--website", type=Path, required=True, help="read-only product Git repository")
    for option in ("product-revision", "model-revision", "audience", "region", "at"):
        p.add_argument(f"--{option}", required=True)
    p.add_argument("--evidence", type=Path)
    a = p.parse_args()
    try:
        matrix = parse(git_object(a.website, a.product_revision, MATRIX).encode())
        proposals = tuple(re.findall(r"^\| (R[0-9]+) \|", git_object(a.website, a.product_revision, PRO), re.M))
        records = []
        if a.evidence:
            with a.evidence.open("rb") as f:
                raw = f.read(16 * 1024 * 1024 + 1)
            if len(raw) > 16 * 1024 * 1024:
                raise ReviewError("evidence_file_too_large")
            records = parse(raw)
        print(json.dumps(review(
            matrix, proposals, records, product=a.product_revision, model=a.model_revision,
            audience=a.audience, region=a.region, at=a.at,
        ), indent=2))
    except (DsiError, OSError, ValueError, RecursionError, subprocess.SubprocessError) as error:
        print(json.dumps({"state": "blocked", "reason": str(error) if isinstance(error, ReviewError) else "input_unavailable"}))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
