"""Warm results and passage storage have different lifetimes."""

from types import SimpleNamespace

import pytest
from retrieval.retrieval_support import NONE, ask, doc, ids, pool, run

from dsi_intelligence.retrieval.retriever import create_retriever
from dsi_intelligence.retrieval.vectors import build_vectors


def test_a_new_query_prefix_refreshes_ranking_without_reembedding():
    seen = []

    async def embed(texts, *, signal=None):
        seen.extend(texts)
        return [[0, 1] if text.startswith("second:") or "second passage" in text else [1, 0] for text in texts]

    documents = pool([doc("a", "Reserve policy first passage."), doc("b", "Reserve policy second passage.")])
    port = SimpleNamespace(name="same", version="1", model_digest="a" * 64, dim=2, learned=True, query_prefix="first:", embed=embed)
    view = documents["store"].view(use="embedding")
    vectors = run(build_vectors(embedder=port, view=view))
    kwargs = dict(documents=documents, exclusion=NONE, embedder=port, vectors={"documents": vectors}, config={"arms": ["learned"]})
    r = create_retriever(**kwargs)
    assert ids(ask(r, "reserve policy")) == ["doc.a"]
    assert ask(r, "reserve policy")["cached"]
    port.query_prefix = "second:"
    warm = ask(r, "reserve policy")
    cold = ask(create_retriever(**kwargs), "reserve policy")
    assert warm == cold and ids(warm) == ["doc.b"]
    assert len(seen) == 5
    assert run(build_vectors(embedder=port, view=view, previous=vectors))["reused"] == 2
    assert len(seen) == 5


@pytest.mark.parametrize("change", ["artifact", "settings"])
def test_reranker_identity_is_in_the_result_pin(change):
    documents = pool([doc("a", "Reserve policy first."), doc("b", "Reserve policy second.")])
    calls = []

    async def score(_q, texts, *, signal=None):
        calls.append(1)
        return [float(j if len(calls) == 1 else -j) for j in range(len(texts))]

    port = SimpleNamespace(name="same", version="1", model_digest="a" * 64, preprocessing={"order": "first"}, score=score)
    r = create_retriever(documents=documents, exclusion=NONE, reranker=port)
    before = r._pinned()
    first = ask(r, "reserve policy")
    assert ask(r, "reserve policy")["cached"]
    if change == "artifact":
        port.model_digest = "b" * 64
    else:
        port.preprocessing = {"order": "second"}
    second = ask(r, "reserve policy")
    assert r._pinned() != before
    assert not second["cached"] and len(calls) == 2
    assert ids(second) == list(reversed(ids(first)))
    cold = create_retriever(documents=documents, exclusion=NONE, reranker=port)
    assert second == ask(cold, "reserve policy") and len(calls) == 3


def test_registered_query_profile_changes_keep_the_same_passage_index():
    seen = []

    async def embed(texts, *, signal=None):
        seen.extend(texts)
        return [[1, 0] for _ in texts]

    def fitted(prefix, profile_digest):
        pin = {"name": "same", "version": "1", "model_digest": profile_digest, "dim": 2}
        return SimpleNamespace(
            **pin, query_prefix=prefix, embed=embed,
            retrieval_profile={"pin": pin, "settings": {"query_prefix": prefix}, "index_digest": "b" * 64, "task_kind": "retrieval_search"},
        )

    documents = pool([doc("a", "Reserve policy first passage.")])
    view = documents["store"].view(use="embedding")
    first = fitted("first:", "a" * 64)
    index = run(build_vectors(embedder=first, view=view))
    second = fitted("second:", "c" * 64)
    assert run(build_vectors(embedder=second, view=view, previous=index))["reused"] == 1
    assert len(seen) == 1
    bound = create_retriever(documents=documents, exclusion=NONE, embedder=second, vectors={"documents": index}, config={"arms": ["learned"]})
    assert ids(ask(bound, "reserve policy")) == ["doc.a"]
    second.query_prefix = "unauthorized:"
    denied = ask(bound, "reserve policy")
    assert denied["code"] == "retrieval_model_unavailable" and denied["degraded"] == ["learned:retrieval_profile_mismatch"]
    assert seen[-1] == "second:reserve policy"


def test_vector_generation_rejects_tampering_and_uses_an_immutable_snapshot():
    from dsi_intelligence.retrieval.vectors import verified_index

    async def embed(texts, *, signal=None):
        return [[1, 0] for _ in texts]

    port = SimpleNamespace(name="same", version="1", model_digest="a" * 64, dim=2, embed=embed)
    d = pool([doc("a", "Reserve policy first passage.")])
    vector = run(build_vectors(embedder=port, view=d["store"].view(use="embedding")))
    held = verified_index(vector)
    vector["entries"]["doc.a"]["vector"][:] = [0, 1]
    assert held["entries"]["doc.a"]["vector"] == (1, 0)
    assert verified_index(vector)["problem"] == "vectors_unverified"
    other = create_retriever(documents=d, exclusion=NONE, vectors={"documents": vector}, embedder=port, config={"arms": ["learned"]})
    assert ask(other, "reserve policy")["degraded"] == ["documents:vectors_unverified"]


def test_a_current_signed_view_must_match_notice_audience_and_exclusion():
    from dsi_intelligence.retrieval.identity import view_rights
    from dsi_intelligence.retrieval.vectors import vector_problem

    async def embed(texts, *, signal=None):
        return [[1, 0] for _ in texts]

    port = SimpleNamespace(name="same", version="1", model_digest="a" * 64, dim=2, embed=embed)
    d = pool([doc("a", "Reserve policy first passage.")])
    view = {**d["store"].view(use="embedding"), "purpose": "engineering", "audience": "programme"}
    index = run(build_vectors(embedder=port, view=view, exclusion=NONE.digest))
    assert vector_problem(index, port, view["release"], rights=view_rights(view, NONE.digest)) is None
    changed = {**view, "notice": {"sequence": 2, "sha256": "d" * 64}}
    assert vector_problem(index, port, view["release"], rights=view_rights(changed, NONE.digest)) == "vectors_rights_changed"
    assert vector_problem(index, port, view["release"], rights=view_rights(view, "e" * 64)) == "vectors_rights_changed"
    assert vector_problem(index, port, view["release"], rights=view_rights({**view, "audience": "other"}, NONE.digest)) == "vectors_rights_changed"


def signed_view(documents):
    store = documents["store"]

    def view(*, purpose, audience, use="rag"):
        return {**store.view(use=use), "purpose": purpose, "audience": audience}

    def recheck(previous, ids):
        current = view(purpose=previous["purpose"], audience=previous["audience"])
        same = all(current[field] == previous[field] for field in ("release", "notice"))
        return {**store.recheck(previous, ids), "same_state": same}

    return {**documents, "store": SimpleNamespace(view=view, recheck=recheck)}


@pytest.mark.parametrize("field", ["audience", "purpose"])
def test_a_warm_ranking_cannot_bypass_scope_checks(field):
    seen = []

    async def embed(texts, *, signal=None):
        seen.extend(texts)
        return [[1, 0] for _ in texts]

    source = signed_view(pool([doc("a", "Reserve policy first passage.")]))
    port = SimpleNamespace(name="same", version="1", model_digest="a" * 64, dim=2, embed=embed)
    view = source["store"].view(use="embedding", audience=source["audience"], purpose=source["purpose"])
    index = run(build_vectors(embedder=port, view=view, exclusion=NONE.digest))
    kwargs = dict(documents=source, exclusion=NONE, embedder=port, vectors={"documents": index}, config={"arms": ["learned"]})
    r = create_retriever(**kwargs)
    assert ids(ask(r, "reserve policy")) == ["doc.a"]
    assert ask(r, "reserve policy")["cached"]
    source[field] = "different"
    warm = ask(r, "reserve policy")
    assert warm == ask(create_retriever(**kwargs), "reserve policy")
    assert ids(warm) == [] and warm["degraded"] == ["documents:vectors_rights_changed"] and len(seen) == 2


@pytest.mark.parametrize("change", ["notice", "release"])
def test_a_release_state_change_during_reranking_invalidates_the_rank_even_if_its_top_passage_survives(change):
    underlying = pool([doc("a", "The reserve policy has 4 checks."), doc("b", "The reserve policy has 8 checks.")])
    source = signed_view(underlying)
    calls = []

    async def score(_q, texts, *, signal=None):
        calls.append(texts)
        if change == "notice":
            underlying["store"].withdraw("doc.b")
        elif len(calls) == 1:
            underlying["store"]._release = {"generation": 2, "manifest_sha256": "1" * 64}
        return [1 for _ in texts]

    reranker = SimpleNamespace(name="scope", version="1", score=score, allows_passage=lambda _: True)
    r = create_retriever(documents=source, exclusion=NONE, reranker=reranker)
    stale = ask(r, "reserve policy")
    assert stale["code"] == "retrieval_release_changed" and stale["passages"] == [] and r._cache == {}
    fresh = ask(r, "reserve policy")
    assert len(calls) == 2 and ids(fresh) == (["doc.a"] if change == "notice" else ["doc.a", "doc.b"])


def test_a_warm_rerank_rechecks_per_passage_permissions():
    documents = pool([doc("a", "The reserve policy has 4 checks."), doc("b", "The reserve policy has 8 checks.")])
    authorized = {"doc.a", "doc.b"}
    received = []

    async def score(_q, texts, *, signal=None):
        received.append(texts)
        return [i for i in range(len(texts))]

    reranker = SimpleNamespace(name="scope", version="1", score=score, allows_passage=lambda p: p["id"] in authorized)
    kwargs = dict(documents=documents, exclusion=NONE, reranker=reranker)
    r = create_retriever(**kwargs)
    assert ask(r, "reserve policy")["status"] == "ok"
    assert ask(r, "reserve policy")["cached"]
    authorized.remove("doc.b")
    warm = ask(r, "reserve policy")
    assert warm == ask(create_retriever(**kwargs), "reserve policy")
    assert received[1:] == [["The reserve policy has 4 checks."]] * 2
