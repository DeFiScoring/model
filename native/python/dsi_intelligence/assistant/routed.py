"""Takes one question through the routes under one budget: index, local model, independent challenger, person.

Development only. Production routing uses only qualified models, and there is none, so without the development mode every
question that the index cannot answer ends as an abstention. In the development mode a person has named the local servers in a
file. Its results always say "unqualified", and no claim of a model leaves it without needing a person.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from types import MappingProxyType, SimpleNamespace
from typing import Any

from .. import routing as _routing
from ..core.cancel import CancelToken
from ..core.canonical import digest, loads
from ..core.errors import fail
from ..core.jsre import js
from ..core.times import iso, utc_ms
from ..inference.ports import now_ms
from ..routing.ladder import RunBudget, climb
from ..routing.router import create_router
from .ask import CLASSES, Infer, _problem_of, answer_receipt, ask
from .backend import Backend
from .question import unsupported_reason
from .specialists import ANSWERING, SPECIALISTS, Metered, answer_as, challenge

BUDGET: Mapping[str, int] = MappingProxyType({"tokens": 24_000, "wall_ms": 240_000})
_BACKEND_ID, _HOUR_MS = js(r"^[a-z0-9][a-z0-9.-]{0,40}$"), 3_600_000
Json = dict[str, Any]


def _backend_ok(b: Any) -> bool:
    return (
        isinstance(b, dict) and isinstance(b.get("id"), str) and _BACKEND_ID.search(b["id"]) is not None and b.get("use") in ("author", "challenger")
        and isinstance(b.get("family"), str) and bool(b["family"]) and isinstance(b.get("config"), dict)
    )


def check_backends(list_: Any) -> list[Json]:
    """[{id, use: "author" | "challenger", family, config}] in the order in which authors are tried."""
    if not isinstance(list_, list) or not 1 <= len(list_) <= 4 or not all(map(_backend_ok, list_)):
        fail("usage", "bad_backend_file")
    models = [digest(b["config"].get("model_id")) for b in list_]
    if len({b["id"] for b in list_}) != len(list_) or len(set(models)) != len(list_):
        fail("usage", "duplicate_backend")
    if any(b["config"].get("allow_unqualified") is not True for b in list_):
        fail("refused", "no_model_is_qualified")
    return list_


def production_router(registry: Sequence[Json] = ()) -> Any:
    """The routing policy with its registry of qualified models. The registry is empty until one is qualified."""
    policy = loads(Path(_routing.__file__).with_name("policy.v1.json").read_bytes())
    return create_router(policy=policy, registry=list(registry), tools=["repository-index"])


def development_router(backends: Sequence[Json], kind: str, at: str) -> Any:
    """A policy for the named servers. The IDs say that nobody has qualified them."""

    def kind_of(b: Json) -> str:
        return "independent_review" if b["use"] == "challenger" else kind

    tool = {
        "id": "tool.repository", "kinds": ["lookup"], "executor": "tool", "max_classification": "restricted", "risk_ceiling": "high",
        "tool": "repository-index",
    }
    routes = [
        {
            "id": f"development.{b['id']}", "kinds": [kind_of(b)], "executor": "model", "max_classification": "restricted", "risk_ceiling": "low",
            "candidate": b["id"], "family": b["family"],
        }
        for b in backends
    ]
    expires_at = iso(_ms(at) + _HOUR_MS)
    registry = [
        {
            "candidate": b["id"], "model_id": b["config"].get("model_id"), "digest": b["config"].get("model_digest"), "qualification_version": 1,
            "revoked": False, "qualified": {kind_of(b): {"evidence_ref": "operator_opt_in", "expires_at": expires_at}},
            "max_context_tokens": b["config"].get("context_tokens"), "required_bytes": b["config"].get("memory_bytes"),
            # The order of the file decides, so the cost is the place in it and no measured price.
            "cost_per_accepted_micros": i,
        }
        for i, b in enumerate(backends)
    ]
    policy = {"schema": "dsi.routing-policy.v1", "version": 1, "status": "development", "routes": [tool, *routes]}
    return create_router(policy=policy, registry=registry, tools=["repository-index"])


def _ms(at: str) -> int:
    ms = utc_ms(at)
    if ms is None:
        fail("usage", "bad_time")
    return ms


class _Once:
    """The search runs once. Every step checks the citations of what it uses again."""

    def __init__(self, source: Any) -> None:
        self._source, self._found = source, None
        self.passages: dict[str, str] = {}
        self.verify = source.verify
        self.verify_pinned = getattr(source, "verify_pinned", None)

    async def search(self, **q: Any) -> Json:
        if self._found is None:
            search = getattr(self._source, "search_for_prompt", self._source.search)
            self._found = await search(**q)
        self.passages |= {x["evidence"]["id"]: x["text"] for x in self._found["items"]}
        return self._found

    def invalid(self, cited: set[str], query: Json) -> dict[str, str]:
        records = {x["evidence"]["id"]: x for x in (self._found or {}).get("items", ())}
        needed, pending = set(cited), list(cited)
        while pending:
            item = records.get(pending.pop(), {})
            for other in set(item.get("conflicts_with") or ()) | set(item.get("support_needs") or ()) | set(item.get("packing_links") or ()):
                if other not in needed:
                    needed.add(other)
                    pending.append(other)
        return {i: why for i in sorted(needed) if (why := _problem_of(records[i], query, self) if i in records else "citation_not_released")}


class _Steps:
    """What the ladder runs. `answer` is the one of the last step."""

    def __init__(
        self, query: Json, *, source: Any, facts: Any, specialist: str, backend_of: Any, classification: str, at: str, ctx: Any,
        literal_needs_reader: bool | None, claim_verification: bool,
    ) -> None:
        self.answer: Json | None = None
        self._query, self._once, self._facts, self._specialist = query, _Once(source), facts, specialist
        self._backend_of, self._classification, self._at, self._ctx, self._literal = backend_of, classification, at, ctx, literal_needs_reader
        self._claim_verification = claim_verification
        self._attempts: dict[tuple[str, str], tuple[Metered, bool | None]] = {}
        self._removed = 0
        self.invalid_review_evidence: dict[str, str] = {}
        # The review reads the same passages as the author, so it has their class.
        self._shown_class = "restricted"

    def _backend(self, decision: Json) -> Any:
        b = self._backend_of(decision["model_id"])
        if b is None or b.model_digest != decision["model_digest"]:
            fail("drift", "other_model_served")
        return b

    def _infer(self, b: Any) -> Infer:
        async def infer(**request: Any) -> Json:
            self._shown_class = request["classification"]
            if CLASSES.index(self._shown_class) > CLASSES.index(self._classification):
                return {"ok": False, "error": {"code": "rights_exceeded"}, "tool_proposals": [], "accounting": {"dispatched": False, "tokens_charged": 0}}
            if not isinstance(b, Backend):
                request.pop("before_dispatch", None)
            return await b.infer(**request)

        return infer

    async def look(self) -> Json:
        """No model here: the index answers, or the passages are found and checked and the question moves on."""
        self.answer = await ask(self._query, source=self._once, facts=self._facts, infer=None, ctx=self._ctx)
        return self.answer

    async def tool(self, *_: Any) -> Json:
        answer = await self.look()
        if answer["status"] == "answered":
            return {"status": "answered", "output": answer}
        return {"status": "abstained", "reason": answer["abstention_reason"], "final": answer["abstention_reason"] != "no_model_available"}

    async def model(self, decision: Json, _task: Json, allowed: Json) -> Json:
        backend = self._backend(decision)
        m = Metered(self._infer(backend), **allowed)
        self._attempts["model", decision["route"]] = (m, getattr(backend, "synthetic", None))
        fit = (lambda messages, schema: backend.prompt_fits(messages, schema, max_tokens=allowed["tokens"])) if getattr(backend, "hard_budget", False) else None
        answer = self.answer = await answer_as(
            self._specialist, self._query, source=self._once, infer=m.infer, ctx=self._ctx, literal_needs_reader=self._literal, prompt_fits=fit,
            claim_verification=self._claim_verification)
        reason = answer["abstention_reason"]
        status = "answered" if answer["status"] == "answered" else "failed" if (reason or "").startswith("inference_") else "abstained"
        return {"status": status, "output": answer, "reason": reason, "tokens": m.tokens if m.calls else 0}

    async def review(self, decision: Json, _task: Json, output: Json, allowed: Json) -> Json:
        cited = {i for claim in output["claims"] for i in claim["evidence"]}

        def recheck() -> str | None:
            self.invalid_review_evidence.update(self._once.invalid(cited, self._query))
            return "review_evidence_revoked" if self.invalid_review_evidence else None

        if why := recheck():
            return {"status": "unsure", "reason": why, "tokens": 0}

        def authorize() -> str | None:
            return recheck() or allowed["authorize"]()

        backend = self._backend(decision)
        m = Metered(self._infer(backend), **{**allowed, "authorize": authorize})
        self._attempts["review", decision["route"]] = (m, getattr(backend, "synthetic", None))
        r = await challenge(
            output, self._once.passages, infer=m.infer, reviewer_id=f"model.{decision['route']}", at=self._at, expires_at=iso(_ms(self._at) + _HOUR_MS),
            query=self._query, ctx=self._ctx, classification=self._shown_class)
        self.answer = r["answer"]
        objected = r["status"] == "objected"
        self._removed = len(output["claims"]) - len(self.answer["claims"])
        if why := recheck():
            return {"status": "objected" if objected else "unsure", "reason": why, "tokens": m.tokens if m.calls else 0}
        partial = objected and r.get("complete") is True and bool(self.answer["claims"])
        return {
            "status": "partial" if partial else r["status"], "output": self.answer if partial else None,
            "reason": r.get("reason") or ("claims_removed_after_objection" if objected else None), "tokens": m.tokens if m.calls else 0,
        }

    def trace(self, steps: Sequence[Json]) -> list[Json]:
        out = []
        for step in steps:
            if step["kind"] == "tool":
                out.append(step)
                continue
            attempt = self._attempts.get((step["kind"], step["route"]))
            sent, synthetic = False, None
            if attempt is not None:
                meter, configured = attempt
                sent = meter.dispatched
                if sent is True:
                    synthetic = meter.synthetic if meter.synthetic is not None else configured
            item = {**step, "dispatched": sent, "synthetic": synthetic}
            if step["kind"] == "review":
                item["removed_claims"] = self._removed
            out.append(item)
        return out


async def ask_routed(
    query: Json, *, source: Any, facts: Any, router: Any, specialist: str = "repository-analyst", backend_of: Callable[[str], Any] | None = None,
    budget: Mapping[str, int] = BUDGET, budget_bytes: int | Callable[[], int] | None = None, needs_review: bool = True,
    classification: str = "restricted", at: str, ctx: Mapping[str, Any], now: Callable[[], float] | None = None,
    literal_needs_reader: bool | None = None, signal: CancelToken | None = None, claim_verification: bool = False,
) -> Json:
    """query: as for ask(). source, facts: the ports of open_sources().

    router: production_router(), which has no model today, or development_router().
    backend_of(model_id): an object with infer(), model_digest and close(). It is asked only for a model that the router chose.
    needs_review: a second family has to read the claims first. Without one the author is not run.
    """
    if specialist not in SPECIALISTS:
        fail("usage", "unknown_specialist")
    if specialist not in ANSWERING:
        fail("usage", "not_an_answering_specialist")
    if classification not in CLASSES:
        fail("usage", "bad_classification")
    account = RunBudget(budget, now=now or now_ms, signal=signal)
    steps = _Steps(
        query, source=source, facts=facts, specialist=specialist, backend_of=backend_of or (lambda _: None), classification=classification, at=at, ctx=ctx,
        literal_needs_reader=literal_needs_reader, claim_verification=claim_verification)
    share = budget["tokens"] // (3 if needs_review else 2)

    async def go(kind: str) -> Json:
        return await climb(
            router=router, run=SimpleNamespace(tool=steps.tool, model=steps.model, review=steps.review),
            task={"kind": kind, "risk": "low", "classification": classification, "context_tokens": min(share, 8192)},
            at=at, budget_bytes=budget_bytes, budget=budget, step_tokens=share, review_tokens=share if needs_review else 0,
            needs_review=needs_review, max_models=1 if needs_review else 2, account=account, approval_time=ctx["clock"])

    # The index first. Then a model with what is left of the same budget.
    try:
        if unsupported_reason(query["question"]):
            answer = await steps.look()
            ladder = {k: v for k, v in account.end("abstained", answer["abstention_reason"]).items() if k not in ("schema", "review")}
        else:
            ladder = await go("lookup")
            if ladder["outcome"] == "abstained" and steps.answer and steps.answer["abstention_reason"] == "no_model_available" and not account.check():
                ladder = await go(SPECIALISTS[specialist]["kind"])
            empty = SimpleNamespace(search=lambda **_: {"items": [], "gaps": [ladder["reason"]]})
            answer = steps.answer or await ask(query, source=empty, ctx=ctx)
    finally:
        account.close()
    route = {k: v for k, v in ladder.items() if k != "output"}
    route["steps"] = steps.trace(route["steps"])
    if route["reason"] in ("reviewer_objected", "review_failed"):
        route["review"] = "objection" if route["reason"] == "reviewer_objected" else "incomplete"
    if steps.invalid_review_evidence:
        answer = _withhold(answer, "review_evidence_revoked", query=query, ctx=ctx, invalid=steps.invalid_review_evidence)
    elif route["outcome"] == "abstained" and (
        answer["status"] == "answered" or route["reason"] in ("reviewer_objected", "budget_exhausted", "budget_exceeded", "cancelled")
    ):
        answer = _withhold(answer, route["reason"], query=query, ctx=ctx)
    attempts = [s for s in route["steps"] if s["kind"] != "tool"]
    used = [s["synthetic"] for s in attempts if s["dispatched"] is True]
    unknown = any(s["dispatched"] is None for s in attempts)
    return {
        "schema": "dsi.routed-answer.v1", "specialist": specialist,
        "qualification": "unqualified_development_run" if used else "model_use_unknown" if unknown else "no_model_used",
        "synthetic_backend": True if True in used else False if used and not unknown and all(s is False for s in used) else None,
        "needs_person": answer["claims_to_review"] > 0,
        "route": {**route, "policy_digest": router.policy_digest}, "answer": answer,
    }


def _withhold(a: Json, reason: str, *, query: Json, ctx: Mapping[str, Any], invalid: Mapping[str, str] | None = None) -> Json:
    """The route ended without an answer, for example over budget. The claims are not shown. Their digests stay."""
    old, receipt = {k: v for k, v in a.items() if k != "receipt"}, a["receipt"]
    hidden = [{"claim_digest": digest(c["text"]), "reason": "route_abstained"} for c in a["claims"]]
    notes = a["unchecked_model_notes"]
    body = {
        **old, "status": "abstained", "abstention_reason": reason, "answered_by": None, "claims": [], "claims_to_review": 0,
        "rejected_claims": [*a["rejected_claims"], *hidden],
        "unchecked_model_notes": {k: [] for k in notes}, "notes_withheld": a["notes_withheld"] + sum(map(len, notes.values())),
    }
    if invalid:
        body["evidence"] = [e for e in a["evidence"] if e["id"] not in invalid]
        body["conflicting_proposals"] = [p for p in a["conflicting_proposals"] if p["evidence"] not in invalid]
        body["rejected_evidence"] = [*a["rejected_evidence"], *({"id": i, "reason": why} for i, why in invalid.items())]
    return {**body, "receipt": answer_receipt(body, query=query, input_digests=receipt["input_digests"], ctx=ctx, role=receipt["author"]["role"])}
