"""A signed release binds bytes. Admitted provenance and replay bind the claims about those bytes."""

import asyncio
from dataclasses import replace

import pytest
from knowledge.knowledge_support import USE, Channel

from dsi_intelligence.assistant.retrieval import release_id
from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.protocols.evidence import Deployment, EvidenceResolver, Observation, ReplayPoint
from dsi_intelligence.protocols.profile_evidence import resolve_entries

WHEN = "2026-03-01T00:00:00Z"
LATER = "2026-04-01T00:00:00Z"
SEEN = "2026-02-01T00:00:00Z"
SUBJECT = Deployment("eip155:1", "fixture", "3.0", "pool")


@pytest.fixture
def witness(tmp_path):
    channel = Channel(tmp_path / "channel")
    store, _ = channel.ready([
        {"path": path, "data": text, "source_state": "verified", "access_class": "public"}
        for path, text in (("alpha.txt", "A first syndicated observation."),
                           ("mirror.txt", "The alternate wording of an upstream observation."),
                           ("independent.txt", "An independent factual observation."))
    ])
    view = store.view(**USE)
    entries = {p["text"].strip(): p for p in view["passages"]}
    first, mirror, other = (entries[text] for text in
                            ("A first syndicated observation.", "The alternate wording of an upstream observation.", "An independent factual observation."))
    release = release_id(view["release"])
    rows = {p["id"]: [Observation(release, p["id"], p["digest"], SUBJECT, SEEN, SEEN, digest(["observation", p["digest"]]), (101, "block-a"))]
            for p in view["passages"]}
    providers = {key: ("independent" if p is other else "one-provider") for p in view["passages"] for key in p["lineage"]}
    block = [ReplayPoint("eip155:1", 101, "block-a", "parent", SEEN, SEEN, "finalized", digest("replay.a"), WHEN)]
    resolver = EvidenceResolver(store=store, release=release, **USE,
                                observations=lambda _release, record, _relation: rows[record],
                                replay=lambda _chain, _height, cutoff: replace(block[0], cutoff=cutoff),
                                provider=lambda key, _: providers.get(key))
    return resolver, channel, store, (first, mirror, other), rows, providers, block


def got(resolver, passage, **over):
    options = {"at": WHEN, "known_at": WHEN, **over}
    return resolver.resolve(passage["id"], passage["citation"], passage["digest"], **options)


def test_different_names_and_text_from_one_provider_only_count_once(witness):
    resolver, _, _, passages, _, providers, _ = witness
    first, mirror, other = (got(resolver, p) for p in passages)
    assert first.origin == mirror.origin != other.origin
    assert len({first.origin, other.origin}) == 2
    assert first.identity == SUBJECT and first.finality == "finalized" and first.block.parent_hash == "parent"
    assert first.provenance_digest != mirror.provenance_digest
    del providers[passages[2]["lineage"][0]]
    with pytest.raises(DsiError, match="upstream_origin_unknown"):
        got(resolver, passages[2])


def test_cutoff_provisional_reorg_staleness_and_exact_identity(witness):
    resolver, _, _, (first, _, _), rows, _, block = witness
    old = got(resolver, first)
    with pytest.raises(DsiError, match="deployment_identity_mismatch"):
        got(resolver, first, expected=replace(SUBJECT, chain_id="eip155:10"))
    with pytest.raises(DsiError, match="stale_observation"):
        got(resolver, first, max_age_seconds=10)
    block[0] = replace(block[0], finality="observed")
    with pytest.raises(DsiError, match="not_finalized"):
        got(resolver, first)
    assert got(resolver, first, require_finalized=False).finality == "unfinalized"
    block[0] = replace(block[0], hash="replacement")
    with pytest.raises(DsiError, match="reorged"):
        got(resolver, first, known_at=LATER)
    block[0] = old.block
    rows[first["id"]].append(replace(rows[first["id"]][0], known_at=LATER, identity=replace(SUBJECT, version="4")))
    assert got(resolver, first) == old
    with pytest.raises(DsiError, match="ambiguous_observation"):
        got(resolver, first, known_at=LATER)


def test_impossible_block_lineage_cannot_establish_finality(witness):
    resolver, _, _, (first, _, _), _, _, block = witness
    original = block[0]
    for mismatch in ({"parent_hash": original.hash}, {"known_at": "2026-01-31T23:59:59Z"}):
        block[0] = replace(original, **mismatch)
        with pytest.raises(DsiError, match="block_lineage_unknown"):
            got(resolver, first)


def test_locator_statement_release_and_passage_are_bound(witness):
    resolver, channel, store, (first, _, _), rows, _, _ = witness
    with pytest.raises(DsiError, match="passage_identity_mismatch"):
        resolver.resolve(first["id"], first["citation"], digest("substituted bytes"), at=WHEN, known_at=WHEN)
    slot = digest(["pool", "priced_by", "oracle"])
    rows[first["id"]] = [replace(rows[first["id"]][0], relation_digest=slot, locator="characters 0 to 10")]
    assert got(resolver, first, relation_digest=slot, locator="characters 0 to 10").identity == SUBJECT
    with pytest.raises(DsiError, match="observation_not_admitted"):
        got(resolver, first, relation_digest=slot, locator="characters 0 to 11")
    with pytest.raises(DsiError, match="unverified_locator"):
        got(resolver, first, relation_digest=slot, locator="characters 0 to 900")
    channel.revoke(store, {"records": [{"record_id": first["id"], "reason_code": "incorrect"}]})
    with pytest.raises(DsiError, match="release_changed"):
        got(resolver, first, relation_digest=slot, locator="characters 0 to 10")


def test_profile_entries_ignore_caller_summaries_and_keep_redacted_proofs(witness):
    resolver, _, _, (first, mirror, _), _, _, block = witness
    task = {"release": resolver.release, "as_of": WHEN, "classification": "public",
            "subject": {"protocol": "fixture", "deployment": "pool", "chain_ids": ["eip155:1"], "version": "3.0"}}
    inputs = [(p["id"], {"text": p["text"], "evidence": {"id": p["id"], "content_digest": p["digest"], "classification": "public",
               "admission": "admitted", "citations": [p["citation"]]}, "about": {"upstream_group": "caller-invented", "finality": "finalized"}})
              for p in (first, mirror)]
    kept, omitted, proofs = resolve_entries(resolver, task, inputs, require_finalized=True)
    assert not omitted and len(proofs) == 2 and kept[0]["about"]["upstream_group"] == kept[1]["about"]["upstream_group"]
    assert kept[0]["about"]["upstream_group"] != "caller-invented"
    block[0] = replace(block[0], finality="observed")
    kept, omitted, proofs = resolve_entries(resolver, task, inputs, require_finalized=True)
    assert not kept and not proofs and [o["reason"] for o in omitted] == ["not_finalized", "not_finalized"]


def test_mirrors_alone_stop_specialist_dispatch(witness):
    from types import SimpleNamespace

    from dsi_intelligence.protocols.profile_evidence import run_verified_specialist
    from dsi_intelligence.specialists.profiles.demo import CTX, task

    resolver, _, _, passages, _, _, block = witness
    given = task("protocol-intelligence", "version-difference", "How do the versions of the fixture differ?",
                 as_of=WHEN, release=resolver.release, subject={"protocol": "fixture", "deployment": None, "chain_ids": ["eip155:1"], "version": None})
    inputs = []
    for p in passages:
        evidence = {
            "schema": "dsi.evidence.v1", "id": p["id"], "content_digest": p["digest"], "classification": "public",
            "admission": "admitted", "citations": [p["citation"]], "kind": "research", "trust": "reviewed",
            "summary": "Public synthetic fixture", "produced_by": {"id": "tool.fixture", "kind": "tool", "role": "verification-runner"},
            "produced_at": SEEN, "parents": [],
        }
        inputs.append((p["id"], {"text": p["text"], "evidence": evidence, "proposal": None}))
    seen = []

    async def infer(**request):
        seen.append(request)
        return {"ok": True, "json": {"claims": [], "uncertainty": [], "missing": []}, "run": {}, "tool_proposals": []}

    def verify(citation, text, **_):
        return None if any(p["citation"] == citation and p["text"] == text for p in passages) else "different_citation"

    port = SimpleNamespace(verify=verify)
    ctx = {**CTX, "started_at": WHEN, "clock": lambda: WHEN}
    mirror = asyncio.run(run_verified_specialist(given, resolver=resolver, entries=inputs[:2], ctx=ctx, infer=infer, port=port))
    assert not seen and mirror["result"]["answer"]["abstention_reason"] == "too_few_independent_sources"
    positive = asyncio.run(run_verified_specialist(given, resolver=resolver, entries=[inputs[0], inputs[2]], ctx=ctx, infer=infer, port=port))
    assert len(seen) == 1 and len(positive["provenance_digests"]) == 2
    block[0] = replace(block[0], finality="observed")
    provisional = asyncio.run(run_verified_specialist(given, resolver=resolver, entries=inputs, ctx=ctx, infer=infer, port=port))
    assert len(seen) == 1 and [r["reason"] for r in provisional["omitted"]] == ["not_finalized"] * 3
