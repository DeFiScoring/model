"""Offline assistant entry with supervised local synthetic ports and worker sessions."""

import asyncio
import json
from functools import partial
from types import SimpleNamespace

import pytest
from approvals.test_sessions import StandIn
from assistant.assistant_support import PRODUCT, run
from assistant.test_assistant_release import NOTE, QUESTION, Released, research
from inference.test_local import gone
from inference.trials.trial_support import PROGRAM
from model_registry.registry_support import model_authority
from model_registry.test_retrieval_profiles import shelf
from retrieval.retrieval_support import AT, NONE, REVISION, ConceptEmbedder, ask, doc, pool

from dsi_intelligence.assistant import search
from dsi_intelligence.assistant.command import run as ask_command
from dsi_intelligence.assistant.sources import exclusion_for
from dsi_intelligence.core.cancel import Cancelled, CancelToken
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.times import utc_ms
from dsi_intelligence.inference.trials.trial import pin as tool_pin
from dsi_intelligence.model_registry.retrieval import index_digest, pin, settings
from dsi_intelligence.retrieval.retriever import create_retriever
from dsi_intelligence.retrieval.vectors import _generation, build_vectors
from dsi_intelligence.telemetry.command import switch_file
from dsi_intelligence.telemetry.kill_switch import set_switch

ROUTE = b'''        if path in (b"/v1/embeddings", b"/v1/rerank"):
            payload = json.loads(rest)
            note("retrieval-calls", path.decode())
            if path == b"/v1/embeddings":
                value = {"data": [{"index": n, "embedding": [1, 0, 0, 0, 0]} for n, _ in enumerate(payload["input"])]}
            else:
                value = {"results": [{"index": n, "relevance_score": (-1 if "quarter" in text else -5)}
                                     for n, text in enumerate(payload["documents"])]}
            value["usage"] = {"prompt_tokens": 40}
            body = json.dumps(value).encode()
            head(c, "application/json", f"Content-Length: {len(body)}\r\n")
            c.sendall(body)
        elif path == b"/v1/chat/completions":
'''.replace(b"\r\n", b"\\r\\n")
STAND_IN = PROGRAM.replace(b'        if path == b"/v1/chat/completions":\n', ROUTE)


@pytest.fixture(params=("embed", "rerank"))
def station(repo, tmp_path, monkeypatch, request):
    kind = request.param
    task_kind = f"retrieval_{kind}"
    case = Released(repo, tmp_path, access_class="public")
    world = model_authority(tmp_path / "people")
    fixture = shelf(tmp_path / "model", kind, program=STAND_IN)
    fixture.profile["role"] = "repository_analyst"
    fixture.profile["serving"]["memory_bytes"] = 200_000_000
    dates = {"issued_at": "2026-01-01T00:00:00Z", "expires_at": "2027-01-01T00:00:00Z"}
    monkeypatch.setattr(fixture, "receipt", partial(fixture.receipt, measured_at="2025-12-30T00:00:00Z"))
    fixture.sign(world, "admission", fixture.admission(**dates))
    fixture.sign(world, "qualification", fixture.qualification(task_kind=task_kind, **dates))
    registry = fixture.open(world, verify=False)
    m = registry.models()[0]
    (fixture.server / "answers.json").write_text("{}")
    office = StandIn(fixture.base)
    office.pin(tool_pin(m))
    catalogue, places = fixture.write()
    query = {"question": QUESTION, "repo": PRODUCT, "revision": case.revision, "release": case.id, "as_of": None}
    budget = {"memory_bytes": 1_000_000_000, "max_tokens": 4096, "max_wall_ms": 24_000, "max_steps": 8}
    monkeypatch.setattr(search, "registry_from", lambda _: fixture.open(world, verify=False))
    env = {"DSI_HOME": str(case.home)}
    switch = switch_file(env)
    switch.parent.mkdir(exist_ok=True, parents=True)
    set_switch(switch, "enabled")
    arm = {"model": m.id, "profile": m.digest, "role": "repository-analyst"}
    if kind == "embed":
        async def embed(texts, *, signal=None):
            return [[1, 0, 0, 0, 0] if NOTE in text else [0, 1, 0, 0, 0] for text in texts]
        p = SimpleNamespace(
            **pin(m), embed=embed, query_prefix=settings(m)["query_prefix"],
            retrieval_profile={"pin": pin(m), "settings": settings(m), "index_digest": index_digest(m), "task_kind": task_kind},
        )
        opts = {"purpose": "engineering", "audience": "programme"}
        built = run(build_vectors(embedder=p, view=case.store.view(use="embedding", **opts), exclusion=exclusion_for(None, env).digest))
        vectors = fixture.base / "vectors.json"
        vectors.write_text(json.dumps(built))
        vectors.chmod(0o600)
        arm["vectors"] = str(vectors)
        arm["generation"] = built["generation"]
    task = search.search_task(query, registry.digest, m.digest, kind, classification="public", budget=budget, generation=arm.get("generation"))
    who = {"actor": "analyst", "role": arm["role"], "purpose": "answer", "task_id": task}
    (office.places["state"] / "sessions.json").write_text(json.dumps({office.token: list(who.values())}))
    arm["authority"] = str(office.file(sessions=[{**who, "session": office.token}]))
    config = {
        "schema": search.SCHEMA, "catalogue": str(catalogue), "places": str(places), "min-version": "1", "registry_digest": registry.digest,
        "classification": "public", "budget": budget,
        "embed": arm if kind == "embed" else None, "rerank": arm if kind == "rerank" else None,
    }
    file = fixture.base / "search.json"
    file.chmod(0o600) if file.exists() else file.touch(mode=0o600)

    def invoke(learned=True, question=QUESTION, classification="public"):
        file.write_text(json.dumps(config))
        out, err = [], []
        argv = ["--website", str(case.repo.dir), "--repo", PRODUCT, "--revision", case.revision, "--release", case.id, "--knowledge", str(case.file), "--json"]
        if learned:
            argv += ["--retrieval", str(file), "--classification", classification]
        run(ask_command([*argv, question], SimpleNamespace(out=out.append, err=err.append), env=env, clock=lambda: case.ch.time))
        pids = fixture.server / "pids"
        assert not pids.exists() or all(gone(int(pid)) for pid in pids.read_text().splitlines())
        bundle = [json.loads(e.removeprefix("retrieval ")) for e in err if e.startswith("retrieval ")]
        assert office.token not in "".join(out + err)
        return json.loads("".join(out)), bundle[0] if bundle else None

    return kind, case, fixture, invoke


def test_the_offline_entry_calls_only_the_selected_qualified_port_and_cleans_up(station):
    kind, _, fixture, invoke = station
    default, control = invoke(learned=False)
    assert default["evidence"] and control is None and not (fixture.server / "pids").exists()
    found, receipt = invoke()
    assert receipt["unavailable"] == {}, (receipt, found["gaps"])
    assert receipt["operations"][kind]["dispatched"] > 0 and found["evidence"]
    observed = (fixture.server / "retrieval-calls").read_text().splitlines()
    assert set(observed) == {"/v1/embeddings" if kind == "embed" else "/v1/rerank"}


def test_an_unrelated_session_gets_no_inference(station):
    kind, _, fixture, invoke = station
    result, report = invoke(question=QUESTION + " About this market.")
    assert report["unavailable"] == {kind: "search_session_mismatch"}
    assert f"retrieval_{kind}_search_session_mismatch" in result["gaps"]
    assert not (fixture.server / "pids").exists()


def test_a_question_outside_the_authorized_classification_does_not_start_the_port(station):
    _, _, fixture, invoke = station
    with pytest.raises(DsiError) as refused:
        invoke(classification="restricted")
    assert refused.value.code == "search_question_outside_scope"
    assert not (fixture.server / "pids").exists()


def test_an_expired_model_qualification_never_starts_the_selected_port(station):
    kind, case, fixture, invoke = station
    case.ch.time = utc_ms("2028-01-01T00:00:00Z")
    result, report = invoke()
    assert report["unavailable"] == {kind: "search_model_not_qualified"}
    assert f"retrieval_{kind}_search_model_not_qualified" in result["gaps"]
    assert not (fixture.server / "pids").exists()


def test_a_substituted_index_or_runtime_has_a_typed_unavailable_arm(station):
    kind, _, fixture, invoke = station
    if kind == "embed":
        path = fixture.base / "vectors.json"
        index = json.loads(path.read_text())
        next(iter(index["entries"].values()))["vector"] = [0, 0, 1, 0, 0]
        index["generation"] = _generation(index)
        path.write_text(json.dumps(index))
        why = "search_index_incompatible"
    else:
        (fixture.server / "mode").write_text("other-build")
        why = "search_served_identity_changed"
    _, report = invoke()
    assert report["unavailable"] == {kind: why}
    assert not (fixture.server / "retrieval-calls").exists()


def test_withdrawn_evidence_reaches_neither_the_port_nor_the_answer(station):
    kind, case, fixture, invoke = station
    case.ch.time += 60_000
    case.store.apply_notice(case.ch.notice({"records": [{"record_id": r["record_id"], "reason_code": "incorrect"} for r in case.records]}))
    found, receipt = invoke()
    assert research(found) == []
    assert receipt["operations"][kind]["dispatched"] == 0
    assert not (fixture.server / "retrieval-calls").exists()


def test_learned_search_can_offer_a_paraphrase_outside_the_lexical_shortlist():
    query = "How often do reserve reviews happen?"
    documents = pool([
        doc("a", "There are 4 scheduled examinations per calendar year."),
        doc("z", "How often do reserve reviews happen remains a question for the next board meeting."),
    ])

    async def embed(texts, *, signal=None):
        return [[1, 0] if text.startswith("query: ") or "examinations" in text else [0, 1] for text in texts]

    embedder = SimpleNamespace(name="synthetic", version="1", model_digest="1" * 64, dim=2, query_prefix="query: ", embed=embed)
    vectors = run(build_vectors(embedder=embedder, view=documents["store"].view(use="embedding")))
    for ports, expected in ((search.SearchPorts(), []), (search.SearchPorts(embedder=embedder, vectors=vectors), ["doc.a"])):
        retrieve = create_retriever(documents=documents, exclusion=NONE, **ports.options(), config={**ports.settings(), "depth": 2})
        result = ask(retrieve, query)
        assert [p["id"] for p in result["passages"] if p["supported"]] == expected, result
        if expected:
            assert next(p["ranks"] for p in result["passages"] if p["id"] == "doc.a") == {"learned": 1}
        else:
            assert result["unsupported"] == ["doc.z"]


def test_withdrawal_after_ranking_removes_the_result_even_with_a_high_score():
    documents = pool([doc("policy", "A stale oracle can produce an outdated price feed.")])

    async def score(query, texts, *, signal=None):
        documents["store"].withdraw("doc.policy")
        return [100] * len(texts)

    ports = search.SearchPorts(reranker=SimpleNamespace(name="withdrawing", version="1", score=score, allows_passage=lambda _: True))
    retrieve = create_retriever(documents=documents, exclusion=NONE, **ports.options(), config=ports.settings())
    result = ask(retrieve, "What can a stale oracle produce?")
    assert result["passages"] == []
    assert {"id": "doc.policy", "reason": "withdrawn_during_query"} in result["excluded"]


@pytest.mark.parametrize("kind", ["embed", "rerank"])
def test_search_cancellation_waits_for_the_active_port(kind):
    async def go():
        started, stopped = asyncio.Event(), asyncio.Event()
        token = CancelToken()

        async def hold(*_args, signal=None):
            assert signal is token
            started.set()
            try:
                await asyncio.Future()
            finally:
                stopped.set()

        documents = pool([doc("policy", "A stale oracle can produce an outdated price feed.")])
        if kind == "embed":
            query_port = ConceptEmbedder()
            vectors = await build_vectors(embedder=query_port, view=documents["store"].view(use="embedding"))
            query_port.embed = hold
            ports = search.SearchPorts(embedder=query_port, vectors=vectors)
        else:
            ports = search.SearchPorts(reranker=SimpleNamespace(name="blocking", version="1", score=hold))
        retrieve = create_retriever(documents=documents, exclusion=NONE, **ports.options(), config=ports.settings())
        pending = asyncio.create_task(retrieve.search(query="What makes the oracle stale?", as_of=AT, revision=REVISION, signal=token))
        try:
            await asyncio.wait_for(started.wait(), 2)
        finally:
            token.cancel("operator_cancelled")
        with pytest.raises(Cancelled, match="operator_cancelled"):
            await pending
        assert stopped.is_set()

    run(go())
