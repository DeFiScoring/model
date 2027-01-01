"""Gives retrieval/ what the registry knows about an embedder, a reranker or a model that compares a claim with a passage.

It starts nothing and scores nothing. A port asks the registry again before every call, so an end or a changed file counts at once.
retrieval/ compares the pin with that of its index, and leaves the model out when they differ.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from typing import Any

from ..core.canonical import digest
from ..core.errors import fail
from ..core.times import iso
from ..inference.embedder import create_embedder
from ..inference.reranker import create_reranker
from .documents import Json, scope_covers
from .registry import Model, Registry


def pin(m: Model) -> Json:
    """What an index and a result have to name. model_digest is that of the whole profile, so a changed prefix, pooling or
    threshold is another model too."""
    if m.kind == "chat":
        fail("usage", "not_a_retrieval_model")
    out = {"name": m.id, "version": str(m.profile["revision"]), "model_digest": m.digest}
    return {**out, "dim": m.profile["retrieval"]["dimension"]} if m.kind == "embed" else out


def index_digest(m: Model) -> str:
    """The digest of everything that can change the vector of a passage. The query prefix, the threshold and the memory cannot, so
    an index stays usable when only they change. A cache of results needs the pin instead."""
    if m.kind != "embed":
        fail("usage", "not_an_embedder")
    p, r = m.profile, m.profile["retrieval"]
    return digest({
        "schema": "dsi.passage-vectors.v1", **{k: p[k] for k in ("weights", "adapter", "runtime")}, **{k: r[k] for k in ("dimension", "text_form", "pooling")},
        "max_input_tokens": p["serving"]["context_tokens"], "over_limit": p["serving"]["over_limit"],
    })


def settings(m: Model) -> Json:
    """How the model has to be used: its text form and prefix, or its labels and input order, its limits, and its threshold or null."""
    if m.kind == "chat":
        fail("usage", "not_a_retrieval_model")
    return {**m.profile["retrieval"], "max_input_tokens": m.profile["serving"]["context_tokens"], "over_limit": m.profile["serving"]["over_limit"]}


def server_options(m: Model) -> list[str]:
    """What llama-server needs for this kind of model, for `extra` of the sidecar. An input over the batch size is an error there."""
    if m.runtime["dialect"] != "llama.cpp" or m.kind not in ("embed", "rerank"):
        fail("unavailable", "runtime_cannot_be_started")
    batch = f"--ubatch-size={m.profile['serving']['batch_tokens']}"
    return ["--reranking", batch] if m.kind == "rerank" else ["--embeddings", f"--pooling={m.profile['retrieval']['pooling']}", batch]


class _Asked:
    """The gateway, but only while the registry says yes to this model."""

    def __init__(self, gateway: Any, refusals: Callable[[], list[str]]) -> None:
        self._gateway, self._refusals = gateway, refusals

    async def _ask(self) -> None:
        # It reads files and may ask the authority, so it stays off the loop.
        if why := await asyncio.to_thread(self._refusals):
            fail("refused", "model_not_allowed", why[0])

    async def embed(self, task: Json, **call: Any) -> Json:
        await self._ask()
        return await self._gateway.embed(task, **call)

    async def rerank(self, task: Json, **call: Any) -> Json:
        await self._ask()
        return await self._gateway.rerank(task, **call)


def connect(registry: Registry, m: Model, *, gateway: Any, task: Json, clock: Callable[[], float], task_kind: str | None = None) -> tuple[Any, Json]:
    """(port, settings) for create_retriever(): an embedder or a reranker, and the threshold that a person qualified.

    task_kind: what the model is qualified for. None is for local trials only: an admission is then enough, and no threshold is given.
    clock: milliseconds since 1970. Call registry.verify(m) first.
    """
    if m.kind not in ("embed", "rerank"):
        fail("usage", "no_port_for_this_kind")

    def refusals() -> list[str]:
        at = iso(clock())
        if task_kind is None:
            return registry.run_refusals(m, at)
        if task.get("kind") != task_kind:
            return ["qualification_task"]
        statement, reasons = registry.qualification(m, task_kind, at)
        return ["qualification_scope"] if statement and not scope_covers(statement["scope"], task) else reasons

    if why := refusals():
        fail("refused", "model_not_allowed", why[0])
    # Both ports of one search count their attempts from 0, so each gets a task of its own.
    own = {**task, "task_id": f"{task['task_id']}.{m.kind}", "model_id": m.id, "model_digest": m.digest}
    p, asked = pin(m), _Asked(gateway, refusals)
    limits = {} if task_kind is None else {k: v for k, v in m.profile["retrieval"]["threshold"].items() if k in ("min_similarity", "min_rerank")}
    names = {"model_id": p["name"], "version": p["version"], "model_digest": p["model_digest"]}
    how = settings(m)
    if m.kind == "rerank":
        port = create_reranker(gateway=asked, task=own, **names)
    else:
        port = create_embedder(gateway=asked, task=own, **names, dim=p["dim"], query_prefix=how["query_prefix"])
    port.retrieval_profile = {"pin": p, "settings": how, "task_kind": task_kind, "index_digest": index_digest(m) if m.kind == "embed" else None}
    port.check_standing = asked._ask
    return port, limits
