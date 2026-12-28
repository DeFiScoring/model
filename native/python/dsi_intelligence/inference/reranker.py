"""Gives the retriever a reranker backed by the gateway."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ..core.cancel import CancelToken
from ..core.errors import fail
from ..core.kit import is_digest


class Reranker:
    """Use create_reranker()."""

    def __init__(self, gateway: Any, task: dict[str, Any] | None, model_id: str, version: str, model_digest: str) -> None:
        if not is_digest(model_digest):
            fail("usage", "reranker_digest_required")
        self.name, self.version, self.model_digest = model_id, version, model_digest
        self._gateway, self._task, self._attempt = gateway, task or {}, 0

    async def score(self, query: str, texts: Sequence[str], *, signal: CancelToken | None = None) -> list[float]:
        """One number for each text, in their order, or an error. It never falls back to another model."""
        attempt, self._attempt = self._attempt, self._attempt + 1
        task = {**self._task, "attempt": attempt, "model_id": self.name, "model_digest": self.model_digest}
        r = await self._gateway.rerank(task, model_id=self.name, query=query, texts=texts, signal=signal)
        if not r["ok"]:
            fail("unavailable", r["error"]["code"])
        return r["scores"]


def create_reranker(*, gateway: Any, task: dict[str, Any] | None = None, model_id: str, version: str, model_digest: str) -> Reranker:
    """`task` needs a task_id of its own. The embedder counts its attempts too, and the ledger refuses the same attempt twice."""
    return Reranker(gateway, task, model_id, version, model_digest)
