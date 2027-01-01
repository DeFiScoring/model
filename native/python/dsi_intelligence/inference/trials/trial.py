"""Runs one admitted model and the scripted control under the same load, and leaves no server behind.

    receipt = await run_trial(registry, model, settings, sessions=..., stop=token)

Every end gives a receipt: completed, failed, cancelled or blocked. blocked means that nothing was started. The order is fixed:
all checks that need no server, then the control, then the server, its identity, the loads, a cancellation, and the clean-up.
The clean-up runs after every end, and a server that is still there makes the trial fail.
"""

from __future__ import annotations

import asyncio
import shutil
import socket as net
import tempfile
import time
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field, replace
from math import ceil
from pathlib import Path
from typing import Any

from ...approvals.worker import Sessions, pin_of
from ...assistant.backend import read_only_broker
from ...core.cancel import CancelToken
from ...core.canonical import digest
from ...core.errors import DsiError
from ...core.times import iso
from ...model_registry.registry import Model, Registry, prompt_matches
from ...telemetry.economics import cost_report
from ...telemetry.kill_switch import read_switch
from ...telemetry.ledger import Ledger, open_ledger
from ...telemetry.meter import create_meter
from ..errors import InferenceError
from ..gateway import create_gateway
from ..ports import PORTS, AnyOf, deadline_in, ended, start
from ..preflight import preflight
from ..sidecar import start_sidecar
from ..supervisor import create_supervisor
from . import machine
from .load import CASES, LONG, PROMPTS_DIGEST, Client, control_provider
from .receipt import seal

Json = dict[str, Any]
#: Backends that this package can start. vLLM has no checked start arguments yet.
STARTABLE = ("llama.cpp", "mlx-lm")
_CONTROL_TASK = {"actor": {"id": "tool.trial-control", "role": "repository-analyst", "kind": "model"}, "purpose": "answer", "task_id": "task.trial.control"}
_SAMPLE_S, _CLEAN_S = 0.1, 30


@dataclass(frozen=True)
class Settings:
    #: What the operator gives the model server on this machine.
    budget_bytes: int
    repeats: int = 5
    startup_ms: int = 300_000
    request_ms: int = 120_000
    total_ms: int = 1_800_000
    #: A server that does not report its build or template can then be measured. Such a receipt can never support a qualification.
    allow_incomplete: bool = False
    role: str = "repository-analyst"
    #: The text of the prompt that the profile names.
    system: str | None = None
    switch_file: Path | None = None
    #: See telemetry.economics.cost_report. A missing rate stays unknown.
    rates: Mapping[str, Any] = field(default_factory=dict)


def bindings(m: Model) -> Json:
    """How the gateway sees this profile. Its digest is what the authority pins. The memory of the profile covers every slot."""
    s = m.profile["serving"]
    own = s.get("own_bytes_per_token") or 0  # a retrieval model keeps nothing between requests
    return {
        "model_id": m.id, "provider": f"local-{m.id}", "digest": m.digest, "synthetic": m.synthetic, "own_bytes_per_token": own,
        "shared_bytes": max(1, s["memory_bytes"] - own * s["context_tokens"] * s["parallel"]),
        "template_sha256": m.weights["template_sha256"], "tokenizer_sha256": m.weights["tokenizer_sha256"],
    }


def _gateway(
    binding: Json, serving: Json, provider: Any, broker: Any, ledger: Ledger, evidence_ref: str, settings: Settings | None,
    *, authorize_model: Callable[[str, str], Any] | None = None,
) -> Any:
    id, slots, room = binding["model_id"], serving["parallel"], 10**15
    budget = {"max_tokens": room, "max_wall_ms": room, "max_steps": 10**9}  # the authority and the total time limit a trial
    memory = max(serving["memory_bytes"], binding["shared_bytes"] + 1)
    meter = create_meter(ledger=ledger, pools={"inference": {"memory_bytes": memory, "machine": "machine.local"}}, task_budget=budget, run_budget=budget)
    entry = {
        "model_id": id, "digest": binding["digest"], "licence_qualified": True, "revoked": False, "risk_ceiling": "low", "memory_mb": ceil(memory / 1e6),
        "max_context_tokens": serving["context_tokens"], "capabilities": {"model_trial": {"qualified": True, "evidence_ref": evidence_ref}},
    }
    return create_gateway(
        upstream=PORTS, providers=[provider], models=[binding], registry=[entry], hardware={"memory_mb_available": ceil(memory / 1e6)},
        limits={"max_concurrent": slots, "max_queued": 2 * slots}, broker=broker, grant_poll_ms=1000, meter=meter,
        authorize_model=authorize_model if authorize_model is not None else lambda _p, m: m == id,
        switch_file=settings.switch_file if settings else None,
    )


def pin(m: Model) -> Json:
    """The entry for the tools file of the authority. It changes with every part of the profile."""

    class _Nobody:
        id, locality = f"local-{m.id}", "loopback"

    g = _gateway(bindings(m), m.profile["serving"], _Nobody(), None, open_ledger(), "none", None)
    try:
        return pin_of(g.tool)
    finally:
        g.close()


def refusals(registry: Registry, m: Model, settings: Settings, sessions: Sessions | None, at: str) -> list[str]:
    """Every reason not to start this model, from what is already on this machine. Call registry.verify(m) first."""
    s, free, out = m.profile["serving"], machine.free_memory(), registry.run_refusals(m, at)
    if m.kind != "chat":
        return [*out, "not_a_chat_model"]
    if m.runtime["dialect"] not in STARTABLE:
        out.append("runtime_cannot_be_started")
    if m.adapter is not None:
        out.append("adapter_cannot_be_loaded")
    if (m.weights["format"] == "gguf") != (m.runtime["dialect"] == "llama.cpp"):
        out.append("format_not_for_runtime")
    if m.weights["format"] == "gguf" and len(m.weights["files"]) > 1:
        out.append("split_gguf_trial_unverified")
    if s["memory_bytes"] < sum(f["size_bytes"] for f in m.weights["files"]):
        out.append("reservation_below_weight_size")
    if s["memory_bytes"] > settings.budget_bytes:
        out.append("memory_over_budget")
    if free is None:
        out.append("host_memory_unknown")
    elif s["memory_bytes"] > free:
        out.append("memory_not_free")
    if s["max_output_tokens"] < max(c["max_output_tokens"] for c in CASES):
        out.append("output_limit_too_small")
    if m.prompt is not None and (settings.system is None or not prompt_matches(m, settings.system)):
        out.append("prompt_text_missing" if settings.system is None else "prompt_text_differs")
    if m.prompt is None and settings.system is not None:
        out.append("prompt_not_in_profile")
    if sessions is None or sessions.task_of(settings.role) is None:
        out.append("session_missing")
    if settings.switch_file is not None and read_switch(settings.switch_file) != "enabled":
        out.append("kill_switch")
    return list(dict.fromkeys(out))


class _Server:
    """One model server under the supervisor, with everything that a trial has to clean up."""

    def __init__(
        self, registry: Registry, m: Model, settings: Settings, stop: CancelToken, abort: Callable[[str], object],
        *, before_start: Callable[[], Awaitable[None]] | None = None,
    ) -> None:
        self._before_start = before_start
        self._registry, self._m, self._settings, self._stop, self._abort = registry, m, settings, stop, abort
        self._folder = Path(tempfile.mkdtemp(prefix="dsi-"))  # only its owner can enter it, so nobody else reaches the socket
        self.server: Any = None
        self.lease: Any = None
        self.after_load: int | None = None
        self.peak: int | None = None
        self._watching: asyncio.Task[None] | None = None
        self._closing = False
        s = m.profile["serving"]
        self._supervisor = create_supervisor(
            models=[{
                "model_id": m.id, "required_bytes": s["memory_bytes"], "weights_sha256": m.digest, "max_output_tokens": s["max_output_tokens"],
                "target": self._target(),
            }],
            budget_bytes=settings.budget_bytes, max_restarts=0, start=self._start, hash=self._identity, memory_of=lambda x: machine.group_memory(x.pid),
        )

    def _target(self) -> Json:
        m, s = self._m, self._m.profile["serving"]
        program = next(f for f in m.runtime["files"] if f["path"] == m.runtime["program"])
        root = Path(self._registry.root_of(m.profile["weights"]) or "")
        # A server for safetensors reads the whole folder, which holds the listed files and nothing else.
        where = (root, m.weights["files"][0]["path"]) if m.weights["format"] == "gguf" else (root.parent, root.name)
        place: Json = {"socket": str(self._folder / "m.sock")}
        if m.runtime["dialect"] != "llama.cpp":
            with net.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                place = {"port": probe.getsockname()[1]}
        return {
            "dialect": m.runtime["dialect"], "binary": str(Path(self._registry.root_of(m.profile["runtime"]) or "", m.runtime["program"])),
            "binary_sha256": program["sha256"], "model_root": str(where[0]), "model_file": where[1], **place, "alias": m.id,
            "context_tokens": s["context_tokens"], "parallel": s["parallel"], "batch_tokens": s["batch_tokens"], "startup_ms": self._settings.startup_ms,
        }

    async def _identity(self, _: str) -> str:
        """Asked right before the start. The digest stands for every file of the profile, and not only for the weights."""
        return self._m.digest if not self._registry.file_problems(self._m) else "0" * 64

    async def _start(self, **target: Any) -> Any:
        if self._before_start is not None:
            await self._before_start()
        if self._stop.cancelled:
            raise InferenceError("cancelled")
        work = start(start_sidecar(**target))
        if not await ended(work, self._stop):
            work.cancel()
            await asyncio.wait({work})  # its group is gone after this
            raise InferenceError("cancelled")
        self.server = work.result()
        return self.server

    async def load(self) -> None:
        self.lease = await self._supervisor.acquire(self._m.id, signal=self._stop)
        self.after_load = self.peak = machine.group_memory(self.server.pid)
        self._watching = start(self._watch())
        self.server.exit.add_done_callback(lambda _: None if self._closing else self._abort("server_ended"))

    async def _watch(self) -> None:
        """The supervisor looks after the load and at the end. A trial also looks in between, because a cache grows with use."""
        most = self._m.profile["serving"]["memory_bytes"]
        while True:
            await asyncio.sleep(_SAMPLE_S)
            used = await asyncio.to_thread(machine.group_memory, self.server.pid)
            if used:
                self.peak = max(self.peak or 0, used)
                if used > most:
                    self._abort("reservation_exceeded")
                    return

    async def check(self) -> Json:
        m, s = self._m, self._m.profile["serving"]
        program = Path(self._registry.root_of(m.profile["runtime"]) or "", m.runtime["program"])
        return await preflight(
            dialect=m.runtime["dialect"], endpoint=self.lease.endpoint, model_root=self._registry.root_of(m.profile["weights"]) or "",
            budget_bytes=self._settings.budget_bytes, signal=self._stop,
            expected={
                "model_id": m.id, "files": m.weights["files"], "runtime": {"name": m.runtime["id"], "build": m.runtime["build"]},
                "runtime_binary": {"path": str(program), "sha256": next(f["sha256"] for f in m.runtime["files"] if f["path"] == m.runtime["program"])},
                "template_sha256": m.weights["template_sha256"], "context_tokens": s["context_tokens"], "parallel": s["parallel"],
                "required_bytes": s["memory_bytes"],
            },
        )

    async def clean(self) -> Json:
        """Ends the server at once. Its slots still hold the last prompts, and only the end of the process removes them."""
        self._closing = True
        if self._watching is not None:
            self._watching.cancel()

        async def end() -> None:
            if self.lease is not None:
                await self.lease.release(forget=True)
            await self._supervisor.close()

        work = start(end())
        await asyncio.wait({work}, timeout=_CLEAN_S)
        left = machine.group_memory(self.server.pid) if self.server is not None else 0
        shutil.rmtree(self._folder, ignore_errors=True)
        erased = work.done() and left == 0 and not self._folder.exists()
        return {"server_started": self.server is not None, "server_gone": left == 0, "prompts_erased": erased}


class _Trial:
    def __init__(
        self, registry: Registry, m: Model, settings: Settings, sessions: Sessions | None, stop: CancelToken, clock: Callable[[], float],
    ) -> None:
        self.registry, self.m, self.settings, self.sessions, self.operator = registry, m, settings, sessions, stop
        self.clock = clock
        self.reasons: list[str] = []
        self.arms: Json = {"control": None, "candidate": None}
        self.found: Json = {"identity": None, "preflight": None, "cold_load_ms": None, "after_load_bytes": None, "peak_bytes": None}
        self.cleanup: Json = {"server_started": False, "server_gone": True, "prompts_erased": True}
        self.cost: Json | None = None

    async def run(self) -> str:
        """The result. self holds the rest."""
        try:
            await asyncio.to_thread(self.registry.verify, self.m)
            self.reasons = refusals(self.registry, self.m, self.settings, self.sessions, iso(self.clock()))
        except DsiError as e:
            self.reasons = [e.code]
        if self.reasons:
            return "blocked"
        limit, broken = deadline_in(self.settings.total_ms), CancelToken()
        everything = AnyOf(self.operator, limit.signal, broken)

        def abort(why: str) -> None:
            self.reasons.append(why)
            broken.cancel(why)

        try:
            self.arms["control"] = await self._control(everything)
            if not everything.cancelled:
                admission, reasons = await asyncio.to_thread(self.registry.admission, self.m, iso(self.clock()))
                if reasons:
                    self.reasons.extend(reasons)
                    return "blocked"
                if not everything.cancelled:
                    await self._candidate(everything, abort, digest(admission))
        except DsiError as e:
            if not everything.cancelled:
                self.reasons.append(e.code)
        finally:
            limit.clear()
            everything.close()
        if limit.signal.cancelled:
            self.reasons.append("trial_timeout")
        if not self.cleanup["prompts_erased"]:
            self.reasons.append("server_not_ended")
        if self.operator.cancelled and self.cleanup["prompts_erased"]:
            self.reasons.append("cancelled_by_operator")
            return "cancelled"
        return "failed" if self.reasons else "completed"

    async def _control(self, stop: CancelToken) -> Json:
        serving = self.m.profile["serving"]
        binding = {**bindings(self.m), "model_id": "control", "provider": "control", "synthetic": True, "digest": PROMPTS_DIGEST}
        return await control_arm(serving, binding, self.settings, stop)

    async def _candidate(self, stop: CancelToken, abort: Callable[[str], object], admitted: str) -> None:
        async def authorize_start() -> None:
            _, reasons = await asyncio.to_thread(self.registry.admission, self.m, iso(self.clock()), statement_digest=admitted)
            if reasons:
                self.reasons.extend(reasons[:-1])
                raise DsiError("refused", reasons[-1])
            # The authority check can take time. Recheck the file stamps before the process starts.
            if self.registry.file_problems(self.m):
                raise InferenceError("backend_identity_mismatch")

        server = _Server(self.registry, self.m, self.settings, stop, abort, before_start=authorize_start)
        ledger, gateway = open_ledger(), None
        try:
            await server.load()
            self.found["cold_load_ms"] = round(server.server.cold_load_ms)
            checked = await server.check()
            self.found |= {"identity": checked["identity"], "preflight": [{k: c[k] for k in ("name", "state")} for c in checked["checks"]]}
            if checked["identity"] == "mismatch":
                raise InferenceError("backend_identity_mismatch")
            if checked["identity"] != "verified" and not self.settings.allow_incomplete:
                abort("identity_incomplete")
                return

            def failed(error: Json) -> None:
                # Without the authority there is no reason to ask again.
                if error["class"] == "policy" and not stop.cancelled:
                    abort("authority_refused")
                if error["code"] == "halted" and not stop.cancelled:
                    abort("kill_switch")

            async def allowed(provider: str, model_id: str) -> bool:
                if model_id != self.m.id or provider != binding["provider"]:
                    return False
                reasons = await asyncio.to_thread(self.registry.run_refusals, self.m, iso(self.clock()), statement_digest=admitted)
                if reasons and not stop.cancelled:
                    self.reasons.extend(reasons[:-1])
                    abort(reasons[-1])
                return not reasons and not stop.cancelled

            binding = bindings(self.m)
            gateway = _gateway(
                binding, self.m.profile["serving"], server.lease.provider, self.sessions, ledger, f"model-admission:{admitted}", self.settings,
                authorize_model=allowed,
            )
            self.arms["candidate"] = await _arm(
                gateway, self.sessions.task_of(self.settings.role), self.m.id, self.m.profile["serving"], self.settings, stop, failed, wait_ms=5000)
            if self.arms["candidate"]["loads"][0]["structured"]["valid"] == 0 and not stop.cancelled:
                abort("no_usable_answer")
        finally:
            if gateway is not None:
                gateway.close()
            cleaning = start(server.clean())
            try:
                await asyncio.shield(cleaning)
            finally:
                await asyncio.wait({cleaning})  # also when somebody cancels this task a second time
                self.cleanup = cleaning.result()
            self.found |= {"after_load_bytes": server.after_load, "peak_bytes": server.peak}
            report = cost_report(ledger.events(), dict(self.settings.rates))
            self.cost = {k: report[k] for k in ("currency", "total_micros", "accepted", "per_accepted_micros", "per_accepted_status", "missing")}
            ledger.close()


async def _arm(
    gateway: Any, task: Json, model_id: str, serving: Json, settings: Settings, stop: CancelToken, on_failure: Callable[[Json], object], *, wait_ms: float,
    long_gateway: Any = None,
) -> Json:
    """One request on the cold server, the load that fills every slot, twice that load, and one cancelled answer."""
    slots = serving["parallel"]

    def client(g: Any) -> Client:
        most = min(serving["max_output_tokens"], LONG["max_output_tokens"], serving["context_tokens"] // 2)
        return Client(g, task, model_id=model_id, system=settings.system, most=most, request_ms=settings.request_ms, on_failure=on_failure)

    c = client(gateway)
    first = await c.ask(CASES[0], stop)
    loads = [await c.load(n, settings.repeats, stop) for n in (slots, 2 * slots)]
    probe = None if stop.cancelled else await (c if long_gateway is None else client(long_gateway)).cancelled(stop, wait_ms)
    cold = {k: first[k] if first[k] is None or k == "code" else round(first[k], 2) for k in ("code", "total_ms", "ttft_ms")}
    return {"model_id": model_id, "cold_request": cold, "loads": loads, "cancellation": probe}


async def control_arm(serving: Json, binding: Json, settings: Settings, stop: CancelToken) -> Json:
    ledger, slow_ledger = open_ledger(), open_ledger()
    settings = replace(settings, switch_file=None, role="repository-analyst")  # the switch is for models, and no model runs here
    gateways = [
        _gateway(binding, serving, control_provider(serving, latency_ms=ms), read_only_broker, book, "scripted-control", settings)
        for ms, book in ((0, ledger), (60_000, slow_ledger))
    ]
    try:
        return await _arm(gateways[0], _CONTROL_TASK, "control", serving, settings, stop, lambda _: None, wait_ms=50, long_gateway=gateways[1])
    finally:
        for g in gateways:
            g.close()
        for book in (ledger, slow_ledger):
            book.close()


def _wall() -> float:
    return time.time() * 1000


async def run_trial(
    registry: Registry, m: Model, settings: Settings, *, sessions: Sessions | None, stop: CancelToken | None = None, clock: Callable[[], float] = _wall,
) -> Json:
    started, trial = iso(clock()), _Trial(registry, m, settings, sessions, stop or CancelToken(), clock)
    result = await trial.run()
    s = m.profile["serving"]
    return seal({
        "result": result, "reasons": sorted(set(trial.reasons)), "synthetic": m.synthetic, "identity": trial.found["identity"], "profile": m.digest,
        "parts": {k: v for k, v in m.identity().items() if k != "profile"}, "registry_digest": registry.digest,
        "runtime": {k: m.runtime[k] for k in ("dialect", "version", "build")}, "prompts_digest": PROMPTS_DIGEST,
        "plan": {
            "repeats": settings.repeats, "at_once": [s["parallel"], 2 * s["parallel"]], "request_ms": settings.request_ms, "total_ms": settings.total_ms,
            "startup_ms": settings.startup_ms, "budget_bytes": settings.budget_bytes,
        },
        "machine": machine.describe(), "preflight": trial.found["preflight"], "cold_load_ms": trial.found["cold_load_ms"],
        "memory": {
            "reserved_bytes": s["memory_bytes"], "after_load_bytes": trial.found["after_load_bytes"], "peak_bytes": trial.found["peak_bytes"],
            "basis": "resident memory of the process group",
        },
        "arms": trial.arms, "cost": trial.cost, "cleanup": trial.cleanup, "authority_refusals": sorted(set(sessions.refusals)) if sessions else [],
        "started_at": started, "finished_at": iso(clock()),
    })


#: A place for the control when no model is there: small, and with two slots.
CONTROL_SERVING = {"context_tokens": 4096, "parallel": 2, "max_output_tokens": 1024, "memory_bytes": 10**6, "own_bytes_per_token": 0}


async def run_control(settings: Settings, *, reasons: list[str], stop: CancelToken | None = None, clock: Callable[[], float] = _wall) -> Json:
    """The control alone. It says what the path around a model costs. As a trial it is blocked, because no model ran."""
    started = iso(clock())
    binding = {"model_id": "control", "provider": "control", "digest": PROMPTS_DIGEST, "synthetic": True, "shared_bytes": 1, "own_bytes_per_token": 0}
    control = await control_arm(CONTROL_SERVING, binding, settings, stop or CancelToken())
    return seal({
        "result": "blocked", "reasons": sorted(set(reasons)), "synthetic": True,
        **dict.fromkeys(("identity", "profile", "parts", "registry_digest", "runtime")),
        "prompts_digest": PROMPTS_DIGEST,
        "plan": {
            "repeats": settings.repeats, "at_once": [2, 4], "request_ms": settings.request_ms, "total_ms": settings.total_ms,
            "startup_ms": settings.startup_ms, "budget_bytes": settings.budget_bytes,
        },
        "machine": machine.describe(), "preflight": None, "cold_load_ms": None, "memory": None, "arms": {"control": control, "candidate": None}, "cost": None,
        "cleanup": {"server_started": False, "server_gone": True, "prompts_erased": True}, "authority_refusals": [], "started_at": started,
        "finished_at": iso(clock()),
    })
