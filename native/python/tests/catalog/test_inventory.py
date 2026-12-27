from __future__ import annotations

import json
import re
from copy import deepcopy
from pathlib import Path
from typing import Any

from catalog.catalog_support import KEY, POLICY, REQUIRED, observed
from intake.intake_support import command, refused, to_bytes

from dsi_intelligence.intake.catalog.inventory import check_required, compare_inventories, draft_manifest, redacted_inventory, take_inventory
from dsi_intelligence.intake.catalog.reconcile import reconcile_tabs
from dsi_intelligence.intake.catalog.synthetic import synthetic_register
from dsi_intelligence.intake.importer import import_export, list_candidates
from dsi_intelligence.intake.store import open_store

AT = "2026-01-10T00:00:00Z"
MASTER = "DeFi Scoring _ Local AI Intelligence Master Register.xlsx"


def inventory(files: dict[str, str | bytes]) -> dict[str, Any]:
    return take_inventory({k: to_bytes(v) for k, v in files.items()}, captured_at=AT)


def master_status(files: dict[str, str | bytes]) -> str:
    return next(line for line in check_required(REQUIRED, inventory(files))["lines"] if line["id"] == "master-register")["status"]


def test_every_export_and_topic_is_well_formed_and_a_topic_without_a_public_title_says_so() -> None:
    exports = REQUIRED["exports"]
    assert len({e["id"] for e in exports}) == len(exports)
    for e in exports:
        assert set(e["topics"]) <= set(REQUIRED["topics"]) and e["issues"] and re.fullmatch(r"2026-12-\d\d", e["modified_on"])
    assert not re.search(r"https?:|docs\.google|drive\.google", json.dumps(REQUIRED))
    r = check_required(REQUIRED, inventory({}))
    assert r["complete"] is False and all(line["status"] == "missing" for line in r["lines"])
    assert [t["topic"] for t in r["topics"] if t["status"] == "no_title_known"] == ["blockchain-infrastructure", "node-rpc-research"]


def test_a_title_is_found_after_a_download_changed_its_punctuation_and_its_revision_stays_unconfirmed() -> None:
    assert check_required(REQUIRED, inventory({f"a/{MASTER}": "x", "other.txt": "y"}))["other_files"] == 1
    assert master_status({f"a/{MASTER}": "x", "other.txt": "y"}) == "found_revision_unconfirmed"
    assert master_status({MASTER.replace("xlsx", "pdf"): "x"}) == "unusable_format"
    assert master_status({f"a/{MASTER}": "x", f"b/{MASTER}": "y"}) == "ambiguous"
    assert master_status({f"Copy of {MASTER}": "x"}) == "missing", "a similar title is not the title"


def test_two_inventories_give_one_status_for_each_file_and_a_move_is_only_a_proposal() -> None:
    old = inventory({"a.md": "1", "b.md": "2", "c.md": "3", "d.md": "4"})
    c = compare_inventories(old, inventory({"a.md": "1", "b.md": "changed", "moved.md": "3", "new.md": "9", "twin.md": "9"}))
    assert c["counts"] == {"unchanged": 1, "changed": 1, "possible_rename": 1, "added": 2, "missing": 1}
    assert c["duplicates"] == [["new.md", "twin.md"]]
    assert next(line for line in c["lines"] if line["path"] == "moved.md")["from"] == "c.md"
    assert compare_inventories(None, inventory({"a.md": "1"}))["counts"]["added"] == 1


def test_a_draft_manifest_opens_nothing_and_an_import_of_it_stores_no_text(tmp_path: Path) -> None:
    files = {"a.md": b"Readable text.", "heldout/x.md": b"An answer."}
    manifest = draft_manifest(take_inventory(files, captured_at=AT), hmac_key=KEY, export_id="folder-1", exported_at=AT, exported_by="owner")["manifest"]
    assert all(m["disposition"] == "hold" and m["access_class"] == "restricted" for m in manifest["members"])
    assert manifest["members"][1]["eval_holdout"] is True
    store = open_store(tmp_path / "research")
    r = import_export(store=store, manifest_bytes=json.dumps(manifest).encode(), files=files, imported_at=AT)
    assert r["counts"]["held"] == 2 and list_candidates(store) == []
    assert list((store.root / "objects").iterdir()) == []


def test_the_public_report_has_no_path_digest_or_unknown_title() -> None:
    i = inventory({"PRIVATE-NAME.md": "x", MASTER: "y"})
    s = json.dumps(redacted_inventory(check_required(REQUIRED, i), compare_inventories(None, i)))
    assert "PRIVATE" not in s and not re.search("[0-9a-f]{64}", s) and MASTER not in s


def test_the_command_keeps_the_paths_private_compares_with_the_last_run_and_imports_with_a_separate_manifest(tmp_path: Path) -> None:
    home, folder = tmp_path / "home", tmp_path / "folder"
    folder.mkdir()
    (folder / "PRIVATE-NAME.md").write_text("PRIVATE-TEXT")
    (folder / "manifest.json").write_text("{}")
    first = command(home, "inventory", folder, "--exported-by", "owner")
    second = command(home, "inventory", folder, "--exported-by", "owner")
    assert (first[0], first[2]["files"]) == (1, {"added": 2}) and (second[0], second[2]["files"]) == (1, {"unchanged": 2})
    third = command(home, "import", folder, "--manifest", home / "research" / "draft-manifest.json")
    assert third[0] == 0 and "PRIVATE" not in first[1] + second[1] + third[1]
    for argv in (["inventory", folder], ["register", "x.xlsx", "--manifest", "y"]):
        with refused("invalid_arguments"):
            command(home, *argv)


def test_changed_values_of_a_tab_are_recorded_without_a_review_and_95_tabs_stay_95_lines() -> None:
    a = synthetic_register()
    b = deepcopy(a)
    b[0]["rows"][1]["cells"][3]["v"] = "another value"
    r = reconcile_tabs(policy=POLICY, observed=observed(b), previous=observed(a))
    assert len(r["lines"]) == 95
    changed = [line for line in r["lines"] if "values_changed" in line["reasons"]]
    assert [(line["title"], line["review_required"], line["disposition"]) for line in changed] == [("Evidence Log", False, "import")]
