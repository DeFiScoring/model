"""Ports to an embedding model and a reranker that run on this machine behind an OpenAI-style HTTP server.

Only a loopback address is accepted, so no text can leave the machine. No proxy setting is read, and no redirect is followed.
"""

from __future__ import annotations

import asyncio
import http.client
import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

from ...core.cancel import CancelToken, guarded
from ...core.canonical import loads
from ...core.errors import fail

_SECONDS = 120
Address = tuple[str, int]


def _address(url: str) -> Address:
    try:
        u = urlsplit(url)
        host, port = u.hostname, u.port
    except ValueError:
        fail("usage", "invalid_arguments")
    if not u.scheme or not host:
        fail("usage", "invalid_arguments")
    if u.scheme != "http" or host not in ("127.0.0.1", "::1") or "@" in u.netloc:
        fail("refused", "not_a_loopback_address")
    return host, port or 80


async def _post(at: Address, path: str, body: Any, signal: CancelToken | None) -> Any:
    connection = http.client.HTTPConnection(*at, timeout=_SECONDS)

    def exchange() -> tuple[int, bytes]:
        connection.request("POST", path, json.dumps(body).encode(), {"content-type": "application/json"})
        response = connection.getresponse()
        return response.status, response.read()

    try:
        async with asyncio.timeout(_SECONDS):
            status, answer = await guarded(asyncio.to_thread(exchange), signal)
    except (OSError, http.client.HTTPException):
        fail("unavailable", "local_model_unreachable")
    finally:
        # This also ends the exchange in the other thread when the search was cancelled.
        connection.close()
    if 300 <= status < 400:
        fail("unavailable", "local_model_unreachable")
    if not 200 <= status < 300:
        fail("unavailable", "local_model_failed", str(status))
    try:
        return loads(answer)
    except ValueError:
        return fail("unavailable", "local_model_failed", "the answer is not JSON")


def _rows(answer: Any, name: str) -> list[Any]:
    return (answer.get(name) if isinstance(answer, Mapping) else None) or []


@dataclass(frozen=True)
class LocalEmbedder:
    name: str
    version: str
    model_digest: str
    dim: int
    query_prefix: str
    at: Address
    learned: bool = True

    async def embed(self, texts: list[str], *, signal: CancelToken | None = None) -> list[list[float]]:
        answer = await _post(self.at, "/v1/embeddings", {"input": texts}, signal)
        return [d["embedding"] for d in sorted(_rows(answer, "data"), key=lambda d: d["index"])]


@dataclass(frozen=True)
class LocalReranker:
    name: str
    version: str
    at: Address

    async def score(self, query: str, texts: list[str], *, signal: CancelToken | None = None) -> list[float]:
        answer = await _post(self.at, "/v1/rerank", {"query": query, "documents": texts}, signal)
        out = {x["index"]: x["relevance_score"] for x in _rows(answer, "results")}
        # A text without a score, or a score without a text, makes the whole answer malformed. The retriever checks it.
        return [out.pop(i, math.nan) for i in range(len(texts))] + [math.nan for _ in out]


def local_embedder(url: str, model: Mapping[str, Any], *, query_prefix: str | None = "") -> LocalEmbedder:
    """model: {name, version, digest, dim}. The digest is stated by the caller, because a server cannot prove what it loaded."""
    at = _address(url)
    return LocalEmbedder(model["name"], model["version"], model["digest"], model["dim"], query_prefix or "", at)


def local_reranker(url: str, model: Mapping[str, Any]) -> LocalReranker:
    at = _address(url)
    return LocalReranker(model["name"], f"{model['version']}@{model['digest']}", at)
