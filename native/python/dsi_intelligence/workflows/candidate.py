"""One registered, locally supervised model for a specialist workflow."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Callable
from dataclasses import replace
from math import ceil, floor, inf
from pathlib import Path
from typing import Any

from ..approvals.worker import Sessions, read_private
from ..core.cancel import CancelToken
from ..core.canonical import digest
from ..core.errors import fail
from ..core.kit import has_exactly, is_digest, is_int
from ..core.strict import parse
from ..core.times import iso
from ..inference.errors import InferenceError
from ..inference.gateway import create_gateway, estimate_context
from ..inference.ports import PORTS
from ..inference.trials import machine
from ..inference.trials.trial import Settings, _Server, bindings
from ..model_registry.command import registry_from
from ..model_registry.registry import Model, Registry, prompt_matches
from ..specialists.profiles.catalog import profile
from ..telemetry.kill_switch import read_switch
from ..telemetry.ledger import Ledger, open_ledger
from ..telemetry.meter import create_meter

Json = dict[str, Any]
SCHEMA = "dsi.workflow-registry-backend.v1"
_FIELDS = ("schema", "catalogue", "places", "min-version", "registry_digest", "model_id", "profile_digest", "system", "budget_bytes")
_AUTHORITY = ("program", "state", "anchor", "policy", "tools")
_START_ATTEMPTS = 2


class Candidate:
    """The registry authorizes eligibility and a worker session authorizes each inference."""

    def __init__(
        self, registry: Registry, config: Json, specialist: Json, sessions: Sessions, *, switch: Path, clock: Callable[[], float], deadline_ms: int,
        workflow_request: str, reopen: Callable[[], Registry] | None = None,
    ) -> None:
        self.registry, self.config, self.specialist, self.sessions = registry, config, specialist, sessions
        self.switch, self.clock = switch, clock
        self._reopen = reopen
        self.task_id = f"task.workflow.{workflow_request}"
        self.settings = Settings(budget_bytes=config["budget_bytes"], startup_ms=deadline_ms, request_ms=deadline_ms, switch_file=switch)
        self.task_kind = specialist["id"].replace("-", "_")
        self.pin = {
            "registry": config["registry_digest"], "profile": config["profile_digest"], "model_id": config["model_id"],
            "task": self.task_kind, "workflow_request": workflow_request,
        }
        self._attempt = 0
        self._used: tuple[Json, Json] | None = None

    def _model(self) -> Model:
        m = self.registry.find(self.pin["model_id"])
        if self.registry.digest != self.pin["registry"] or m.digest != self.pin["profile"]:
            fail("drift", "candidate_identity_mismatch")
        identity = m.profile.get("specialist")
        # The registry stores a numeric revision. The digest covers the complete semantic version and profile.
        if not isinstance(identity, dict) or any(identity[k] != self.specialist[k] for k in ("id", "digest")):
            fail("refused", "candidate_specialist_mismatch")
        if m.profile["role"] != self.specialist["role"].replace("-", "_") or self.task_kind not in m.profile["tasks"]:
            fail("refused", "candidate_specialist_mismatch")
        if m.kind != "chat" or m.adapter is not None:
            fail("refused", "candidate_runtime_not_supported")
        if m.runtime["dialect"] != "llama.cpp" or m.weights["format"] != "gguf" or len(m.weights["files"]) != 1:
            fail("refused", "candidate_runtime_not_verified")
        text = self.config["system"]
        if (m.prompt is None and text is not None) or (m.prompt is not None and (text is None or not prompt_matches(m, text))):
            fail("drift", "candidate_prompt_mismatch")
        return m

    def _standing(self, m: Model) -> tuple[Json, Json]:
        at = iso(self.clock())
        if self._reopen is not None and self._reopen().digest != self.pin["registry"]:
            fail("drift", "candidate_registry_changed")
        if self.registry.file_problems(m):
            fail("drift", "candidate_artifacts_changed")
        if why := self.registry.run_refusals(m, at):
            fail("refused", why[0])
        admitted, reasons = self.registry.admission(m, at)
        if admitted is None:
            fail("refused", reasons[0])
        if read_switch(self.switch) != "enabled":
            fail("refused", "kill_switch")
        qualified, _ = self.registry.qualification(m, self.task_kind, at)
        if qualified is None:
            fail("refused", "candidate_not_qualified")
        standing = (admitted, qualified)
        if self._used is not None and standing != self._used:
            fail("drift", "candidate_approval_changed")
        return standing

    def confirm(self) -> None:
        if self._used is not None:
            self._standing(self._model())

    def _runtime_ready(self, m: Model) -> None:
        reserved = m.profile["serving"]["memory_bytes"]
        if reserved > self.config["budget_bytes"]:
            fail("refused", "candidate_over_budget")
        if reserved < m.weights["files"][0]["size_bytes"]:
            fail("refused", "candidate_reservation_below_weight_size")
        if self.registry.verify(m):
            fail("drift", "candidate_artifacts_changed")
        program = Path(self.registry.root_of(m.profile["runtime"]) or "", m.runtime["program"])
        if not os.access(program, os.X_OK):
            fail("refused", "candidate_runtime_not_executable")
        free = machine.free_memory()
        if free is None:
            fail("refused", "candidate_host_memory_unknown")
        if reserved > free:
            fail("refused", "candidate_memory_not_free")

    def _require_standing(self, m: Model, standing: tuple[Json, Json]) -> None:
        if self._standing(m) != standing:
            fail("drift", "candidate_approval_changed")

    def _gateway(self, m: Model, standing: tuple[Json, Json], provider: Any, history: Ledger) -> Any:
        _, qualified = standing
        serving, binding = m.profile["serving"], bindings(m)
        tokens = min(qualified["max_context_tokens"], serving["context_tokens"])
        memory = self.config["budget_bytes"]
        budget = {"max_tokens": 2 * tokens, "max_wall_ms": 2 * self.settings.request_ms, "max_steps": 2}
        meter = create_meter(ledger=history, pools={"inference": {"memory_bytes": memory, "machine": "machine.local"}}, task_budget=budget, run_budget=budget)
        entry = {
            "model_id": m.id, "digest": m.digest, "licence_qualified": True, "revoked": False, "risk_ceiling": "low",
            "max_context_tokens": tokens, "memory_mb": ceil(serving["memory_bytes"] / 1e6),
            "capabilities": {self.task_kind: {"qualified": True, "evidence_ref": f"model-qualification:{digest(qualified)}"}},
        }
        async def allowed(provider_id: str, model_id: str) -> bool:
            if (provider_id, model_id) != (binding["provider"], m.id):
                return False
            await asyncio.to_thread(self._require_standing, m, standing)
            return True

        return create_gateway(
            upstream=PORTS, providers=[provider], models=[binding], registry=[entry], hardware={"memory_mb_available": ceil(memory / 1e6)},
            limits={"max_concurrent": 1, "max_queued": 0}, broker=self.sessions, grant_poll_ms=1000, meter=meter,
            authorize_model=allowed,
            switch_file=self.switch,
        )

    async def infer(
        self, *, messages: list[Json], schema: Json, role: str, classification: str, signal: CancelToken | None = None,
        max_tokens: float = inf, max_ms: float = inf, max_output_tokens: float = inf,
    ) -> Json:
        if role not in (self.specialist["role"], self.specialist["answers_as"]) or classification != "public":
            fail("refused", "candidate_scope_denied")
        task = self.sessions.task_of(self.specialist["role"])
        if task is None:
            fail("refused", "candidate_session_missing")
        if task["task_id"] != self.task_id or task["purpose"] != "answer":
            fail("refused", "candidate_session_mismatch")
        loop = asyncio.get_running_loop()
        deadline = loop.time() + min(max_ms, self.settings.request_ms) / 1000

        def remaining() -> int:
            ms = floor((deadline - loop.time()) * 1000)
            if ms < 1:
                raise InferenceError("timeout")
            return ms

        m = self._model()
        prompt, serving = self.config["system"], m.profile["serving"]
        sent = messages if prompt is None else [{"role": "system", "content": prompt}, *messages]
        standing = None
        try:
            async with asyncio.timeout_at(deadline):
                for started in range(1, _START_ATTEMPTS + 1):
                    remaining()
                    if signal is not None and signal.cancelled:
                        fail("failed", "candidate_cancelled")
                    await asyncio.to_thread(self._runtime_ready, m)
                    if standing is None:
                        standing = await asyncio.to_thread(self._standing, m)
                    else:
                        await asyncio.to_thread(self._require_standing, m, standing)
                    context = min(standing[1]["max_context_tokens"], serving["context_tokens"], max_tokens)
                    output = int(min(serving["max_output_tokens"], max_output_tokens, context - estimate_context(sent)))
                    if output < 1:
                        fail("refused", "candidate_context_exceeded")
                    reply = await self._invoke(
                        m, standing, task, sent, schema, classification, context=int(context), output=output,
                        remaining=remaining, signal=signal, startup_attempt=started,
                    )
                    if reply is not None:
                        return reply
        except TimeoutError:
            raise InferenceError("timeout") from None
        raise AssertionError("startup retry did not terminate")

    async def _invoke(
        self, m: Model, standing: tuple[Json, Json], task: Json, messages: list[Json], schema: Json, classification: str, *,
        context: int, output: int, remaining: Callable[[], int], signal: CancelToken | None, startup_attempt: int,
    ) -> Json | None:
        settings = replace(self.settings, startup_ms=remaining(), context_tokens=context, cpu_only=True)
        stop = CancelToken(signal)
        server = _Server(self.registry, m, settings, stop, stop.cancel)
        history, gateway = open_ledger(), None
        try:
            self._live(stop)
            try:
                await server.load()
            except InferenceError as error:
                self._live(stop)
                if (startup_attempt < _START_ATTEMPTS and error.code == "backend_unavailable"
                        and error.detail == "exited during startup"):
                    return None
                raise
            self._live(stop)
            if not server.after_load:
                fail("refused", "candidate_runtime_memory_unknown")
            checked = await server.check()
            self._live(stop)
            if checked["identity"] != "verified":
                fail("drift", "backend_identity_mismatch" if checked["identity"] == "mismatch" else "backend_identity_incomplete")
            await asyncio.to_thread(self._require_standing, m, standing)
            gateway = self._gateway(m, standing, server.lease.provider, history)
            attempt, self._attempt = self._attempt, self._attempt + 1
            reply = await gateway.submit(
                {**task, "attempt": attempt, "kind": self.task_kind, "risk": "low", "classification": classification,
                 "model_id": m.id, "model_digest": m.digest},
                {"messages": messages, "schema": schema, "max_output_tokens": output, "timeout_ms": remaining(), "temperature": 0},
                signal=stop,
            )
            self._live(stop)
            if reply.get("tool_proposals"):
                fail("refused", "candidate_unexpected_tool_call")
            if reply["ok"] or reply["error"]["code"] == "model_not_approved":
                await asyncio.to_thread(self._require_standing, m, standing)
            if reply["ok"]:
                if reply["run"]["model_digest"] != m.digest or reply["run"]["served_model"] != m.id:
                    fail("drift", "candidate_identity_mismatch")
                if reply["tokens_in"] + output > context:
                    fail("refused", "candidate_context_exceeded")
                self._used = standing
                admitted, qualified = standing
                reply["run"]["workflow_candidate"] = {
                    **self.pin, "parts": m.identity(), "admission": digest(admitted), "qualification": digest(qualified),
                    "runtime": {k: m.runtime[k] for k in ("id", "dialect", "build", "version")},
                    "tokenizer": m.weights["tokenizer_sha256"], "template": m.weights["template_sha256"], "quantization": m.weights["quantization"],
                    "prompt": digest(messages), "context_tokens": context, "input": digest([messages, schema, output, classification]),
                    "startup_attempts": startup_attempt,
                }
            return reply
        finally:
            if gateway is not None:
                gateway.close()
            cleaning = asyncio.create_task(server.clean())
            try:
                await asyncio.shield(cleaning)
            finally:
                await asyncio.wait({cleaning})
                stop.close()
                history.close()
            if not cleaning.result()["prompts_erased"]:
                fail("failed", "candidate_server_not_ended")

    @staticmethod
    def _live(stop: CancelToken) -> None:
        if stop.reason == "reservation_exceeded":
            fail("refused", "candidate_memory_reservation_exceeded")
        if stop.reason == "server_ended":
            raise InferenceError("backend_unavailable")
        if stop.cancelled:
            fail("failed", "candidate_cancelled")


def open_candidate(
    config: Json, request: Json, authority: str, sessions: Sessions, *, switch: Path, clock: Callable[[], float],
) -> Candidate:
    if (
        not has_exactly(config, _FIELDS)
        or not all(isinstance(config[k], str) and config[k] for k in ("catalogue", "places", "min-version", "model_id"))
        or not all(is_digest(config[k]) for k in ("registry_digest", "profile_digest"))
        or not is_int(config["budget_bytes"], 1)
        or (config["system"] is not None and not isinstance(config["system"], str))
    ):
        fail("usage", "bad_registry_backend")
    places = parse(read_private(Path(authority)))
    options = {**config, **{k: places[k] for k in _AUTHORITY}}

    def reopen() -> Registry:
        return registry_from(options)

    return Candidate(reopen(), config, profile(request["specialist"]), sessions,
                     switch=switch, clock=clock, deadline_ms=request["limits"]["answer_ms"], workflow_request=digest(request), reopen=reopen)
