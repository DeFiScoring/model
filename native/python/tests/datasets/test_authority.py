"""Synthetic signed releases and the installed Rust authority, with no stand-in for either."""

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest
from approvals.approval_support import BIN, CONTEXT, Rust, now_ms, person
from datasets.dataset_support import ALL, build
from datasets.test_command import _facts_of
from knowledge.knowledge_support import HOUR, NONE, Channel, code, iso

from dsi_intelligence.approvals.service import connect
from dsi_intelligence.core.canonical import digest
from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.datasets.authority import OPERATION, PURPOSE, DatasetDecisions
from dsi_intelligence.datasets.materials import from_view
from dsi_intelligence.datasets.summary import summarize
from dsi_intelligence.datasets.use import recheck_dataset
from dsi_intelligence.intake.importer import list_candidates

pytestmark = pytest.mark.skipif(not BIN, reason="set DSI_AUTHORITY_BIN to the built dsi-authority")
HOST = {**CONTEXT, "purpose": PURPOSE, "issue": 390}
BUILDER = "model-writer"


def _policy(policy: dict[str, Any]) -> None:
    policy["principals"]["author-alias"] = person("owner-1", "human", "human-owner")
    policy["issuers"]["issuer-people"]["principals"].append("author-alias")
    policy["issuers"]["issuer-people"]["audiences"].append("datasets")
    policy["operations"][OPERATION] = {"reviewer_roles": ["human-owner"], "purposes": [PURPOSE], "max_age_ms": HOUR, "max_run_ms": 60_000}


@pytest.fixture
def prepared(tmp_path: Path) -> tuple[Any, ...]:
    authority_path = tmp_path / "authority-fixture"
    authority_path.mkdir()
    host = Rust(authority_path, configure=_policy)
    ch = Channel(tmp_path / "release-fixture")
    ch.time = now_ms()
    ch.keyring["test-key"]["not_after"] = "2099-01-01T00:00:00Z"
    store, _ = ch.ready([{
        "path": "note.md", "data": "The synthetic observation is measured at the cutoff.",
        "grant": {"rights": ALL, "purposes": ["research", "training"], "expires_at": iso(ch.time + HOUR)},
        "framing": {"review_expires_at": iso(ch.time + HOUR)},
    }])
    expires, rights = iso(ch.time + 60_000), iso(ch.time + HOUR)
    view = store.view(use="indexing", purpose="research", audience="programme")
    facts = [_facts_of(candidate) for candidate in list_candidates(ch.intake)]
    materials = from_view(view, facts)
    manifest = build(materials, purpose="research", release=view["release"], at=iso(ch.time))["manifest"]
    current = recheck_dataset(manifest, materials, at=iso(ch.time), exclusion=NONE, withdrawn=())
    assert current["usable"]
    return host, ch, store, view, facts, materials, manifest, current, expires, rights


def _reconnect(host: Rust):
    assert BIN
    return connect(program=BIN, state=host.files["--state"], anchor=host.files["--anchor"], policy=host.files["--policy"], tools=host.root / "tools.json")


def _signed(host: Rust, request: dict[str, Any], expires: str, **over: Any) -> dict[str, Any]:
    return host.approve(request, statement={"authors": request["authors"]}, expires_at=expires, **over)


def test_one_exact_signed_summary_then_replay_notice_and_revocation_after_restart(prepared) -> None:
    host, ch, store, view, facts, _, manifest, _, expires, rights = prepared
    adapter = DatasetDecisions(host.service, context=HOST, expires_at=expires)
    args = {"notice": view["notice"], "built_by": BUILDER}
    request = adapter.request_for(manifest, **args)
    signed = _signed(host, request, expires)
    call = {"store": store, "facts": facts, "exclusion": NONE, "decision": signed, "built_by": BUILDER, "now": lambda: ch.time,
            "purpose": "research", "authority": adapter}
    out = summarize(manifest, **call)
    assert out["synthetic"] is True and out["authority"] == "authenticated" and out["rights_expire_at"] == expires
    assert out["digest"] == manifest["digest"] and out["items"] == 1
    assert code(lambda: summarize(manifest, **call)) == "dataset_use_already_consumed"
    fresh = DatasetDecisions(_reconnect(host), context=HOST, expires_at=expires)
    current = {"at": iso(ch.time), "rights_expire_at": rights, **args}
    fresh.require_current(manifest, **current)
    store.apply_notice(ch.notice())
    assert code(lambda: fresh.require_current(manifest, **{**current, "notice": store.status()["notice"]})) == "not_recorded"
    host.revoke("record-digest", request["subject"]["digest"])
    reopened = DatasetDecisions(_reconnect(host), context=HOST, expires_at=expires)
    assert code(lambda: reopened.require_current(manifest, **current)) == "decision_revoked"


def test_signed_research_rejects_self_review_substitution_training_and_expired_rights(prepared) -> None:
    host, ch, _, view, _, materials, manifest, checked, expires, rights = prepared
    adapter = DatasetDecisions(host.service, context=HOST, expires_at=expires)
    args = {"notice": view["notice"], "built_by": BUILDER}
    request = adapter.request_for(manifest, **args)
    signed = _signed(host, request, expires)
    at = iso(ch.time)

    def record(envelope=signed, m=manifest, recheck=checked, **over):
        return adapter.record(m, recheck, envelope, **{"at": at, "rights_expire_at": rights, **args, **over})

    own = adapter.request_for(manifest, **{**args, "built_by": "author-alias"})
    assert code(lambda: record(_signed(host, own, expires), built_by="author-alias")) == "reviewer_is_author"
    assert code(lambda: record(notice={"sequence": 2, "sha256": digest("new notice")})) == "input_changed"
    for changed in ({"name": "substituted"}, {"audience": "other-audience"}, {"as_of": iso(ch.time)},
                    {"release": {**manifest["release"], "generation": 2}}):
        other = {**manifest, **changed}
        other["digest"] = digest({k: v for k, v in other.items() if k != "digest"})
        assert code(lambda: record(m=other, recheck={**checked, "manifest_digest": other["digest"]})) == "input_changed"
    training = build(materials, purpose="training", release=view["release"], at=at)["manifest"]
    assert code(lambda: adapter.request_for(training, **args)) == "dataset_use_purpose_denied"
    non_test = {**manifest, "release": {**manifest["release"], "channel": "private-research"}}
    non_test["digest"] = digest({k: v for k, v in non_test.items() if k != "digest"})
    assert code(lambda: adapter.request_for(non_test, **args)) == "test_authority_only"
    assert code(lambda: record(rights_expire_at=at)) == "dataset_use_outlives_rights"
    expired = _signed(host, request, iso(ch.time - 500), decided_at=iso(ch.time - 1000))
    assert code(lambda: record(expired)) == "decision_expired"
    assert host.service.standing(request) == "not_recorded"


def test_concurrent_dataset_replay_issues_one_permit(prepared) -> None:
    host, ch, _, view, _, _, manifest, checked, expires, rights = prepared
    adapter = DatasetDecisions(host.service, context=HOST, expires_at=expires)
    args = {"notice": view["notice"], "built_by": BUILDER}
    request = adapter.request_for(manifest, **args)
    envelope = _signed(host, request, expires)

    def record(_: int) -> str:
        try:
            adapter.record(manifest, checked, envelope, **args, at=iso(ch.time), rights_expire_at=rights)
        except DsiError as error:
            return error.code
        return "done"

    with ThreadPoolExecutor(4) as pool:
        assert sorted(pool.map(record, range(4))) == ["dataset_use_already_consumed"] * 3 + ["done"]
