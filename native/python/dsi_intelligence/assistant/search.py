"""Opt-in qualified local ranking for the offline assistant."""

from __future__ import annotations

import asyncio
import os
import stat
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass, field
from math import ceil
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from ..approvals.worker import open_sessions, read_private
from ..core.canonical import digest
from ..core.errors import DsiError, fail
from ..core.kit import has_exactly, is_digest, is_int
from ..core.strict import parse
from ..core.times import iso
from ..inference.errors import InferenceError
from ..inference.gateway import create_gateway
from ..inference.ports import PORTS
from ..inference.preflight import preflight
from ..inference.supervisor import create_supervisor
from ..inference.trials import machine
from ..inference.trials.trial import bindings
from ..model_registry.command import registry_from
from ..model_registry.retrieval import connect, index_digest, server_options
from ..retrieval.vectors import verified_index
from ..telemetry.command import switch_file
from ..telemetry.kill_switch import read_switch
from ..telemetry.ledger import Ledger, open_ledger
from ..telemetry.meter import create_meter
from .retrieval import _class_of

Json = dict[str, Any]
SCHEMA = "dsi.assistant-search.v1"
_FIELDS = ("schema", "catalogue", "places", "min-version", "registry_digest", "budget", "classification", "embed", "rerank")
_ARM = ("model", "profile", "role", "authority")
_AUTHORITY = ("program", "state", "anchor", "policy", "tools")
_CLASSES = ("public", "internal", "restricted")
_MAX_INDEX = 128 * 1024 * 1024


def _vectors(path: str) -> Mapping[str, Any]:
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as stream:
            attr = os.fstat(stream.fileno())
            if not stat.S_ISREG(attr.st_mode) or attr.st_uid != os.geteuid() or attr.st_mode & 0o077:
                fail("refused", "search_index_not_private")
            if attr.st_size > _MAX_INDEX:
                fail("refused", "search_index_too_large")
            raw = stream.read(_MAX_INDEX + 1)
    except OSError:
        fail("unavailable", "search_index_unavailable")
    if len(raw) > _MAX_INDEX:
        fail("refused", "search_index_too_large")
    return parse(raw)


@dataclass
class SearchPorts:
    """Optional document-only learned arms, and the settings that travel with them."""

    embedder: Any = None
    vectors: Mapping[str, Any] | None = None
    reranker: Any = None
    similarity: float | None = None
    unavailable: dict[str, str] = field(default_factory=dict)
    degraded: set[str] = field(default_factory=set)
    profiles: dict[str, str] = field(default_factory=dict)
    ledger: Ledger | None = None
    request: Json = field(default_factory=dict)

    def options(self) -> Json:
        return {"embedder": self.embedder, "vectors": {"documents": self.vectors} if self.vectors is not None else {}, "reranker": self.reranker}

    def settings(self) -> Json:
        out: Json = {"arms": ["exact", "lexical"], "learned_pools": ("documents",), "rerank_pools": ("documents",)}
        if self.embedder is not None:
            out["arms"].append("learned")
            if self.similarity is not None:
                out["min_similarity"] = self.similarity
        # The assistant keeps citation and support validation. Reranking only reorders.
        return out

    def receipt(self) -> Json:
        events = self.ledger.events() if self.ledger is not None else []
        reserved = {e["reservation_id"]: e["task_id"].rsplit(".", 1)[-1] for e in events if e["kind"] == "reserve"}
        settled = [e for e in events if e["kind"] == "settle" and e["reservation_id"] in reserved]
        operations = {
            kind: {
                "reserved": sum(k == kind for k in reserved.values()),
                "dispatched": sum(e["tokens_basis"] != "none" and reserved[e["reservation_id"]] == kind for e in settled),
                "tokens_charged": sum(e["tokens_charged"] for e in settled if reserved[e["reservation_id"]] == kind),
            }
            for kind in sorted(set(reserved.values()) | self.profiles.keys())
        }
        return {"schema": "dsi.assistant-search-receipt.v1", **self.request, "profiles": self.profiles,
                "vector_generation": self.vectors["generation"] if self.vectors is not None else None,
                "unavailable": self.unavailable, "degraded": sorted(self.degraded), "operations": operations}


def _config(file: str) -> Json:
    obj = parse(read_private(Path(file)))
    if not has_exactly(obj, _FIELDS) or obj["schema"] != SCHEMA or not is_digest(obj["registry_digest"]):
        fail("usage", "bad_search_config")
    if not all(isinstance(obj[k], str) and obj[k] for k in ("catalogue", "places", "min-version")) or obj["classification"] not in _CLASSES:
        fail("usage", "bad_search_config")
    budget = obj["budget"]
    if not has_exactly(budget, ["memory_bytes", "max_tokens", "max_wall_ms", "max_steps"]) or not all(is_int(budget[k], 1) for k in budget):
        fail("usage", "bad_search_budget")
    if not any(obj[k] is not None for k in ("embed", "rerank")):
        fail("usage", "search_model_required")
    for kind in ("embed", "rerank"):
        arm = obj[kind]
        if arm is not None and (
            not has_exactly(arm, [*_ARM, "vectors", "generation"] if kind == "embed" else _ARM)
            or not all(isinstance(v, str) and v for v in arm.values()) or not is_digest(arm["profile"])
            or (kind == "embed" and not is_digest(arm["generation"]))
        ):
            fail("usage", "bad_search_arm")
    return obj


def search_task(
    query: Mapping[str, Any], registry: str, profile: str, kind: str, *, classification: str, budget: Mapping[str, int], generation: str | None = None,
) -> str:
    """Bind the worker session to its question, candidate, scope, and limits."""
    return f"task.search.{digest([query, registry, profile, classification, budget, generation])}.{kind}"


def _qualification(registry: Any, model: Any, classification: str, clock: Callable[[], float]) -> None:
    at = iso(clock())
    approved, _ = registry.qualification(model, f"retrieval_{model.kind}", at)
    if approved is None or registry.run_refusals(model, at):
        fail("refused", "search_model_not_qualified")
    if _CLASSES.index(classification) > _CLASSES.index(approved["scope"]["max_classification"]):
        fail("refused", "search_scope_not_qualified")
    if model.profile["serving"]["context_tokens"] > approved["max_context_tokens"]:
        fail("refused", "search_context_not_qualified")


def _allows(passage: Mapping[str, Any], classification: str, kind: str) -> bool:
    grant = passage.get("grant") or {}
    return (
        passage.get("pool") == "documents" and not passage.get("injection_suspect")
        and _CLASSES.index(_class_of(passage.get("access_class"))) <= _CLASSES.index(classification)
        and (grant.get("rights") or {}).get("embedding" if kind == "embed" else "rag") is True
    )


async def _open_arm(
    kind: str, config: Json, query: Mapping[str, Any], folder: Path, stack: AsyncExitStack, *, env: Mapping[str, str],
    clock: Callable[[], float], meter: Any, room: int,
) -> tuple[Any, Any, Json, int]:
    arm, classification = config[kind], config["classification"]
    authority = parse(read_private(Path(arm["authority"])))
    if not isinstance(authority, dict) or not all(k in authority for k in _AUTHORITY):
        fail("usage", "bad_authority_file")
    options = {**config, **{k: authority[k] for k in _AUTHORITY}}
    registry = await asyncio.to_thread(registry_from, options)
    model = registry.find(arm["model"])
    if registry.digest != config["registry_digest"] or model.digest != arm["profile"] or model.kind != kind:
        fail("drift", "search_profile_changed")
    if model.runtime["dialect"] != "llama.cpp" or model.weights["format"] != "gguf" or model.adapter is not None:
        fail("refused", "search_runtime_unsupported")
    if model.profile["role"].replace("_", "-") != arm["role"]:
        fail("refused", "search_role_mismatch")
    sessions = open_sessions(arm["authority"])
    task = sessions.task_of(arm["role"])
    budget = config["budget"]
    expected = search_task(query, registry.digest, model.digest, kind, classification=classification, budget=budget, generation=arm.get("generation"))
    if task is None or task["task_id"] != expected or task["purpose"] != "answer":
        fail("refused", "search_session_mismatch")
    if read_switch(switch_file(env)) != "enabled":
        fail("refused", "kill_switch")
    if await asyncio.to_thread(registry.verify, model):
        fail("drift", "search_artifacts_changed")
    _qualification(registry, model, classification, clock)

    vectors = None
    if kind == "embed":
        raw = await asyncio.to_thread(_vectors, arm["vectors"])
        index = await asyncio.to_thread(verified_index, raw)
        if index.get("generation") != arm["generation"] or index.get("passage") != index_digest(model) or not (index.get("rights") or {}).get("exclusion"):
            fail("drift", "search_index_incompatible")
        vectors = raw

    serving = model.profile["serving"]
    free = machine.free_memory()
    if serving["memory_bytes"] > room or (free is not None and serving["memory_bytes"] > free):
        fail("refused", "search_memory_over_budget")
    weight = model.weights["files"][0]
    binary = next(f for f in model.runtime["files"] if f["path"] == model.runtime["program"])
    path = Path(registry.root_of(model.profile["runtime"]) or "", binary["path"])
    root = registry.root_of(model.profile["weights"]) or ""
    feature = "embeddings" if kind == "embed" else "reranking"
    target = {
        "dialect": "llama.cpp", "binary": str(path), "binary_sha256": binary["sha256"], "model_root": root, "model_file": weight["path"],
        "socket": str(folder / f"{kind}.sock"), "alias": model.id, "context_tokens": serving["context_tokens"],
        "parallel": serving["parallel"], "batch_tokens": serving["batch_tokens"], "startup_ms": budget["max_wall_ms"], "extra": server_options(model),
    }

    async def files_still_match(_: str) -> str:
        return model.digest if not registry.file_problems(model) else "0" * 64

    supervisor = create_supervisor(
        models=[{
            "model_id": model.id, "required_bytes": serving["memory_bytes"], "weights_sha256": model.digest,
            "max_output_tokens": serving.get("max_output_tokens") or 1, feature: True, "target": target,
        }],
        budget_bytes=room, max_restarts=0, hash=files_still_match, memory_of=lambda p: machine.group_memory(p.pid),
    )
    stack.push_async_callback(supervisor.close)
    lease = await supervisor.acquire(model.id)
    stack.push_async_callback(lease.release, forget=True)
    identity = await preflight(
        dialect="llama.cpp", endpoint=lease.endpoint, model_root=root, budget_bytes=room,
        expected={
            "model_id": model.id, "files": [weight], "runtime": model.runtime,
            "runtime_binary": {"path": str(path), "sha256": binary["sha256"]},
            "template_sha256": model.weights["template_sha256"], "context_tokens": serving["context_tokens"],
            "parallel": serving["parallel"], "required_bytes": serving["memory_bytes"],
        },
    )
    # Embedding and reranking send plain text. A chat template is irrelevant when the profile has none.
    unknown = set(identity["unknown"]) - ({"chat_template"} if model.weights["template_sha256"] is None else set())
    if identity["failed"] or unknown:
        fail("drift", "search_served_identity_changed")
    gateway = create_gateway(
        upstream=PORTS, providers=[lease.provider], models=[bindings(model)], registry=[],
        hardware={"memory_mb_available": ceil(budget["memory_bytes"] / 1e6)}, limits={"max_concurrent": 1, "max_queued": 0},
        broker=sessions, grant_poll_ms=1000, meter=meter, switch_file=switch_file(env),
        authorize_model=lambda provider, name: (provider, name) == (lease.provider.id, model.id),
    )
    stack.callback(gateway.close)

    def fresh() -> None:
        if read_switch(switch_file(env)) != "enabled":
            fail("refused", "kill_switch")
        if registry_from(options).digest != registry.digest:
            fail("drift", "search_registry_changed")
        _qualification(registry, model, classification, clock)

    async def checked() -> None:
        await asyncio.to_thread(fresh)

    timeout = max(1, budget["max_wall_ms"] // budget["max_steps"])

    class LimitedGateway:
        async def embed(self, task: Json, **given: Any) -> Any:
            await checked()
            return await gateway.embed(task, **given, timeout_ms=timeout)

        async def rerank(self, task: Json, **given: Any) -> Any:
            await checked()
            return await gateway.rerank(task, **given, timeout_ms=timeout)

    task_kind = f"retrieval_{kind}"
    port, limits = connect(
        registry, model, gateway=LimitedGateway(),
        task={**task, "task_id": task["task_id"].rsplit(".", 1)[0], "kind": task_kind, "risk": "low", "classification": classification},
        clock=clock, task_kind=task_kind,
    )
    port.check_standing = checked
    port.allows_passage = lambda p: _allows(p, classification, kind)
    return port, vectors, limits, serving["memory_bytes"]


@asynccontextmanager
async def open_search(
    file: str, query: Mapping[str, Any], *, classification: str, env: Mapping[str, str], clock: Callable[[], float],
) -> AsyncIterator[SearchPorts]:
    config = _config(file)
    if classification not in _CLASSES or _CLASSES.index(classification) > _CLASSES.index(config["classification"]):
        fail("refused", "search_question_outside_scope")
    budget = config["budget"]
    limits = {k: v for k, v in budget.items() if k != "memory_bytes"}
    ledger = open_ledger()
    ports = SearchPorts(ledger=ledger, request={"question_digest": digest(query), "registry": config["registry_digest"],
                                                "classification": config["classification"], "budget": budget})
    meter = create_meter(
        ledger=ledger, pools={"inference": {"memory_bytes": budget["memory_bytes"], "machine": "machine.local"}},
        task_budget=limits, run_budget=limits,
    )
    async with AsyncExitStack() as stack:
        stack.callback(ledger.close)
        folder = Path(stack.enter_context(TemporaryDirectory(prefix="dsi-search-")))
        room = budget["memory_bytes"]
        deadline = asyncio.get_running_loop().time() + budget["max_wall_ms"] / 1000
        for kind in ("embed", "rerank"):
            if config[kind] is None:
                continue
            async with AsyncExitStack() as arm_stack:
                try:
                    async with asyncio.timeout_at(deadline):
                        port, vectors, learned_limits, held = await _open_arm(
                            kind, config, query, folder, arm_stack, env=env, clock=clock, meter=meter, room=room,
                        )
                except TimeoutError:
                    ports.unavailable[kind] = "search_startup_timeout"
                    continue
                except (DsiError, InferenceError) as error:
                    ports.unavailable[kind] = error.code
                    continue
                stack.push_async_callback(arm_stack.pop_all().aclose)
            room -= held
            ports.profiles[kind] = port.model_digest
            if kind == "embed":
                ports.embedder, ports.vectors, ports.similarity = port, vectors, learned_limits.get("min_similarity")
            else:
                ports.reranker = port
        yield ports
