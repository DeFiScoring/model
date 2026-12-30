"""One offline specialist projection, backed by an operator-pinned synthetic cohort and exact Rust replay."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..core.canonical import digest, sha256
from ..core.errors import DsiError, fail
from ..core.kit import has_exactly, is_digest, is_int
from ..core.strict import parse
from ..core.times import utc_ms
from ..specialists.profiles.catalog import profile
from ..specialists.profiles.rust import rust_tools
from ..specialists.profiles.tools import as_evidence, check_receipt, domain_request
from ..workflows import bundle
from ..workflows.bundle import as_bytes
from ..workflows.domain import REPORT, DomainInput, check_domain_request, check_input
from .publish import NotAvailable

REQUEST, RESULT = "dsi.platform-specialist-request.v1", "dsi.platform-specialist-result.v1"
PROFILE, FAMILY, METHOD = "liquidity-liquidation", "depth-under-stress", "liquidity.constant_product"
CHAIN, UNIT = "eip155:1", "reserve_out_raw_units"
MAX_AGE_MS = 900_000
_REVISION = re.compile(r"[0-9a-f]{40}")
_AMOUNT = re.compile(r"0|[1-9][0-9]{0,77}")
_FIELDS = ("schema", "report", "revision", "audience", "chain_id", "max_age_ms")
_MEMBERS = frozenset({"report.json", "evidence.json", "request.json", "cohort.json", "calculation.ndjson"})


def check_request(r: Any) -> dict[str, Any]:
    if (not has_exactly(r, _FIELDS) or r["schema"] != REQUEST or not is_digest(r["report"])
            or not isinstance(r["revision"], str) or not _REVISION.fullmatch(r["revision"])
            or not is_int(r["max_age_ms"], 1) or r["max_age_ms"] > MAX_AGE_MS or r["chain_id"] != CHAIN
            or r["audience"] not in ("public", "internal")):
        fail("usage", "invalid_platform_request")
    if r["audience"] != "public":
        fail("unavailable", "authority_unavailable")
    return r


def read_bundle(root: Path, report: str) -> dict[str, bytes]:
    """The specialist projection needs the complete deterministic inputs and receipt."""
    try:
        selected = getattr(bundle, "read_selected", None)
        if selected is not None:
            return selected(root, report, _MEMBERS).files
        # The PR #384 base still has only the whole-bundle reader.
        return bundle.read(root, report)
    except DsiError as error:
        raise NotAvailable(error.code) from None


@dataclass(frozen=True)
class BoundReport:
    cohort: DomainInput
    request: dict[str, Any]
    receipt: dict[str, Any]
    profile: dict[str, Any]
    status: str
    build: str
    as_of: int
    max_age_seconds: int


def _bind(
    r: dict[str, Any], files: dict[str, bytes], *, clock: Callable[[], int], synthetic_cohort: str, release: str | None,
) -> BoundReport:
    """Check all stored inputs before asking the current authority to replay anything."""
    if not _MEMBERS <= files.keys():
        raise NotAvailable("specialist_bundle_incomplete")
    report, evidence, request = (parse(files[n]) for n in ("report.json", "evidence.json", "request.json"))
    if report["schema"] != REPORT:
        raise NotAvailable("report_form_not_offered")
    q = check_domain_request(request)
    p = profile(PROFILE)
    profile_ref = {k: p[k] for k in ("id", "version", "digest")}
    if (q["specialist"], q["family"], q["subject"]["chain_ids"]) != (PROFILE, FAMILY, [CHAIN]):
        raise NotAvailable("scope_not_offered")
    if release is not None and q["release"] != release:
        raise NotAvailable("report_release_changed")
    if q["revision"] != r["revision"]:
        fail("drift", "revision_changed")
    if (report["request"] != digest(q) or report["evidence_digest"] != digest(evidence) or report["profile"] != profile_ref
            or any(report[k] != q[k] for k in ("revision", "repo", "release", "as_of", "specialist", "family", "subject"))):
        raise NotAvailable("report_binding_changed")
    if (report["status"] not in ("answered", "abstained") or report["qualification"]["data"] != "synthetic"
            or report["qualification"]["authorizes"] != [] or q["input"]["sha256"] != synthetic_cohort
            or any(e["gives"] != "calculation" for e in evidence)):
        raise NotAvailable("synthetic_evidence_required")
    as_of = utc_ms(q["as_of"])
    if as_of is None or not as_of <= clock() < as_of + r["max_age_ms"]:
        fail("drift", "stale_report")

    cohort = check_input(files["cohort.json"], q)
    if len(cohort.calls) != 1 or cohort.about or len(cohort.admitted) != 1:
        raise NotAvailable("scope_not_offered")
    asked = cohort.calls[0]
    (source,) = cohort.admitted.values()
    if (asked["method"] != METHOD or asked["chain_id"] is not None or asked["numeraire"] is not None
            or source.basis != "assumed" or source.chain_id != CHAIN or source.position is not None
            or source.finality is not None or source.digest != digest(asked["inputs"])):
        raise NotAvailable("synthetic_evidence_required")

    work = domain_request(asked, {**q, "max_age_seconds": q["input"]["max_age_seconds"], "classification": "public"})
    lines = files["calculation.ndjson"].splitlines()
    if len(lines) != 1:
        raise NotAvailable("calculation_binding_changed")
    kept = check_receipt(parse(lines[0]), work)
    build = q["calculation"]["program_sha256"]
    expected = [as_evidence(kept, work, classification="public")] if kept["output"] is not None else []
    public = [{"evidence": x["evidence"], "gives": "calculation", "text": x["text"]} for x in expected]
    if (not kept["synthetic"] or kept["engine"]["build_digest"] != build or kept["basis"] != "scenario"
            or q["calculation"]["tool"] != "domain-tools" or evidence != public or files["calculation.ndjson"] != as_bytes(kept)
            or report["calculation"] != {
                "tool": "domain-tools", "program_sha256": build, "input_sha256": synthetic_cohort,
                "output_sha256": sha256(as_bytes(kept)), "result_digest": digest([kept]), "events": 1,
                "evidence": [x["evidence"]["id"] for x in expected],
            }):
        raise NotAvailable("calculation_binding_changed")

    method = (kept["origin"] or {}).get("method") or {}
    if (method.get("id"), method.get("version"), method.get("units")) != (METHOD, "1", "raw token units, parts per million"):
        raise NotAvailable("calculation_units_unknown")

    return BoundReport(cohort, work, kept, profile_ref, report["status"], build, as_of, q["input"]["max_age_seconds"])


def project(
    r: dict[str, Any], files: dict[str, bytes], *, clock: Callable[[], int], synthetic_cohort: str, connect: Callable[[str], Any],
    release: str | None = None,
) -> dict[str, Any]:
    """Only deterministic results are projected. Research and model output never enter the response."""
    try:
        bound = _bind(r, files, clock=clock, synthetic_cohort=synthetic_cohort, release=release)
    except DsiError as error:
        if error.code in ("revision_changed", "stale_report"):
            raise
        raise NotAvailable(error.code) from None
    except (KeyError, TypeError, ValueError, RecursionError):
        raise NotAvailable("specialist_artifact_malformed") from None

    # A self-consistent bundle can still contain invented numbers. Repeat using the registered tool and authority.
    work, kept = bound.request, bound.receipt
    role = profile(PROFILE)["role"]
    replay = rust_tools(connect(role), admitted=bound.cohort.admitted, max_age_seconds=bound.max_age_seconds, synthetic=True)
    if check_receipt(replay(work), work) != kept:
        raise NotAvailable("calculation_replay_changed")
    issued = clock()
    if not bound.as_of <= issued < bound.as_of + r["max_age_ms"]:
        fail("drift", "stale_report")
    value = None
    if kept["status"] == "ok" and bound.status == "answered":
        amount = kept["output"].get("amount_out")
        if not isinstance(amount, str) or not _AMOUNT.fullmatch(amount) or kept["units"]:
            raise NotAvailable("calculation_units_unknown")
        value = {"field": "amount_out", "decimal": amount, "unit": UNIT, "output_digest": kept["output_digest"]}
    reason = None if value is not None else "calculation_incomplete" if kept["status"] != "ok" else "report_abstained"
    return {
        "schema": RESULT, "request": digest(r), "report": r["report"], "revision": r["revision"], "audience": "public", "chain_id": CHAIN,
        "as_of_ms": bound.as_of, "issued_at_ms": issued, "expires_at_ms": bound.as_of + r["max_age_ms"],
        "profile": bound.profile, "family": FAMILY, "data": "synthetic", "use": "development_only",
        "status": "supported" if value is not None else "abstained", "reason": reason,
        "basis": "scenario", "method": METHOD, "method_version": "1", "engine_digest": bound.build,
        "receipt_digest": digest(kept), "source": {"kind": "synthetic_cohort", "digest": synthetic_cohort}, "value": value,
    }
