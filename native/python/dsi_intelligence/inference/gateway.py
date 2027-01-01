"""Model-agnostic local inference gateway.

    caller -> gateway -> scheduler port -> bridge -> runtime port -> local provider

The ports are injected (ports.py). The gateway adds what lies between the two:
- The scheduler passes one prompt string and the runtime takes role-separated messages. The scheduler gets an opaque
  handle and the gateway keeps the messages, so no text is parsed for roles.
- The scheduler reduces a backend failure to "runtime_error". The gateway keeps the typed cause.
- The runtime returns at once on cancellation. The bridge waits for the backend to stop, so its slot and memory stay
  counted until it does.
- Every dispatch is authorized, reserved and settled exactly once. Success that could not be metered is returned as a
  failure.
No call moves to another model, provider or host after a failure.
"""

from __future__ import annotations

import asyncio
import math
import re
import time
import uuid
from array import array
from collections.abc import Awaitable, Callable, Mapping, Sequence
from copy import deepcopy
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from types import SimpleNamespace
from typing import Any, NamedTuple, NoReturn

from ..core.cancel import CancelToken
from ..core.canonical import digest, sha256, u16, utf8
from ..core.contracts import assert_contract
from ..core.jsre import js
from ..core.kit import is_int, trim
from ..core.times import iso
from ..telemetry.economics import finite
from ..telemetry.jsontext import parse_json
from ..telemetry.kill_switch import read_switch, watch_switch
from ..telemetry.ledger import LedgerError
from .errors import FROM_RUNTIME, InferenceError, failure, from_scheduler
from .grants import OPERATION, Grant, request_grant
from .ports import LOCAL, AnyOf, deadline_in, ended, now_ms, start, value_of
from .prompt_budget import PromptCounter, PromptPlan, measure
from .scope import Scope, new_scope, run_in_scope, scoped
from .structured import schema_problems, validate_against

#: Describes one completed run. It is not a verification receipt (dsi.receipt.v1) and proves no quality.
RUN_SCHEMA = "dsi.inference-run.v1"
ROLES = ("system", "user", "assistant")
#: A broker maps a Permission v1 request to a Decision v1. Without one, everything is denied.
DENY_BROKER = SimpleNamespace(authorize=lambda _permission: None)

_TASK_ID = re.compile(r"[a-z][a-z0-9]*(?:[._:-][A-Za-z0-9]+)*")
_REQUEST_FIELDS = ("messages", "max_output_tokens", "schema", "seed", "stop", "temperature", "timeout_ms", "allow_truncated")
_STOPS = ("cancelled", "timeout", "halted")
_CALLER_CLEANUP_SECONDS = 0.05
_FENCED = js(r"^```(?:json)?\n([\s\S]*)\n```$")
#: No tokenizer in use puts this many bytes into one token.
_MAX_TOKEN_BYTES = 256


def _content_bytes(messages: Sequence[dict[str, Any]]) -> int:
    return sum(len(utf8(m["content"])) for m in messages)


def estimate_context(messages: Sequence[dict[str, Any]]) -> int:
    """Token estimate used before a tokenizer is involved: three bytes a token plus role overhead.

    It is not an upper bound. The backend still refuses an oversized prompt, and actual use is what gets charged.
    """
    return -(-(_content_bytes(messages) + len(messages) * 8) // 3) + 8


def _request_problem(r: Any) -> dict[str, Any] | None:
    if not isinstance(r, dict):
        return failure("invalid_request", "request")
    if any(k not in _REQUEST_FIELDS for k in r):
        return failure("invalid_request", "unknown field")
    messages = r.get("messages")
    if not isinstance(messages, list | tuple) or not messages:
        return failure("invalid_request", "messages")
    for i, m in enumerate(messages):
        role = m.get("role") if isinstance(m, dict) else None
        if role not in ROLES or (role == "system" and i > 0):
            return failure("unsupported_role")
        if not isinstance(m.get("content"), str):
            return failure("invalid_request", "content")
    if not is_int(r.get("max_output_tokens"), 1):
        return failure("invalid_request", "max_output_tokens")
    problems = schema_problems(r["schema"]) if "schema" in r else []
    return failure("invalid_request", problems[0]) if problems else None


def _task_ok(task: Any) -> bool:
    id = task.get("task_id") if isinstance(task, dict) else None
    return isinstance(id, str) and _TASK_ID.fullmatch(id) is not None and len(id) <= 100 and is_int(task.get("attempt"), 0)


def _measure(v: Any) -> Any:
    """Only a sane number may reach the ledger. Anything else a backend reports is unknown."""
    return v if finite(v) and v >= 0 else None


def _count(v: Any) -> int | None:
    return v if is_int(v, 0) else None


def _unfence(text: str) -> str:
    m = _FENCED.search(trim(text))
    return m[1] if m else text


class _Stopped(Exception):
    """Ends a dispatch. The typed cause is on the job, because the scheduler port passes no cause on."""


class _Reading(NamedTuple):
    """A request that a model answers with numbers: the method of the provider, the kind in the ledger and the name of the feature."""

    port: str
    kind: str
    feature: str


@dataclass
class _NumericWork:
    reservation: str | None = None
    task: asyncio.Task[Any] | None = None
    began: float | None = None

    def active(self) -> bool:
        return self.task is not None and not self.task.done()


class _Need:
    """What a request will use at most. A permission is asked for exactly this."""

    __slots__ = ("bytes", "input_digest", "max_tokens", "timeout_ms")

    def __init__(self, bytes: int, input_digest: str, max_tokens: int, timeout_ms: int) -> None:
        self.bytes, self.input_digest, self.max_tokens, self.timeout_ms = bytes, input_digest, max_tokens, timeout_ms


class _Job:
    """One accepted request between submit() and its dispatch."""

    def __init__(self, task: dict[str, Any], request: dict[str, Any], need: _Need, context_tokens: int, on_text: Callable[[str], object] | None) -> None:
        self.task, self.request, self.need, self.context_tokens, self._on_text = task, request, need, context_tokens, on_text
        self.model_id: str | None = None
        self.binding: dict[str, Any] | None = None
        self.failure: dict[str, Any] | None = None
        self.result: dict[str, Any] | None = None
        self.scope: Scope | None = None
        self.reservation: str | None = None
        self.structured_mode: str | None = None
        self.began: float | None = None
        self.plan: PromptPlan | None = None
        self.charged: int | None = None
        self.count_mismatch = False
        self.interrupted_counts: tuple[int | None, int | None] | None = None
        self.before_dispatch: Callable[[], str | None] | None = None
        self.deadline_ms: float = 0
        self.finished = self.settled = False

    def stop(self, code: str, detail: str | None = None) -> NoReturn:
        self.failure = self.failure or failure(code, detail)
        raise _Stopped(code)

    def preview(self, *signals: CancelToken) -> Callable[[str], None] | None:
        """Passes text on until one of the tokens is cancelled. A broken display does not break the run."""
        if self._on_text is None:
            return None

        def show(text: str) -> None:
            if not any(s.cancelled for s in signals):
                try:
                    self._on_text(text)
                except Exception:
                    return

        return show

    def evidence(self) -> dict[str, Any]:
        return self.scope.evidence if self.scope else {}

    def counts(self) -> tuple[int | None, int | None]:
        if self.interrupted_counts is not None:
            return self.interrupted_counts
        if self.result:
            return self.result["usage"]["prompt_tokens"], self.result["usage"]["output_tokens"]
        ev = self.evidence()
        return _count(ev.get("tokens_in")), _count(ev.get("tokens_out"))

    def freeze_usage(self) -> None:
        """The ledger may close before the provider exits. Its usage and the grant's must agree."""
        self.interrupted_counts = self.counts()

    def tokens_used(self) -> int:
        """Unknown use counts as everything that was asked for."""
        used_in, used_out = self.counts()
        actual = self.need.max_tokens if used_in is None or used_out is None else used_in + used_out
        return max(self.need.max_tokens, actual) if self.count_mismatch else actual


class _Limit:
    """One deadline for a whole request, so no step before or after the scheduler can outlast it."""

    def __init__(self, stop_all: CancelToken, timeout_ms: float, caller: CancelToken) -> None:
        self._stop_all, self._caller, self._deadline = stop_all, caller, deadline_in(timeout_ms)
        self.signal = AnyOf(stop_all, self._deadline.signal, caller)

    def why(self) -> str:
        return "halted" if self._stop_all.cancelled else "cancelled" if self._caller.cancelled else "timeout"

    def clear(self) -> None:
        self._deadline.clear()
        self.signal.close()


def _refused(error: dict[str, Any]) -> dict[str, Any]:
    return {"ok": False, "error": error}


class Gateway:
    """Use create_gateway()."""

    def __init__(
        self, *, upstream: Any, providers: Sequence[Any], models: Sequence[dict[str, Any]], registry: Sequence[dict[str, Any]], hardware: dict[str, Any] | None,
        limits: dict[str, int], policy: Any, broker: Any, meter: Any, authorize_model: Callable[[str, str], Any], switch_file: str | Path | None,
        grant_poll_ms: float, now: Callable[[], float], clock: Callable[[], float], prompt_counters: Mapping[str, PromptCounter] | None,
    ) -> None:
        if meter is None:
            raise ValueError("a meter is required")
        if any(p.locality not in LOCAL for p in providers):
            raise InferenceError("remote_denied")
        self._bindings = {m["model_id"]: dict(m) for m in models}
        for r in registry:
            b = self._bindings.get(r["model_id"])
            if b is not None and b.get("digest") != r.get("digest"):
                raise InferenceError("backend_identity_mismatch", "registry and binding name different model bytes")
        self._providers = {p.id: p for p in providers}
        self._counters = dict(prompt_counters or {})
        ordered = sorted(self._bindings.values(), key=lambda b: u16(b["model_id"]))
        self._tool = {"name": OPERATION["tool"], "version": "1", "digest": digest(ordered)}
        self._upstream, self._limits, self._broker, self._meter = upstream, limits, broker, meter
        self._authorize_model, self._switch_file, self._grant_poll_ms = authorize_model, switch_file, grant_poll_ms
        self._now, self._clock = now, clock
        self._runtime = upstream.runtime.create_runtime(providers=[scoped(p) for p in providers], authorize_model=authorize_model)
        self._scheduler = upstream.routing.create_scheduler(
            registry=registry, hardware=hardware, runtime=SimpleNamespace(generate=self._generate), limits=limits, policy=policy
        )
        self._jobs: dict[str, _Job] = {}
        self._features: dict[str, set[str]] = {}
        self._tasks: set[asyncio.Task[Any]] = set()
        self._stop_all = CancelToken()
        self._embedding = 0
        self._embed_done: set[asyncio.Future[None]] = set()
        self._stopped: str | None = None
        self._closed = False
        self._off_halt = meter.on_halt(self._halt)
        self._watch_loop: asyncio.AbstractEventLoop | None = None
        self._off_switch: Callable[[], None] = lambda: None
        self._watch()

    # -- stopping -----------------------------------------------------------------------------------------------------

    @property
    def tool(self) -> dict[str, str]:
        """Pin this digest in the capability policy. It changes when any model binding changes."""
        return dict(self._tool)

    def _halt(self, reason: str) -> None:
        if self._stopped is None:
            self._stopped = reason
            self._stop_all.cancel("halted")
            self._scheduler.halt()

    def _watch(self) -> None:
        """The watch needs an event loop. A gateway that is made before the loop runs starts it with its first request."""
        if self._switch_file is None or self._closed:
            return
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return
        if loop is not self._watch_loop:
            self._watch_loop = loop
            self._off_switch = watch_switch(self._switch_file, self._meter.halt)

    def _why_stopped(self) -> str | None:
        if self._stopped is not None:
            return self._stopped
        return "kill_switch" if self._switch_file is not None and read_switch(self._switch_file) != "enabled" else None

    def halt(self, reason: str = "operator") -> None:
        self._meter.halt(reason)

    def close(self) -> None:
        self._closed = True
        self._off_halt()
        self._off_switch()
        self._stop_all.cancel("halted")
        self._scheduler.halt()

    async def idle(self) -> None:
        """Returns when no backend works any more."""
        while True:
            await self._scheduler.idle()
            if not self._embedding:
                return
            done = asyncio.get_running_loop().create_future()
            self._embed_done.add(done)
            try:
                await done
            finally:
                self._embed_done.discard(done)

    def snapshot(self) -> dict[str, Any]:
        return {"stopped": self._stopped, "scheduler": self._scheduler.snapshot(), "meter": self._meter.snapshot()}

    async def _own(self, work: Callable[[CancelToken], Awaitable[dict[str, Any]]], signal: CancelToken | None) -> dict[str, Any]:
        """Runs a request as its own task. When the task of the caller is cancelled, the request ends like any cancelled one.

        Otherwise a reservation could stay open, or a backend could go on for nobody.
        """
        own = AnyOf(signal)
        task = start(work(own))
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            if not task.done():
                own.cancel("cancelled")
                await asyncio.wait({task})
            raise
        finally:
            own.close()

    # -- permission ---------------------------------------------------------------------------------------------------

    async def _authorize(self, task: dict[str, Any], need: _Need, model_id: str | None = None) -> tuple[dict[str, Any] | None, Grant | None]:
        """The input digest covers the messages and, once chosen, the exact model binding, so a decision cannot cover another."""
        at = self._clock()
        try:
            purpose = task.get("purpose")
            permission = assert_contract("permission", {
                "schema": "dsi.permission.v1", "id": f"permission.inference.{uuid.uuid4()}", "actor": task.get("actor"), "task_id": task.get("task_id"),
                "purpose": task.get("kind") if purpose is None else purpose, "operation": OPERATION["operation"], "tool": self.tool,
                "inputs": [{
                    "digest": digest({"input": need.input_digest, "model": self._bindings.get(model_id) if model_id else None}),
                    "classification": task.get("classification"), "bytes": need.bytes,
                }],
                "paths": [], "host": OPERATION["host"], "max_bytes": need.bytes,
                "budget": {"max_steps": 1, "max_wall_ms": need.timeout_ms, "max_tokens": need.max_tokens, "max_files": 0, "max_changed_lines": 0},
                "approval_digest": task.get("approval_digest"), "requested_at": iso(at), "expires_at": iso(at + need.timeout_ms + 1000),
            })
        except Exception:
            return failure("invalid_request", "task"), None
        return await request_grant(self._broker, permission, clock=self._clock, poll_ms=self._grant_poll_ms)

    async def _authorize_in(self, signal: CancelToken, *args: Any) -> tuple[dict[str, Any] | None, Grant | None] | None:
        """Authorizes, or gives up with None when the token is cancelled. A grant that arrives after that goes back unused."""
        if signal.cancelled:
            return None
        pending = start(self._authorize(*args))
        try:
            await ended(pending, signal)
        except asyncio.CancelledError:
            pending.add_done_callback(self._give_back)
            raise
        if signal.cancelled:
            pending.add_done_callback(self._give_back)
            return None
        return pending.result()

    def _give_back(self, pending: asyncio.Task[Any]) -> None:
        if not pending.cancelled() and pending.exception() is None and (grant := pending.result()[1]) is not None:
            task = start(grant.settle())
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    # -- generation ---------------------------------------------------------------------------------------------------

    async def _generate(self, *, model_id: str, prompt: str, max_tokens: int, signal: CancelToken) -> dict[str, Any]:
        """What the scheduler calls. prompt is the handle of a job."""
        job = self._jobs.get(prompt)
        if job is None:
            raise _Stopped("invalid_request")
        job.model_id, job.binding = model_id, self._bindings.get(model_id)
        if job.binding is None:
            job.stop("model_not_approved", "no binding")
        if "model_id" in job.task and job.task["model_id"] != model_id:
            job.stop("no_qualified_route", "another model was chosen")
        if self._switch_file is not None and read_switch(self._switch_file) != "enabled":
            job.stop("halted", "kill_switch")
        # Asked again here: a permission can lapse while the job waits, and only now is the model known.
        asked = await self._authorize_in(signal, job.task, job.need, model_id)
        if asked is None:
            raise _Stopped("cancelled")
        denied, grant = asked
        if denied is not None:
            job.failure = denied
            raise _Stopped(denied["code"])
        try:
            return await self._dispatch(job, grant, max_tokens, signal)
        finally:
            used = None
            if job.began is not None and job.scope is not None and job.scope.dispatched:
                used = {"calls": 1, "bytes": job.need.bytes, "tokens": job.tokens_used(), "wall_ms": math.ceil(self._now() - job.began)}
            try:
                confirmed = await grant.settle(used)
                if not confirmed and job.result is not None and job.failure is None:
                    job.stop("policy_denied", "grant_settlement_failed")
            finally:
                job.finished = True
                # Before settlement the meter still needs the memory held. _settle() releases it.
                if job.settled:
                    self._meter.release_memory(job.reservation)

    async def _dispatch(self, job: _Job, grant: Grant, max_tokens: int, signal: CancelToken) -> dict[str, Any]:
        provider = job.binding["provider"]
        if "schema" in job.request and job.plan is None:
            await self._learn_features(provider, signal)
        # A counted schema always uses the same native wire format. Runtime checks live capabilities before sending it.
        native = "schema" in job.request and (job.plan is not None or "json-output" in self._features.get(provider, ()))
        call = self._call(job.binding, job.request, job.context_tokens, native)
        await self._embeddings_leave_room(signal)
        # Nothing may be reserved for a caller that has already left: nobody would settle it.
        if signal.cancelled:
            raise _Stopped("cancelled")
        r = self._reserve(job)
        if not r["ok"]:
            job.stop(r["code"], r["reason"])
        job.reservation = r["reservation_id"]
        refused = await grant.start()
        if refused is not None:
            job.stop(refused["code"], refused.get("detail"))
        if signal.cancelled:
            raise _Stopped("cancelled")
        lost = CancelToken()

        def on_lost(f: dict[str, Any]) -> None:
            job.failure = job.failure or f
            lost.cancel("policy_denied")

        unwatch, either = grant.watch(on_lost), AnyOf(signal, lost)
        stop_usage = either.on_cancel(job.freeze_usage)
        try:
            job.structured_mode = None if "schema" not in job.request else "backend-constrained" if native else "checked-after"
            async def recheck(runtime_signal: CancelToken | None) -> str | None:
                boundary = runtime_signal if runtime_signal is not None else either
                if boundary.cancelled:
                    return "dispatch_cancelled"
                if not await self._model_allowed(job.binding, boundary):
                    raise InferenceError("model_not_approved")
                if denied := await self._while_live(grant.check(), boundary):
                    return denied.get("detail", "broker_denied")
                if boundary.cancelled:
                    return "dispatch_cancelled"
                if job.plan is not None:
                    current = measure(self._counters.get(job.model_id), job.binding, self._providers[provider], call, job.request.get("schema"))
                    if current != job.plan:
                        raise InferenceError("context_exceeded", "prompt_plan_changed")
                if self._now() >= job.deadline_ms:
                    raise InferenceError("timeout")
                reason = job.before_dispatch() if job.before_dispatch is not None else None
                if boundary.cancelled:
                    return "dispatch_cancelled"
                if self._why_stopped():
                    return "kill_switch"
                if grant.expired():
                    return "decision_expired"
                if self._now() >= job.deadline_ms:
                    raise InferenceError("timeout")
                return reason

            job.scope = scope = new_scope(
                schema=job.request["schema"] if native else None, on_text=job.preview(signal, lost), before_dispatch=recheck,
                payload_digest=job.plan.payload_digest if job.plan is not None else None,
            )
            if max_tokens != call["max_output_tokens"]:
                if job.plan is not None:
                    job.stop("context_exceeded", "prompt_plan_changed")
                call["max_output_tokens"] = max_tokens
            job.began = self._now()
            out = await run_in_scope(scope, lambda: self._runtime.generate(call, signal=either))
            if not out["ok"] and out["error"]["code"] in _STOPS:
                job.freeze_usage()
            if scope.work is not None:
                await asyncio.wait({scope.work})
        finally:
            stop_usage()
            unwatch()
            either.close()
        if lost.cancelled:
            job.stop("policy_denied")
        if not out["ok"]:
            self._backend_failure(job, out["error"]["code"])
        self._check_counts(job, out["result"])
        job.result = out["result"]
        if denied := await self._current_authority(job.binding, grant, signal):
            job.stop(denied["code"], denied.get("detail"))
        if stopped := self._why_stopped():
            job.stop("halted", stopped)
        if signal.cancelled or self._now() >= job.deadline_ms:
            job.stop("cancelled" if signal.cancelled else "timeout")
        usage = job.result["usage"]
        return {"text": job.result["text"], "tokens_in": usage["prompt_tokens"], "tokens_out": usage["output_tokens"]}

    @staticmethod
    def _call(binding: Mapping[str, Any], r: Mapping[str, Any], context: int, native: bool) -> dict[str, Any]:
        temperature = r.get("temperature")
        call = {
            "provider": binding["provider"], "model": binding["model_id"], "messages": r["messages"], "max_output_tokens": r["max_output_tokens"],
            "context_tokens": context, "temperature": 0 if temperature is None else temperature,
            "response_format": "json" if native else "text", "deadline_ms": r.get("timeout_ms") or 120_000,
        }
        if "seed" in r:
            call["seed"] = r["seed"]
        if r.get("stop"):
            call["stop"] = r["stop"]
        return call

    def count_prompt(self, model_id: str | None, request: dict[str, Any]) -> PromptPlan:
        """Plan an exact model using the same provider payload as dispatch. Hard mode requires native schema support."""
        binding = self._bindings.get(model_id)
        if binding is None:
            raise InferenceError("model_not_approved", "prompt_requires_exact_model")
        call = self._call(binding, request, 0, "schema" in request)
        return measure(self._counters.get(model_id), binding, self._providers[binding["provider"]], call, request.get("schema"))

    async def _learn_features(self, provider: str, signal: CancelToken) -> None:
        """An unreachable backend is asked again next time."""
        if provider in self._features:
            return
        asking = start(self._runtime.capabilities(provider, signal=signal))
        if await ended(asking, signal) and not asking.cancelled() and asking.exception() is None and (c := asking.result())["ok"]:
            self._features[provider] = {f for m in c["models"] for f in m["features"]}

    async def _embeddings_leave_room(self, signal: CancelToken) -> None:
        """Embeddings run outside the scheduler, so a free slot there can still be taken here."""
        while self._embedding > 0 and self._scheduler.snapshot()["running"] + self._embedding > self._limits["max_concurrent"] and not signal.cancelled:
            done = asyncio.get_running_loop().create_future()
            self._embed_done.add(done)
            await ended(done, signal)
            self._embed_done.discard(done)

    def _reserve(self, job: _Job) -> dict[str, Any]:
        b, tokens = job.binding, job.need.max_tokens
        return self._meter.reserve(
            task_id=job.task["task_id"], attempt=job.task["attempt"], pool="inference", model_id=b["model_id"], backend=b["provider"],
            context_tokens=job.context_tokens, tokens=tokens, wall_ms=job.need.timeout_ms, shared_bytes=b.get("shared_bytes", 0),
            own_bytes=(b.get("own_bytes_per_token") or 0) * tokens,
        )

    @staticmethod
    def _backend_failure(job: _Job, code: str) -> NoReturn:
        error = job.scope.error
        if error is not None and code not in ("cancelled", "timeout"):
            job.stop(error.code, error.detail or None)
        # JSON cut off by the token cap reads as malformed. Name the real cause.
        if code == "malformed-output" and job.evidence().get("finish_reason") == "length":
            job.stop("truncated")
        job.stop(FROM_RUNTIME.get(code, "backend_error"))

    @staticmethod
    def _check_counts(job: _Job, result: dict[str, Any]) -> None:
        """A count that is too low for the bytes is wrong, and the work is charged in full."""
        usage = result["usage"]
        too_little_output = usage["output_tokens"] * _MAX_TOKEN_BYTES < len(utf8(result["text"]))
        if too_little_output or (job.plan is None and usage["prompt_tokens"] * _MAX_TOKEN_BYTES < job.need.bytes):
            job.scope.evidence.update(tokens_in=None, tokens_out=None)
            job.stop("backend_error", "token_counts_too_low")
        if job.plan is not None and usage["prompt_tokens"] != job.plan.prompt_tokens:
            job.count_mismatch = True
            job.scope.evidence.update(tokens_in=usage["prompt_tokens"], tokens_out=usage["output_tokens"])
            job.stop("backend_error", "prompt_token_mismatch")

    async def submit(
        self, task: dict[str, Any], request: dict[str, Any], *, signal: CancelToken | None = None, on_text: Callable[[str], object] | None = None,
        token_budget: int | None = None, report_attempt: bool = False, before_dispatch: Callable[[], str | None] | None = None,
    ) -> dict[str, Any]:
        """Runs one request on one local model. Every expected failure is a result with a typed error, never an exception.

        task: {task_id, attempt, kind, risk, actor, classification, purpose?, approval_digest?, model_id?, model_digest?}
        request: {messages, max_output_tokens, schema?, seed?, stop?, temperature?, timeout_ms?, allow_truncated?}
        on_text(text) gets the pieces as they arrive. They are a preview: nothing has checked them, and the request can still
        fail. It is refused together with a schema, because half a document cannot be checked. Nothing arrives after a stop.
        """
        return await self._own(lambda own: self._submit(task, request, own, on_text, token_budget, report_attempt, before_dispatch), signal)

    async def _submit(
        self, task: Any, request: Any, signal: CancelToken, on_text: Any, token_budget: int | None, report_attempt: bool,
        before_dispatch: Callable[[], str | None] | None,
    ) -> dict[str, Any]:
        t0 = self._now()

        def done(error: dict[str, Any], job: _Job | None = None) -> dict[str, Any]:
            of = task if isinstance(task, dict) else {}
            return {
                **_refused(error), "task_id": of.get("task_id"), "attempt": of.get("attempt"), "model_id": job.model_id if job else None,
                "tool_proposals": job.evidence().get("tool_proposals", []) if job and error["code"] not in (
                    *_STOPS, "policy_denied", "model_not_approved",
                ) else [],
                **({"accounting": self._accounting(job)} if report_attempt or token_budget is not None else {}),
            }

        bad = _request_problem(request) or (None if _task_ok(task) else failure("invalid_request", "task"))
        if bad is None and on_text is not None and (not callable(on_text) or "schema" in request):
            bad = failure("invalid_request", "streaming")
        if bad is not None:
            return done(bad)
        self._watch()
        if stopped := self._why_stopped():
            return done(failure("halted", stopped))
        if signal.cancelled:
            return done(failure("cancelled"))
        # Pin the permission subject and the request before any asynchronous check.
        task = deepcopy(task)
        messages = [{"role": m["role"], "content": m["content"]} for m in request["messages"]]
        req = {**deepcopy(request), "messages": messages}
        try:
            request_digest = digest(req)
        except (TypeError, ValueError, RecursionError):
            return done(failure("invalid_request", "not canonical"))
        if "model_digest" in task and self._bindings.get(task.get("model_id"), {}).get("digest") != task["model_digest"]:
            return done(failure("backend_identity_mismatch", "the qualified model bytes are not the ones served"))
        timeout_ms = 120_000 if request.get("timeout_ms") is None else request["timeout_ms"]
        if not is_int(timeout_ms, 1):
            return done(failure("invalid_request", "timeout_ms"))
        context_tokens = estimate_context(messages)
        plan = None
        if token_budget is not None:
            if not is_int(token_budget, 1):
                return done(failure("invalid_request", "token_budget"))
            try:
                plan = self.count_prompt(task.get("model_id"), req)
            except InferenceError as e:
                return done(failure(e.code, e.detail or None))
            if plan.total > token_budget:
                return done(failure("context_exceeded", "complete_prompt_over_budget"))
            context_tokens = plan.prompt_tokens
        bytes_in, input_digest = (plan.payload_bytes, plan.payload_digest) if plan else (_content_bytes(messages), digest(messages))
        need = _Need(bytes_in, input_digest, context_tokens + req["max_output_tokens"], timeout_ms)
        remaining = timeout_ms - (self._now() - t0)
        if remaining <= 0:
            return done(failure("timeout"))
        limit = _Limit(self._stop_all, remaining, signal)
        try:
            # A first check, so that work which policy forbids never waits in the queue. Its grant goes back unused.
            first = await self._authorize_in(limit.signal, task, need)
            if first is None:
                return done(failure(limit.why()))
            if first[0] is not None:
                return done(first[0])
            if not await first[1].settle():
                return done(failure("policy_denied", "grant_settlement_failed"))
            job = _Job(task, req, need, context_tokens, on_text)
            job.plan = plan
            job.before_dispatch = before_dispatch
            job.deadline_ms = t0 + timeout_ms
            s = await self._schedule(job, limit)
            error, parsed = self._judge(job, s)
            if not self._settle(job, s, error):
                error = failure("meter_unavailable")
            if error is not None:
                return done(error, job)
            result = self._success(job, s, parsed, request_digest, t0)
            return {**result, **({"accounting": self._accounting(job)} if report_attempt or plan is not None else {})}
        finally:
            limit.clear()

    async def _schedule(self, job: _Job, limit: _Limit) -> dict[str, Any]:
        handle, task = f"dsi-job:{uuid.uuid4()}", job.task
        self._jobs[handle] = job
        try:
            s = await self._scheduler.submit({
                "task_id": f"{task['task_id']}:{task['attempt']}", "kind": task.get("kind"), "risk": task.get("risk"),
                **({"model_id": task["model_id"]} if "model_id" in task else {}), "context_tokens": job.context_tokens,
                "max_output_tokens": job.request["max_output_tokens"], "timeout_ms": job.need.timeout_ms,
            }, prompt=handle, signal=limit.signal)
        finally:
            del self._jobs[handle]
        # The scheduler sees one combined signal and calls it "cancelled". Name the real cause.
        return {**s, "outcome": limit.why()} if s["outcome"] == "cancelled" else s

    def _judge(self, job: _Job, s: dict[str, Any]) -> tuple[dict[str, Any] | None, dict[str, Any]]:
        """(error, {}) or (None, {json} when the request had a schema)."""
        if s["outcome"] != "completed":
            if s["outcome"] in _STOPS:
                return failure(s["outcome"]), {}
            return job.failure or failure(from_scheduler(s), s.get("code")), {}
        structured = "schema" in job.request
        if job.result["finish_reason"] == "length" and (structured or job.request.get("allow_truncated") is not True):
            return failure("truncated"), {}
        if not trim(s["text"]):
            return failure("empty_output"), {}
        if not structured:
            return None, {}
        try:
            value = parse_json(_unfence(s["text"]) if job.structured_mode == "checked-after" else s["text"])
        except ValueError:
            return failure("malformed_output", "not JSON"), {}
        try:
            problems = validate_against(value, job.request["schema"])
        except (TypeError, ValueError, RecursionError):
            problems = ["the schema could not be applied"]
        return (failure("schema_mismatch", problems[0]), {}) if problems else (None, {"json": value})

    def _success(self, job: _Job, s: dict[str, Any], parsed: dict[str, Any], request_digest: str, t0: float) -> dict[str, Any]:
        b, ev = job.binding, job.evidence()
        return {
            "ok": True, "task_id": job.task["task_id"], "attempt": job.task["attempt"], "text": s["text"], **parsed,
            "truncated": job.result["finish_reason"] == "length", "structured_mode": job.structured_mode, "model_id": s["model_id"],
            "tokens_in": s["tokens_in"], "tokens_out": s["tokens_out"], "tool_proposals": ev.get("tool_proposals", []),
            "timing": {
                "queue_ms": s["queued_ms"], "run_ms": s["run_ms"], "ttft_ms": ev.get("ttft_ms"), "decode_ms": ev.get("decode_ms"),
                "total_ms": self._now() - t0,
            },
            "run": {
                "schema": RUN_SCHEMA, "request_digest": request_digest, "output_digest": sha256(s["text"]), "model_id": s["model_id"],
                "model_digest": b.get("digest"), "template_sha256": b.get("template_sha256"), "tokenizer_sha256": b.get("tokenizer_sha256"),
                "backend": b["provider"], "served_model": ev.get("served_model"), "upstream_commit": self._upstream.commit,
                "synthetic": b.get("synthetic") is True, "qualification": "unqualified",
            },
        }

    @staticmethod
    def _accounting(job: _Job | None) -> dict[str, Any]:
        dispatched = job is not None and job.scope is not None and job.scope.dispatched
        return {
            "dispatched": dispatched, "tokens_charged": job.charged if dispatched else 0,
            "prompt_tokens": job.context_tokens if job else None, "output_reserved": job.request["max_output_tokens"] if job else None,
            "basis": None if job is None else "measured" if job.plan else "estimated",
            "payload_digest": job.plan.payload_digest if job and job.plan else None,
        }

    def _settle(self, job: _Job, s: dict[str, Any], error: dict[str, Any] | None) -> bool:
        """False when the use could not be recorded."""
        if job.reservation is None:
            return True  # refused before anything was reserved
        ev, completed = job.evidence(), s["outcome"] == "completed"
        used_in, used_out = (s["tokens_in"], s["tokens_out"]) if completed else job.counts()
        code = error["code"] if error else None
        try:
            settled = self._meter.settle(
                job.reservation, outcome="completed" if error is None else code if code in _STOPS else "failed", error_code=code,
                tokens_in=used_in, tokens_out=used_out,
                dispatched=job.scope is not None and job.scope.dispatched, wall_ms=_measure(s["run_ms"]) or 0, queue_ms=_measure(s["queued_ms"]),
                ttft_ms=_measure(ev.get("ttft_ms")), decode_ms=_measure(ev.get("decode_ms")), memory_held=not job.finished,
                synthetic=job.binding is not None and job.binding.get("synthetic") is True,
                reserve_on_mismatch=job.count_mismatch,
            )
            if not settled["ok"]:
                return False
            job.charged = settled.get("tokens_charged")
            job.settled = True
            if job.finished:
                self._meter.release_memory(job.reservation)
            return True
        except Exception:
            return False

    # -- embeddings and scores ----------------------------------------------------------------------------------------

    async def embed(
        self, task: dict[str, Any], *, model_id: str, texts: Sequence[str], timeout_ms: int = 60_000, signal: CancelToken | None = None,
        token_budget: int | None = None, check_qualification: Callable[[], Any] | None = None,
    ) -> dict[str, Any]:
        """Run local embeddings with an optional remaining allowance and live qualification check."""
        what = _Reading("embed", "embedding", "embeddings")
        return await self._numeric(what, task, model_id, None, texts, timeout_ms, signal, token_budget, check_qualification)

    async def rerank(
        self, task: dict[str, Any], *, model_id: str, query: str, texts: Sequence[str], timeout_ms: int = 60_000, signal: CancelToken | None = None,
        token_budget: int | None = None, check_qualification: Callable[[], Any] | None = None,
    ) -> dict[str, Any]:
        """One score for each text, in the order of the texts, under the same checks. Scores of two models cannot be compared."""
        what = _Reading("rerank", "reranking", "reranking")
        return await self._numeric(what, task, model_id, query, texts, timeout_ms, signal, token_budget, check_qualification)

    async def _numeric(
        self, what: _Reading, task: Any, model_id: str, query: Any, texts: Any, timeout_ms: Any, signal: CancelToken | None,
        token_budget: int | None, check_qualification: Callable[[], Any] | None,
    ) -> dict[str, Any]:
        work = _NumericWork()
        try:
            return await self._own(
                lambda own: self._read(what, task, model_id, query, texts, timeout_ms, own, token_budget, check_qualification, work), signal,
            )
        except asyncio.CancelledError:
            # Give cooperative transports a bounded chance to close on direct Task.cancel().
            # A backend that keeps running still owns its slot until its completion callback.
            if work.task is not None and work.active():
                await asyncio.wait({work.task}, timeout=_CALLER_CLEANUP_SECONDS)
            raise

    async def _read(
        self, what: _Reading, task: Any, model_id: str, query: Any, texts: Any, timeout_ms: Any, signal: CancelToken,
        token_budget: int | None, check_qualification: Callable[[], Any] | None, work: _NumericWork,
    ) -> dict[str, Any]:
        t0 = self._now()
        if not isinstance(model_id, str):
            return _refused(failure("invalid_request", "model_id"))
        b = self._bindings.get(model_id)
        p = self._providers.get(b["provider"]) if b else None
        send = getattr(p, what.port, None)
        if send is None:
            return _refused(failure("capability_unsupported", what.feature))
        if not _task_ok(task):
            return _refused(failure("invalid_request", "task"))
        if ("model_id" in task and task["model_id"] != model_id) or ("model_digest" in task and b.get("digest") != task["model_digest"]):
            return _refused(failure("backend_identity_mismatch"))
        if not isinstance(texts, list | tuple) or not texts or not all(isinstance(t, str) and t for t in texts):
            return _refused(failure("invalid_request", "texts"))
        if what.port == "rerank" and (not isinstance(query, str) or not query):
            return _refused(failure("invalid_request", "query"))
        self._watch()
        if self._why_stopped():
            return _refused(failure("halted"))
        if not is_int(timeout_ms, 1):
            return _refused(failure("invalid_request", "timeout_ms"))
        if self._scheduler.snapshot()["running"] + self._embedding >= self._limits["max_concurrent"]:
            return _refused(failure("overloaded"))
        texts = list(texts)
        # The server reads the query again with every text.
        size = sum(len(utf8(t)) for t in texts) + (0 if query is None else len(utf8(query)) * len(texts))
        need = _Need(size, digest(texts if query is None else {"query": query, "texts": texts}), -(-size // 3) + 8 * len(texts), timeout_ms)
        if token_budget is not None:
            if not is_int(token_budget, 0):
                return _refused(failure("invalid_request", "token_budget"))
            if need.max_tokens > token_budget:
                return _refused(failure("budget_exceeded", "retrieval_reservation_over_budget"))
        call = partial(send, texts=texts) if query is None else partial(send, query=query, texts=texts)
        remaining = timeout_ms - (self._now() - t0)
        if remaining <= 0:
            return _refused(failure("timeout"))
        limit = _Limit(self._stop_all, remaining, signal)
        self._embedding += 1
        try:
            return await self._read_now(
                what, {**deepcopy(task), "kind": what.kind}, b, call, need, limit, len(texts), t0 + timeout_ms, work, check_qualification,
            )
        finally:
            limit.clear()
            if work.task is not None and work.active():
                work.task.add_done_callback(lambda _: self._finish_read(work.reservation))
            else:
                self._finish_read(work.reservation)

    def _finish_read(self, reservation: str | None) -> None:
        try:
            if reservation is not None:
                self._meter.release_memory(reservation)
        except LedgerError:
            self._halt("meter_unavailable")
        finally:
            self._embedding -= 1
            for done in self._embed_done:
                if not done.done():
                    done.set_result(None)

    async def _read_now(
        self, what: _Reading, task: dict[str, Any], b: dict[str, Any], call: Callable[..., Any], need: _Need, limit: _Limit, rows: int, deadline: float,
        work: _NumericWork, check_qualification: Callable[[], Any] | None,
    ) -> dict[str, Any]:
        asked = await self._authorize_in(limit.signal, task, need, b["model_id"])
        if asked is None:
            return _refused(failure(limit.why()))
        denied, grant = asked
        if denied is not None:
            return _refused(denied)
        used = None
        out = error = None
        try:
            allowed = await self._model_allowed(b, limit.signal)
            if limit.signal.cancelled or not allowed:
                return _refused(failure(limit.why() if limit.signal.cancelled else "model_not_approved"))
            r = self._meter.reserve(
                task_id=task["task_id"], attempt=task["attempt"], model_id=b["model_id"], backend=b["provider"], context_tokens=need.max_tokens,
                tokens=need.max_tokens, wall_ms=need.timeout_ms, shared_bytes=b.get("shared_bytes", 0), own_bytes=0,
            )
            if not r["ok"]:
                return _refused(failure(r["code"], r["reason"]))
            work.reservation = r["reservation_id"]
            error = await self._while_live(grant.start(), limit.signal)
            reply = None
            if error is None and not limit.signal.cancelled:
                reply, error = await self._read_call(call, b, grant, limit, deadline, work, check_qualification)
            if limit.signal.cancelled:
                error = failure(limit.why())
            elif self._why_stopped():
                error = failure("halted")
            elif self._now() >= deadline:
                error = failure("timeout")
            tokens_in = None
            wall_ms = 0
            if work.began is not None:
                if isinstance(reply, dict):
                    tokens_in = _count(reply.get("tokens_in"))
                if error is None:
                    out, error = self._read_result(what, reply, tokens_in, need.max_tokens, rows)
                wall_ms = self._now() - work.began
                used = {"calls": 1, "bytes": need.bytes, "tokens": need.max_tokens if tokens_in is None else tokens_in, "wall_ms": math.ceil(wall_ms)}
            code = error["code"] if error else None
            try:
                settled = self._meter.settle(
                    r["reservation_id"], outcome="completed" if error is None else code if code in _STOPS else "failed", error_code=code,
                    tokens_in=tokens_in, tokens_out=0 if tokens_in is not None else None, dispatched=work.began is not None, wall_ms=wall_ms,
                    memory_held=work.active(),
                )
                if not settled["ok"]:
                    error = failure("meter_unavailable")
            except Exception:
                error = failure("meter_unavailable")
        finally:
            confirmed = await grant.settle(used)
        if error is None:
            if limit.signal.cancelled:
                error = failure(limit.why())
            elif self._now() >= deadline:
                error = failure("timeout")
            elif not confirmed:
                error = failure("policy_denied", "grant_settlement_failed")
        return _refused(error) if error is not None else {"ok": True, "model_id": b["model_id"], **out}

    @staticmethod
    def _read_result(what: _Reading, reply: Any, tokens: int | None, budget: int, rows: int) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
        if not isinstance(reply, dict):
            return None, failure("malformed_output")
        if tokens is None:
            return None, failure("usage_missing")
        if tokens > budget:
            return None, failure("budget_exceeded")
        field = "vectors" if what.port == "embed" else "scores"
        values = reply.get(field)
        if not isinstance(values, list) or len(values) != rows:
            return None, failure("malformed_output")
        if field == "scores":
            if not all(finite(value) for value in values):
                return None, failure("malformed_output")
            return {"scores": values, "tokens_in": tokens}, None
        dim = reply.get("dim")
        if not is_int(dim, 1) or not all(isinstance(v, array | list | tuple) and len(v) == dim and all(map(finite, v)) for v in values):
            return None, failure("malformed_output")
        return {"vectors": values, "dim": dim, "tokens_in": tokens}, None

    @staticmethod
    async def _while_live(work: Awaitable[Any], signal: CancelToken) -> Any:
        pending = start(work)
        try:
            if await ended(pending, signal) and not signal.cancelled:
                return pending.result()
            return None
        finally:
            if not pending.done():
                pending.cancel()

    async def _model_allowed(self, b: dict[str, Any], signal: CancelToken) -> bool:
        try:
            return await self._while_live(value_of(self._authorize_model(b["provider"], b["model_id"])), signal) is True
        except Exception:
            return False

    async def _current_authority(
        self, binding: dict[str, Any], grant: Grant, signal: CancelToken, check_qualification: Callable[[], Any] | None = None,
    ) -> dict[str, Any] | None:
        if not await self._model_allowed(binding, signal):
            return failure("model_not_approved")
        if check_qualification is not None:
            try:
                if await self._while_live(value_of(check_qualification()), signal) is not True:
                    return failure("model_not_approved", "retrieval_qualification_lost")
            except Exception:
                return failure("model_not_approved", "retrieval_qualification_unavailable")
        return await self._while_live(grant.check(), signal)

    async def _read_call(
        self, call: Callable[..., Any], binding: dict[str, Any], grant: Grant, limit: _Limit, deadline: float, work: _NumericWork,
        check_qualification: Callable[[], Any] | None,
    ) -> tuple[Any, dict[str, Any] | None]:
        lost, gone = CancelToken(), []

        def on_lost(f: dict[str, Any]) -> None:
            gone.append(f)
            lost.cancel("policy_denied")

        unwatch, either = grant.watch(on_lost), AnyOf(limit.signal, lost)

        async def send() -> tuple[Any, dict[str, Any] | None]:
            if denied := await self._current_authority(binding, grant, either, check_qualification):
                return None, denied
            if either.cancelled:
                return None, failure(limit.why())
            if self._why_stopped():
                return None, failure("halted")
            if grant.expired():
                return None, failure("policy_denied", "decision_expired")
            if self._now() >= deadline:
                return None, failure("timeout")
            work.began = self._now()
            return await call(signal=either), None

        out = error = None
        try:
            work.task = start(send())
            if await ended(work.task, either) and not either.cancelled:
                if work.task.cancelled():
                    error = failure("backend_error")
                else:
                    out, error = work.task.result()
                    if error is None:
                        error = await self._current_authority(binding, grant, either, check_qualification)
        except Exception as e:
            error = failure(getattr(e, "code", "backend_error"))
        finally:
            unwatch()
            either.close()
        if gone:
            return out, gone[0]
        if limit.signal.cancelled:
            return out, failure(limit.why())
        return out, error


def create_gateway(
    *, upstream: Any, providers: Sequence[Any], models: Sequence[dict[str, Any]], registry: Sequence[dict[str, Any]] = (),
    hardware: dict[str, Any] | None = None, limits: dict[str, int] | None = None, policy: Any = None, broker: Any = DENY_BROKER, meter: Any = None,
    authorize_model: Callable[[str, str], Any] = lambda _provider, _model: False, switch_file: str | Path | None = None, grant_poll_ms: float = 250,
    now: Callable[[], float] = now_ms, clock: Callable[[], float] = lambda: time.time() * 1000, prompt_counters: Mapping[str, PromptCounter] | None = None,
) -> Gateway:
    """models: [{model_id, provider, digest, synthetic?, shared_bytes, own_bytes_per_token, template_sha256?, tokenizer_sha256?}]

    registry: routing entries for the same model ids. limits: {max_concurrent, max_queued}.
    """
    return Gateway(
        upstream=upstream, providers=providers, models=models, registry=registry, hardware=hardware, limits=limits, policy=policy, broker=broker, meter=meter,
        authorize_model=authorize_model, switch_file=switch_file, grant_poll_ms=grant_poll_ms, now=now, clock=clock, prompt_counters=prompt_counters,
    )
