from __future__ import annotations

import asyncio
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from inference.inference_support import allow, ask, broker, clean, code_of, event, fake_server, in_loop, rig, say, sse, task, until, within
from retrieval.retrieval_support import AT, NONE, doc, pool

from dsi_intelligence.core.cancel import CancelToken
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.inference.embedder import create_embedder
from dsi_intelligence.inference.providers.loopback import create_loopback_provider, get_json, parse_endpoint
from dsi_intelligence.inference.reranker import create_reranker
from dsi_intelligence.inference.scope import new_scope, run_in_scope
from dsi_intelligence.inference.sidecar import sidecar_args
from dsi_intelligence.inference.supervisor import Supervisor
from dsi_intelligence.retrieval.retriever import create_retriever

MODEL = {"id": "tiny", "context_tokens": 4096, "max_output_tokens": 1024}


def call(**o: Any) -> dict[str, Any]:
    return {"model": "tiny", "messages": [{"role": "user", "content": "hi"}], "max_output_tokens": 20, "temperature": 0, **o}


def provider(endpoint: str, dialect: str = "llama.cpp", **o: Any) -> Any:
    return create_loopback_provider(id="local", dialect=dialect, endpoint=endpoint, model={**MODEL, **o})


def test_only_a_unix_socket_or_a_literal_loopback_address_is_an_endpoint() -> None:
    assert parse_endpoint("http://127.0.0.1:8080") == {"host": "127.0.0.1", "port": 8080}
    assert parse_endpoint("http://[::1]:8080")["host"] == "::1"
    assert parse_endpoint("unix:/run/dsi/m.sock")["socketPath"] == "/run/dsi/m.sock"
    bad = [
        "http://localhost:8080", "https://127.0.0.1:1", "http://127.0.0.1", "http://10.0.0.1:80", "http://a@127.0.0.1:80", "http://127.0.0.1:80/v1",
        "unix:rel.sock", "unix:/a", "", None, "http://example.com:80", "http://127.0.0.1:8080\n", "unix:/run/a.sock\n", "http://127.0.0.1.example.com:8080",
        "http://127.0.0.1:99999", "http://127.0.0.1:0", "http://127.0.0.2:8080", "http://0.0.0.0:8080", "http://0x7f.1:8080", "http://127.0.0.1:٨٠٨٠", 8080,
        "http://127.0.0.1:8080?x", "http://127.0.0.1:8080#x", "http://[::ffff:10.0.0.1]:8080", "ftp://127.0.0.1:8080", "unix:/run/a\0.sock",
    ]
    for x in bad:
        with pytest.raises(DsiError) as e:
            parse_endpoint(x)
        assert e.value.code == "remote_denied", x


def test_a_socket_path_that_linux_cannot_take_is_named_as_the_cause() -> None:
    fits = "/" + "a" * 100 + ".sock"
    assert parse_endpoint(f"unix:{fits}")["socketPath"] == fits
    # 100 characters are allowed, and here they are 200 bytes.
    for path in ("/" + "a" * 120 + ".sock", "/" + "ż" * 100 + ".sock", "/" + "\ud800" * 60 + ".sock"):
        with pytest.raises(DsiError) as e:
            parse_endpoint(f"unix:{path}")
        assert e.value.code == "remote_denied" and "107 bytes" in e.value.detail
        with pytest.raises(DsiError) as e:
            sidecar_args(dialect="llama.cpp", model_path="/m/x", socket=path, alias="t", context_tokens=1)
        assert e.value.code == "invalid_request" and "107 bytes" in e.value.detail


@in_loop
async def test_each_dialect_sends_what_its_server_understands(tmp_path: Path) -> None:
    async with fake_server(tmp_path, lambda r, res: sse(res, say("hey", model=r.body["model"]))) as s:
        want = {"text": "hey", "finish_reason": "stop", "usage": {"prompt_tokens": 5, "output_tokens": 3}}
        assert await provider(s.endpoint).generate(call(seed=7, stop=["END"])) == want
        await provider(s.endpoint, "mlx-lm").generate(call())
        await provider(s.endpoint, "vllm", wire_id="org/tiny").generate(call())
        a, b, c = (x.body for x in s.seen)
        assert (a["max_tokens"], a["cache_prompt"], a["seed"], a["stop"]) == (20, False, 7, ["END"])
        assert b["model"] == "default_model", "an MLX server would otherwise load whatever is named"
        assert (b["max_completion_tokens"], c["model"]) == (20, "org/tiny")
        for x in (a, b, c):
            assert "tools" not in x and x["stream_options"]["include_usage"] is True


@in_loop
async def test_a_stream_split_at_any_byte_decodes_to_the_same_text(tmp_path: Path) -> None:
    raw = "".join(event(c).replace("\n", "\r\n") for c in say("zażółć ✓ 😀")).encode()

    async def slowly(_r: Any, res: Any) -> None:
        for b in raw:
            res.write(bytes([b]))
            if b % 16 == 0:
                await asyncio.sleep(0)
        res.end()

    async with fake_server(tmp_path, slowly) as s:
        assert (await provider(s.endpoint).generate(call()))["text"] == "zażółć ✓ 😀"


def status(code: int, body: str) -> Callable[[Any], None]:
    def answer(res: Any) -> None:
        res.status, res.headers = code, {"Location": "http://example.com/"}
        res.end(body)

    return answer


def broken_later(res: Any) -> None:
    res.write(event(say("x")[1]))
    asyncio.get_running_loop().call_later(0.02, res.destroy)


FAULTS = [
    (status(400, '{"error":{"type":"exceed_context_size_error"}}'), "context_exceeded"), (status(503, "{}"), "backend_unavailable"),
    (status(500, "{}"), "backend_error"), (status(302, "{}"), "backend_error"), (lambda res: sse(res, ["{bad"]), "malformed_output"),
    (lambda res: sse(res, say("x")[:2]), "backend_error"), (lambda res: sse(res, say("x", usage=None)), "usage_missing"),
    (lambda res: sse(res, say("x", usage={"prompt_tokens": 5, "completion_tokens": None})), "usage_missing"),
    (lambda res: sse(res, say("x", model="other")), "backend_identity_mismatch"), (lambda res: sse(res, say("x", finish="content_filter")), "refused_by_model"),
    (lambda res: sse(res, say("x", finish="length")), "context_exceeded"), (lambda res: sse(res, [{"error": {"code": 500, "message": "boom"}}]), "backend_error"),
    (lambda res: res.destroy(), "backend_error"), (broken_later, "backend_error"),
]


@in_loop
async def test_backend_faults_become_typed_errors(tmp_path: Path) -> None:
    reply: list[Any] = [None]
    async with fake_server(tmp_path, lambda _r, res: reply[0](res)) as s:
        for i, (answer, code) in enumerate(FAULTS):
            reply[0] = answer
            assert await code_of(provider(s.endpoint).generate(call())) == code, i
    assert await code_of(provider("unix:/nonexistent/m.sock").generate(call())) == "backend_unavailable"


OK_BODY = b"".join(event(c).encode() for c in say("x"))
HEAD = b"HTTP/1.1 200 OK\r\n"
WRONG_HTTP = [
    b"", b"\r\n\r\n", b"garbage\r\n\r\n", b"HTTP/2 200 OK\r\n\r\n", b"HTTP/1.1 20 OK\r\n\r\n", b"HTTP/1.1 200 OK\nX: 1\n\n",
    HEAD + b"Content-Length: 5\r\nTransfer-Encoding: chunked\r\n\r\n0\r\n\r\n", HEAD + b"Content-Length: 5\r\nContent-Length: 6\r\n\r\nabcde",
    HEAD + b"Content-Length: -1\r\n\r\n", HEAD + b"Content-Length: +5\r\n\r\nabcde", HEAD + b"Content-Length: 5x\r\n\r\nabcde",
    HEAD + b"Transfer-Encoding: gzip, chunked\r\n\r\n0\r\n\r\n", HEAD + b"Transfer-Encoding: chunked\r\n\r\nzz\r\n", HEAD + b"Transfer-Encoding: chunked\r\n\r\n-1\r\n",
    HEAD + b"Transfer-Encoding: chunked\r\n\r\n3\r\nabcXX", HEAD + b"Content-Length: 500\r\n\r\n" + OK_BODY[:100], HEAD + b"Bad Name: x\r\n\r\n",
    HEAD + b" folded\r\n\r\n", HEAD + b"X: " + b"a" * 200_000 + b"\r\n\r\n", HEAD + b"X: 1\r\n" * 50_000,
]


@in_loop
async def test_http_that_is_not_exact_is_an_error_and_never_a_text(tmp_path: Path) -> None:
    reply: list[bytes] = [b""]

    def answer(_r: Any, res: Any) -> None:
        res.raw(reply[0])
        res.ended = True

    async with fake_server(tmp_path, answer) as s:
        for raw in WRONG_HTTP:
            reply[0] = raw
            assert await within(asyncio.ensure_future(code_of(provider(s.endpoint).generate(call())))) in ("backend_error", "malformed_output"), raw[:80]
        for raw in (HEAD + b"\r\n" + OK_BODY, HEAD + b"Content-Length: %d\r\n\r\n" % len(OK_BODY) + OK_BODY, HEAD + b"Transfer-Encoding: Chunked\r\n\r\n%X;x=1\r\n%s\r\n0\r\nT: 1\r\n\r\n" % (len(OK_BODY), OK_BODY)):
            reply[0] = raw
            assert (await provider(s.endpoint).generate(call()))["text"] == "x"


@in_loop
async def test_a_reply_that_never_ends_is_cut(tmp_path: Path) -> None:
    async def flood(_r: Any, res: Any) -> None:
        try:
            for _ in range(5000):
                res.write(": " + "x" * 65536)
                await res._writer.drain()
        except ConnectionError:
            return

    async with fake_server(tmp_path, flood) as s:
        assert await code_of(provider(s.endpoint).generate(call())) == "malformed_output"
        assert await code_of(get_json(s.endpoint, "/props")) == "malformed_output"


@in_loop
async def test_the_text_of_a_backend_error_is_not_repeated(tmp_path: Path) -> None:
    secret = "/home/example/private canary"
    async with fake_server(tmp_path, lambda _r, res: sse(res, [{"error": {"code": secret, "message": secret}}])) as s:
        r = await rig(provider=provider(s.endpoint)).gateway.submit(task(), ask())
        assert r["error"]["code"] == "backend_error" and "canary" not in repr(r)


@in_loop
async def test_a_tcp_server_on_loopback_works_and_no_proxy_is_asked(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for k in ("http_proxy", "HTTP_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(k, "http://127.0.0.1:9")
    async with fake_server(tmp_path, lambda _r, res: sse(res, say("tcp")), tcp=True) as s:
        assert (await provider(s.endpoint).generate(call()))["text"] == "tcp"
        assert s.seen[0].headers["host"].startswith("127.0.0.1")


@in_loop
async def test_a_tool_call_from_the_model_stays_an_inert_proposal(tmp_path: Path) -> None:
    def part(**f: Any) -> dict[str, Any]:
        return {"model": "tiny", "choices": [{"delta": {"tool_calls": [{"index": 0, "function": f}]}}]}

    chunks = [
        part(name="run_shell", arguments='{"cmd":'), part(arguments='"id"}'), {"model": "tiny", "choices": [{"delta": {}, "finish_reason": "tool_calls"}]},
        {"model": "tiny", "choices": [], "usage": {"prompt_tokens": 1, "completion_tokens": 1}}, "[DONE]",
    ]
    async with fake_server(tmp_path, lambda _r, res: sse(res, chunks)) as s:
        r = await rig(provider=provider(s.endpoint)).gateway.submit(task(), ask())
        assert r["error"]["code"] == "empty_output"
        assert r["tool_proposals"] == [{"name": "run_shell", "arguments": '{"cmd":"id"}', "executable": False}]


@in_loop
async def test_cancellation_closes_the_connection_to_the_backend(tmp_path: Path) -> None:
    async with fake_server(tmp_path, lambda _r, res: res.write(event(say("a")[1]))) as s:
        f, c = rig(provider=provider(s.endpoint)), CancelToken()
        p = asyncio.ensure_future(f.gateway.submit(task(), ask(), signal=c))
        await until(lambda: any(r.body for r in s.seen))
        c.cancel()
        assert (await p)["error"]["code"] == "cancelled"
        await f.gateway.idle()
        await until(lambda: next(r for r in s.seen if r.body).closed, 1000)
        clean(f.meter)


@in_loop
async def test_a_schema_reaches_llama_cpp_as_a_constraint_and_mlx_output_is_checked_afterwards(tmp_path: Path) -> None:
    def answer(r: Any, res: Any) -> None:
        sse(res, say('{"n":1}' if r.body.get("response_format") else '```json\n{"n":1}\n```'))

    schema = {"type": "object", "required": ["n"], "properties": {"n": {"type": "integer"}}}
    async with fake_server(tmp_path, answer) as s:
        a = await rig(provider=provider(s.endpoint)).gateway.submit(task(), ask("x", schema=schema))
        b = await rig(provider=provider(s.endpoint, "mlx-lm")).gateway.submit(task(), ask("x", schema=schema))
        assert (a["json"], a["structured_mode"], b["json"], b["structured_mode"]) == ({"n": 1}, "backend-constrained", {"n": 1}, "checked-after")
        assert next(r for r in s.seen if r.body).body["response_format"]["json_schema"]["schema"] == schema


@in_loop
async def test_embeddings_keep_input_order_and_must_have_one_shape(tmp_path: Path) -> None:
    rows: list[Any] = []

    async with fake_server(tmp_path, lambda _r, res: res.end(json.dumps({"data": rows, "usage": {"prompt_tokens": 4}}))) as s:
        gateway = rig(provider=provider(s.endpoint, embeddings=True)).gateway
        o = {"gateway": gateway, "task": task(), "model_id": "tiny", "version": "1", "model_digest": "1" * 64, "dim": 2}
        e = create_embedder(**o)
        rows[:] = [{"index": 1, "embedding": [3, 4]}, {"index": 0, "embedding": [1, 2]}]
        assert [list(v) for v in await e.embed(["a", "b"])] == [[1, 2], [3, 4]]
        for bad in (
            [{"index": 0, "embedding": [1, 2]}, {"index": 1, "embedding": [1]}], [{"index": 0, "embedding": [1, 2]}] * 2, [{"index": 0, "embedding": [1, 2]}],
            [{"index": 0, "embedding": [1, "2"]}, {"index": 1, "embedding": [1, 2]}], [{"index": 0, "embedding": []}, {"index": 1, "embedding": []}],
        ):
            rows[:] = bad
            assert await code_of(e.embed(["a", "b"])) == "malformed_output", bad
        rows[:] = [{"index": 0, "embedding": [1, 2, 3]}]
        assert await code_of(e.embed(["a"])) == "embedding_dimension_changed"
        assert create_embedder(**o, query_prefix="Query: ").query_prefix == "Query: "
        before, gone = len(s.seen), CancelToken()
        gone.cancel()
        assert await code_of(e.embed(["a"], signal=gone)) == "cancelled"
        assert len(s.seen) == before, "a cancelled call sends nothing"
        with pytest.raises(DsiError) as x:
            create_embedder(gateway=gateway, model_id="tiny")
        assert x.value.code == "embedder_digest_required"
        r = await rig(provider=provider(s.endpoint)).gateway.embed(task(), model_id="tiny", texts=["a"])
        assert r["error"]["code"] == "capability_unsupported"


@in_loop
async def test_scores_come_back_in_the_order_of_the_texts_or_not_at_all(tmp_path: Path) -> None:
    rows: list[Any] = []
    usage: dict[str, Any] = {"prompt_tokens": 9}

    async with fake_server(tmp_path, lambda _r, res: res.end(json.dumps({"results": rows, "usage": usage}))) as s:
        f = rig(provider=provider(s.endpoint, reranking=True))
        o = {"gateway": f.gateway, "model_id": "tiny", "version": "1", "model_digest": "1" * 64}
        r = create_reranker(**o, task=task())
        rows[:] = [{"index": 1, "relevance_score": 2.5}, {"index": 0, "relevance_score": -7}]
        assert await r.score("q", ["a", "b"]) == [-7, 2.5]
        assert (s.seen[-1].url, s.seen[-1].body) == ("/v1/rerank", {"model": "tiny", "query": "q", "documents": ["a", "b"]})
        assert (r.name, r.version, r.model_digest) == ("tiny", "1", "1" * 64)
        one, two = {"index": 0, "relevance_score": 1}, {"index": 1, "relevance_score": 1}
        for bad in ([one], [one, one], [one, one, two], [one, two, {"index": 2, "relevance_score": 1}], [one, {"index": 5, "relevance_score": 1}], [one, {"index": 1}],
                    [one, {"index": 1, "relevance_score": "1"}], [one, {"index": 1, "relevance_score": True}], []):
            rows[:] = bad
            assert await code_of(r.score("q", ["a", "b"])) == "malformed_output", bad
        rows[:] = [one]
        usage.clear()
        assert await code_of(r.score("q", ["a"])) == "usage_missing"
        usage["prompt_tokens"] = 1
        before, gone = len(s.seen), CancelToken()
        gone.cancel()
        assert await code_of(r.score("q", ["a"], signal=gone)) == "cancelled"
        assert await code_of(create_reranker(**{**o, "model_digest": "2" * 64}, task=task(task_id="t.2")).score("q", ["a"])) == "backend_identity_mismatch"
        for n, (query, texts) in enumerate((("", ["a"]), (None, ["a"]), ("q", []), ("q", [""]), ("q", "a"))):
            out = await f.gateway.rerank(task(task_id=f"bad.{n}"), model_id="tiny", query=query, texts=texts)
            assert out["error"]["code"] == "invalid_request"
        assert len(s.seen) == before, "a refused call sends nothing"
        with pytest.raises(DsiError) as x:
            create_reranker(**{**o, "model_digest": "latest"})
        assert x.value.code == "reranker_digest_required"
        for p in (provider(s.endpoint), provider(s.endpoint, "mlx-lm", reranking=True)):
            assert (await rig(provider=p).gateway.rerank(task(), model_id="tiny", query="q", texts=["a"]))["error"]["code"] == "capability_unsupported"
        clean(f.meter)


def test_the_supervisor_passes_on_what_a_model_can_do() -> None:
    m = {"model_id": "m", "max_output_tokens": 1, "target": {"alias": "m", "context_tokens": 10, "dialect": "llama.cpp"}}
    for given, wanted in (({}, []), ({"reranking": True}, ["reranking"]), ({"embeddings": True, "reranking": False}, ["embeddings"])):
        assert Supervisor._provider({**m, **given}, "http://127.0.0.1:8080")._features[5:] == wanted


@in_loop
async def test_a_reranking_reserves_the_query_for_every_text_and_an_error_of_the_server_gives_no_score(tmp_path: Path) -> None:
    def answer(_r: Any, res: Any) -> None:
        res.status = 500
        res.end('{"error":{"message":"input is too large to process"}}')

    asked: list[Any] = []
    async with fake_server(tmp_path, answer) as s:
        f = rig(provider=provider(s.endpoint, reranking=True), gateway={"broker": broker(lambda p: asked.append(p) or allow(p))})
        out = await f.gateway.rerank(task(), model_id="tiny", query="q" * 30, texts=["a" * 3, "b" * 3])
        await f.gateway.rerank(task(attempt=1), model_id="tiny", query="p" * 30, texts=["a" * 3, "b" * 3])
        assert out["ok"] is False and "scores" not in out and "too large" not in json.dumps(out)
        clean(f.meter)
        assert (await rig().gateway.rerank(task(), model_id="tiny", query="q", texts=["a"]))["error"]["code"] == "capability_unsupported"
    first, second = asked
    assert first["max_bytes"] == 2 * 30 + 6 and first["inputs"][0]["digest"] != second["inputs"][0]["digest"], "another query is another request"
    assert "aaa" not in json.dumps(first) and "qqq" not in json.dumps(first)


@in_loop
async def test_the_retriever_orders_its_passages_with_the_scores_of_the_gateway(tmp_path: Path) -> None:
    def answer(r: Any, res: Any) -> None:
        scores = [("share" in x) - 0.5 for x in r.body["documents"]]
        rows = [{"index": i, "relevance_score": x} for i, x in enumerate(scores)]
        res.end(json.dumps({"results": rows[::-1], "usage": {"prompt_tokens": 9}}))

    docs = [doc("a", "The reserve factor, the reserve factor."), doc("b", "The reserve factor is a share.")]
    async with fake_server(tmp_path, answer) as s:
        f = rig(provider=provider(s.endpoint, reranking=True))
        ports = {"documents": pool(docs), "exclusion": NONE, "config": {"arms": ["exact", "lexical"]}}
        model = create_reranker(gateway=f.gateway, task=task(), model_id="tiny", version="1", model_digest="1" * 64)
        plain = await create_retriever(**ports).search(query="reserve factor", as_of=AT)
        found = await create_retriever(**ports, reranker=model).search(query="reserve factor", as_of=AT)
        assert [p["id"] for p in plain["passages"]] == ["doc.a", "doc.b"] and [p["id"] for p in found["passages"]] == ["doc.b", "doc.a"]
        assert len(s.seen) == 1
        clean(f.meter)


@in_loop
async def test_the_side_channel_belongs_to_one_call(tmp_path: Path) -> None:
    async with fake_server(tmp_path, lambda r, res: sse(res, say(r.body["messages"][0]["content"]))) as s:
        p, scopes = provider(s.endpoint), [new_scope(), new_scope()]
        await asyncio.gather(*(
            run_in_scope(x, lambda i=i: p.generate(call(messages=[{"role": "user", "content": f"m{i}"}]))) for i, x in enumerate(scopes)
        ))
        assert [x.evidence["tokens_out"] for x in scopes] == [3, 3]
        assert scopes[0].evidence is not scopes[1].evidence


@in_loop
async def test_an_end_or_a_tool_name_that_is_not_text_is_none(tmp_path: Path) -> None:
    """Stricter than the legacy, which took any value as an end and wrote it into the evidence."""
    chunks: list[Any] = []
    async with fake_server(tmp_path, lambda _r, res: sse(res, chunks)) as s:
        for finish in (5, {"a": 1}, [], True):
            chunks[:] = say("x")[:-1]  # no [DONE], so only the reason could end the answer
            chunks[2]["choices"][0]["finish_reason"] = finish
            assert await code_of(provider(s.endpoint).generate(call())) == "backend_error"
        chunks[:] = say("x")
        chunks[1]["choices"][0]["delta"]["tool_calls"] = [{"index": {}, "function": {"name": 5, "arguments": ["x"]}}]
        scope = new_scope()
        await run_in_scope(scope, lambda: provider(s.endpoint).generate(call()))
        assert scope.evidence["tool_proposals"] == [{"name": "", "arguments": "", "executable": False}]


@in_loop
async def test_numeric_loopback_refuses_an_explicitly_different_served_model(tmp_path: Path) -> None:
    def reply(_r, res):
        res.end(json.dumps({
            "model": "other", "data": [{"index": 0, "embedding": [1, 2]}],
            "results": [{"index": 0, "relevance_score": 1}], "usage": {"prompt_tokens": 2},
        }))

    async with fake_server(tmp_path, reply) as s:
        f = rig(provider=provider(s.endpoint, embeddings=True, reranking=True))
        wrong = create_embedder(gateway=f.gateway, task=task(), model_id="tiny", model_digest="2" * 64, dim=2)
        assert await code_of(wrong.embed(["a"])) == "backend_identity_mismatch"
        assert not s.seen
        a = await f.gateway.embed(task(attempt=1), model_id="tiny", texts=["a"])
        b = await f.gateway.rerank(task(attempt=2), model_id="tiny", query="q", texts=["a"])
        assert [x["error"]["code"] for x in (a, b)] == ["backend_identity_mismatch"] * 2
        assert "vectors" not in a and "scores" not in b
        clean(f.meter)
