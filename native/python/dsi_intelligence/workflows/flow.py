"""The workflow: request, cohort, retrieval, calculation, answer, second look at the evidence, request for an independent evaluation.

Each step can stop the run. What happened before it stays in the report, and nothing is filled in for what did not happen.
"""

from __future__ import annotations

import asyncio
import inspect
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

from ..assistant.ask import build_messages, output_schema
from ..assistant.specialists import SPECIALISTS, answer_as
from ..core.cancel import Cancelled, CancelToken, guarded
from ..core.canonical import canonical, digest, sha256
from ..core.contracts import assert_contract
from ..core.errors import DsiError, fail
from ..core.kit import has_exactly, is_digest, is_int
from ..core.strict import parse
from ..core.times import utc_ms
from ..inference.gateway import _unfence
from ..telemetry.jsontext import parse_json
from .bundle import as_bytes
from .calculation import Calculation, items_of
from .request import Cohort, check_cohort, check_request

Json = dict[str, Any]
REPORT, RECORD, EVALUATION = "dsi.workflow-report.v1", "dsi.workflow-record.v1", "dsi.evaluation-request.v1"
STEPS = ("cohort", "retrieval", "calculation", "answer", "evidence_still_stands", "independent_evaluation")
_TOOL = MappingProxyType({"id": "tool.workflow", "role": "documentation-evidence-editor", "kind": "tool"})
#: Codes of the retriever that mean "nothing fits". Every other one means that a source could not be used.
_NOTHING_FOUND = ("retrieval_insufficient_evidence", "retrieval_no_eligible_evidence")
_NOT_A_FAILURE = (*_NOTHING_FOUND, "retrieval_degraded_")
_DENIED = ("inference_policy_denied", "inference_rights_exceeded")
_OUTCOME = {"refused": "refused", "drift": "refused", "usage": "refused", "abstained": "abstained"}
_LIMITATIONS = (
    "The cohort is synthetic. Nothing here describes a real protocol, chain or market.",
    "No model is qualified. Fixed rules compared its claims with their quotes, which does not prove them.",
    "No independent evaluator and no person has read this report.",
    "It gives no score, grade or probability, and it authorizes nothing.",
)


@dataclass(frozen=True)
class Parts:
    """What a run works with. source_at(time) opens the approved research and code. calculator: a Calculator, or DomainPrograms."""

    source_at: Callable[[str], Any]
    calculator: Any
    revision_time: str
    environment: Json
    #: The settings of the search, for whoever repeats it.
    retriever: Mapping[str, Any] | None = None


class Tape:
    """Every reading of the clock and every reply of a model, so that a run can be repeated without either. infer: None without a model."""

    def __init__(self, clock: Callable[[], str], infer: Any, *, candidate: Json | None = None,
                 confirm: Callable[[Sequence[Json]], Awaitable[None]] | None = None) -> None:
        self._clock, self._infer, self.has_model = clock, infer, infer is not None
        self.candidate, self.confirm = candidate, confirm
        self.times: list[str] = []
        self.replies: list[Json] = []

    def now(self) -> str:
        self.times.append(self._clock())
        return self.times[-1]

    async def infer(self, *, signal: CancelToken | None = None, **request: Any) -> Json:
        r = self._infer(signal=signal, **request)
        r = await r if inspect.isawaitable(r) else r
        if self.candidate is not None and r.get("ok"):
            self._candidate_reply(r)
        self.replies.append({"request": digest(request), "reply": r})
        return r

    def _candidate_reply(self, r: Json) -> None:
        run = r.get("run")
        identity = run.get("workflow_candidate") if isinstance(run, dict) else None
        text = r.get("text")
        if (
            self.candidate is None or not isinstance(identity, dict) or any(identity.get(k) != v for k, v in self.candidate.items())
            or run.get("model_digest") != self.candidate["profile"] or run.get("model_id") != self.candidate["model_id"]
            or not isinstance(text, str) or run.get("output_digest") != sha256(text)
        ):
            fail("drift", "model_receipt_identity_changed")
        parts = identity.get("parts")
        if (
            not isinstance(parts, dict) or parts.get("profile") != self.candidate["profile"]
            or not all(is_digest(parts.get(k)) for k in ("weights", "runtime"))
            or not all(is_digest(identity.get(k)) for k in ("qualification", "prompt", "input"))
            or not is_int(identity.get("context_tokens"), 1)
            or any(k not in identity or f"{k}_sha256" not in run or identity[k] != run[f"{k}_sha256"] for k in ("template", "tokenizer"))
        ):
            fail("drift", "model_receipt_identity_changed")
        try:
            parsed = parse_json(_unfence(text) if r.get("structured_mode") == "checked-after" else text)
            matches = isinstance(r.get("json"), dict) and digest(parsed) == digest(r["json"])
        except (ValueError, RecursionError, DsiError):
            matches = False
        if not matches:
            fail("drift", "model_receipt_output_changed")

    def record(self) -> Json:
        out = {"schema": RECORD, "has_model": self.has_model, "times": self.times, "replies": self.replies}
        return {**out, "schema": "dsi.workflow-record.v2", "candidate": self.candidate} if self.candidate is not None else out


class Replay(Tape):
    """Gives the recorded times and replies again. Another question to the model finds no reply."""

    def __init__(self, record: Any) -> None:
        self.check_candidate: Callable[[Json], None] | None = None
        keys = ["schema", "has_model", "times", "replies"]
        bound = isinstance(record, dict) and record.get("schema") == "dsi.workflow-record.v2"
        if (
            not has_exactly(record, [*keys, "candidate"] if bound else keys)
            or (not bound and record["schema"] != RECORD)
            or not isinstance(record["has_model"], bool)
            or not isinstance(record["times"], list) or not record["times"] or not all(utc_ms(t) is not None for t in record["times"])
            or not isinstance(record["replies"], list)
            or not all(has_exactly(row, ["request", "reply"]) and is_digest(row["request"]) and isinstance(row["reply"], dict) for row in record["replies"])
        ):
            fail("drift", "record_malformed")
        candidate = record.get("candidate")
        if bound and (
            not has_exactly(candidate, ["profile", "registry", "task", "model_id", "workflow_request"]) or not record["has_model"]
            or not all(is_digest(candidate[k]) for k in ("profile", "registry", "workflow_request"))
            or not all(isinstance(candidate[k], str) and candidate[k] for k in ("task", "model_id"))
        ):
            fail("drift", "record_malformed")
        if not bound and any(
            isinstance(row["reply"].get("run"), dict) and "workflow_candidate" in row["reply"]["run"] for row in record["replies"]
        ):
            fail("drift", "record_malformed")
        times, replies = iter(record["times"]), iter(record["replies"])
        self.start = record["times"][0]

        def reply(*, signal: Any = None, **request: Any) -> Json:
            said = next(replies, None)
            if said is None or said["request"] != digest(request):
                fail("drift", "model_request_changed")
            return said["reply"]

        super().__init__(lambda: next(times, None) or fail("drift", "more_steps_than_recorded"), reply if record["has_model"] else None, candidate=candidate)

    def _candidate_reply(self, r: Json) -> None:
        super()._candidate_reply(r)
        if self.check_candidate is not None:
            self.check_candidate(r["run"]["workflow_candidate"])


class Source:
    """The passages that retrieval found, with the results of the calculation. Each side checks its own citations."""

    def __init__(self, research: Any, found: Json, computed: Sequence[Json]) -> None:
        self._research, self._gaps = research, found["gaps"]
        self.items = [*computed, *found["items"]]
        self._computed = {digest(x["evidence"]["citations"][0]): x["text"] for x in computed}
        self._text = {digest(x["evidence"]["citations"]): x["text"] for x in self.items}

    async def search(self, **_: Any) -> Json:
        return {"items": self.items, "gaps": self._gaps}

    def verify(self, citation: Mapping[str, Any], text: str, *, as_of: str | None = None) -> str | None:
        if citation["kind"] == "document" and citation["source_id"].startswith(("calculation.", "computation.")):
            return None if self._computed.get(digest(citation)) == text else "citation_not_from_this_result"
        return self._research.verify(citation, text, as_of=as_of)

    def withdrawn(self, evidence: Sequence[Json], *, as_of: str) -> list[str]:
        """The passages of an answer that would be refused if it were asked now."""
        return [
            e["id"] for e in evidence
            if any(self.verify(c, self._text.get(digest(e["citations"]), ""), as_of=as_of) is not None for c in e["citations"])]


class Run:
    """One run of the steps. domain.py replaces the input, the calculation and the specialist."""

    schema = REPORT
    #: The field of the request that pins the input.
    pinned = "cohort"

    def __init__(self, request: Json, cohort: bytes, parts: Parts, tape: Tape, signal: CancelToken) -> None:
        self.request, self.data, self.parts, self.tape, self.signal = request, cohort, parts, tape, signal
        self.at = tape.now()
        self.steps: dict[str, Json] = {s: {"step": s, "status": "not_run", "code": None} for s in STEPS}
        self.cohort: Cohort | None = None
        self.calculation: Calculation | None = None
        self.items: list[Json] = []
        self.source: Source | None = None
        self.gaps: list[str] = []
        self.answer: Json | None = None
        self._redacted = False
        self.status, self.reason = "failed", "not_finished"
        self.role = SPECIALISTS[request["specialist"]]["profile"] if request["specialist"] in SPECIALISTS else ""

    def _end(self, step: str, status: str, code: str | None) -> None:
        if self.tape.candidate is not None and (step == "evidence_still_stands" or code in ("cancelled", "deadline_exceeded")):
            self._forget()
        self.steps[step].update(status=status, code=code)
        self.status, self.reason = status, code or ""

    async def go(self) -> None:
        if self.tape.candidate is not None and self.tape.candidate["workflow_request"] != digest(self.request):
            return self._end("cohort", "refused", "candidate_request_mismatch")
        for step, work, ms in (
            ("cohort", self._cohort, None), ("retrieval", self._retrieval, None), ("calculation", self._calculate, "calculation_ms"),
            ("answer", self._answer, "answer_ms"), ("evidence_still_stands", self._recheck, None),
        ):
            try:
                await self._timed(work, ms and self.request["limits"][ms])
            except Cancelled as e:
                late = e.reason == "deadline_exceeded"
                return self._end(step, "failed" if late else "cancelled", "deadline_exceeded" if late else "cancelled")
            except DsiError as e:
                return self._end(step, _OUTCOME.get(e.kind, "failed"), e.code)
            except (OSError, ValueError, RecursionError):
                # The message of the system can name a private path.
                return self._end(step, "failed", "source_unreadable")
            if self.steps[step]["status"] != "not_run":
                return
            self.steps[step]["status"] = "passed"
        self.status, self.reason = "answered", "claims_need_a_reader"

    async def _timed(self, work: Callable[[CancelToken], Awaitable[None]], ms: int | None) -> None:
        token = CancelToken(self.signal)
        timer = asyncio.get_running_loop().call_later(ms / 1000, token.cancel, "deadline_exceeded") if ms else None
        try:
            if token.cancelled:
                raise Cancelled(token.reason)
            await guarded(work(token), token)
            if token.cancelled:
                raise Cancelled(token.reason)
        finally:
            if timer:
                timer.cancel()
            token.close()

    async def _cohort(self, _: CancelToken) -> None:
        self.cohort = check_cohort(self.data, self.request)

    async def _retrieval(self, _: CancelToken) -> None:
        r = self.request
        self._research = self.parts.source_at(self.at)
        found = await self._research.search(question=r["question"], revision=r["revision"], release=r["release"], as_of=r["as_of"])
        self.gaps = found["gaps"]
        # A pinned release that expired, changed or cannot be read is no reason to answer without it.
        unusable = next((g for g in found["gaps"] if g.startswith("retrieval_") and not g.startswith(_NOT_A_FAILURE)), None)
        if unusable or "release_not_pinned" in found["gaps"]:
            fail("refused", unusable or "release_not_pinned")
        self._found = found

    async def _calculate(self, _: CancelToken) -> None:
        assert self.cohort
        t = self.request["calculation"]
        if t["tool"] != self.parts.calculator.tool:
            fail("refused", "calculation_not_offered")
        self.calculation = await self.parts.calculator.calculate(self.cohort, program_sha256=t["program_sha256"])
        self.items = items_of(self.calculation, self.cohort, at=self.at)

    async def _before_inference(self) -> None:
        """A domain workflow may require live dataset standing for each dispatch."""

    async def _answer(self, token: CancelToken) -> None:
        async def infer(**request: Any) -> Json:
            await self._before_inference()
            if token.cancelled:
                raise Cancelled(token.reason)
            return await self.tape.infer(signal=token, **request)

        ctx = {"started_at": self.at, "clock": self.tape.now, "revision_time": self.parts.revision_time, "environment": self.parts.environment}
        self.answer = await self._ask(infer if self.tape.has_model else None, ctx)
        if self.answer["status"] != "answered":
            await self._candidate_still_stands()
            why = self.answer["abstention_reason"]
            self._end("answer", "refused" if why in _DENIED else "failed" if why.startswith("inference_") else "abstained", why)

    async def _ask(self, infer: Any, ctx: Json) -> Json:
        r = self.request
        self.source = Source(self._research, self._found, self.items)
        query = {k: r[k] for k in ("question", "repo", "revision", "release", "as_of")}
        return await answer_as(r["specialist"], query, source=self.source, infer=infer, ctx=ctx)

    def _forget(self) -> None:
        self.answer, self.tape.replies = None, []

    async def _recheck(self, _: CancelToken) -> None:
        """A passage can be withdrawn while the model writes. Then the claims go, and not only the passage."""
        assert self.source and self.answer
        if self.source.withdrawn(self.answer["evidence"], as_of=self.request["as_of"]):
            self._forget()
            fail("refused", "evidence_withdrawn")
        await self._candidate_still_stands()

    async def _candidate_still_stands(self) -> None:
        if self.tape.confirm is not None:
            try:
                await self.tape.confirm(self.tape.replies)
            except DsiError:
                self._forget()
                raise

    # --- the report -------------------------------------------------------------------------------------------------------

    def _more(self) -> Json:
        """What another form of the report adds to it."""
        return {}

    def _answer_receipts(self) -> list[Json]:
        return [self.answer["receipt"]] if self.answer else []

    def _prompt(self) -> str:
        return digest([build_messages("", [], self.role), output_schema()])

    def _limitations(self) -> tuple[str, ...]:
        return _LIMITATIONS

    def _request_file(self) -> Json:
        return self.request

    def files(self) -> dict[str, bytes]:
        r, c, a = self.request, self.calculation, self.answer
        shown = self.source.items if self.source and a else self.items
        evidence = [
            {"evidence": x["evidence"], "gives": "calculation" if x["evidence"]["kind"] == "computation" else "source",
             "text": x["text"] if x["evidence"]["kind"] == "computation" else None}
            for x in shown]
        run, more = a["model_run"] if a else None, self._more()
        if self.tape.candidate is not None:
            more = {**more, "registered_candidate": {"requested": self.tape.candidate, "used": (run or {}).get("workflow_candidate")}}
        meaning = {
            **more,
            "status": self.status, "reason": self.reason, "gaps": self.gaps, "calculation": c.result_digest if c else None, "claims": a["claims"] if a else [],
            "evidence": [[x["evidence"][k] for k in ("id", "kind", "trust", "classification", "content_digest")] for x in evidence]}
        report = {
            "schema": self.schema, "request": digest(r), "question": None if self._redacted else r["question"],
            "specialist": r["specialist"], "repo": r["repo"], "revision": r["revision"],
            "release": r["release"], "as_of": r["as_of"], "started_at": self.at, "status": self.status, "reason": self.reason,
            "steps": list(self.steps.values()), "gaps": self.gaps, "cohort": self.cohort.shown() if self.cohort else None,
            "calculation": None if c is None else {
                "tool": c.tool, "program_sha256": c.program_sha256, "input_sha256": self.cohort.sha256 if self.cohort else None,
                "output_sha256": sha256(c.output), "result_digest": c.result_digest, "events": len(c.events),
                "evidence": [x["evidence"]["id"] for x in self.items]},
            "answer": a, "evidence_digest": digest(evidence), "semantic_digest": digest(meaning),
            "qualification": {
                "model": "none" if run is None else "unqualified", "model_digest": (run or {}).get("model_digest"), "data": r[self.pinned]["data"],
                "stand_ins": ["model"] if (run or {}).get("synthetic") else [], "use": "development_only",
                "read_by_a_person": False, "independently_evaluated": False, "authorizes": []},
            "limitations": list(self._limitations()), **more,
        }
        receipts = [x for x in (self._calculation_receipt(), *self._answer_receipts(), self._receipt(report)) if x]
        evaluation = {
            "schema": EVALUATION, "report": digest(report), "semantic_digest": report["semantic_digest"], "request": digest(r),
            "specialist": r["specialist"], "status": "not_run",
            "subject": {
                "status": self.status, "answer": digest(a) if a else None, "calculation": c.result_digest if c else None,
                "model_digest": report["qualification"]["model_digest"], "program_sha256": c.program_sha256 if c else None},
            "candidate": self._candidate(),
            "authors": [{"id": "model.local", "role": self.role, "kind": "model"}, dict(_TOOL)], "evaluator_must_not_be_an_author": True,
        }
        out = {
            "request.json": as_bytes(self._request_file()), "cohort.json": self.data,
            "record.json": as_bytes(self.tape.record()), "report.json": as_bytes(report),
            "evidence.json": as_bytes(evidence), "receipts.json": as_bytes(receipts), "evaluation-request.json": as_bytes(evaluation),
        }
        return out if c is None else {**out, "calculation.ndjson": c.output}

    def _candidate(self) -> Json:
        """What an evaluator has to pin. A part that nobody fixed here says why, so that nobody takes it as fixed."""
        r, search = self.request, self.parts.retriever
        known = lambda value: {"value": value, "absent": None}
        absent = lambda reason: {"value": None, "absent": reason}
        by_backend = absent("set_by_the_backend_file" if self.tape.has_model else "no_model")
        return {
            "retriever_revision": absent("program_does_not_know_its_commit"),
            "retriever_config": absent("not_given") if search is None else known(digest(dict(search))),
            "prompt": known(self._prompt()), "model_tools": known(digest([])),
            "frozen_at": absent("not_frozen_before_the_run"),
            "budget": {"answer_ms": known(r["limits"]["answer_ms"]), "calls": by_backend, "tokens": by_backend, "context_tokens": by_backend}}

    def _calculation_receipt(self) -> Json | None:
        c = self.calculation
        if c is None or not self.items or self.cohort is None:
            return None
        checks = [_check(f"check.{n}", "passed", d) for n, d in (
            ("program-as-pinned", c.program_sha256), ("cohort-as-pinned", self.cohort.sha256), ("output-chain", c.result_digest))]
        return self._signed("calculation", "replay", digest([c.tool, c.program_sha256, self.cohort.sha256, c.result_digest]), checks, {
            "author": {"id": f"tool.{c.tool}", "role": "defi-researcher", "kind": "tool"}, "input_digests": [self.cohort.sha256, c.program_sha256],
            "output_digests": [sha256(c.output)], "limitations": ["The checks show that the output is whole. They do not repeat the calculation."]})

    def _receipt(self, report: Json) -> Json:
        said = {"passed": "passed", "not_run": "not_run", "abstained": "failed"}
        checks = [_check(f"check.{s['step'].replace('_', '-')}", said.get(s["status"], "failed")) for s in self.steps.values()]
        inputs = [digest(self.request), sha256(self.data), *([self.calculation.program_sha256] if self.calculation else [])]
        return self._signed("workflow", "packet", digest(report), checks, {
            "author": {"id": "model.local", "role": self.role, "kind": "model"},
            "input_digests": list(dict.fromkeys(inputs)), "output_digests": [digest(report), report["semantic_digest"]],
            "limitations": list(self._limitations())})

    def _signed(self, name: str, kind: str, subject: str, checks: list[Json], more: Json) -> Json:
        counts = {k: sum(c["outcome"] == k for c in checks) for k in ("passed", "failed", "skipped", "not_run")}
        return assert_contract("receipt", {
            "schema": "dsi.receipt.v1", "id": f"receipt.{name}.{subject[:16]}", "task_id": f"task.workflow.{digest(self.request)[:16]}",
            "subject": {"kind": kind, "digest": subject}, "repo": self.request["repo"], "base_sha": self.request["revision"], "verifier": dict(_TOOL),
            "independent": False, "checks": checks, "counts": counts,
            "result": "failed" if counts["failed"] else "incomplete" if counts["not_run"] else "passed", "environment": self.parts.environment,
            "started_at": self.at, "finished_at": self.tape.times[-1], **more})


def _check(id: str, outcome: str, output_digest: str | None = None) -> Json:
    return {"id": id, "argv": None, "required": True, "outcome": outcome, "exit_code": None, "output_digest": output_digest}


async def run_workflow(request: Any, cohort: bytes, *, parts: Parts, tape: Tape, signal: CancelToken | None = None) -> dict[str, bytes]:
    """The files of one report. Only a malformed request raises: every other end is a report that names the step and the reason."""
    # A copy, so that nobody changes the request while it runs.
    r = check_request(parse(canonical(request).encode()))
    run = Run(r, cohort, parts, tape, signal or CancelToken())
    await run.go()
    return run.files()
