"""Gives the retrieval index an embedder backed by the gateway."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from ..core.cancel import CancelToken
from ..core.errors import fail
from ..core.kit import is_digest


class Embedder:
    """Use create_embedder()."""

    learned = True

    def __init__(
        self, gateway: Any, task: dict[str, Any] | None, model_id: str, version: str | None, model_digest: str | None, dim: int | None, query_prefix: str,
    ) -> None:
        if not is_digest(model_digest):
            fail("usage", "embedder_digest_required")
        self.name, self.version, self.model_digest, self.dim, self.query_prefix = model_id, version, model_digest, dim, query_prefix
        self._gateway, self._task, self._attempt = gateway, task or {}, 0

    async def embed(self, texts: Sequence[str], *, signal: CancelToken | None = None) -> list[Any]:
        """One array of doubles per text, or an error. It never falls back to another embedder."""
        attempt, self._attempt = self._attempt, self._attempt + 1
        task = {**self._task, "attempt": attempt, "model_id": self.name, "model_digest": self.model_digest}
        r = await self._gateway.embed(task, model_id=self.name, texts=texts, signal=signal)
        if not r["ok"]:
            fail("unavailable", r["error"]["code"])
        if r["dim"] != self.dim:
            fail("drift", "embedding_dimension_changed")
        return r["vectors"]


def create_embedder(
    *, gateway: Any, task: dict[str, Any] | None = None, model_id: str, version: str | None = None, model_digest: str | None = None, dim: int | None = None,
    query_prefix: str = "",
) -> Embedder:
    return Embedder(gateway, task, model_id, version, model_digest, dim, query_prefix)
