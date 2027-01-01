"""A question for one specialist profile, with typed calculations of the Rust program `dsi-domain-tools`.

The steps are those of flow.py. The input file holds the exact calls and says what is known about the sources. The model sees
neither: it reads the results and the passages, and cannot start or change a calculation.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from ..assistant.ask import build_messages, output_schema
from ..core.cancel import CancelToken
from ..core.canonical import canonical, digest, sha256
from ..core.errors import DsiError, fail
from ..core.kit import has_exactly, is_digest, is_int
from ..core.strict import parse
from ..core.times import utc_ms
from ..domain_tools.calls import Evidence
from ..specialists.profiles.catalog import profile
from ..specialists.profiles.packet import ABOUT
from ..specialists.profiles.run import run_specialist
from ..specialists.profiles.rust import rust_tools
from ..specialists.profiles.tools import as_evidence, check_receipt, domain_request, method_problem, request_problem
from .bundle import as_bytes
from .calculation import Calculation
from .cohort import HistoricalCohorts, check_reference
from .flow import Run, Source
from .request import MAX_COHORT, check_common

Json = dict[str, Any]
SCHEMA, INPUT, REPORT = "dsi.workflow-request.v2", "dsi.workflow-input.v1", "dsi.workflow-report.v2"
TOOL = "domain-tools"
MAX_CALLS = 16
_FIELDS = (
    "schema", "question", "specialist", "family", "subject", "repo", "revision", "release", "as_of", "input", "calculation", "limits")
_CALL = ("method", "chain_id", "numeraire", "inputs", "evidence")
_EVIDENCE = ("id", "digest", "basis", "chain_id", "block", "finality", "observed_at", "known_at")
_UNKNOWN = dict.fromkeys(ABOUT)


@dataclass(frozen=True)
class DomainPrograms:
    """connect(role, deadline_ms) -> a client with one session of the Rust authority, as in `domain_tools.client`."""

    connect: Callable[[str, int], Any]


def check_domain_request(r: Any) -> Json:
    if not has_exactly(r, _FIELDS) or r["schema"] != SCHEMA:
        fail("usage", "invalid_workflow_request")
    check_common(r)
    i, s = r["input"], r["subject"]
    fields = ["data", "sha256", "max_age_seconds"]
    if isinstance(i, dict) and "reference" in i:
        fields.append("reference")
        if i.get("data") != "historical":
            fail("usage", "invalid_workflow_request", "input")
        check_reference(i["reference"])
    if not has_exactly(i, fields) or not is_digest(i["sha256"]) or not is_int(i["max_age_seconds"], 1):
        fail("usage", "invalid_workflow_request", "input")
    if not isinstance(i["data"], str) or not isinstance(r["specialist"], str) or not isinstance(r["family"], str):
        fail("usage", "invalid_workflow_request", "input, specialist or family")
    if not has_exactly(s, ["protocol", "version", "chain_ids", "deployment"]) or not isinstance(s["chain_ids"], list):
        fail("usage", "invalid_workflow_request", "subject")
    if r["family"] not in profile(r["specialist"])["families"]:
        fail("usage", "invalid_workflow_request", "family of this specialist")
    return dict(r)


@dataclass(frozen=True)
class DomainInput:
    """The calls of one question, byte for byte, with the record of each source."""

    data: bytes
    sha256: str
    calls: list[Json]
    admitted: Mapping[str, Evidence]
    about: Mapping[str, Json]

    def shown(self) -> Json:
        return {"sha256": self.sha256, "calls": [c["method"] for c in self.calls], "sources": sorted(self.about)}


def _evidence(e: Any) -> Evidence:
    if not has_exactly(e, _EVIDENCE) or not is_digest(e["digest"]):
        fail("refused", "input_malformed")
    block = e["block"]
    if block is not None and not has_exactly(block, ["position", "hash"]):
        fail("refused", "input_malformed")
    place = {} if block is None else {"position": block["position"], "block_hash": block["hash"]}
    return Evidence(**{k: e[k] for k in _EVIDENCE if k != "block"}, **place)


def check_input(data: bytes, r: Json) -> DomainInput:
    """Refuses an input that the question must not see. The ages and the chains are for Rust to judge."""
    if r["input"]["data"] != "synthetic":
        fail("refused", "cohort_rights_not_checked")
    return _parse_input(data, r)


def _parse_input(data: bytes, r: Json) -> DomainInput:
    pinned = r["input"]
    if len(data) > MAX_COHORT:
        fail("refused", "cohort_too_large")
    if sha256(data) != pinned["sha256"]:
        fail("drift", "cohort_changed")
    given, as_of = parse(data), utc_ms(r["as_of"]) or 0
    if not has_exactly(given, ["schema", "calls", "about"]) or given["schema"] != INPUT:
        fail("refused", "input_malformed")
    calls, sources = given["calls"], given["about"]
    if not isinstance(calls, list) or not 1 <= len(calls) <= MAX_CALLS or not isinstance(sources, dict):
        fail("refused", "input_malformed")
    admitted: dict[str, Evidence] = {}
    asked = []
    for c in calls:
        if not has_exactly(c, _CALL) or not isinstance(c["evidence"], list) or not c["evidence"]:
            fail("refused", "input_malformed")
        records = [_evidence(e) for e in c["evidence"]]
        if any(admitted.setdefault(e.digest, e) != e for e in records):
            fail("refused", "input_contradicts_itself")
        asked.append({**{k: c[k] for k in _CALL if k != "evidence"}, "evidence_digests": [e.digest for e in records]})
    if any(request_problem(a) for a in asked):
        fail("refused", "input_malformed")
    for a in sources.values():
        if not has_exactly(a, ABOUT) or not isinstance(a["upstream_group"], str):
            fail("refused", "input_malformed")
    times = [x for e in admitted.values() for x in (e.observed_at, e.known_at)] + [a[k] for a in sources.values() for k in ("observed_at", "known_at")]
    if any(utc_ms(x) is None for x in times):
        fail("refused", "input_malformed")
    if any((utc_ms(x) or 0) > as_of for x in times):
        fail("refused", "cohort_after_as_of")
    return DomainInput(data, pinned["sha256"], asked, admitted, sources)


class DomainRun(Run):
    """Run with another input, other calculations and the rules of a profile."""

    schema, pinned = REPORT, "input"

    def __init__(self, request: Json, *rest: Any, historical: HistoricalCohorts | None = None) -> None:
        super().__init__(request, *rest)
        self.profile = profile(request["specialist"])
        self.role = self.profile["role"]
        self.receipts: dict[str, Json] = {}
        self.result: Json | None = None
        self._historical = historical
        self._private = request["input"]["data"] == "historical"
        self._admission: Json | None = None

    async def _cohort(self, _: CancelToken) -> None:
        if self._private:
            if self._historical is None or "reference" not in self.request["input"]:
                fail("refused", "cohort_rights_not_checked")
            self._admission = self._historical.resolve(self.request, self.data, model=self.tape.has_model)
            self.cohort = _parse_input(self.data, self.request)
        else:
            self.cohort = check_input(self.data, self.request)
        r = self.request
        self.task = {
            "schema": "dsi.specialist-task.v1", "id": f"task.workflow.{digest(r)[:16]}", "profile": r["specialist"],
            **{k: r[k] for k in ("family", "question", "subject", "as_of", "repo", "revision", "release")},
            # A passage that is not public is left out, and named in the report.
            "max_age_seconds": r["input"]["max_age_seconds"], "classification": "internal" if self._private else "public", "tools": self.cohort.calls}
        if why := method_problem([c["method"] for c in self.cohort.calls], self.profile["families"][r["family"]]):
            fail("refused", why)

    async def _calculate(self, token: CancelToken) -> None:
        self._rights_still_stand()
        t, ms = self.request["calculation"], self.request["limits"]["calculation_ms"]
        if t["tool"] != TOOL:
            fail("refused", "calculation_not_offered")

        def work() -> list[tuple[Json, Json]]:
            out = []
            client = self.parts.calculator.connect(self.role, ms)
            synthetic = not self._private or (self._admission or {}).get("synthetic") is True
            tools = rust_tools(client, admitted=self.cohort.admitted, max_age_seconds=self.request["input"]["max_age_seconds"], synthetic=synthetic)
            for asked in self.cohort.calls:
                if token.cancelled:
                    break
                request = domain_request(asked, self.task)
                receipt = check_receipt(tools(request), request)
                if receipt["engine"]["build_digest"] != t["program_sha256"]:
                    fail("drift", "calculator_changed")
                out.append((request, receipt))
            return out

        # The client blocks. After a stop, the call that is running ends by its own deadline and its result is dropped.
        done = await asyncio.to_thread(work)
        self.receipts = {digest(q): r for q, r in done}
        whole = [r for _, r in done]
        self.calculation = Calculation(TOOL, t["program_sha256"], b"".join(map(as_bytes, whole)), digest(whole), whole)
        self.items = [as_evidence(r, q, classification=self.task["classification"]) for q, r in done if r["output"] is not None]

    def _rights_still_stand(self) -> None:
        if self._admission is not None and self._historical is not None:
            current = self._historical.resolve(self.request, self.data, model=self.tape.has_model)
            if current != self._admission:
                fail("refused", "cohort_admission_changed")

    async def _answer(self, token: CancelToken) -> None:
        self._rights_still_stand()
        await super()._answer(token)

    def redact_on_denial(self) -> None:
        """Perform the final rights check even if a calculation failed or no model answered."""
        if not self._private:
            return
        try:
            self._rights_still_stand()
            if self._admission is not None and self.reason != "evidence_withdrawn":
                return
        except DsiError as error:
            self._end("evidence_still_stands", "refused", error.code)
        self._forget()
        self._admission, self.cohort, self.calculation = None, None, None
        self.items, self.receipts, self.data = [], {}, b""

    def _about(self, item: Json) -> Json:
        """What the input file says about the source. A source that it does not name stays unknown, and is then left out."""
        c = item["evidence"]["citations"][0]
        name = c["source_id"] if c["kind"] == "document" else f"{c['repo']}/{c['path']}"
        return dict(self.cohort.about.get(name) or {**_UNKNOWN, "upstream_group": name})

    async def _ask(self, infer: Any, ctx: Json) -> Json:
        entries = [{"item": x, "about": self._about(x)} for x in self._found["items"]]
        self.result = await run_specialist(
            self.task, evidence=entries, port=self._research, tools=lambda request: self.receipts[digest(request)], infer=infer, ctx=ctx)
        out = {x["id"] for x in self.result["evidence_left_out"]}
        kept = [x for x in self._found["items"] if x["evidence"]["id"] not in out]
        self.source = Source(self._research, {**self._found, "items": kept}, self.items)
        return self.result["answer"]

    def _forget(self) -> None:
        super()._forget()
        self.result = None

    # --- the report -------------------------------------------------------------------------------------------------------

    def _more(self) -> Json:
        r, x = self.request, self.result
        return {
            **({"cohort_admission": self._admission} if self._private else {}),
            "profile": {k: self.profile[k] for k in ("id", "version", "digest")}, "family": r["family"], "subject": r["subject"],
            "claim_types": [c["type"] for c in x["claims"]] if x else [], "uncertainty": x["uncertainty"] if x else [],
            "escalation": x["escalation"] if x else None, "evidence_left_out": x["evidence_left_out"] if x else [],
            "calculations": [{k: c[k] for k in ("method", "status", "reason", "basis", "output_digest")} for c in self.receipts.values()]}

    def _answer_receipts(self) -> list[Json]:
        return [*super()._answer_receipts(), *([self.result["receipt"]] if self.result else [])]

    def _prompt(self) -> str:
        p = self.profile
        return digest([p["digest"], self.request["family"], build_messages("", [], p["answers_as"]), output_schema()])

    def _limitations(self) -> tuple[str, ...]:
        existing = super()._limitations()
        if self._private and (self._admission or {}).get("synthetic") is True:
            return ("Historical workflow rehearsal only: the cohort and its admission are synthetic.", *existing[1:])
        return ("The cohort is historical and its admission is limited to this workflow.", *existing[1:]) if self._private else existing

    def files(self) -> dict[str, bytes]:
        out = super().files()
        return out if self.result is None else {**out, "specialist.json": as_bytes(self.result)}


async def run_domain(
    request: Any,
    data: bytes,
    *,
    parts: Any,
    tape: Any,
    signal: CancelToken | None = None,
    historical: HistoricalCohorts | None = None,
) -> dict[str, bytes]:
    """The files of one report, as run_workflow() gives them."""
    r = check_domain_request(parse(canonical(request).encode()))
    run = DomainRun(r, data, parts, tape, signal or CancelToken(), historical=historical)
    await run.go()
    run.redact_on_denial()
    return run.files()
