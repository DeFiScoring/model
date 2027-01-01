"""Historical workflow rights over invented observations and a signed fixture release."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace

import pytest
from datasets.dataset_support import build, grant, row, scope
from knowledge.knowledge_support import NONE, decision_for, iso
from workflows.test_domain import ONE, SWAP, Client, Domain

from dsi_intelligence.core.canonical import canonical, digest, sha256
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.datasets.materials import from_observations
from dsi_intelligence.datasets.use import use_subject
from dsi_intelligence.workflows import running
from dsi_intelligence.workflows.cohort import SCHEMA, HistoricalCohorts, HistoricalState, Review
from dsi_intelligence.workflows.domain import run_domain
from dsi_intelligence.workflows.flow import Replay, Tape


class PrivateClient(Client):
    def calculate(self, question, *, classification):
        assert classification == "internal"
        return super().calculate(question, classification="public")


DEPLOYMENT = "heron-v1-mainnet"
VERSION = "1.0"


@pytest.fixture
def historical(repo, tmp_path, monkeypatch):
    case = Domain(repo, tmp_path)
    case.prepare()
    case.client = PrivateClient()
    monkeypatch.setattr(running, "connect", lambda *_args, **_kw: case.client)
    current, seen = iso(case.ch.time), iso(case.ch.time - 60_000)
    observed, published = iso(case.ch.time - 62_000), iso(case.ch.time - 61_000)
    view = case.store.view(use="indexing", purpose="research", audience="programme")
    observation = row("0", seen, event=observed, fetched_at=current, values=SWAP,
                      scope=scope(network=ONE, protocol="Heron", deployment=DEPLOYMENT, version=VERSION))
    materials = from_observations([observation], grants=[grant("feed", issued_at=seen, expires_at=iso(case.ch.time + 60_000))], role="quantitative-risk")
    [material] = materials
    evidence = {
        "id": material["id"],
        "digest": material["digest"],
        "basis": "observed",
        "chain_id": ONE,
        "block": {"position": 11, "hash": "0x" + "e" * 64},
        "finality": "final",
        "observed_at": observed,
        "known_at": seen,
    }
    chain_evidence = {material["id"]: {**evidence, "published_at": published}}
    call = {"method": "liquidity.constant_product", "chain_id": ONE, "numeraire": None, "inputs": SWAP, "evidence": [evidence]}
    data = canonical({"schema": "dsi.workflow-input.v1", "about": {}, "calls": [call]}).encode()
    manifest = build(materials, purpose="research", at=current, as_of=case.as_of, release=view["release"])["manifest"]
    reference = {
        "schema": SCHEMA,
        "manifest": manifest["digest"],
        "context_manifest": None,
        "audience": "programme",
        "release": view["release"]["manifest_sha256"],
        "generation": view["release"]["generation"],
        "notice": view["notice"]["sha256"],
        "notice_sequence": view["notice"]["sequence"],
        "chain_evidence": digest(chain_evidence),
    }
    case.cohort.write_bytes(data)
    request = case.request(input={"data": "historical", "sha256": sha256(data), "reference": reference},
                           subject={"protocol": "Heron", "chain_ids": [ONE], "deployment": DEPLOYMENT, "version": VERSION})
    decision = decision_for(use_subject(manifest), decided_at=seen, expires_at=iso(case.ch.time + 60_000))
    state = HistoricalState(
        case.store, materials, NONE, Review(manifest, decision, "builder-1"), chain_evidence, frozenset()
    )

    def authenticate(envelope, context):
        assert envelope["subject"]["digest"] == digest(context["subject"])
        return envelope

    options = {"knowledge": str(case.knowledge), "website": str(case.repo.dir), "domain-tools": "fixture"}
    parts = running._parts(request, options, env={"DSI_HOME": str(case.home)}, clock=lambda: case.ch.time)
    return case, request, data, parts, state, authenticate


def test_private_calculation_is_bound_to_a_live_dataset_and_never_relabeled(historical):
    case, request, data, parts, state, authenticate = historical
    resolver = HistoricalCohorts(current=lambda _: state, authenticate=authenticate, now=lambda: iso(case.ch.time))
    files = asyncio.run(run_domain(request, data, parts=parts, tape=Tape(lambda: iso(case.ch.time), None), historical=resolver))
    report = json.loads(files["report.json"])
    assert report["qualification"]["data"] == "historical"
    assert report["cohort_admission"]["dataset"] == state.compute.manifest["digest"]
    assert report["cohort_admission"]["chain_evidence"] == digest(state.chain_evidence)
    assert report["cohort_admission"]["compute_permit"] == digest(state.compute.decision)
    assert report["steps"][2]["status"] == "passed" and len(case.client.asked) == 1
    assert json.loads(files["calculation.ndjson"])["synthetic"] is False


def test_private_input_without_model_context_rights_never_dispatches(historical):
    case, request, data, parts, state, authenticate = historical

    async def unavailable(**_):
        pytest.fail("inference must not run")

    resolver = HistoricalCohorts(current=lambda _: state, authenticate=authenticate, now=lambda: iso(case.ch.time))
    files = asyncio.run(run_domain(request, data, parts=parts, tape=Tape(lambda: iso(case.ch.time), unavailable), historical=resolver))
    report = json.loads(files["report.json"])
    assert report["reason"] == "cohort_model_context_not_approved"
    assert case.client.asked == []
    assert files["cohort.json"] == b"" and "calculation.ndjson" not in files


def test_pinned_rights_and_source_identity_mismatches_refuse(historical):
    case, request, data, _, state, authenticate = historical
    [id] = state.chain_evidence
    verified = state.chain_evidence[id]
    substituted = build(state.materials, name="other-review", purpose="research", at=iso(case.ch.time), as_of=case.as_of,
                        release=state.compute.manifest["release"])["manifest"]
    for found, reason in (
        (replace(state, compute=replace(state.compute, manifest=substituted)), "cohort_manifest_mismatch"),
        (replace(state, materials=[]), "cohort_no_longer_available"),
        (replace(state, chain_evidence={id: {**verified, "chain_id": "eip155:2"}}), "cohort_wrong_chain"),
        (replace(state, chain_evidence={id: {**verified, "known_at": iso(case.ch.time + 60_000)}}), "cohort_after_as_of"),
        (replace(state, exclusion=replace(NONE, ids=frozenset({id}))), "cohort_evaluation_material"),
        (replace(state, chain_evidence={id: {**verified, "published_at": verified["known_at"]}}), "cohort_evidence_changed"),
    ):
        with pytest.raises(DsiError, match=reason):
            HistoricalCohorts(current=lambda _: found, authenticate=authenticate, now=lambda: iso(case.ch.time)).resolve(request, data, model=False)
    with pytest.raises(DsiError, match="cohort_changed"):
        HistoricalCohorts(current=lambda _: state, authenticate=authenticate, now=lambda: iso(case.ch.time)).resolve(request, data + b" ", model=False)


@pytest.mark.parametrize(("field", "substituted", "reason"), [
    ("deployment", None, "cohort_deployment_unpinned"),
    ("deployment", "heron-other-market", "cohort_wrong_deployment"),
    ("version", "2.0", "cohort_wrong_deployment"),
])
def test_historical_request_must_pin_the_admitted_deployment(historical, field, substituted, reason):
    case, request, data, _, state, authenticate = historical
    request["subject"][field] = substituted
    resolver = HistoricalCohorts(current=lambda _: state, authenticate=authenticate, now=lambda: iso(case.ch.time))
    with pytest.raises(DsiError, match=reason):
        resolver.resolve(request, data, model=False)


def test_notice_change_during_authentication_cannot_publish_an_admission(historical):
    case, request, data, _, state, authenticate = historical

    def changed(decision, standing):
        checked = authenticate(decision, standing)
        state.store.apply_notice(case.ch.notice())
        return checked

    resolver = HistoricalCohorts(current=lambda _: state, authenticate=changed, now=lambda: iso(case.ch.time))
    with pytest.raises(DsiError, match="cohort_release_changed"):
        resolver.resolve(request, data, model=False)


def test_late_revocation_discards_the_calculation_and_the_private_input(historical):
    case, request, data, parts, state, authenticate = historical
    [id] = state.chain_evidence
    resolver = HistoricalCohorts(current=lambda _: replace(state, withdrawn=frozenset({id})) if case.client.asked else state, authenticate=authenticate, now=lambda: iso(case.ch.time))
    files = asyncio.run(run_domain(request, data, parts=parts, tape=Tape(lambda: iso(case.ch.time), None), historical=resolver))
    report = json.loads(files["report.json"])
    assert len(case.client.asked) == 1
    assert report["status"] == "refused" and report["reason"] == "cohort_withdrawn"
    assert report["calculation"] is None and report["cohort_admission"] is None and files["cohort.json"] == b""
    assert "calculation.ndjson" not in files


def test_replay_rechecks_expired_rights_at_live_time(historical):
    case, request, data, parts, state, authenticate = historical
    live = iso(case.ch.time)
    resolver = HistoricalCohorts(current=lambda _: state, authenticate=authenticate, now=lambda: live)
    first = asyncio.run(run_domain(request, data, parts=parts, tape=Tape(lambda: live, None), historical=resolver))
    live = iso(case.ch.time + 60_001)
    replayed = asyncio.run(run_domain(request, data, parts=parts, tape=Replay(json.loads(first["record.json"])), historical=resolver))
    report = json.loads(replayed["report.json"])
    assert report["status"] == "refused" and "expired" in report["reason"]
    assert len(case.client.asked) == 1 and replayed["cohort.json"] == b"" and "calculation.ndjson" not in replayed


def test_release_or_notice_cannot_roll_back(historical):
    case, request, data, _, state, authenticate = historical
    resolver = HistoricalCohorts(current=lambda _: state, authenticate=authenticate, now=lambda: iso(case.ch.time))
    request["input"]["reference"]["notice_sequence"] += 1
    with pytest.raises(DsiError, match="cohort_generation_rollback"):
        resolver.resolve(request, data, model=False)


def test_compute_and_context_require_independent_review_for_the_same_rows(historical):
    case, request, data, _, state, authenticate = historical
    now = iso(case.ch.time)
    expected = state.compute.manifest
    context = build(
        state.materials, name="retrieval-review", purpose="retrieval", grant_purpose="research", as_of=case.as_of, at=now, release=expected["release"],
    )["manifest"]
    request["input"]["reference"]["context_manifest"] = context["digest"]
    context_review = Review(context, decision_for(use_subject(context), decided_at=iso(case.ch.time - 60_000)), "builder-1")
    permitted = replace(state, context=context_review)
    resolver = HistoricalCohorts(current=lambda _: permitted, authenticate=authenticate, now=lambda: now)
    assert resolver.resolve(request, data, model=True)["context_permit"] == digest(context_review.decision)
    permitted = replace(permitted, context=replace(context_review, decision=state.compute.decision))
    with pytest.raises(DsiError, match="use_not_approved"):
        HistoricalCohorts(current=lambda _: permitted, authenticate=lambda envelope, _: envelope, now=lambda: now).resolve(request, data, model=True)


def test_late_correction_known_at_the_cutoff_invalidates_the_original_manifest(historical):
    case, request, data, _, state, authenticate = historical
    [original] = state.materials
    corrected = {**original, "id": "obs.corrected", "correction_of": original["id"]}
    changed = replace(state, materials=[original, corrected])
    with pytest.raises(DsiError, match="cohort_corrected"):
        HistoricalCohorts(current=lambda _: changed, authenticate=authenticate, now=lambda: iso(case.ch.time)).resolve(request, data, model=False)


def test_operator_runs_and_replays_with_live_rights(historical):
    from types import SimpleNamespace

    from dsi_intelligence.workflows.command import run

    case, request, data, _, state, authenticate = historical
    live = state
    resolver = HistoricalCohorts(current=lambda _: live, authenticate=authenticate, now=lambda: iso(case.ch.time))
    name = case.base / "private-request.json"
    name.write_bytes(canonical(request).encode())
    common = ["--domain-tools", "fixture", "--knowledge", str(case.knowledge), "--json"]
    env = {"DSI_HOME": str(case.home), "DSI_WEBSITE_REPO": str(case.repo.dir)}

    def invoke(*args, historical=None):
        output = []
        io = SimpleNamespace(out=output.append, err=lambda _: None)
        code = asyncio.run(run([*args, *common], io, env=env, clock=lambda: case.ch.time, historical=historical))
        return code, json.loads("".join(output))

    _, attempt = invoke("run", str(name), "--cohort", str(case.cohort), historical=resolver)
    assert attempt["report"]["cohort_admission"]["dataset"] == state.compute.manifest["digest"]
    assert len(case.client.asked) == 1
    assert invoke("replay", attempt["bundle"], historical=resolver)[1]["same"]
    assert len(case.client.asked) == 2

    reissued = decision_for(use_subject(state.compute.manifest), decided_at=iso(case.ch.time - 60_000),
                            expires_at=iso(case.ch.time + 30_000))
    live = replace(state, compute=replace(state.compute, decision=reissued))
    code, changed = invoke("replay", attempt["bundle"], historical=resolver)
    assert (code, changed["reason"]) == (3, "cohort_admission_changed")
    assert len(case.client.asked) == 2

    live = replace(state, withdrawn=frozenset(state.chain_evidence))
    code, denied = invoke("replay", attempt["bundle"], historical=resolver)
    assert (code, denied["same"], denied["status"], denied["reason"]) == (3, False, "refused", "cohort_withdrawn")
    assert len(case.client.asked) == 2
    assert data.decode() not in json.dumps(denied)
    with pytest.raises(DsiError, match="cohort_rights_not_checked"):
        invoke("replay", attempt["bundle"])


def test_revocation_between_two_calculations_stops_the_second(historical):
    case, request, data, parts, state, authenticate = historical
    value = json.loads(data)
    value["calls"].append(value["calls"][0])
    data = canonical(value).encode()
    request["input"]["sha256"] = sha256(data)
    request["question"] = "Private operator question"
    resolver = HistoricalCohorts(
        current=lambda _: replace(state, withdrawn=frozenset(state.chain_evidence)) if case.client.asked else state,
        authenticate=authenticate,
        now=lambda: iso(case.ch.time),
    )
    files = asyncio.run(run_domain(request, data, parts=parts, tape=Tape(lambda: iso(case.ch.time), None), historical=resolver))
    assert len(case.client.asked) == 1
    assert json.loads(files["report.json"])["reason"] == "cohort_withdrawn"
    assert b"Private operator question" not in b"".join(files.values())
    assert files["cohort.json"] == b"" and "calculation.ndjson" not in files


def test_private_terminal_attempt_erases_question_and_scope(historical):
    case, request, data, parts, _, _ = historical
    request["question"] = "Private operator question"
    request["subject"]["protocol"] = "Unpublished deployment"
    files = asyncio.run(run_domain(request, data, parts=parts, tape=Tape(lambda: iso(case.ch.time), None)))
    assert json.loads(files["report.json"])["reason"] == "cohort_rights_not_checked"
    for private in (b"Private operator question", b"Unpublished deployment"):
        assert private not in b"".join(files.values())


def test_unavailable_live_provider_redacts_instead_of_returning_cached_rights(historical):
    case, request, data, parts, state, authenticate = historical

    def current(_):
        if case.client.asked:
            raise OSError("private provider path")
        return state

    resolver = HistoricalCohorts(current=current, authenticate=authenticate, now=lambda: iso(case.ch.time))
    files = asyncio.run(run_domain(request, data, parts=parts, tape=Tape(lambda: iso(case.ch.time), None), historical=resolver))
    report = json.loads(files["report.json"])
    assert report["status"] == "refused" and report["reason"] == "cohort_state_unavailable"
    assert report["calculation"] is None and files["cohort.json"] == b""
    assert b"private provider path" not in b"".join(files.values())


def test_a_denied_step_stays_redacted_even_if_the_provider_recovers(historical):
    case, request, data, parts, state, authenticate = historical
    checks_after_calculation = 0

    def current(_):
        nonlocal checks_after_calculation
        if case.client.asked:
            checks_after_calculation += 1
            if checks_after_calculation == 1:
                return replace(state, withdrawn=frozenset(state.chain_evidence))
        return state

    resolver = HistoricalCohorts(current=current, authenticate=authenticate, now=lambda: iso(case.ch.time))
    files = asyncio.run(run_domain(request, data, parts=parts, tape=Tape(lambda: iso(case.ch.time), None), historical=resolver))
    report = json.loads(files["report.json"])
    assert checks_after_calculation == 2
    assert report["status"] == "refused" and report["reason"] == "cohort_withdrawn"
    assert report["cohort_admission"] is None and files["cohort.json"] == b""
    assert "calculation.ndjson" not in files


def test_private_call_requires_the_chain_of_its_admitted_evidence(historical):
    case, request, data, _, state, authenticate = historical
    changed = json.loads(data)
    changed["calls"][0]["chain_id"] = None
    data = canonical(changed).encode()
    request["input"]["sha256"] = sha256(data)
    resolver = HistoricalCohorts(current=lambda _: state, authenticate=authenticate, now=lambda: iso(case.ch.time))
    with pytest.raises(DsiError, match="cohort_wrong_chain"):
        resolver.resolve(request, data, model=False)
