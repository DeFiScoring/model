"""Synthetic, independently paged metadata for the offline folder catalogue."""

from __future__ import annotations

import json
import time
from copy import deepcopy
from pathlib import Path

import pytest
from intake.intake_support import command, load, refused

from dsi_intelligence.core.canonical import sha256
from dsi_intelligence.core.times import iso
from dsi_intelligence.intake.importer import list_candidates, resolve_citation
from dsi_intelligence.intake.store import open_store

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
