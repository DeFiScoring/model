"""DSI's own scheduler and runtime behind the two ports the gateway calls.

The call shapes follow website contracts INT-053 (scheduler) and INT-049 (runtime). This code is written for DSI and
contains no website code. It has not been tested against the website's own suite.
"""

from __future__ import annotations

import asyncio
import inspect
import time
from collections import deque
from collections.abc import Awaitable, Callable, Sequence
from functools import partial
from types import SimpleNamespace
from typing import Any

from ..core.cancel import CancelToken
from ..core.canonical import u16
from ..core.kit import is_int
from ..telemetry.economics import finite
from ..telemetry.jsontext import parse_json

RUNTIME_CONTRACT = "dsi.runtime-port.v1"
LOCAL = ("loopback", "in-process")
_RISKS = ("low", "medium", "high")


def now_ms() -> float:
    return time.perf_counter() * 1000


class AnyOf(CancelToken):
    """Cancelled as soon as one of its sources is. close() lets go of them, because some of them live long."""

    def __init__(self, *sources: CancelToken | None) -> None:
        super().__init__()
        self._detachers = [s.on_cancel(partial(self._follow, s)) for s in sources if s is not None]

    def _follow(self, source: CancelToken) -> None:
        self.cancel(source.reason)

    def close(self) -> None:
        for detach in self._detachers:
            detach()


class Deadline:
    """signal is cancelled after ms. clear() ends the timer."""

    def __init__(self, ms: float) -> None:
        self.signal = CancelToken()
        self._timer = asyncio.get_running_loop().call_later(ms / 1000, self.signal.cancel, "timeout")

    def clear(self) -> None:
        self._timer.cancel()


def deadline_in(ms: float) -> Deadline:
    return Deadline(ms)


async def aborted(signal: CancelToken) -> None:
    """Returns when the token is cancelled."""
    gone = asyncio.get_running_loop().create_future()
    remove = signal.on_cancel(lambda: None if gone.done() else gone.set_result(None))
    try:
        await gone
    finally:
        remove()


async def ended(work: asyncio.Future[Any], signal: CancelToken | None) -> bool:
    """Waits until the work ends or the token is cancelled. True when the work has ended. It is not stopped here."""
    if signal is None:
        await asyncio.wait({work})
    elif not work.done() and not signal.cancelled:
        gone = asyncio.get_running_loop().create_future()
        remove = signal.on_cancel(lambda: None if gone.done() else gone.set_result(None))
        try:
            await asyncio.wait({work, gone}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            remove()
            gone.cancel()
    return work.done()


def start(work: Awaitable[Any]) -> asyncio.Task[Any]:
    """A task whose failure may stay unread, because the caller can have left before it ends."""
    task = asyncio.ensure_future(work)
    task.add_done_callback(lambda t: t.cancelled() or t.exception())
    return task


async def value_of(x: Any) -> Any:
    """A port may answer at once or later."""
    return await x if inspect.isawaitable(x) else x


def _no(code: str) -> dict[str, Any]:
    return {"ok": False, "error": {"code": code}}


def _capabilities_ok(c: Any) -> bool:
    return isinstance(c, dict) and c.get("contract") == RUNTIME_CONTRACT and isinstance(c.get("models"), list) and all(
        isinstance(m, dict) and isinstance(m.get("id"), str) and is_int(m.get("context_tokens"), 1) and is_int(m.get("max_output_tokens"), 1)
        and isinstance(m.get("features"), list) for m in c["models"]
    )


def _result_ok(r: Any, max_output_tokens: int) -> bool:
    """A cut-off answer has exactly as many tokens as were allowed. Any other count is a wrong count."""
    u = r.get("usage") if isinstance(r, dict) else None
    return (
        isinstance(u, dict) and isinstance(r.get("text"), str) and r.get("finish_reason") in ("stop", "length")
        and is_int(u.get("prompt_tokens"), 0) and is_int(u.get("output_tokens"), 0) and u["output_tokens"] <= max_output_tokens
        and (r["finish_reason"] == "stop" or u["output_tokens"] == max_output_tokens)
    )


class Runtime:
    """Use create_runtime()."""

    def __init__(self, providers: Sequence[Any], authorize_model: Callable[[str, str], Any]) -> None:
        self._by_id = {p.id: p for p in providers}
        if len(self._by_id) != len(providers):
            raise TypeError("duplicate provider")
        self._authorize = authorize_model

    async def capabilities(self, id: str, *, signal: CancelToken | None = None) -> dict[str, Any]:
        p = self._by_id.get(id)
        if p is None:
            return _no("provider-unknown")
        try:
            c = await p.capabilities(signal=signal)
        except Exception:
            return _no("provider-unavailable")
        return {"ok": True, "models": c["models"]} if _capabilities_ok(c) else _no("capabilities-invalid")

    async def _allowed(self, provider: str, model: str) -> bool:
        try:
            return await value_of(self._authorize(provider, model)) is True
        except Exception:
            return False

    async def _refusal(self, call: dict[str, Any], signal: CancelToken | None) -> str | None:
        p = self._by_id.get(call["provider"])
        if p is None:
            return "provider-unknown"
        if p.locality not in LOCAL:
            return "remote-not-approved"
        if not await self._allowed(call["provider"], call["model"]):
            return "model-not-approved"
        caps = await self.capabilities(call["provider"], signal=signal)
        if signal is not None and signal.cancelled:
            return "cancelled"
        if not caps["ok"]:
            return caps["error"]["code"]
        m = next((m for m in caps["models"] if m["id"] == call["model"]), None)
        if m is None:
            return "model-unsupported"
        if call.get("response_format") == "json" and "json-output" not in m["features"]:
            return "capability-unsupported"
        if call["max_output_tokens"] > m["max_output_tokens"] or call["context_tokens"] + call["max_output_tokens"] > m["context_tokens"]:
            return "context-exceeded"
        return None

    async def generate(self, call: dict[str, Any], *, signal: CancelToken | None = None) -> dict[str, Any]:
        """Returns at once on cancellation. The provider gets the same token and stops by itself."""
        refusal = await self._refusal(call, signal)
        if refusal:
            return _no(refusal)
        deadline = deadline_in(call["deadline_ms"])
        both = AnyOf(signal, deadline.signal)
        wire = {k: v for k, v in call.items() if k not in ("provider", "deadline_ms", "context_tokens")}
        work = start(self._by_id[call["provider"]].generate(wire, signal=both))
        try:
            await ended(work, both)
        except asyncio.CancelledError:
            both.cancel("cancelled")
            raise
        finally:
            deadline.clear()
            both.close()
        if signal is not None and signal.cancelled:
            return _no("cancelled")
        if deadline.signal.cancelled:
            return _no("timeout")
        if work.cancelled() or work.exception() is not None:
            return _no("provider-error")
        return self._checked(work.result(), call)

    @staticmethod
    def _checked(r: Any, call: dict[str, Any]) -> dict[str, Any]:
        if not _result_ok(r, call["max_output_tokens"]):
            return _no("malformed-output")
        if call.get("response_format") == "json":
            try:
                parse_json(r["text"])
            except ValueError:
                return _no("malformed-output")
        u = r["usage"]
        usage = {"prompt_tokens": u["prompt_tokens"], "output_tokens": u["output_tokens"]}
        return {"ok": True, "result": {"text": r["text"], "finish_reason": r["finish_reason"], "usage": usage}}


def create_runtime(*, providers: Sequence[Any], authorize_model: Callable[[str, str], Any] = lambda _p, _m: False) -> Runtime:
    """providers: objects with id, locality, capabilities() and generate(call, signal=). Only local ones are used."""
    return Runtime(providers, authorize_model)


def _qualified(m: dict[str, Any], task: dict[str, Any]) -> bool:
    kind = task.get("kind")
    q = m.get("capabilities", {}).get(kind) if isinstance(kind, str) else None
    return (
        m.get("licence_qualified") is True and m.get("revoked") is False and isinstance(m.get("digest"), str)
        and isinstance(q, dict) and q.get("qualified") is True and bool(q.get("evidence_ref"))
        and m.get("risk_ceiling") in _RISKS and _RISKS.index(task["risk"]) <= _RISKS.index(m["risk_ceiling"])
    )


def route(task: dict[str, Any], *, registry: Sequence[dict[str, Any]], hardware: dict[str, Any] | None) -> dict[str, Any]:
    """Picks the smallest model that is qualified, unrevoked and large enough. A task that names a model gets that one or a refusal.

    registry: [{model_id, digest, licence_qualified, revoked, capabilities: {kind: {qualified, evidence_ref}}, risk_ceiling,
    max_context_tokens, memory_mb}]
    """
    free = (hardware or {}).get("memory_mb_available")
    if not finite(free):
        return {"ok": False, "code": "hardware_unknown"}
    total = task["context_tokens"] + task["max_output_tokens"]
    fit = [m for m in registry if ("model_id" not in task or m["model_id"] == task["model_id"]) and _qualified(m, task)]
    if not fit:
        return {"ok": False, "code": "no_qualified_model"}
    fit = [m for m in fit if finite(m.get("max_context_tokens")) and total <= m["max_context_tokens"]]
    if not fit:
        return {"ok": False, "code": "context_too_large"}
    fit = [m for m in fit if finite(m.get("memory_mb")) and m["memory_mb"] <= free]
    if not fit:
        return {"ok": False, "code": "insufficient_memory"}
    return {"ok": True, "model_id": min(fit, key=lambda m: (m["memory_mb"], u16(m["model_id"])))["model_id"]}


class _Entry:
    """One accepted task: in the queue until `started` is done, then in the running set until its backend has stopped."""

    def __init__(self, task_id: str) -> None:
        self.task_id = task_id
        self.halt = CancelToken()
        self.started: asyncio.Future[None] = asyncio.get_running_loop().create_future()


class Scheduler:
    """Use create_scheduler(). A slot stays taken until its backend has really stopped."""

    def __init__(self, registry: Sequence[dict[str, Any]], hardware: dict[str, Any] | None, runtime: Any, limits: dict[str, int]) -> None:
        if not isinstance(limits, dict) or not is_int(limits.get("max_concurrent"), 1) or not is_int(limits.get("max_queued"), 0):
            raise TypeError("limits")
        self._registry, self._hardware, self._runtime, self._limits = registry, hardware, runtime, limits
        self._queue: deque[_Entry] = deque()
        self._running: dict[str, _Entry] = {}
        self._seen: set[str] = set()
        self._waiters: set[asyncio.Future[None]] = set()
        self._halted = False

    def _pump(self) -> None:
        while self._queue and not self._full():
            self._start(self._queue.popleft())
        if not self._running and not self._queue:
            for w in self._waiters:
                if not w.done():
                    w.set_result(None)
            self._waiters.clear()

    def _full(self) -> bool:
        return len(self._running) >= self._limits["max_concurrent"]

    def _start(self, entry: _Entry) -> None:
        self._running[entry.task_id] = entry
        if not entry.started.done():
            entry.started.set_result(None)

    def _finish(self, entry: _Entry) -> None:
        self._running.pop(entry.task_id, None)
        self._pump()

    def _refusal(self, task: Any) -> tuple[str, str | None] | str:
        """(outcome, code) of a refusal, or the chosen model."""
        ok = isinstance(task, dict) and isinstance(task.get("task_id"), str) and task.get("risk") in _RISKS
        if not ok or not all(is_int(task.get(k), 1) for k in ("context_tokens", "max_output_tokens", "timeout_ms")):
            return "refused", "invalid_task"
        if self._halted:
            return "halted", None
        if task["task_id"] in self._seen:
            return "refused", "duplicate_task_id"
        r = route(task, registry=self._registry, hardware=self._hardware)
        if not r["ok"]:
            return "refused", r["code"]
        if self._full() and len(self._queue) >= self._limits["max_queued"]:
            return "overloaded", None
        return r["model_id"]

    async def submit(self, task: dict[str, Any], *, prompt: str, signal: CancelToken | None = None) -> dict[str, Any]:
        t0 = now_ms()
        base = {"task_id": task.get("task_id") if isinstance(task, dict) else None, "model_id": None, "queued_ms": 0, "run_ms": 0}

        def stop(outcome: str, code: str | None = None, **more: Any) -> dict[str, Any]:
            return {**base, "outcome": outcome, "code": code, **more}

        chosen = self._refusal(task)
        if isinstance(chosen, tuple):
            return stop(*chosen)
        self._seen.add(task["task_id"])
        base["model_id"] = chosen
        entry, deadline = _Entry(task["task_id"]), deadline_in(task["timeout_ms"])
        either = AnyOf(entry.halt, deadline.signal, signal)
        work: asyncio.Task[Any] | None = None

        def why() -> str:
            return "halted" if entry.halt.cancelled else "cancelled" if signal is not None and signal.cancelled else "timeout"

        try:
            if self._full():
                self._queue.append(entry)
                await ended(entry.started, either)
                base["queued_ms"] = now_ms() - t0
                if entry in self._queue:
                    self._queue.remove(entry)
                    self._pump()
                    return stop(why())
            else:
                self._start(entry)
            t1 = now_ms()
            work = start(self._runtime.generate(model_id=chosen, prompt=prompt, max_tokens=task["max_output_tokens"], signal=either))
            work.add_done_callback(lambda _: self._finish(entry))
            await ended(work, either)
            base["run_ms"] = now_ms() - t1
            if either.cancelled:
                return stop(why())
        except asyncio.CancelledError:
            # The caller's own task was cancelled. The work behind it has to stop as well.
            entry.halt.cancel("cancelled")
            if entry in self._queue:
                self._queue.remove(entry)
            if work is None:
                self._finish(entry)
            raise
        finally:
            deadline.clear()
            either.close()
        if work.cancelled() or work.exception() is not None:
            return stop("runtime_error", "adapter_failed")
        out = work.result()
        if not isinstance(out, dict) or not isinstance(out.get("text"), str) or not is_int(out.get("tokens_in")) or not is_int(out.get("tokens_out")):
            return stop("runtime_error", "malformed_runtime_output")
        if out["tokens_out"] > task["max_output_tokens"]:
            return stop("output_limit_exceeded")
        return stop("completed", None, text=out["text"], tokens_in=out["tokens_in"], tokens_out=out["tokens_out"])

    def halt(self) -> None:
        self._halted = True
        for e in [*self._queue, *self._running.values()]:
            e.halt.cancel("halted")

    def snapshot(self) -> dict[str, Any]:
        return {"halted": self._halted, "running": len(self._running), "queued": len(self._queue)}

    async def idle(self) -> None:
        if self._running or self._queue:
            w = asyncio.get_running_loop().create_future()
            self._waiters.add(w)
            await w


def create_scheduler(
    *, registry: Sequence[dict[str, Any]], hardware: dict[str, Any] | None, runtime: Any, limits: dict[str, int], policy: Any = None
) -> Scheduler:
    """limits: {max_concurrent, max_queued}. policy belongs to the port and this scheduler has no use for it."""
    return Scheduler(registry, hardware, runtime, limits)


#: What the gateway needs.
PORTS = SimpleNamespace(commit=None, runtime=SimpleNamespace(create_runtime=create_runtime), routing=SimpleNamespace(create_scheduler=create_scheduler))
