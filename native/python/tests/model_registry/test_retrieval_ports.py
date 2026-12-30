"""From a signed profile to the ports of the retriever. The server is a stand-in and no model runs."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from approvals.approval_support import World
from inference.inference_support import clean, code_of, fake_server, in_loop, rig, task
from model_registry.registry_support import AT as SHELF_AT
from model_registry.registry_support import END, Shelf, model_authority
from model_registry.test_retrieval_profiles import KINDS, shelf
from retrieval.retrieval_support import AT, NONE, doc, pool

from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.times import utc_ms
from dsi_intelligence.inference.providers.loopback import create_loopback_provider
from dsi_intelligence.inference.sidecar import sidecar_args
from dsi_intelligence.inference.trials.trial import bindings
from dsi_intelligence.model_registry.registry import Registry
from dsi_intelligence.model_registry.retrieval import connect, server_options
from dsi_intelligence.retrieval.retriever import create_retriever

NOW = utc_ms(SHELF_AT) or 0


def signed(tmp_path: Path, kind: str) -> tuple[Shelf, World, Registry]:
    world, s = model_authority(tmp_path / "people"), shelf(tmp_path / "shelf", kind)
    s.sign(world, "admission", s.admission())
    s.sign(world, "qualification", s.qualification())
    return s, world, s.open(world)


def test_a_retrieval_port_defers_when_its_profile_cannot_enforce_the_signed_context(tmp_path: Path) -> None:
    world, s = model_authority(tmp_path / "people"), shelf(tmp_path / "shelf", "embed")
    s.sign(world, "qualification", s.qualification(max_context_tokens=1024))
    registry = s.open(world)
    assert registry.qualification(registry.models()[0], "retrieval_embed", SHELF_AT) == (None, ["qualification_context_unenforced"])


def gateway_of(registry: Registry, endpoint: str) -> Any:
    m = registry.models()[0]
    b = bindings(m)
    feature = {"embed": "embeddings", "rerank": "reranking"}[m.kind]
    server = {"id": m.id, "context_tokens": 2048, "max_output_tokens": 1, feature: True}
    provider = create_loopback_provider(id=b["provider"], dialect="llama.cpp", endpoint=endpoint, model=server)
    return rig(provider=provider, gateway={"models": [b], "registry": []})


def answer(r: Any, res: Any) -> None:
    if r.url == "/v1/rerank":
        rows = [{"index": i, "relevance_score": 3 if "share" in x else -9} for i, x in enumerate(r.body["documents"])]
        res.end(json.dumps({"results": rows[::-1], "usage": {"prompt_tokens": 9}}))
    else:
        res.end(json.dumps({"data": [{"index": i, "embedding": [1, 0, 0, 0, 0]} for i in range(len(r.body["input"]))], "usage": {"prompt_tokens": 9}}))


@in_loop
async def test_a_qualified_reranker_decides_with_the_threshold_that_was_signed(tmp_path: Path) -> None:
    _, _, registry = signed(tmp_path, "rerank")
    m = registry.models()[0]
    async with fake_server(tmp_path, answer) as s:
        f = gateway_of(registry, s.endpoint)
        port, limits = connect(registry, m, gateway=f.gateway, task=task(kind=f"retrieval_{m.kind}"), clock=lambda: NOW, task_kind=f"retrieval_{m.kind}")
        assert limits == {"min_rerank": -1.5} and (port.name, port.version, port.model_digest) == (m.id, "1", m.digest)
        docs = [doc("a", "The reserve factor, the reserve factor."), doc("b", "The reserve factor is a share.")]
        r = create_retriever(documents=pool(docs), exclusion=NONE, reranker=port, config={"arms": ["exact", "lexical"], **limits})
        found = await r.search(query="reserve factor", as_of=AT)
        assert {p["id"]: p["supported"] for p in found["passages"]} == {"doc.b": True, "doc.a": False}, "one is below the threshold"
        alone = create_retriever(documents=pool(docs[:1]), exclusion=NONE, reranker=port, config={"arms": ["exact", "lexical"], **limits})
        assert (await alone.search(query="reserve factor", as_of=AT))["code"] == "insufficient_evidence"
        clean(f.meter)


@in_loop
async def test_an_embedder_brings_its_prefix_and_its_dimension(tmp_path: Path) -> None:
    _, _, registry = signed(tmp_path, "embed")
    m = registry.models()[0]
    async with fake_server(tmp_path, answer) as s:
        f = gateway_of(registry, s.endpoint)
        port, limits = connect(registry, m, gateway=f.gateway, task=task(kind=f"retrieval_{m.kind}"), clock=lambda: NOW, task_kind=f"retrieval_{m.kind}")
        assert limits == {"min_similarity": 0.42} and (port.dim, port.query_prefix, port.learned) == (5, "query: ", True)
        assert [list(v) for v in await port.embed(["a", "b"])] == [[1, 0, 0, 0, 0]] * 2
        clean(f.meter)


@pytest.mark.parametrize("kind", ["embed", "rerank"])
@in_loop
async def test_an_end_a_withdrawal_or_a_changed_file_stops_the_next_call(tmp_path: Path, kind: str) -> None:
    s, world, registry = signed(tmp_path, kind)
    m, now = registry.models()[0], [NOW]
    async with fake_server(tmp_path, answer) as server:
        f = gateway_of(registry, server.endpoint)

        def port(r: Registry = registry) -> Any:
            return connect(r, m, gateway=f.gateway, task=task(kind=f"retrieval_{m.kind}"), clock=lambda: now[0], task_kind=f"retrieval_{m.kind}")[0]

        def use(p: Any) -> Any:
            return p.embed(["a"]) if kind == "embed" else p.score("q", ["a"])

        p = port()
        await use(p)
        now[0] = utc_ms(END) or 0
        assert await code_of(use(p)) == "model_not_allowed"
        now[0], sent = NOW, len(server.seen)
        (s.models / "tiny/tiny.gguf").write_bytes(b"x")
        assert await code_of(use(p)) == "model_not_allowed" and len(server.seen) == sent, "nothing was sent"
        with pytest.raises(DsiError):
            port()
        s.withdrawn.append(m.digest)
        with pytest.raises(DsiError):
            port(s.open(world))


def test_an_admission_is_enough_for_a_trial_and_gives_no_threshold(tmp_path: Path) -> None:
    world, s = model_authority(tmp_path / "people"), shelf(tmp_path / "shelf", "rerank")
    s.profile["retrieval"]["threshold"] = None

    def go(**o: Any) -> Any:
        r = s.open(world)
        return connect(r, r.models()[0], gateway=SimpleNamespace(), task=task(), clock=lambda: NOW, **o)

    with pytest.raises(DsiError, match="model_not_allowed"):
        go()
    s.sign(world, "admission", s.admission())
    assert go()[1] == {}
    with pytest.raises(DsiError, match="model_not_allowed"):
        go(task_kind="triage")


def test_a_kind_without_a_port_is_refused(tmp_path: Path) -> None:
    def go(s: Shelf) -> Any:
        r = s.open()
        return connect(r, r.models()[0], gateway=None, task=task(), clock=lambda: NOW)

    for s in (shelf(tmp_path / "a", "entail"), Shelf(tmp_path / "b")):
        with pytest.raises(DsiError, match="no_port_for_this_kind"):
            go(s)
        with pytest.raises(DsiError, match="runtime_cannot_be_started"):
            server_options(s.open().models()[0])


@pytest.mark.parametrize(("kind", "wanted"), [("embed", ["--embeddings", "--pooling=mean", "--ubatch-size=512"]), ("rerank", ["--reranking", "--ubatch-size=512"])])
def test_the_server_gets_the_options_of_the_profile(tmp_path: Path, kind: str, wanted: list[str]) -> None:
    assert set(KINDS) == {"embed", "rerank", "entail"}
    options = server_options(shelf(tmp_path, kind).open().models()[0])
    assert options == wanted
    args = sidecar_args(dialect="llama.cpp", model_path="/m/x.gguf", port=8080, alias="m", context_tokens=2048, extra=options)
    assert args[-len(wanted) :][-1] == "512" and wanted[0] in args


@pytest.mark.parametrize("kind", ["embed", "rerank"])
@in_loop
async def test_a_port_names_the_exact_profile_and_a_task_of_its_own(tmp_path: Path, kind: str) -> None:
    _, _, registry = signed(tmp_path, kind)
    m, asked = registry.models()[0], []

    async def called(given: dict[str, Any], **_: Any) -> dict[str, Any]:
        asked.append(given)
        return {"ok": False, "error": {"code": "halted"}}

    port, _ = connect(registry, m, gateway=SimpleNamespace(embed=called, rerank=called), task=task(kind=f"retrieval_{m.kind}"), clock=lambda: NOW, task_kind=f"retrieval_{m.kind}")
    assert await code_of(port.embed(["a"]) if kind == "embed" else port.score("q", ["a"])) == "halted"
    assert (asked[0]["model_digest"], asked[0]["model_id"], asked[0]["task_id"]) == (m.digest, m.id, f"{task()['task_id']}.{kind}")


def test_only_llama_server_has_known_options(tmp_path: Path) -> None:
    s = shelf(tmp_path, "rerank")
    s.runtime["dialect"] = "vllm"
    s.sync()
    s.profile["prompt"] = None
    with pytest.raises(DsiError, match="runtime_cannot_be_started"):
        server_options(s.open().models()[0])
