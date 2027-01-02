"""Synthetic, independently paged metadata for the offline folder catalogue."""

from __future__ import annotations

import asyncio
import json
import time
from copy import deepcopy
from pathlib import Path

import pytest
from intake.intake_support import command, load, refused
from knowledge.knowledge_support import NONE, USE, Channel, admit_one, grant_for

from dsi_intelligence.core.canonical import sha256
from dsi_intelligence.core.times import iso
from dsi_intelligence.intake.catalog import observations
from dsi_intelligence.intake.catalog.snapshot import export_revision
from dsi_intelligence.intake.importer import list_candidates, resolve_citation
from dsi_intelligence.intake.store import open_store
from dsi_intelligence.knowledge.release.wire import outdated
from dsi_intelligence.retrieval.retriever import create_retriever

ROOT, SUB, FIRST, COPY = "fixture-root", "fixture-subtree", "fixture-item-a", "fixture-item-b"
AT = "2026-01-03T00:00:00Z"


def _export() -> dict:
    data = {"kind": "file", "revision": "fixture-generation-1", "bytes": 9, "sha256": sha256("synthetic")}
    listing = {
        ROOT: {"complete": True, "child_count": 2, "items": [
            {"id": SUB, "kind": "folder", "name": "Private fixture folder"},
            {"id": FIRST, "name": "Private fixture A.md", **data},
        ]},
        SUB: {"complete": True, "child_count": 1, "items": [{"id": COPY, "name": "Private fixture copy.md", **data}]},
    }
    return {"schema": "dsi.drive-folder-export.v1", "root_id": ROOT, "captured_at": AT, "before": listing, "after": deepcopy(listing)}


def _run(home: Path, capture: dict) -> tuple[int, str, dict]:
    path = home.parent / "observation.json"
    path.write_text(json.dumps(capture), "utf-8")
    return command(home, "catalog", path)


def test_offline_capture_keeps_duplicate_ids_separate_and_versions_append_only(tmp_path: Path) -> None:
    home, capture = tmp_path / "home", _export()
    code, _, report = _run(home, capture)
    assert (code, report["status"], report["duplicate_content_groups"]) == (0, "added", 1)
    assert report["changes"] == {"added": 3, "missing": 0}
    path = home / "research" / "drive-folder-catalog.json"
    first = path.read_bytes()
    for private in (ROOT, SUB, FIRST, COPY):
        assert private.encode() not in first
    for private in ("Private fixture", "fixture-generation-1", "src_", sha256("synthetic")):
        assert private not in json.dumps(report)
    assert _run(home, capture)[2]["status"] == "duplicate"
    assert path.read_bytes() == first

    capture["captured_at"] = "2026-01-04T00:00:00Z"
    for observation in (capture["before"], capture["after"]):
        observation[ROOT]["items"][1].update(revision="fixture-generation-2", sha256=sha256("corrected"))
        observation[SUB].update(items=[], child_count=0)
    report = _run(home, capture)[2]
    assert report["status"] == "corrected"
    assert report["changes"] == {"changed": 1, "unchanged": 1, "missing": 1}
    history = json.loads(path.read_bytes())["log"]
    assert len(history) == 2 and history[0]["snapshot"]["file_count"] == 3

    capture["captured_at"] = "2026-01-05T00:00:00Z"
    for observation in (capture["before"], capture["after"]):
        observation[ROOT]["items"][1]["sha256"] = sha256("contradictory bytes")
    before = path.read_bytes()
    with refused("revision_content_conflict"):
        _run(home, capture)
    assert path.read_bytes() == before


@pytest.mark.parametrize(("fault", "reason"), [
    ("count", "partial_snapshot"), ("missing_folder", "partial_snapshot"), ("duplicate_id", "partial_snapshot"),
    ("mixed_revision", "mixed_snapshot"), ("unrelated_folder", "partial_snapshot"), ("bad_metadata", "partial_snapshot"),
])
def test_incomplete_or_conflicting_observations_leave_no_catalogue(tmp_path: Path, fault: str, reason: str) -> None:
    home, capture = tmp_path / "home", _export()
    after = capture["after"]
    if fault == "count":
        after[ROOT]["child_count"] += 1
    elif fault == "missing_folder":
        del after[SUB]
    elif fault == "duplicate_id":
        after[SUB]["items"][0]["id"] = FIRST
    elif fault == "mixed_revision":
        after[ROOT]["items"][1]["revision"] = "fixture-generation-2"
    elif fault == "unrelated_folder":
        after["fixture-unrelated"] = {"complete": True, "child_count": 0, "items": []}
    else:
        after[ROOT]["items"][1]["bytes"] = True
    with refused(reason):
        _run(home, capture)
    assert not (home / "research" / "drive-folder-catalog.json").exists()


def test_bound_import_requires_a_review_of_the_current_revision_even_with_equal_bytes(tmp_path: Path) -> None:
    capture = _export()
    home, download = tmp_path / "home", tmp_path / "download"
    (download / "Private fixture folder").mkdir(parents=True)
    for path in (download / "Private fixture A.md", download / "Private fixture folder" / "Private fixture copy.md"):
        path.write_text("synthetic", "utf-8")
    assert _run(home, capture)[0] == 0
    _, text, report = command(home, "inventory", download, "--exported-by", "operator", "--bind-catalog")
    assert report["catalogue_bound"] and "Private fixture" not in text
    draft = home / "research" / "draft-manifest.json"
    originals = json.loads(draft.read_bytes())["members"]
    history = json.loads((draft.parent / "drive-folder-catalog.json").read_bytes())["log"]
    by_name = {f["name"]: f for f in history[0]["snapshot"]["files"]}
    assert all(m["source_key"] == by_name[Path(m["path"]).name]["source_key"] and m["disposition"] == "hold" for m in originals)
    command(home, "review")
    template = json.loads((draft.parent / "review-template.json").read_bytes())
    reviewed = template["items"][0]
    stamp = iso(time.time() * 1000)
    reviewed.update(reason="Synthetic review", disposition="import")
    review = tmp_path / "review.json"
    review.write_text(json.dumps({**template, "reviewer": "reviewer", "decided_at": stamp, "items": [reviewed]}), "utf-8")
    assert command(home, "decide", review)[2]["open_for_import"] == 1
    assert command(home, "import", download, "--approved")[2]["counts"]["candidate"] == 1
    store = open_store(home / "research")
    [original] = list_candidates(store)
    assert resolve_citation(store, original["citation"]) == "synthetic"

    capture["captured_at"] = "2026-01-04T00:00:00Z"
    for observation in (capture["before"], capture["after"]):
        for folder in observation.values():
            for item in folder["items"]:
                if item["kind"] == "file":
                    item["revision"] = "fixture-generation-2"
    assert _run(home, capture)[0] == 0
    assert list_candidates(store) == []
    assert resolve_citation(store, original["citation"]) is None
    with refused("catalogue_changed_since_inventory"):
        command(home, "import", download, "--approved")
    command(home, "inventory", download, "--exported-by", "operator", "--bind-catalog")
    assert command(home, "review")[2]["open_for_import"] == 0
    with refused("review_of_other_revision"):
        command(home, "decide", review)
    report = command(home, "import", download, "--approved")[2]
    assert report["counts"]["held"] == 2
    (download / "Private fixture A.md").unlink()
    before = draft.read_bytes()
    with refused("catalogue_export_membership"):
        command(home, "inventory", download, "--exported-by", "operator", "--bind-catalog")
    assert draft.read_bytes() == before


def test_missing_catalogued_source_and_its_old_revision_stay_closed_after_reappearance(tmp_path: Path) -> None:
    home, capture = tmp_path / "home", _export()
    assert _run(home, capture)[0] == 0
    history = json.loads((home / "research" / "drive-folder-catalog.json").read_bytes())["log"]
    source = next(f for f in history[0]["snapshot"]["files"] if f["name"] == "Private fixture A.md")
    revision = sha256(json.dumps({"revision": source["revision"], "source_key": source["source_key"]}, separators=(",", ":")))
    store = open_store(home / "research")
    load(store, [
        {"path": "a.md", "data": "synthetic", "source_key": source["source_key"], "revision": revision, "parent_key": source["parent_key"]},
        {"path": "other.md", "data": "Unrelated."},
    ])
    original = next(c for c in list_candidates(store) if c["text"] == "synthetic")
    missing = deepcopy(capture)
    missing["captured_at"] = "2026-01-04T00:00:00Z"
    for obs in (missing["before"], missing["after"]):
        obs[ROOT]["items"].pop()
        obs[ROOT]["child_count"] -= 1
    assert _run(home, missing)[2]["changes"]["missing"] == 1
    assert [c["text"] for c in list_candidates(store)] == ["Unrelated."]
    assert resolve_citation(store, original["citation"]) is None

    capture["captured_at"] = "2026-01-05T00:00:00Z"
    assert _run(home, capture)[0] == 0
    assert [c["text"] for c in list_candidates(store)] == ["Unrelated."]
    assert resolve_citation(store, original["citation"]) is None


def _missing(capture: dict, when: str) -> dict:
    absent = deepcopy(capture)
    absent["captured_at"] = when
    for obs in (absent["before"], absent["after"]):
        obs[ROOT]["items"].pop()
        obs[ROOT]["child_count"] -= 1
    return absent


def test_newer_identical_capture_fences_a_delayed_conflicting_observation(tmp_path: Path) -> None:
    home, capture = tmp_path / "home", _export()
    assert _run(home, capture)[2]["status"] == "added"
    capture["captured_at"] = "2026-01-05T00:00:00.000Z"
    assert _run(home, capture)[2]["status"] == "duplicate"
    with refused("older_than_current"):
        _run(home, _missing(capture, "2026-01-04T00:00:00Z"))
    with refused("capture_order_unknown"):
        _run(home, _missing(capture, "2026-01-05T00:00:00Z"))
    assert _run(home, capture)[2]["status"] == "duplicate"
    history = json.loads((home / "research" / "drive-folder-catalog.json").read_bytes())["log"]
    assert len(history) == 1


def test_restored_or_lost_catalogue_cannot_reopen_an_already_withdrawn_citation(tmp_path: Path) -> None:
    home, capture = tmp_path / "home", _export()
    assert _run(home, capture)[2]["status"] == "added"
    path = home / "research" / "drive-folder-catalog.json"
    previous = path.read_bytes()
    source = next(f for f in json.loads(previous)["log"][0]["snapshot"]["files"] if f["name"] == "Private fixture A.md")
    revision = export_revision(source)
    store = open_store(home / "research")
    member = {"path": "a.md", "data": "synthetic", "source_key": source["source_key"], "revision": revision, "parent_key": source["parent_key"]}
    load(store, [member])
    [original] = list_candidates(store)
    assert resolve_citation(store, original["citation"]) == "synthetic"

    missing = _missing(capture, "2026-01-04T00:00:00Z")
    assert _run(home, missing)[2]["changes"]["missing"] == 1
    assert resolve_citation(store, original["citation"]) is None
    current = path.read_bytes()
    for restored in (previous, None):
        if restored is None:
            path.unlink()
        else:
            path.write_bytes(restored)
        with refused("drive_catalogue_behind_watermark"):
            resolve_citation(store, original["citation"])
        with refused("drive_catalogue_behind_watermark"):
            list_candidates(store)
    path.write_bytes(current)
    assert resolve_citation(store, original["citation"]) is None


def test_catalogue_rejects_an_unrelated_root_without_replacing_current_sources(tmp_path: Path) -> None:
    home, capture = tmp_path / "home", _export()
    assert _run(home, capture)[0] == 0
    other = {"complete": True, "child_count": 0, "items": []}
    conflicting = {**capture, "root_id": "unrelated-fixture", "before": {"unrelated-fixture": other}, "after": {"unrelated-fixture": other}}
    with refused("catalogue_root_not_unique"):
        _run(home, conflicting)
    assert _run(home, capture)[2]["status"] == "duplicate"


def test_withdrawn_catalogue_member_is_not_parsed_from_an_explicit_manifest(tmp_path: Path) -> None:
    home, capture = tmp_path / "home", _export()
    assert _run(home, capture)[0] == 0
    path = home / "research" / "drive-folder-catalog.json"
    source = next(f for f in json.loads(path.read_bytes())["log"][0]["snapshot"]["files"] if f["name"] == "Private fixture A.md")
    revision = export_revision(source)
    store = open_store(home / "research")
    missing = _missing(capture, "2026-01-04T00:00:00Z")
    assert _run(home, missing)[2]["changes"]["missing"] == 1
    report = load(store, [{"path": "a.md", "data": "synthetic", "source_key": source["source_key"], "revision": revision, "parent_key": source["parent_key"]}])
    assert report["reasons"] == {"catalogue_source_not_current": 1}
    assert report["counts"]["refused"] == 1
    assert not list((store.root / "objects").rglob("*"))


def test_unopened_catalogued_parent_cannot_supply_a_derivation(tmp_path: Path) -> None:
    home, capture = tmp_path / "home", _export()
    assert _run(home, capture)[0] == 0
    history = json.loads((home / "research" / "drive-folder-catalog.json").read_bytes())["log"]
    parent = next(f for f in history[0]["snapshot"]["files"] if f["name"] == "Private fixture A.md")
    store = open_store(home / "research")
    load(store, [
        {"path": "derived.md", "data": "Synthetic derivation", "parent_key": parent["source_key"]},
        {"path": "unrelated.md", "data": "Unrelated synthetic evidence"},
    ])
    assert [c["text"] for c in list_candidates(store)] == ["Unrelated synthetic evidence"]
    load(store, [
        {"path": "parent.md", "data": "synthetic", "source_key": parent["source_key"],
         "revision": export_revision(parent), "parent_key": parent["parent_key"]},
    ])
    candidates = {c["text"]: c for c in list_candidates(store)}
    derived = candidates["Synthetic derivation"]
    assert parent["source_key"] in derived["lineage"]
    assert _run(home, _missing(capture, "2026-01-04T00:00:00Z"))[2]["changes"]["missing"] == 1
    assert [c["text"] for c in list_candidates(store)] == ["Unrelated synthetic evidence"]
    assert resolve_citation(store, derived["citation"]) is None

    returned = {**capture, "captured_at": "2026-01-05T00:00:00Z"}
    for obs in (returned["before"], returned["after"]):
        obs[ROOT]["items"][-1]["revision"] = "fixture-generation-2"
    assert _run(home, returned)[0] == 0
    history = json.loads((home / "research" / "drive-folder-catalog.json").read_bytes())["log"]
    renewed = next(f for f in history[-1]["snapshot"]["files"] if f["source_key"] == parent["source_key"])
    load(store, [
        {"path": "parent.md", "data": "synthetic", "source_key": renewed["source_key"],
         "revision": export_revision(renewed), "parent_key": renewed["parent_key"]},
    ], at="2026-01-11T00:00:00Z")
    assert {c["text"] for c in list_candidates(store)} == {"Unrelated synthetic evidence", "synthetic"}
    assert resolve_citation(store, derived["citation"]) is None


def test_interrupted_catalogue_commit_allows_only_the_exact_pending_observation(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    home, capture = tmp_path / "home", _export()
    assert _run(home, capture)[0] == 0
    path = home / "research" / "drive-folder-catalog.json"
    mark = home / "watermarks" / "research-drive-catalogue.sha256"
    previous_mark = mark.read_bytes()
    missing = _missing(capture, "2026-01-04T00:00:00Z")
    save = observations._save

    def interrupted(target: Path, data: bytes) -> None:
        if target == path:
            raise OSError("synthetic interruption")
        save(target, data)

    with monkeypatch.context() as fault:
        fault.setattr(observations, "_save", interrupted)
        with pytest.raises(OSError, match="synthetic interruption"):
            _run(home, missing)
    assert mark.read_bytes() != previous_mark
    with refused("drive_catalogue_behind_watermark"):
        list_candidates(open_store(home / "research"))
    later = {**capture, "captured_at": "2026-01-05T00:00:00Z"}
    with refused("drive_catalogue_behind_watermark"):
        _run(home, later)
    assert _run(home, missing)[2]["changes"]["missing"] == 1
    assert _run(home, missing)[2]["status"] == "duplicate"
    assert list_candidates(open_store(home / "research")) == []


def test_existing_catalogue_can_be_anchored_but_a_missing_new_watermark_blocks_reads(tmp_path: Path) -> None:
    home, capture = tmp_path / "home", _export()
    assert _run(home, capture)[0] == 0
    path = home / "research" / "drive-folder-catalog.json"
    mark = home / "watermarks" / "research-drive-catalogue.sha256"
    legacy = json.loads(path.read_bytes())
    del legacy["observed_at"]
    path.write_text(json.dumps(legacy), "utf-8")
    mark.unlink()
    assert _run(home, capture)[2]["status"] == "duplicate"
    assert mark.exists()
    mark.unlink()
    with refused("drive_catalogue_watermark_missing"):
        list_candidates(open_store(home / "research"))
    with refused("drive_catalogue_watermark_missing"):
        _run(home, capture)


def test_catalogue_withdrawal_produces_a_signed_search_invalidation(tmp_path: Path) -> None:
    home, capture = tmp_path / "home", _export()
    channel = Channel(home)
    claim = "Synthetic Veridian collateral experiment reports a hypothetical change."
    for obs in (capture["before"], capture["after"]):
        obs[ROOT]["items"][-1].update(bytes=len(claim), sha256=sha256(claim))
    assert _run(home, capture)[0] == 0
    history = json.loads((home / "research" / "drive-folder-catalog.json").read_bytes())["log"]
    source = next(f for f in history[0]["snapshot"]["files"] if f["name"] == "Private fixture A.md")
    load(channel.intake, [
        {"path": "notes.md", "data": claim, "source_key": source["source_key"], "revision": export_revision(source),
         "parent_key": source["parent_key"], "family": "risk", "original_ids": ["Fixture-R01"],
         "attribution": {"author": "Fixture", "publisher": "Fixture", "published_at": AT, "licence": None}},
        {"path": "other.md", "data": "Unrelated synthetic evidence about maintenance."},
    ])
    records = []
    for index, c in enumerate(list_candidates(channel.intake), 1):
        if c["text"] == claim:
            assert c["family"] == "risk" and c["original_ids"] == ["Fixture-R01"]
            assert c["attribution"]["published_at"] == AT
        grant = grant_for(c["citation"]["source_id"], rights={"training": False})
        records.append(admit_one(channel.intake, c, grant=grant, decision_id=index))
    released = channel.start(records)
    retriever = create_retriever(documents={"store": released, **USE}, exclusion=NONE)

    def search() -> dict:
        return asyncio.run(retriever.search(query="Veridian collateral experiment", as_of=iso(channel.time)))

    before = search()
    assert claim in json.dumps(before)
    assert released.view(**{**USE, "use": "training"})["passages"] == []
    assert _run(home, _missing(capture, "2026-01-04T00:00:00Z"))[2]["changes"]["missing"] == 1
    revocations = outdated(records, list_candidates(channel.intake))
    record_id = next(r["record_id"] for r in records if r["data"]["text"] == claim)
    assert revocations == [{"record_id": record_id, "reason_code": "superseded"}]
    channel.revoke(released, {"records": revocations})
    after = search()
    assert claim not in json.dumps(after)
    assert record_id in released.revoked()
    assert [p["text"] for p in released.view(**USE)["passages"]] == ["Unrelated synthetic evidence about maintenance."]


def test_catalogue_watermark_cannot_follow_a_link_into_the_research_backup(tmp_path: Path) -> None:
    home, capture = tmp_path / "home", _export()
    (home / "research").mkdir(parents=True)
    (home / "watermarks").symlink_to(home / "research", target_is_directory=True)
    with refused("watermark_inside_store"):
        _run(home, capture)
    assert not (home / "research" / "drive-folder-catalog.json").exists()
