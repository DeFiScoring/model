"""Loopback provider for llama.cpp `llama-server`, `mlx_lm.server` and vLLM.

All three speak POST /v1/chat/completions with server-sent events. The dialect records where they differ. The dialects were
checked against the sources of llama.cpp (vendored in llama-cpp-python 0.3.38) and mlx-lm 0.32.2.

- The connection goes only to a Unix socket or a literal 127.0.0.1 or [::1]. No DNS, proxy or redirect is followed.
  "localhost" is refused, because a hosts file can point it elsewhere.
- No `tools` are sent. A tool call that appears anyway is recorded as an inert proposal and never executed.
- Missing token counts are a failure, never an estimate.
"""

from __future__ import annotations

import codecs
import json
import re
from array import array
from collections.abc import Callable, Sequence
from hashlib import sha256
from typing import Any

from ...core.cancel import CancelToken
from ...core.canonical import u16len
from ...core.kit import is_int
from ...telemetry.economics import finite
from ...telemetry.jsontext import parse_json
from ..errors import InferenceError
from ..ports import RUNTIME_CONTRACT, now_ms
from ..scope import current_scope, emit, note
from .http import Response, request

DIALECTS: dict[str, dict[str, Any]] = {
    # mlx_lm.server loads, and may download, whatever model the request names. Only the reserved name "default_model"
    # keeps the model given at start.
    "mlx-lm": {
        "wire_model": "default_model", "reports_model": False, "features": ("chat", "streaming", "stop-sequences"),
        "max_tokens": "max_completion_tokens", "reranks": False,
    },
    "llama.cpp": {
        "wire_model": None, "reports_model": True, "features": ("chat", "streaming", "stop-sequences", "json-output", "seed-determinism"),
        "max_tokens": "max_tokens", "reranks": True,
    },
    "vllm": {
        "wire_model": None, "reports_model": True, "features": ("chat", "streaming", "stop-sequences", "json-output"), "max_tokens": "max_tokens",
        "reranks": True,
    },
}
_MAX_CONTROL_BYTES = 4 * 1024 * 1024
_MAX_EMBEDDING_BYTES = 256 * 1024 * 1024
#: Linux takes no more bytes in the address of a socket. A long TMPDIR gets there quickly.
MAX_SOCKET_PATH = 107
SOCKET_TOO_LONG = f"the socket path has more than {MAX_SOCKET_PATH} bytes, use a shorter folder"


def socket_too_long(path: str) -> bool:
    return len(path.encode("utf-8", "surrogatepass")) > MAX_SOCKET_PATH


_SOCKET = re.compile(r"unix:(/[^\0?#]{1,100}\.sock)")
_ADDRESS = re.compile(r"http://(127\.0\.0\.1|\[::1\]):([1-9][0-9]{0,4})/?")
_LEADING = "\t\n\v\f\r \u00a0\u1680\u2000\u2001\u2002\u2003\u2004\u2005\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000\ufeff"


def parse_endpoint(endpoint: object) -> dict[str, Any]:
    text = endpoint if isinstance(endpoint, str) else ""
    if (m := _SOCKET.fullmatch(text)) and not socket_too_long(m[1]):
        return {"socketPath": m[1], "host": "localhost"}
    if text.startswith("unix:/") and socket_too_long(text[5:]):
        raise InferenceError("remote_denied", SOCKET_TOO_LONG)
    m = _ADDRESS.fullmatch(text)
    # Port 80 is not written in a normal URL. A model server has a port of its own.
    if m is None or int(m[2]) > 65535 or int(m[2]) == 80:
        raise InferenceError("remote_denied", "endpoint must be unix:/path.sock, http://127.0.0.1:<port> or http://[::1]:<port>")
    return {"host": m[1].strip("[]"), "port": int(m[2])}


def _get(o: Any, key: str) -> Any:
    return o.get(key) if isinstance(o, dict) else None


def _present(v: Any) -> bool:
    """An empty list or object counts as something that was sent."""
    return isinstance(v, list | dict) or bool(v)


def _http_failure(status: int, text: str) -> InferenceError:
    try:
        kind = _get(_get(parse_json(text), "error"), "type")
    except ValueError:
        kind = None  # the body is not needed
    if kind == "exceed_context_size_error":
        return InferenceError("context_exceeded", "backend")
    if status == 503:
        return InferenceError("backend_unavailable", "loading")
    if 300 <= status < 400:
        return InferenceError("backend_error", "redirect refused")
    return InferenceError("backend_error", f"http {status}")


async def _read_ok(res: Response, cap: int = _MAX_CONTROL_BYTES) -> str:
    text = (await res.read(cap)).decode("utf-8", "replace")
    if res.status != 200:
        raise _http_failure(res.status, text)
    return text


async def check_health(endpoint: str, *, signal: CancelToken | None = None) -> bool:
    """True when the server is up. vLLM answers /health with an empty body, so only the status is read."""
    await request(parse_endpoint(endpoint), path="/health", signal=signal, on_response=_read_ok)
    return True


async def get_json(endpoint: str, path: str, *, signal: CancelToken | None = None) -> Any:
    text = await request(parse_endpoint(endpoint), path=path, signal=signal, on_response=_read_ok)
    try:
        return parse_json(text)
    except ValueError:
        raise InferenceError("malformed_output", "control response is not JSON") from None


class EventStream:
    """Server-sent events: feed() returns the `data:` payloads that a piece of the stream completes.

    An event without its closing empty line does not count.
    """

    def __init__(self, cap: int) -> None:
        self._decoder, self._left, self._fresh = codecs.getincrementaldecoder("utf-8")("strict"), cap, True
        self._begun: list[str] = []  # the start of a line whose end has not arrived
        self._data: list[str] = []

    def feed(self, chunk: bytes) -> list[str]:
        self._left -= len(chunk)
        if self._left < 0:
            raise InferenceError("malformed_output", "stream too large")
        try:
            text = self._decoder.decode(chunk)
        except UnicodeDecodeError:
            raise InferenceError("malformed_output", "stream is not UTF-8") from None
        if self._fresh and text:
            text, self._fresh = text.removeprefix("\ufeff"), False
        *whole, rest = text.split("\n")
        payloads = []
        for piece in whole:
            line = "".join([*self._begun, piece]).removesuffix("\r")
            self._begun = []
            if line.startswith("data:"):
                self._data.append(line[5:].lstrip(_LEADING))
            elif not line:
                payload, self._data = "\n".join(self._data), []
                if payload:
                    payloads.append(payload)
        if rest:
            self._begun.append(rest)
        return payloads


def _cut(s: str, n: int) -> str:
    """The first n UTF-16 units, which is how the legacy records count."""
    if len(s) <= n and u16len(s) <= n:
        return s
    return s.encode("utf-16-le", "surrogatepass")[: n * 2].decode("utf-16-le", "surrogatepass")


class _Answer:
    """Collects the pieces of one streamed answer."""

    def __init__(self, t0: float, now: Callable[[], float]) -> None:
        self._t0, self._now = t0, now
        self.text: list[str] = []
        self.reasoning = 0
        self.refusal = self.done = False
        self.finish: str | None = None
        self.ttft: float | None = None
        self.served: str | None = None
        self.usage: Any = None
        self.timings: Any = None
        self._proposals: dict[Any, tuple[list[str], list[str]]] = {}

    def add(self, data: str) -> None:
        if data == "[DONE]":
            self.done = True
            return
        try:
            j = parse_json(data)
        except ValueError:
            raise InferenceError("malformed_output", "event is not JSON") from None
        if j is None:
            raise InferenceError("backend_error", "stream broke")
        if _present(_get(j, "error")):
            code = _get(j["error"], "code")
            # Only a status goes into the record. The backend could put any text here.
            raise _http_failure(code if is_int(code, 100) and code < 600 else 500, data)
        if self.served is None and isinstance(_get(j, "model"), str):
            self.served = j["model"]
        if _present(usage := _get(j, "usage")):
            self.usage = usage
        if _present(timings := _get(j, "timings")):
            self.timings = timings
        choices = _get(j, "choices")
        if isinstance(choices, list) and choices and _present(choices[0]):
            self._choice(choices[0])

    def _choice(self, choice: Any) -> None:
        delta = _get(choice, "delta")
        content, calls = _get(delta, "content"), _get(delta, "tool_calls")
        thought = _get(delta, "reasoning_content")
        if thought is None:
            thought = _get(delta, "reasoning")
        if self.ttft is None and (_present(content) or _present(thought) or _present(calls)):
            self.ttft = self._now() - self._t0
        if isinstance(content, str) and content:
            self.text.append(content)
            emit(content)
        if isinstance(thought, str):
            self.reasoning += u16len(thought)
        self.refusal = self.refusal or _present(_get(delta, "refusal"))
        if calls is not None:
            if not isinstance(calls, list | str):  # an empty text is no call
                raise InferenceError("backend_error", "stream broke")
            for call in calls:
                if call is None:
                    raise InferenceError("backend_error", "stream broke")
                self._propose(call)
        finish = _get(choice, "finish_reason")
        if isinstance(finish, str) and finish:
            self.finish = finish

    def _propose(self, call: Any) -> None:
        index, fn = _get(call, "index"), _get(call, "function")
        name, arguments = self._proposals.setdefault(index if is_int(index) else 0, ([], []))
        for parts, value in ((name, _get(fn, "name")), (arguments, _get(fn, "arguments"))):
            if isinstance(value, str):
                parts.append(value)

    def proposals(self) -> list[dict[str, Any]]:
        """What the model asked for, as data. Nothing runs it."""
        return [
            {"name": _cut("".join(name), 128), "arguments": _cut("".join(arguments), 16384), "executable": False}
            for name, arguments in list(self._proposals.values())[:16]
        ]


class LoopbackProvider:
    """Use create_loopback_provider()."""

    locality = "loopback"

    def __init__(
        self, id: str, dialect: str, endpoint: str, model: dict[str, Any], contract: str, template_kwargs: dict[str, Any] | None, now: Callable[[], float],
    ) -> None:
        if dialect not in DIALECTS:
            raise InferenceError("invalid_request", "unknown dialect")
        self.id, self.dialect, self.endpoint = id, dialect, endpoint
        self._dialect, self._target = DIALECTS[dialect], parse_endpoint(endpoint)
        self._model, self._contract, self._template_kwargs, self._now = model, contract, template_kwargs, now
        names = (self._dialect["wire_model"], model.get("wire_id"), model["id"])
        self._wire_model: str = next(n for n in names if n is not None)
        self._features = [*self._dialect["features"], *(n for n in ("embeddings", "reranking") if model.get(n))]

    async def capabilities(self, *, signal: CancelToken | None = None) -> dict[str, Any]:
        await check_health(self.endpoint, signal=signal)
        limits = {k: self._model[k] for k in ("id", "context_tokens", "max_output_tokens")}
        return {"contract": self._contract, "models": [{**limits, "features": list(self._features)}]}

    def prompt_payload(self, call: dict[str, Any], *, schema: dict[str, Any] | None = None) -> dict[str, Any]:
        temperature = call.get("temperature")
        body: dict[str, Any] = {
            "model": self._wire_model, "messages": call["messages"], self._dialect["max_tokens"]: call["max_output_tokens"],
            "temperature": 0 if temperature is None else temperature, "stream": True, "stream_options": {"include_usage": True},
        }
        if call.get("stop"):
            body["stop"] = call["stop"]
        if "seed" in call:
            body["seed"] = call["seed"]
        if self._template_kwargs:
            body["chat_template_kwargs"] = self._template_kwargs
        if self.dialect == "llama.cpp":
            # A warm prefix can change float rounding, so a seeded call starts cold.
            body["cache_prompt"] = "seed" not in call
        if call.get("response_format") == "json":
            wrapped = {"type": "json_schema", "json_schema": {"name": "output", "strict": True, "schema": schema}}
            body["response_format"] = wrapped if schema is not None else {"type": "json_object"}
        return body

    @staticmethod
    def serialize_prompt(payload: dict[str, Any]) -> bytes:
        return _wire(payload)

    async def generate(self, call: dict[str, Any], *, signal: CancelToken | None = None) -> dict[str, Any]:
        scope = current_scope()
        body, t0 = self.serialize_prompt(self.prompt_payload(call, schema=scope.schema if scope else None)), self._now()
        if scope is not None and scope.payload_digest is not None and sha256(body).hexdigest() != scope.payload_digest:
            scope.dispatched = False
            raise InferenceError("context_exceeded", "prompt_plan_changed")

        async def receive(res: Response) -> dict[str, Any]:
            if res.status != 200:
                await _read_ok(res)
            answer, events = _Answer(t0, self._now), EventStream(64 * 1024 + call["max_output_tokens"] * 4096)
            while not answer.done and (chunk := await res.piece()):
                for data in events.feed(chunk):
                    answer.add(data)
                    if answer.done:
                        break
            return self._result(answer, call, self._now() - t0)

        return await request(self._target, method="POST", path="/v1/chat/completions", body=body, signal=signal, on_response=receive)

    def _result(self, a: _Answer, call: dict[str, Any], total_ms: float) -> dict[str, Any]:
        if not a.done and a.finish is None:
            raise InferenceError("backend_error", "stream ended early")
        used_in, used_out = _get(a.usage, "prompt_tokens"), _get(a.usage, "completion_tokens")
        counts = {k: v for k, v in (("tokens_in", used_in), ("tokens_out", used_out)) if is_int(v, 0)}
        times = {"prompt_ms": _get(a.timings, "prompt_ms"), "decode_ms": _get(a.timings, "predicted_ms")} if a.timings is not None else {}
        served = a.served if self._dialect["reports_model"] else None
        note(
            ttft_ms=a.ttft, total_ms=total_ms, reasoning_chars=a.reasoning, finish_reason=a.finish, served_model=served, **counts, **times,
            tool_proposals=a.proposals(),
        )
        if served is not None and served != self._wire_model:
            raise InferenceError("backend_identity_mismatch", "served model differs")
        if a.refusal or a.finish == "content_filter":
            raise InferenceError("refused_by_model")
        if len(counts) != 2:
            raise InferenceError("usage_missing")
        if a.finish == "length" and used_out < call["max_output_tokens"]:
            raise InferenceError("context_exceeded", "backend context full")
        usage = {"prompt_tokens": used_in, "output_tokens": used_out}
        return {"text": "".join(a.text), "finish_reason": "length" if a.finish == "length" else "stop", "usage": usage}

    async def embed(self, *, texts: Sequence[str], signal: CancelToken | None = None) -> dict[str, Any]:
        """{vectors, dim, tokens_in}. Vectors come in the order of the texts and have one length."""
        if not self._model.get("embeddings"):
            raise InferenceError("capability_unsupported", "embeddings")

        async def receive(res: Response) -> dict[str, Any]:
            return _vectors(self._numeric_reply(await _read_ok(res, _MAX_EMBEDDING_BYTES)), len(texts))

        body = _wire({"model": self._wire_model, "input": list(texts), "encoding_format": "float"})
        return await request(self._target, method="POST", path="/v1/embeddings", body=body, signal=signal, on_response=receive)


    async def rerank(self, *, query: str, texts: Sequence[str], signal: CancelToken | None = None) -> dict[str, Any]:
        """{scores, tokens_in}. One score for each text, in the order of the texts."""
        if not self._model.get("reranking") or not self._dialect["reranks"]:
            raise InferenceError("capability_unsupported", "reranking")

        async def receive(res: Response) -> dict[str, Any]:
            return _scores(self._numeric_reply(await _read_ok(res)), len(texts))

        body = _wire({"model": self._wire_model, "query": query, "documents": list(texts)})
        return await request(self._target, method="POST", path="/v1/rerank", body=body, signal=signal, on_response=receive)

    def _numeric_reply(self, raw: str) -> Any:
        try:
            reply = parse_json(raw)
        except ValueError:
            raise InferenceError("malformed_output") from None
        if isinstance(reply, dict) and "model" in reply and reply["model"] != self._wire_model:
            raise InferenceError("backend_identity_mismatch", "served model differs")
        return reply


def _wire(body: dict[str, Any]) -> bytes:
    """Keys keep their order: a server can write a grammar from the order of the properties in a schema."""
    try:
        try:
            return json.dumps(body, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")
        except UnicodeEncodeError:
            return json.dumps(body, allow_nan=False, separators=(",", ":")).encode("ascii")
    except (ValueError, TypeError, RecursionError):
        raise InferenceError("invalid_request", "not JSON") from None


def _by_index(rows: Any, wanted: int, what: str) -> list[Any]:
    """The rows in the order of the texts. A missing or repeated number would give a text the result of another one."""
    if not isinstance(rows, list) or len(rows) != wanted or not all(is_int(_get(r, "index")) for r in rows) or {r["index"] for r in rows} != set(range(wanted)):
        raise InferenceError("malformed_output", what)
    return sorted(rows, key=lambda r: r["index"])


def _tokens_in(j: Any) -> int:
    n = _get(_get(j, "usage"), "prompt_tokens")
    if not is_int(n, 0):
        raise InferenceError("usage_missing")
    return n


def _scores(j: Any, wanted: int) -> dict[str, Any]:
    """The server sorts its answer by score. A score is any finite number, and it can be negative."""
    scores = [_get(r, "relevance_score") for r in _by_index(_get(j, "results"), wanted, "scores")]
    if not all(map(finite, scores)):
        raise InferenceError("malformed_output", "scores")
    return {"scores": scores, "tokens_in": _tokens_in(j)}


def _vectors(j: Any, wanted: int) -> dict[str, Any]:
    vectors = [_get(r, "embedding") for r in _by_index(_get(j, "data"), wanted, "embedding shape")]
    dim = len(vectors[0]) if vectors and isinstance(vectors[0], list) else 0
    if not dim or any(not isinstance(v, list) or len(v) != dim or not all(map(finite, v)) for v in vectors):
        raise InferenceError("malformed_output", "embedding shape")
    return {"vectors": [array("d", v) for v in vectors], "dim": dim, "tokens_in": _tokens_in(j)}


def create_loopback_provider(
    *, id: str, dialect: str, endpoint: str, model: dict[str, Any], contract: str = RUNTIME_CONTRACT, template_kwargs: dict[str, Any] | None = None,
    now: Callable[[], float] = now_ms,
) -> LoopbackProvider:
    """model: {id, context_tokens, max_output_tokens, wire_id?, embeddings?, reranking?}."""
    return LoopbackProvider(id, dialect, endpoint, model, contract, template_kwargs, now)
