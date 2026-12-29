"""From a stored report to a result that one audience may read. Rights come first, and a refusal does not say what exists."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from pathlib import Path
from typing import Any

from ..core.canonical import loads, sha256
from ..core.errors import DsiError
from ..core.times import iso, utc_ms
from ..workflows import bundle
from ..workflows.calculation import chain_of, periods_of, source_id_of
from ..workflows.flow import REPORT as WORKFLOW_REPORT
from .contract import PARTS, check_request, check_result, digest_of_request, refuse_as

Json = dict[str, Any]
#: (repo, question, revision, release, as_of) -> the passages that may be read now
Search = Callable[..., Awaitable[Json]]
_GAPS = {"research_approval_not_checked": "research_approval_not_checked", "retrieval_insufficient_evidence": "nothing_found",
         "retrieval_no_eligible_evidence": "nothing_found"}
_REASONS = ("claims_need_a_reader", "no_model_available")


class NotAvailable(Exception):
    """The report may not be read here. why is for the operator, and the reader gets `not_available`."""

    def __init__(self, why: str) -> None:
        super().__init__(why)
        self.why = why


def _open(root: Path, id: str, *, incidents: bool) -> dict[str, bytes]:
    try:
        names = {"report.json", "evidence.json"}
        if incidents:
            names.add("calculation.ndjson")
        return bundle.read_selected(root, id, names).files
    except DsiError as e:
        raise NotAvailable(e.code) from None


def _public(report: Json, evidence: Sequence[Json]) -> None:
    """One passage that is not public closes the whole report. A gap in it would tell that the passage exists."""
    if report["schema"] != WORKFLOW_REPORT:
        # The contract has no form for the result of a profile yet.
        raise NotAvailable("report_form_not_offered")
    if report["status"] not in ("answered", "abstained") or report["calculation"] is None:
        raise NotAvailable("report_has_no_result")
    if report["qualification"]["data"] != "synthetic":
        raise NotAvailable("data_rights_not_checked")
    if any(x["evidence"]["classification"] != "public" or x["evidence"]["admission"] != "admitted" for x in evidence):
        raise NotAvailable("evidence_not_public")


def _locator(c: Mapping[str, Any]) -> Json:
    names = ("kind", "repo", "commit", "path", "start_line", "end_line") if c["kind"] == "git" else ("kind", "source_id", "revision", "object_digest")
    return {n: c[n] for n in names}


def _incidents(output: bytes, result_digest: str, ids: Mapping[str, str]) -> list[Json]:
    events = [loads(line) for line in output.splitlines()]
    if chain_of(events) != result_digest:
        raise NotAvailable("calculation_receipt_does_not_match")
    out = []
    for subject, periods in periods_of(events).items():
        _, name, metric = subject.split("|")
        out += [{"subject": name, "metric": metric, **p, "evidence": ids[source_id_of(result_digest, subject)]} for p in periods if p["category"] != "none"]
    return out


async def publish(request: Any, *, root: Path, search: Search, now: float) -> Json:
    """The result for a request, or DsiError with a code of REFUSALS, or NotAvailable."""
    r = check_request(request)
    if r["audience"] != "public":
        # The Rust policy has no operation for this yet, and a message is never an authorization.
        raise refuse_as("authority_unavailable")
    parts = PARTS[r["kind"]]
    files = _open(root, r["report"], incidents="incidents" in parts)
    report, evidence = loads(files["report.json"]), loads(files["evidence.json"])
    _public(report, evidence)
    if report["cohort"]["network"] != r["network"]:
        raise refuse_as("wrong_network")
    if report["revision"] != r["revision"]:
        raise refuse_as("revision_changed")
    as_of = utc_ms(report["as_of"]) or 0
    until = as_of + r["max_age_ms"]
    if not as_of <= now < until:
        raise refuse_as("stale_report")
    read = [x["evidence"] for x in evidence if x["gives"] == "source"]
    if read:
        # A source can be withdrawn, or its review can end, after the report was made.
        found = await search(
            repo=report["repo"], question=report["question"], revision=report["revision"], release=report["release"], as_of=report["as_of"])
        current = {x["evidence"]["id"]: (sha256(x["text"]), x["evidence"]["classification"]) for x in found["items"]}
        if any(current.get(e["id"]) != (e["content_digest"], "public") for e in read):
            raise refuse_as("evidence_withdrawn")
    c, claims = report["calculation"], (report["answer"] or {}).get("claims", [])
    computed = [x for x in evidence if x["gives"] == "calculation"]
    ids = {x["evidence"]["citations"][0]["source_id"]: x["evidence"]["id"] for x in computed}
    model = report["qualification"]["model_digest"]
    return check_result({
        "schema": "dsi.platform-result.v1", "request": digest_of_request(r), "kind": r["kind"], "report": r["report"], "audience": r["audience"],
        "network": r["network"], "repo": report["repo"], "revision": report["revision"], "release": report["release"], "as_of": report["as_of"],
        "issued_at": iso(now), "expires_at": iso(until), "status": report["status"],
        "reason": report["reason"] if report["reason"] in _REASONS else "no_supported_claim",
        "method": {
            "calculation": {k: c[k] for k in ("tool", "program_sha256", "input_sha256", "output_sha256", "result_digest")},
            "model": {"state": "none" if model is None else "unqualified", "digest": model}},
        "review": {"read_by_a_person": False, "independently_evaluated": False}, "data": "synthetic", "use": "development_only",
        "statements": [{"text": x["text"], "evidence": x["evidence"]["id"], "written_by": "program"} for x in computed] if "statements" in parts else None,
        "incidents": _incidents(files["calculation.ndjson"], c["result_digest"], ids) if "incidents" in parts else None,
        "evidence": [
            {**{k: x["evidence"][k] for k in ("id", "kind", "trust", "content_digest")}, "locators": [_locator(y) for y in x["evidence"]["citations"]]}
            for x in evidence],
        "withheld": [{"what": "model_claims", "count": len(claims), "reason": "not_read_by_a_person"}] if claims else [],
        "gaps": sorted({_GAPS.get(g, "other") for g in report["gaps"]}), "limitations": report["limitations"],
    })
