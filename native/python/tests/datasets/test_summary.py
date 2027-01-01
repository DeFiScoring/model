"""Corpus status over the real release store and invented research."""

import json

import pytest
from datasets.dataset_support import ALL
from datasets.test_command import _input, run, write
from knowledge.knowledge_support import AT, HOUR, NONE, Channel, code, decision_for, iso
from readiness.readiness_support import evaluation, seal

from dsi_intelligence.core.canonical import MAX_SAFE, digest
from dsi_intelligence.core.times import utc_ms
from dsi_intelligence.datasets import summary
from dsi_intelligence.datasets.use import use_subject
from dsi_intelligence.knowledge.release.exclusion import exclusion_list
from dsi_intelligence.readiness.corpus import rights_identity
from dsi_intelligence.readiness.gates import corpus_gate
from dsi_intelligence.readiness.inputs import read


@pytest.fixture
def ready(tmp_path):
    home = tmp_path / "home"
    ch = Channel(home)
    same = "Market reserves may fall under a conservative synthetic scenario."
    ends = iso(ch.time + HOUR)
    store, records = ch.ready([
        {"path": "a.md", "data": same, "grant": {"rights": ALL, "purposes": ["evaluation"], "expires_at": ends}},
        {"path": "b.md", "data": same, "grant": {"rights": ALL, "purposes": ["evaluation"]}},
    ])
    view = store.view(use="indexing", purpose="evaluation", audience="programme")
    given = _input(ch, view["passages"], purpose="evaluation")
    del given["grant_purpose"]
    status, built = run(home, "build", write(tmp_path / "build.json", given))
    assert status == 0, built
    file = home / "research" / "datasets" / "sample-v1.manifest.json"
    manifest = json.loads(file.read_text())
    assert manifest["digest"] == built["manifest_digest"]
    args = {"store": store, "facts": given["facts"], "exclusion": NONE, "decision": decision_for(use_subject(manifest)), "built_by": "builder-1",
            "purpose": "evaluation", "now": lambda: ch.time, "simulated": True}
    return home, ch, store, records, view, manifest, file, given, args


def test_output_of_the_real_command_is_aggregate_and_repeatable(ready, tmp_path):
    home, _, _, _, view, m, file, given, args = ready
    request = {
        "manifest": str(file), "facts": given["facts"], "exclusion": given["exclusion"], "knowledge": given["knowledge"],
        "decision": args["decision"], "built_by": args["built_by"], "purpose": args["purpose"],
    }
    source = write(tmp_path / "summary.json", request)
    assert code(lambda: run(home, "summary", source)) == "authentication_required"
    result = run(home, "summary", source, "--simulated")
    assert result == run(home, "summary", source, "--simulated")
    status, out = result
    assert status == 0 and out == summary.summarize(m, **args)
    assert out["items"] == out["provenance"]["sources"] == 2
    assert out["authority"] == "simulated"
    assert out["rights_expire_at"] == "2026-02-01T01:00:00Z"
    assert out["digest"] == m["digest"] and out["release"]["generation"] == 1
    assert out["evidence_digest"] == digest({k: v for k, v in out.items() if k != "evidence_digest"})
    raw = json.dumps(out)
    assert all(p["text"] not in raw and p["id"] not in raw and p["citation"]["source_id"] not in raw for p in view["passages"])
    _, legacy = run(home, "summary", source, "--simulated", "--legacy-diagnostic")
    assert legacy["digest"] == m["digest"]
    fixture = evaluation(synthetic=True)
    receipt = seal({**fixture, "parts": {**fixture["parts"], "corpus": m["digest"]}})
    for evidence in (out, legacy):
        accepted = read([json.dumps(doc).encode() for doc in (evidence, receipt)])
        assert not accepted.refused
        [evaluated] = accepted.evaluations.values()
        assert evaluated["parts"]["corpus"] == accepted.corpora[evidence["id"]]["digest"]
        assert corpus_gate(evidence["id"], accepted, int(args["now"]()))["reason"] == "corpus_is_synthetic"


def test_callback_cannot_replace_the_signed_authority_or_mix_modes(ready):
    _, _, _, _, _, manifest, _, _, args = ready

    def authenticate(*_):
        pytest.fail("the callback must not run when the authority mode is refused")

    assert code(lambda: summary.summarize(manifest, **{**args, "simulated": False, "authenticate": authenticate})) == "authentication_required"
    assert code(lambda: summary.summarize(manifest, **{**args, "authority": object()})) == "dataset_authority_ambiguous"
    assert code(lambda: summary.summarize(manifest, **{**args, "authority": object(), "simulated": False,
                                                        "authenticate": authenticate})) == "dataset_authority_ambiguous"


def test_readiness_distinguishes_a_seal_from_current_source_standing(ready):
    _, ch, _, _, _, manifest, _, _, args = ready
    snapshot = summary.summarize(manifest, **args)

    def reseal(**changes):
        body = {k: v for k, v in {**snapshot, **changes}.items() if k != "evidence_digest"}
        return {**body, "evidence_digest": digest(body)}

    claimed = reseal(synthetic=False, authority="authenticated")
    accepted = read([json.dumps(claimed).encode()])
    assert not accepted.refused
    assert corpus_gate(claimed["id"], accepted, ch.time)["reason"] == "corpus_source_state_unverified"
    assert corpus_gate(claimed["id"], accepted, utc_ms(claimed["rights_expire_at"]))["state"] == "expired"
    renewed = reseal(rights_checked_at=iso(ch.time + 1000))
    changed = reseal(notice={**snapshot["notice"], "sequence": snapshot["notice"]["sequence"] + 1})
    assert rights_identity(snapshot) == rights_identity(renewed) != rights_identity(changed)
    for document, reason in (
        ({**snapshot, "items": 99}, "corpus:seal_broken"),
        (reseal(provenance={**snapshot["provenance"], "text": "private passage"}), "corpus:wrong_form"),
        (reseal(excluded={"withheld": MAX_SAFE, "revoked": 1}), "corpus:wrong_form"),
        (reseal(grant_purpose="research"), "corpus:wrong_form"),
        (reseal(synthetic=False), "corpus:wrong_form"),
        (reseal(as_of="2028-01-01T00:00:00Z"), "corpus:impossible_date"),
    ):
        refused = read([json.dumps(document).encode()])
        assert refused.refused == {reason: 1} and not refused.corpora


def test_expired_rights_and_withdrawals_never_return_a_summary(ready):
    _, ch, store, _, view, m, _, _, args = ready
    ch.time += HOUR
    assert code(lambda: summary.summarize(m, **args)) == "corpus_not_current"
    ch.time -= HOUR
    store.apply_notice(ch.notice({"records": [{"record_id": view["passages"][0]["id"], "reason_code": "poisoned"}]}))
    assert code(lambda: summary.summarize(m, **args)) == "corpus_not_current"


def test_changed_release_or_exclusion_refuses_the_original_manifest(ready):
    _, ch, store, records, _, m, _, _, args = ready
    assert code(lambda: summary.summarize(m, **{**args, "purpose": "training"})) == "corpus_purpose_mismatch"
    assert code(lambda: summary.summarize(m, **{**args, "exclusion": exclusion_list(version="next")})) == "corpus_exclusion_changed"
    store.activate(**ch.release(records))
    assert code(lambda: summary.summarize(m, **args)) == "corpus_release_changed"


def test_notice_change_during_review_discards_the_candidate_summary(ready):
    _, ch, store, _, _, m, _, _, args = ready

    def authenticate(envelope, request):
        assert request["subject"] == use_subject(m) and request["purpose"] == "dataset_use"
        assert utc_ms(request["at"]) == utc_ms(AT)
        store.apply_notice(ch.notice())
        return envelope

    assert code(lambda: summary.summarize(m, **{**args, "authenticate": authenticate})) == "corpus_source_changed"

def test_an_authorized_rollback_does_not_refresh_an_older_summary(ready):
    _, ch, store, records, _, m, _, _, args = ready
    first = store.status()["active"]
    store.activate(**ch.release(records))
    result = ch.revoke(store, {"generations": [{"generation": 2, "reason_code": "poisoned"}]}, rollback_to=first)
    assert result["rolled_back"]
    assert code(lambda: summary.summarize(m, **args)) == "corpus_generation_rollback"


def test_conflicting_passages_share_a_split_and_are_counted_without_claim_text(tmp_path):
    home = tmp_path / "research-home"
    ch = Channel(home)
    claim = "claim.invented"
    store, _ = ch.ready([
        {"path": "yes.md", "data": "The fictional vault reopened.", "grant": {"rights": ALL, "purposes": ["evaluation"]},
         "framing": {"claim": claim, "stance": "supports"}},
        {"path": "no.md", "data": "The fictional vault stayed closed.", "grant": {"rights": ALL, "purposes": ["evaluation"]},
         "framing": {"claim": claim, "stance": "disputes"}},
    ])
    view = store.view(use="indexing", purpose="evaluation", audience="programme")
    given = _input(ch, view["passages"], purpose="evaluation", split={"method": "group", "salt": "synthetic", "shares": {"dev": 1, "test": 1}})
    del given["grant_purpose"]
    status, _ = run(home, "build", write(tmp_path / "build.json", given))
    assert status == 0
    manifest = json.loads((home / "research" / "datasets" / "sample-v1.manifest.json").read_text())
    assert len({x["split"] for x in manifest["items"]}) == 1
    out = summary.summarize(
        manifest, store=store, facts=given["facts"], exclusion=NONE, decision=decision_for(use_subject(manifest)),
        built_by="builder-1", purpose="evaluation", now=lambda: ch.time, simulated=True,
    )
    assert out["items"] == 2 and out["conflicting_claims"] == 1
    assert claim not in json.dumps(out)


def test_rights_expiring_during_summary_are_refused(ready):
    _, ch, _, _, _, m, _, _, args = ready
    ticks = iter((ch.time, ch.time + HOUR))
    assert code(lambda: summary.summarize(m, **{**args, "now": lambda: next(ticks)})) == "corpus_rights_expired"
