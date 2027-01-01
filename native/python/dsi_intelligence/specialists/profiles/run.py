"""Runs one specialist on one task: chooses evidence, calls the deterministic tools, asks one local model and checks its claims.

ask() of the assistant does the work on the claims. This module adds what a specialist needs around it. The result is always
unqualified and for research only. It holds no score, no advice and no permission to act.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from typing import Any

from ...assistant.ask import Infer, answer_receipt, ask, recheck_claim_evidence
from ...assistant.review import apply_reviews
from ...assistant.verification import decision_metadata, verify_claim
from ...core.canonical import digest, sha256
from ...core.contracts import assert_contract
from ...core.errors import fail
from ...core.kit import has_exactly, is_int
from ...core.times import utc_ms
from .calculation_claims import KINDS, bind_calculation, financial
from .catalog import CLAIM_TYPES, IDENTITY, profile
from .guards import guard
from .marks import mark_of
from .monitoring import ShadowObservation
from .packet import CLASSES, Packet, missing, origins, select
from .tools import DomainTools, as_evidence, check_receipt, domain_request, figures_of, method_problem, not_final, request_problem

Json = dict[str, Any]
SCHEMA = "dsi.specialist-answer.v1"
_TASK = (
    "schema", "id", "profile", "family", "question", "subject", "as_of", "max_age_seconds", "classification", "repo", "revision", "release", "tools")
_SUBJECT = ("protocol", "version", "chain_ids", "deployment")
LIMITATIONS = (
    "The specialist and its model are unqualified.",
    "The result is for research. It is no score, no advice and no permission to act.",
    "Fixed rules checked the claims. They do not prove that a claim is right.",
)


def _check_task(t: Any) -> tuple[Json, Json]:
    if not has_exactly(t, _TASK) or t["schema"] != "dsi.specialist-task.v1" or not has_exactly(t["subject"], _SUBJECT):
        fail("usage", "bad_specialist_task")
    s = t["subject"]
    chains = s["chain_ids"]
    if not isinstance(chains, list) or not all(isinstance(c, str) and c for c in chains) or len(set(chains)) != len(chains):
        fail("usage", "bad_specialist_task")
    if any(s[k] is not None and not isinstance(s[k], str) for k in ("protocol", "version", "deployment")) or not isinstance(t["tools"], list):
        fail("usage", "bad_specialist_task")
    if t["classification"] not in CLASSES or utc_ms(t["as_of"]) is None:
        fail("usage", "bad_specialist_task")
    if t["max_age_seconds"] is not None and not is_int(t["max_age_seconds"], 1):
        fail("usage", "bad_specialist_task")
    p = profile(t["profile"])
    family = p["families"].get(t["family"])
    if family is None:
        # Another specialist may cover it. This one does not try.
        fail("refused", "family_of_another_specialist")
    return p, family


def _identity_gaps(task: Json, family: Json) -> list[str]:
    s = task["subject"]
    out = [f"subject_without_{k}" for k in IDENTITY if k in family["identity"] and not (s["chain_ids"] if k == "chain_id" else s[k])]
    if len(s["chain_ids"]) < family["min_chains"] and "chain_id" in family["identity"] and s["chain_ids"]:
        out.append("subject_needs_more_chains")
    return out


def _run_tools(task: Json, family: Json, tools: DomainTools | None) -> tuple[list[Json], list[Json], list[str], list[str]]:
    """(evidence items, receipts, reasons to abstain, gaps)"""
    for asked in task["tools"]:
        if why := request_problem(asked):
            fail("usage", why)
        if asked["chain_id"] is not None and task["subject"]["chain_ids"] and asked["chain_id"] not in task["subject"]["chain_ids"]:
            fail("refused", "tool_request_for_another_chain")
    why = method_problem([x["method"] for x in task["tools"]], family)
    if why == "tool_not_allowed":
        fail("refused", why)
    if why:
        return [], [], [why], []
    if task["tools"] and tools is None:
        needed = bool(family["one_tool_of"])
        return [], [], ["no_domain_tools"] if needed else [], [] if needed else ["no_domain_tools"]
    items, receipts, gaps = [], [], []
    for asked in task["tools"]:
        request = domain_request(asked, task)
        receipt = check_receipt(tools(request), request)  # type: ignore[misc]
        receipts.append(receipt)
        if receipt["output"] is not None:
            items.append(as_evidence(receipt, request, classification=task["classification"]))
        if receipt["status"] != "ok":
            gaps.append(f"tool_{receipt['status']}:{asked['method']}:{receipt['reason']}")
    # The family needs one of its methods. An incomplete result counts: that a price is stale is the answer to some questions.
    if family["one_tool_of"] and not any(r["method"] in family["one_tool_of"] and r["output"] is not None for r in receipts):
        return items, receipts, gaps, []
    return items, receipts, [], gaps


_RESULTS = (
    "When a tool result is incomplete, or a scenario, each claim about it says so.\n"
    "For a financial calculation, quote the full output field line including any unit. "
    "Give that field's name, exact value and unit in one sentence. Do not combine separate tool results.\n"
)


class _Typed:
    """Asks for the type of each claim and adds the instructions of the profile. ask() then sees the form that it knows."""

    def __init__(self, infer: Infer, p: Json, family: Json) -> None:
        self._infer, self._p, self._types = infer, p, family["claim_types"]
        self.said: dict[str, set[Any]] = {}

    async def __call__(self, *, messages: list[Json], schema: Json, role: str, **more: Any) -> Json:
        rules = "\n".join(f"- {t}: {CLAIM_TYPES[t]}" for t in self._types)
        extra = f"{self._p['instructions']}\nGive each claim one type:\n{rules}\n{_RESULTS}Give no advice, no score and no forecast of your own."
        system, *rest = messages
        claim = schema["properties"]["claims"]["items"]
        claim["properties"]["type"], claim["required"] = {"enum": list(self._types)}, [*claim["required"], "type"]
        r = self._infer(messages=[{**system, "content": f"{system['content']}\n{extra}"}, *rest], schema=schema, role=self._p["role"], **more)
        r = await r if isinstance(r, Awaitable) else r
        if not r["ok"]:
            return r
        claims = []
        for c in r["json"]["claims"]:
            self.said.setdefault(_key(c), set()).add(c.get("type"))
            claims.append({k: v for k, v in c.items() if k != "type"})
        return {**r, "json": {**r["json"], "claims": claims}}

    def type_of(self, claim: Json) -> str | None:
        """None also for one claim with two types, because nobody can say which is meant."""
        kinds = self.said.get(_key(claim), set())
        return next(iter(kinds)) if len(kinds) == 1 else None


def _key(c: Mapping[str, Any]) -> str:
    return digest([c["text"], c["quote"]])


def _query(task: Mapping[str, Any]) -> Json:
    return {k: task[k] for k in ("question", "repo", "revision", "release", "as_of")}


def _guarded(
    answer: Json, typed: _Typed | None, packet: Packet, receipts: Sequence[Json], family: Json, p: Json, task: Json, ctx: Mapping[str, Any],
    *, verify_source_claims: bool,
) -> tuple[Json, dict[str, str]]:
    """Withhold rejected claims and retain the verified calculation references alongside accepted claims."""
    records = {x["evidence"]["id"]: x for x in packet.items}
    states = {x["evidence"]["id"]: r for x, r in zip(packet.computed, (r for r in receipts if r["output"] is not None), strict=False)}
    requests = {r["request_digest"]: domain_request(asked, task) for asked, r in zip(task["tools"], receipts, strict=False)}
    kept, rejected, kinds = [], list(answer["rejected_claims"]), {}
    revocations: list[Json] = []
    evidence = None
    if verify_source_claims:
        shown = {x["id"] for x in answer["evidence"]}
        items = [{**x, "label": i, "known_at": packet.about[i]["known_at"]} for i, x in records.items() if i in shown and i in packet.about]
        evidence = recheck_claim_evidence(items, _query(task), packet, revocations)
    gone = {x["id"] for x in revocations}
    for c in answer["claims"]:
        used, kind = [records[i] for i in c["evidence"]], typed.type_of(c) if typed else None
        computed = "\n".join(figures_of(x["text"]) for x in used if x["evidence"]["kind"] == "computation")
        cited = [states[i] for i in c["evidence"] if i in states]
        why = guard(c, kind, family["claim_types"], [x["evidence"] for x in used], packet.about, computed, cited)
        details = {}
        if not why and gone.intersection(c["evidence"]):
            why = "citation_no_longer_admitted"
        if not why and any(map(financial, cited)):
            if kind not in KINDS:
                why = "calculation_claim_type_required"
            else:
                fields = [(i, r, requests[r["request_digest"]]) for i in c["evidence"] if (r := states.get(i)) and financial(r)]
                calculation, why = bind_calculation(c, str(kind), fields, task)
                if calculation is not None:
                    c = {**c, "calculation": calculation}
        if not why:
            mark, why = mark_of(c, str(kind), [x["evidence"] for x in used], states)
            c = {**c, "mark": mark}
        if not why and evidence is not None and kind in ("source_statement", "reported_finding", "chain_state"):
            finding = verify_claim(c, evidence, as_of=task["as_of"], question=task["question"])
            details["verification"] = decision_metadata(finding)
            if finding.outcome != "supported":
                why = finding.reason
        if why:
            rejected.append({"claim_digest": sha256(c["text"]), "reason": why, **details})
        else:
            kept.append({**c, **details})
            kinds[_key(c)] = str(kind)
    body = {k: v for k, v in answer.items() if k != "receipt"}
    body |= {"claims": kept, "rejected_claims": rejected, "claims_to_review": sum(c["support"] == "needs_review" for c in kept)}
    if verify_source_claims:
        notes = body["unchecked_model_notes"]
        body["unchecked_model_notes"] = {key: [] for key in notes}
        body["notes_withheld"] += sum(map(len, notes.values()))
    if gone:
        body["evidence"] = [x for x in body["evidence"] if x["id"] not in gone]
        body["rejected_evidence"] = [*body["rejected_evidence"], *revocations]
    if answer["claims"] and not kept:
        body |= {"status": "abstained", "abstention_reason": "no_claim_was_supported", "answered_by": None}
    # ask() signs with the role whose instructions it used. The author of this answer is the specialist.
    receipt = answer_receipt(body, query=_query(task), input_digests=answer["receipt"]["input_digests"], ctx=ctx, role=p["role"])
    return {**body, "receipt": receipt}, kinds


def _uncertainty(answer: Json, packet: Packet, receipts: Sequence[Json]) -> list[str]:
    """Named reasons for doubt that follow from the evidence. A model is never asked how sure it is."""
    used = {i for c in answer["claims"] for i in c["evidence"]}
    entries = [e for e in packet.entries if e["item"]["evidence"]["id"] in used]
    checks = {
        "claims_wait_for_a_reader": bool(answer["claims_to_review"]),
        "sources_disagree": (any(c["contested"] for c in answer["claims"])
                             or any(c["reason"] in ("calculation_sources_disagree", "sources_disagree") for c in answer["rejected_claims"])),
        "single_origin": bool(entries) and origins(entries) == 1,
        "not_finalized": any(e["about"]["finality"] == "unfinalized" for e in entries) or any(map(not_final, receipts)),
        "approval_not_checked": any(e["item"]["evidence"]["trust"] == "unreviewed" for e in entries),
        "identity_not_stated": any(e["about"][k] is None for e in entries for k in IDENTITY),
        "synthetic_figures": any(r["synthetic"] for r in receipts),
        "incomplete_figures": any(r["status"] == "partial" for r in receipts),
        "assumed_inputs": any(r["basis"] == "scenario" for r in receipts),
        "claims_withheld": bool(answer["rejected_claims"]),
    }
    return [name for name, holds in checks.items() if holds]


#: Doubts that a person has to look at, whatever the claims say.
_ESCALATE = ("sources_disagree", "incomplete_figures", "claims_wait_for_a_reader", "claims_withheld", "approval_not_checked", "not_finalized")


def _wrap(
    task: Json, p: Json, answer: Json, kinds: Mapping[str, str], *, left_out: Sequence[Json], receipts: Sequence[Json], doubts: Sequence[str],
    ctx: Mapping[str, Any], shadow: Json | None = None,
) -> Json:
    stopped = answer["status"] == "abstained"
    reasons = [d for d in doubts if d in _ESCALATE] + (["no_answer"] if stopped else [])
    if shadow is not None:
        reasons += shadow["uncertainty"]
    body = {
        "schema": SCHEMA, "profile": {k: p[k] for k in ("id", "version", "digest")}, "role": p["role"], "qualification": "unqualified", "use": "research_only",
        "task": task, "task_digest": digest(task), "status": answer["status"], "reason": answer["abstention_reason"],
        "claims": [
            {**{k: c[k] for k in ("text", "quote", "evidence", "support", "questions", "contested")}, "type": kinds.get(_key(c)),
             **{k: c[k] for k in ("mark", "calculation", "verification") if k in c}} for c in answer["claims"]],
        "uncertainty": list(doubts), "escalation": {"needed": bool(reasons), "to": "person" if reasons else None, "reasons": reasons},
        "evidence_left_out": list(left_out), "tool_receipts": list(receipts), "model_run": answer["model_run"], "answer": answer,
        "limitations": list(LIMITATIONS),
    }
    if shadow is not None:
        body["shadow_observation"] = shadow
    return {**body, "receipt": _receipt(body, ctx)}


def _receipt(body: Json, ctx: Mapping[str, Any]) -> Json:
    inner, claims = body["answer"]["receipt"], body["claims"]

    def check(name: str, outcome: str, output: Any = None) -> Json:
        return {"id": f"check.{name}", "argv": None, "required": True, "outcome": outcome, "exit_code": None, "output_digest": output and digest(output)}

    # A task that names no tool has no such check, so nobody reads one that was never due as passed.
    done = body["tool_receipts"]
    outcome = "not_run" if not done else "passed" if all(r["status"] == "ok" for r in done) else "failed"
    tools = [check("deterministic-tools", outcome, done or None)] if body["task"]["tools"] else []
    checks = [
        *inner["checks"], check("specialist-task", "passed", body["task"]), *tools,
        check("specialist-rules", "passed" if claims else "not_run", claims or None),
        # Only a separate evaluator and a signed decision can change this one.
        check("specialist-qualified", "not_run"),
    ]
    shadow = body.get("shadow_observation")
    shadow_inputs = []
    if shadow is not None:
        shadow_inputs.append(shadow["input_digest"])
        checks.append(check("shadow-availability", "failed" if shadow["uncertainty"] else "passed", shadow))
    counts = {k: sum(c["outcome"] == k for c in checks) for k in ("passed", "failed", "skipped", "not_run")}
    return assert_contract("receipt", {
        **inner, "id": f"receipt.specialist.{digest(body)[:16]}", "task_id": f"task.specialist.{body['task_digest'][:16]}",
        "subject": {"kind": "packet", "digest": digest(body)}, "verifier": {"id": "tool.dsi-specialist", "role": "verification-runner", "kind": "tool"},
        "checks": checks, "counts": counts, "result": "failed" if counts["failed"] else "incomplete", "output_digests": [digest(body)],
        "input_digests": list(dict.fromkeys([body["task_digest"], body["profile"]["digest"], *inner["input_digests"], *shadow_inputs])),
        "limitations": body["limitations"], "finished_at": ctx["clock"](),
    })


async def run_specialist(
    task: Mapping[str, Any], *, evidence: Iterable[Json] = (), port: Any = None, tools: DomainTools | None = None, infer: Infer | None = None,
    ctx: Mapping[str, Any], literal_needs_reader: bool | None = None, shadow: ShadowObservation | None = None, verify_source_claims: bool = False,
) -> Json:
    """task: {schema, id, profile, family, question, subject, as_of, max_age_seconds, classification, repo, revision, release, tools}.
    subject: {protocol, version, chain_ids, deployment}. tools: [{method, chain_id, numeraire, inputs, evidence_digests}], chosen by the caller.

    evidence: [{item, about}]. item is one of a retrieval port. about says what the source records know of it, see packet.py.
    port: its verify() reads each citation again. tools: call(request) -> receipt. infer and ctx: as for ask().
    shadow: an optional host-pinned synthetic observation for this task, which may withhold an answer.
    verify_source_claims: opt into bounded verification of source statements in addition to the receipt field checks.
    Raises for a task that this specialist must not take. A task without enough evidence gives an abstention.
    """
    task = dict(task)
    p, family = _check_task(task)
    monitoring = shadow.for_task(task) if shadow is not None else None
    kept, left_out = select(list(evidence), task, family)
    stop = _identity_gaps(task, family)
    computed, receipts, no_result, gaps = ([], [], [], []) if stop else _run_tools(task, family, tools)
    chains = {a["chain_id"] for a, r in zip(task["tools"], receipts, strict=False) if r["output"] is not None and a["chain_id"]}
    stop += no_result or ([] if stop else missing(kept, computed, chains, task, family))
    if monitoring is not None and monitoring["uncertainty"]:
        stop.append("shadow_evidence_incomplete")
    packet = Packet(port, [] if stop else kept, [] if stop else computed, [*stop, *gaps])
    typed = _Typed(infer, p, family) if infer is not None and not stop else None
    answer = await ask(_query(task), source=packet, infer=typed, ctx=ctx, role=p["answers_as"], literal_needs_reader=literal_needs_reader)
    answer, kinds = _guarded(answer, typed, packet, receipts, family, p, task, ctx, verify_source_claims=verify_source_claims)
    if stop and answer["abstention_reason"] == "no_verified_evidence":
        answer = _with_reason(answer, stop[0].split(":")[0], task, p, ctx)
    doubts = _uncertainty(answer, packet, receipts)
    if monitoring is not None:
        doubts.extend(monitoring["uncertainty"])
    return _wrap(task, p, answer, kinds, left_out=left_out, receipts=receipts, doubts=doubts, ctx=ctx, shadow=monitoring)


def _with_reason(answer: Json, reason: str, task: Json, p: Json, ctx: Mapping[str, Any]) -> Json:
    body = {k: v for k, v in answer.items() if k != "receipt"} | {"abstention_reason": reason}
    return {**body, "receipt": answer_receipt(body, query=_query(task), input_digests=answer["receipt"]["input_digests"], ctx=ctx, role=p["role"])}


def _check_review_calculations(result: Json, task: Json, kinds: Mapping[str, str]) -> None:
    financial_evidence = {}
    for asked, r in zip(task["tools"], result["tool_receipts"], strict=False):
        if financial(r) and r["output"] is not None:
            request = domain_request(asked, task)
            receipt = check_receipt(r, request)
            item = as_evidence(receipt, request, classification=task["classification"])
            financial_evidence[item["evidence"]["id"]] = (receipt, request)
    for claim in result["answer"]["claims"]:
        fields = [(i, *financial_evidence[i]) for i in claim["evidence"] if i in financial_evidence]
        if not fields and "calculation" not in claim:
            continue
        kind = kinds.get(_key(claim), "")
        if kind not in KINDS or "calculation" not in claim:
            fail("refused", "calculation_binding_required")
        binding, problem = bind_calculation(claim, kind, fields, task)
        if problem or binding != claim["calculation"]:
            fail("drift", "calculation_binding_changed")


def review_specialist(
    result: Json, decisions: Sequence[Any], *, authenticate: Callable[..., Any], identity_of: Callable[[str], str | None], at: str, ctx: Mapping[str, Any],
) -> Json:
    """Applies signed decisions of people about single claims. It never qualifies the specialist, also when all claims are accepted."""
    if digest({k: v for k, v in result.items() if k != "receipt"}) != result["receipt"]["subject"]["digest"]:
        fail("drift", "specialist_answer_altered")
    task, p = result["task"], profile(result["profile"]["id"])
    if p["digest"] != result["profile"]["digest"]:
        fail("drift", "profile_changed_since_the_answer")
    kinds = {_key(c): c["type"] for c in result["claims"]}
    _check_review_calculations(result, task, kinds)
    answer = apply_reviews(result["answer"], decisions, authenticate=authenticate, identity_of=identity_of, at=at, query=_query(task), ctx=ctx)
    doubts = [d for d in result["uncertainty"] if d not in ("claims_wait_for_a_reader", "claims_withheld")]
    doubts += ["claims_wait_for_a_reader"] if answer["claims_to_review"] else []
    doubts += ["claims_withheld"] if answer["rejected_claims"] else []
    return _wrap(task, p, answer, kinds, left_out=result["evidence_left_out"], receipts=result["tool_receipts"], doubts=doubts, ctx=ctx,
                 shadow=result.get("shadow_observation"))
