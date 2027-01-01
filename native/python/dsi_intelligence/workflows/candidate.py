"""One registered, locally supervised model for a specialist workflow."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Callable, Sequence
from math import ceil, floor, inf
from pathlib import Path
from typing import Any

from ..approvals.worker import Sessions, read_private
from ..core.cancel import CancelToken
from ..core.canonical import canonical, digest
from ..core.contracts import assert_contract
from ..core.errors import fail
from ..core.kit import has_exactly, is_digest, is_int
from ..core.strict import parse
from ..core.times import iso
from ..inference.gateway import create_gateway, estimate_context
from ..inference.grants import OPERATION, request_grant
from ..inference.ports import PORTS
from ..inference.trials.trial import STARTABLE, Settings, _Server, bindings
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
        self._used: Json | None = None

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
        if m.kind != "chat" or m.runtime["dialect"] not in STARTABLE or m.adapter is not None:
            fail("refused", "candidate_runtime_not_supported")
        if (m.weights["format"] == "gguf") != (m.runtime["dialect"] == "llama.cpp"):
            fail("refused", "candidate_runtime_not_supported")
        text = self.config["system"]
        if (m.prompt is None and text is not None) or (m.prompt is not None and (text is None or not prompt_matches(m, text))):
            fail("drift", "candidate_prompt_mismatch")
        return m

    def _standing(self, m: Model) -> Json:
        at = iso(self.clock())
        if self._reopen is not None and self._reopen().digest != self.pin["registry"]:
            fail("drift", "candidate_registry_changed")
        if self.registry.file_problems(m):
            fail("drift", "candidate_artifacts_changed")
        if why := self.registry.run_refusals(m, at):
            fail("refused", why[0])
        if read_switch(self.switch) != "enabled":
            fail("refused", "kill_switch")
        qualified, _ = self.registry.qualification(m, self.task_kind, at)
        if qualified is None:
            fail("refused", "candidate_not_qualified")
        if self._used is not None and digest(qualified) != digest(self._used):
            fail("drift", "candidate_qualification_changed")
        return qualified

    async def confirm(self, replies: Sequence[Json]) -> None:
        if self._used is not None:
            model = self._model()
            await asyncio.to_thread(self._standing, model)
            await self._require_worker(
                model, self._task(), phase="output", content_digest=digest(replies),
                length=len(canonical(replies).encode()), code="candidate_authority_denied",
            )

    def _task(self) -> Json:
        task = self.sessions.task_of(self.specialist["role"])
        if task is None:
            fail("refused", "candidate_session_missing")
        # The worker authority checks the role's purpose against its current policy.
        if task["task_id"] != self.task_id:
            fail("refused", "candidate_session_mismatch")
        return task

    def _receipt_identity(self, m: Model, qualified: Json) -> Json:
        return {
            **self.pin, "parts": m.identity(), "qualification": digest(qualified),
            "runtime": {k: m.runtime[k] for k in ("id", "dialect", "build", "version")},
            "tokenizer": m.weights["tokenizer_sha256"], "template": m.weights["template_sha256"], "quantization": m.weights["quantization"],
        }

    async def _require_worker(self, model: Model, task: Json, *, phase: str, content_digest: str, length: int, code: str) -> None:
        # The worker authority uses wall time independently of the workflow tape.
        def clock() -> int:
            return time.time_ns() // 1_000_000

        at = clock()
        permission = assert_contract("permission", {
            "schema": "dsi.permission.v1", "id": f"permission.workflow.{uuid.uuid4()}", **task,
            "operation": OPERATION["operation"],
            "tool": {"name": OPERATION["tool"], "version": "1", "digest": digest([bindings(model)])},
            "inputs": [{"digest": digest([phase, self.pin, content_digest]), "classification": "public", "bytes": length}],
            "paths": [], "host": OPERATION["host"], "max_bytes": length,
            "budget": {"max_steps": 1, "max_wall_ms": 4000, "max_tokens": 0, "max_files": 0, "max_changed_lines": 0},
            "approval_digest": None, "requested_at": iso(at), "expires_at": iso(at + 5000),
        })
        error, grant = await request_grant(self.sessions, permission, clock=clock)
        if error is not None or grant is None:
            fail("refused", code)
        try:
            denied = await grant.start()
        finally:
            settled = await grant.settle()
        if denied is not None or not settled:
            fail("refused", code)

    async def authorize_replay(self, pin: Json, *, record_digest: str, record_bytes: int) -> None:
        """Check standing and a live worker grant for the exact saved record without starting a server."""
        if pin != self.pin:
            fail("drift", "candidate_identity_mismatch")
        task, model = self._task(), self._model()
        if self._used is None and await asyncio.to_thread(self.registry.verify, model):
            fail("drift", "candidate_artifacts_changed")
        self._used = await asyncio.to_thread(self._standing, model)
        await self._require_worker(
            model, task, phase="replay", content_digest=record_digest, length=record_bytes, code="candidate_replay_authority_denied",
        )

    def check_replay_receipt(self, recorded: Json) -> None:
        if self._used is None or any(k not in recorded or digest(recorded[k]) != digest(v)
                                    for k, v in self._receipt_identity(self._model(), self._used).items()):
            fail("drift", "model_receipt_identity_changed")

    def _gateway(self, m: Model, qualified: Json, provider: Any, history: Ledger) -> Any:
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
        return create_gateway(
            upstream=PORTS, providers=[provider], models=[binding], registry=[entry], hardware={"memory_mb_available": ceil(memory / 1e6)},
            limits={"max_concurrent": 1, "max_queued": 0}, broker=self.sessions, grant_poll_ms=1000, meter=meter,
            authorize_model=lambda provider_id, model_id: (provider_id, model_id) == (binding["provider"], m.id),
            switch_file=self.switch,
        )

    async def infer(
        self, *, messages: list[Json], schema: Json, role: str, classification: str, signal: CancelToken | None = None,
        max_tokens: float = inf, max_ms: float = inf, max_output_tokens: float = inf,
    ) -> Json:
        if role not in (self.specialist["role"], self.specialist["answers_as"]) or classification != "public":
            fail("refused", "candidate_scope_denied")
        task, m = self._task(), self._model()
        if m.profile["serving"]["memory_bytes"] > self.config["budget_bytes"]:
            fail("refused", "candidate_over_budget")
        if await asyncio.to_thread(self.registry.verify, m):
            fail("drift", "candidate_artifacts_changed")
        qualified = self._standing(m)
        serving, prompt = m.profile["serving"], self.config["system"]
        if prompt is not None:
            messages = [{"role": "system", "content": prompt}, *messages]
        context = min(qualified["max_context_tokens"], serving["context_tokens"], max_tokens)
        output = int(min(serving["max_output_tokens"], max_output_tokens, context - estimate_context(messages)))
        if output < 1:
            fail("refused", "candidate_context_exceeded")
        content = [messages, schema, output, classification]
        await self._require_worker(
            m, task, phase="start", content_digest=digest(content), length=len(canonical(content).encode()), code="candidate_authority_denied",
        )
        stop = CancelToken(signal)
        server = _Server(self.registry, m, self.settings, stop, stop.cancel)
        history, gateway = open_ledger(), None
        try:
            if stop.cancelled:
                fail("failed", "candidate_cancelled")
            await server.load()
            checked = await server.check()
            if checked["identity"] != "verified":
                fail("drift", "backend_identity_mismatch" if checked["identity"] == "mismatch" else "backend_identity_incomplete")
            if self._standing(m) != qualified:
                fail("drift", "candidate_qualification_changed")
            gateway = self._gateway(m, qualified, server.lease.provider, history)
            attempt, self._attempt = self._attempt, self._attempt + 1
            reply = await gateway.submit(
                {**task, "attempt": attempt, "kind": self.task_kind, "risk": "low", "classification": classification,
                 "model_id": m.id, "model_digest": m.digest},
                {"messages": messages, "schema": schema, "max_output_tokens": output,
                 "timeout_ms": max(1, floor(min(max_ms, self.settings.request_ms))), "temperature": 0},
                signal=stop,
            )
            if reply["ok"]:
                if stop.cancelled:
                    fail("failed", "candidate_server_ended" if stop.reason == "server_ended" else "candidate_cancelled")
                if reply["run"]["model_digest"] != m.digest or self._standing(m) != qualified:
                    fail("drift", "candidate_identity_mismatch")
                self._used = qualified
                reply["run"]["workflow_candidate"] = {
                    **self._receipt_identity(m, qualified),
                    "prompt": digest(messages), "context_tokens": int(context), "input": digest(content),
                }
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
        exit_info = server.server.exited() if server.server is not None else None
        if stop.reason == "server_ended" or (not reply["ok"] and exit_info is not None and exit_info["code"] not in (0, None)):
            fail("failed", "candidate_server_ended")
        return reply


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
