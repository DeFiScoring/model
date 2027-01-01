"""Synthetic historical observations through versioned manifests and offline snapshots."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from datasets.dataset_support import AT, CUTS, build, grant, left, row, scope
from knowledge.knowledge_support import NONE, code, key

from dsi_intelligence.core.canonical import canonical, digest, loads, sha256
from dsi_intelligence.core.times import utc_ms
from dsi_intelligence.datasets import command
from dsi_intelligence.datasets.build import check_dataset
from dsi_intelligence.datasets.facts import check_observation, observation_id
from dsi_intelligence.datasets.materials import from_observations
from dsi_intelligence.datasets.snapshot import check_snapshot, take_snapshot
from dsi_intelligence.datasets.use import recheck_dataset
from dsi_intelligence.knowledge.release.exclusion import exclusion_list

from .test_use import _decision

MARCH = "2026-03-01T00:00:00Z"


def historical(value="1.25", **over):
    return row(value, **{
        "known": "2026-01-08T00:00:00Z",
        "schema": "dsi.observation.v2",
        "published_at": "2026-01-06T00:00:00Z",
        "revision": "rev-2",
        "scope": scope(network="1", protocol="synthetic", deployment="lending-1", version="2", market="asset-1"),
        "block": {"number": "9007199254740993", "hash": "0x" + "ab" * 32,
                  "finality": "finalized", "finality_at": "2026-01-07T00:00:00Z"},
        **over,
    })


def materials(*rows):
    return from_observations(rows, grants=[grant("feed")], role="oracle")


@pytest.mark.parametrize("over", [
    {"published_at": None}, {"published_at": "2026-01-09T00:00:00Z"},
    {"published_at": "2026-01-04T00:00:00Z"}, {"revision": None},
    {"scope": scope(network="1", protocol="synthetic", deployment="lending-1")},
    {"scope": scope(network=None)}, {"block": None},
])
def test_bad_provenance_is_refused(over):
    assert check_observation(historical()) == historical()
    assert code(lambda: check_observation(historical(**over))) == "observation_malformed"


@pytest.mark.parametrize("over", [
    {"number": 123}, {"number": "01"}, {"hash": "0xdead"}, {"finality": "guessed"},
    {"finality_at": "2026-01-04T00:00:00Z"}, {"finality_at": "2026-01-09T00:00:00Z"},
])
def test_bad_block_evidence_is_refused(over):
    r = historical(block={**historical()["block"], **over})
    assert code(lambda: check_observation(r)) == "observation_malformed"


def test_cutoff_keeps_first_release_and_late_correction_independent():
    first = historical()
    late = historical("1.40", known="2026-04-04T00:00:00Z", revision="rev-3", correction_of=first["id"],
                      published_at="2026-04-03T00:00:00Z")
    first_version = build(materials(first), split=CUTS, purpose="evaluation", as_of=MARCH)
    preview = build(materials(first, late), split=CUTS, purpose="evaluation", as_of=MARCH)
    base = first_version["manifest"]
    assert preview["manifest"] == base
    assert left(preview) == {late["id"]: "not_yet_known"}
    item, = base["items"]
    assert item["block"] == first["block"] and item["published_at"] == first["published_at"]
    assert item["revision"] == "rev-2" and item["split"] == "train"
    result = build(materials(first, late), split=CUTS, purpose="evaluation", version=2, previous=base)
    assert [(x["id"], x["split"]) for x in result["manifest"]["items"]] == [(late["id"], "dev")]
    assert result["manifest"]["retired"] == [{"id": first["id"], "split": "train"}]
    assert result["manifest"]["previous"] == base["digest"]


def test_a_current_correction_at_the_frozen_cutoff_invalidates_use():
    first = historical()
    m = build(materials(first), purpose="evaluation")["manifest"]
    late = historical("1.40", known="2026-04-04T00:00:00Z", correction_of=first["id"], published_at="2026-04-03T00:00:00Z")
    current = recheck_dataset(m, materials(first, late), at=AT, exclusion=NONE, withdrawn=[late["id"]])
    assert current["problems"] == [{"id": first["id"], "reason": "corrected"}]


def test_simulated_snapshot_binds_exact_data_and_provenance_even_with_a_recomputed_receipt():
    r = historical(None)
    current = materials(r)
    m = build(current, purpose="research")["manifest"]
    given = {"at": AT, "built_by": "builder-1", "exclusion": NONE, "withdrawn": [], "simulated": True}
    s = take_snapshot(m, current, _decision(m), **given)
    check_snapshot(s["data"], s["receipt"], m, simulated=True)
    line = loads(s["data"])
    assert line["block"] == r["block"] and line["missing"] == r["missing"]
    for change in ({"missing": {"price": "another reason"}}, {"values": {"price": "1.25"}}, {"split": "dev"},
                   {"block": {**r["block"], "hash": "0x" + "cd" * 32}}):
        data = (canonical({**line, **change}) + "\n").encode()
        receipt = {**s["receipt"], "sha256": sha256(data), "bytes": len(data)}
        receipt["digest"] = digest({k: v for k, v in receipt.items() if k != "digest"})
        assert code(lambda: check_snapshot(data, receipt, m, simulated=True)) == "snapshot_changed"
    current[0]["values"] = {"values": r["values"], "missing": {"price": "another reason"}}
    assert recheck_dataset(m, current, at=AT, exclusion=NONE, withdrawn=[])["problems"] == [{"id": r["id"], "reason": "changed"}]


def test_unfinalized_is_research_only_and_cannot_be_resealed_as_evaluation():
    r = historical(block={**historical()["block"], "finality": "safe"})
    current = materials(r)
    assert left(build(current, purpose="evaluation")) == {r["id"]: "block_not_finalized"}
    result = build(current, purpose="research")
    assert result["manifest"]["items"][0]["block"]["finality"] == "safe"
    m = {**result["manifest"], "purpose": "evaluation", "grant_purpose": "evaluation"}
    m["digest"] = digest({k: v for k, v in m.items() if k != "digest"})
    assert code(lambda: check_dataset(m)) == "dataset_manifest_malformed"


def test_exclusion_reaches_mirrored_readings_and_their_corrections():
    withheld = historical(source="restricted")
    mirror = historical(source="mirror")
    correction = historical("1.40", known="2026-04-04T00:00:00Z", correction_of=mirror["id"],
                            published_at="2026-04-03T00:00:00Z", source_digest=sha256("correction-object"))
    other_chain = historical(scope={**withheld["scope"], "network": "10"})
    rows = (withheld, mirror, correction, other_chain)
    exclusion = exclusion_list(version="v2", ids=[key("restricted")])
    current = from_observations(rows, grants=[grant(s) for s in ("restricted", "mirror", "feed")], role="oracle")
    baseline = build(current, purpose="research")["manifest"]
    report = build(current, purpose="research", exclusion=exclusion)
    assert left(report) == {r["id"]: "evaluation_material" for r in rows[:3]}
    assert [x["id"] for x in report["manifest"]["items"]] == [other_chain["id"]]
    result = recheck_dataset(baseline, current, at=AT, exclusion=exclusion, withdrawn=[])
    assert result["problems"] == [
        {"id": r["id"], "reason": "evaluation_material"} for r in sorted(rows[:3], key=lambda r: r["id"])
    ]


def test_observation_reorg_does_not_change_the_historical_manifest():
    first = historical()
    reorged = historical("1.31", known="2026-04-04T00:00:00Z", correction_of=first["id"],
                         published_at="2026-04-03T00:00:00Z", revision="rev-3",
                         block={**first["block"], "hash": "0x" + "cd" * 32, "finality": "reorged", "finality_at": "2026-04-02T00:00:00Z"})
    chain = materials(first, reorged)
    historical_manifest = build(chain, purpose="evaluation", as_of=MARCH)["manifest"]
    assert historical_manifest == build(materials(first), purpose="evaluation", as_of=MARCH)["manifest"]
    assert left(build(chain, purpose="evaluation")) == {first["id"]: "corrected", reorged["id"]: "block_not_finalized"}
    changed = {**reorged, "scope": {**reorged["scope"], "network": "10"}}
    changed["id"] = observation_id(changed)
    assert code(lambda: materials(first, changed)) == "observation_malformed"


def test_update_cannot_drop_partition_history_or_switch_grant_scope():
    ms = materials(historical())
    previous = build(ms, split=CUTS)["manifest"]
    assert code(lambda: build(ms, version=2, previous=previous)) == "dataset_input"
    assert code(lambda: build(ms, version=2, previous=previous, split=CUTS, grant_purpose="research")) == "dataset_input"
    assert code(lambda: build(ms, version=2, previous=previous, split=CUTS, audience="other")) == "dataset_input"


def test_dataset_cli_persists_historical_versions_privately(tmp_path):
    from .test_command import OPEN, write

    home = tmp_path / "home"

    def run(*argv):
        out = []
        status = command.run(list(argv), SimpleNamespace(out=out.append, env={"DSI_HOME": str(home)}), clock=lambda: utc_ms(AT))
        return status, loads("".join(out))

    original = historical()
    request = {
        "name": "historical", "audience": "programme", "purpose": "research", "as_of": MARCH,
        "exclusion": OPEN, "split": CUTS, "observations": [original], "grants": [grant("feed")], "role": "oracle",
    }
    request_path = write(tmp_path / "request.json", request)
    status, summary = run("build", request_path)
    assert status == 0 and summary["status"] == "not_approved"
    assert summary["counts"]["splits"] == {"train": 1}
    manifest_path = home / "research" / summary["private_files"][0]
    manifest_bytes = manifest_path.read_bytes()
    manifest = loads(manifest_bytes)
    assert manifest["items"][0]["block"] == original["block"]
    assert original["id"] not in str(summary)
    assert code(lambda: run("build", request_path)) == "dataset_version_exists"
    request.update(version=2, previous=manifest, as_of=AT, observations=[])
    status, _ = run("build", write(tmp_path / "next.json", request))
    assert status == 1
    assert manifest_path.read_bytes() == manifest_bytes
    second = loads(manifest_path.with_name("historical-v2.manifest.json").read_bytes())
    assert second["previous"] == manifest["digest"] and second["retired"] == [{"id": original["id"], "split": "train"}]


def test_a_passage_release_cannot_supply_authority_for_an_observation():
    from approvals.approval_support import CONTEXT

    from dsi_intelligence.datasets.authority import PURPOSE, DatasetDecisions

    current = materials(historical())
    release = {"channel": "synthetic", "generation": 1, "manifest_sha256": sha256("invented release")}
    m = build(current, purpose="research", release=release)["manifest"]
    decisions = DatasetDecisions(None, context={**CONTEXT, "purpose": PURPOSE}, expires_at="2026-07-01T00:00:00Z")
    notice = {"sequence": 1, "sha256": sha256("invented notice")}
    assert code(lambda: decisions.request_for(m, notice=notice, built_by="builder-1")) == "historical_release_unverified"
    given = {"at": AT, "built_by": "builder-1", "exclusion": NONE, "withdrawn": [], "simulated": True}
    assert code(lambda: take_snapshot(m, current, _decision(m), **given)) == "historical_release_unverified"


def test_historical_cutoff_does_not_restore_expired_or_withdrawn_rights():
    original = historical()
    current = materials(original)
    m = build(current, purpose="evaluation", as_of=MARCH)["manifest"]
    expired = from_observations([original], grants=[grant("feed", expires_at=AT)], role="oracle")
    assert recheck_dataset(m, expired, at=AT, exclusion=NONE, withdrawn=[])["problems"] == [
        {"id": original["id"], "reason": "grant_expired"}
    ]
    assert recheck_dataset(m, current, at=AT, exclusion=NONE, withdrawn=[original["source_id"]])["problems"] == [
        {"id": original["id"], "reason": "withdrawn"}
    ]
