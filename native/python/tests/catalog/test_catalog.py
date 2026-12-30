from __future__ import annotations

import asyncio
import base64
import json
import os
import re
import subprocess
from copy import deepcopy
from pathlib import Path
from typing import Any

import pytest
from catalog.catalog_support import KEY, OPTIONS, POLICY, capture, line_of, observed
from intake.intake_support import command, make_xlsx, refused

from dsi_intelligence.core.canonical import sha256
from dsi_intelligence.intake.catalog.catalog import create_catalog, decide_alias, history_of, record_capture, resolve_key
from dsi_intelligence.intake.catalog.reconcile import apply_overlay, reconcile_tabs, redacted_summary
from dsi_intelligence.intake.catalog.snapshot import capture_folder, capture_workbook, describe_tab, xlsx_port
from dsi_intelligence.intake.catalog.synthetic import synthetic_register
from dsi_intelligence.intake.catalog.upstream_bundle import to_upstream_bundle
from dsi_intelligence.intake.restricted import parse_restricted

WEBSITE = os.environ.get("DSI_WEBSITE_REPO")


def test_95_tabs_reconcile_with_one_line_each_and_unnamed_tabs_are_held() -> None:
    r = reconcile_tabs(policy=POLICY, observed=observed(synthetic_register()))
    t = r["totals"]
    assert [t[k] for k in ("observed", "lines", "import", "hold", "missing")] == [95, 95, 6, 89, 0]
    assert r["baseline_reconciles"] and r["no_silent_omissions"]
    assert sum("unreviewed_tab" in line["reasons"] for line in r["lines"]) == 88


@pytest.mark.parametrize("n", [94, 96])
def test_94_or_96_tabs_do_not_reconcile_with_the_baseline(n: int) -> None:
    assert reconcile_tabs(policy=POLICY, observed=observed(synthetic_register(tabs=n)))["baseline_reconciles"] is False


def test_a_missing_tab_a_new_tab_and_a_rename_each_need_review() -> None:
    before, tabs = observed(synthetic_register()), synthetic_register()
    tabs[4]["title"] = "Research Gaps (old)"
    gone = tabs.pop()
    tabs.append({**synthetic_register(tabs=96)[95], "index": 94})
    r = reconcile_tabs(policy=POLICY, observed=observed(tabs), previous=before)
    renamed = line_of(r, "Research Gaps (old)")
    assert (renamed["previous_title"], renamed["disposition"]) == ("Research Gaps", "hold")
    assert "missing_tab" in line_of(r, gone["title"])["reasons"]
    assert "new_tab" in line_of(r, "Synthetic Tab 96")["reasons"]
    assert r["no_silent_omissions"] and not r["baseline_reconciles"]


def test_without_tab_ids_a_rename_is_a_candidate_for_review_never_assumed() -> None:
    strip = lambda ts: [{**t, "tab_id": None} for t in ts]
    before, tabs = observed(strip(synthetic_register())), strip(synthetic_register())
    tabs[50]["title"] = "Renamed"
    line = line_of(reconcile_tabs(policy=POLICY, observed=observed(tabs), previous=before), "Renamed")
    assert line["review_required"] and "renamed_tab" in line["reasons"]


def test_duplicate_titles_and_conflicting_tab_ids_hold_every_tab_involved() -> None:
    tabs = synthetic_register()
    tabs[20]["title"], tabs[30]["tab_id"] = tabs[21]["title"], tabs[31]["tab_id"]
    r = reconcile_tabs(policy=POLICY, observed=[describe_tab(t, t["rows"]) for t in tabs])
    for reason in ("duplicate_title", "conflicting_tab_id"):
        assert sum(reason in line["reasons"] for line in r["lines"]) == 2


def test_a_renamed_header_holds_an_import_tab() -> None:
    before, tabs = observed(synthetic_register()), synthetic_register()
    tabs[0]["rows"][0]["cells"][0]["v"] = "Entry Identifier"
    line = line_of(reconcile_tabs(policy=POLICY, observed=observed(tabs), previous=before), "Evidence Log")
    assert (line["disposition"], line["reasons"]) == ("hold", ["header_changed", "missing_required_header"])


def test_a_formula_change_moves_the_formula_digest_and_not_the_value_digest() -> None:
    a = synthetic_register()[40]
    b = deepcopy(a)
    b["rows"][1]["cells"][2]["f"] = "2+1"
    x, y = describe_tab(a, a["rows"]), describe_tab(b, b["rows"])
    assert x["values_digest"] == y["values_digest"] and x["formulas_digest"] != y["formulas_digest"]
    assert x["header"][2]["types"] == ["formula"]


def test_an_import_tab_with_a_changed_formula_and_the_same_value_needs_review() -> None:
    tabs = synthetic_register(rows_per_tab=1)
    cell = tabs[0]["rows"][1]["cells"][3]
    cell["f"] = "1+2"
    before = observed(tabs)
    cell["f"] = "2+1"
    line = line_of(reconcile_tabs(policy=POLICY, observed=observed(tabs), previous=before), "Evidence Log")
    assert (line["disposition"], line["reasons"]) == ("hold", ["formulas_changed"])


def test_capture_refuses_colliding_tab_indexes_and_malformed_cells() -> None:
    tabs = synthetic_register()
    tabs[1]["index"] = tabs[0]["index"]
    with refused("partial_snapshot"):
        capture(tabs)
    tabs[1]["index"] = 1
    tabs[1]["rows"][1]["cells"][0]["c"] = 0
    with refused("partial_snapshot"):
        capture(tabs)


@pytest.mark.parametrize(("fault", "code"), [
    ({"drop_page": True}, "partial_snapshot"), ({"truncate_tab": "g1005"}, "partial_snapshot"), ({"edit_during_read": True}, "mixed_snapshot"),
])
def test_partial_pagination_a_truncated_tab_and_a_mid_read_edit_are_refused(fault: dict[str, Any], code: str) -> None:
    with refused(code):
        capture(synthetic_register(), **fault)


def test_two_identical_exports_are_one_capture_and_a_correction_keeps_the_prior_evidence() -> None:
    c = create_catalog()

    def record(tabs: list[dict[str, Any]], revision: str, day: int) -> dict[str, Any]:
        at = f"2026-01-0{day}T00:00:00Z"
        snapshot = capture(tabs, revision=revision, options={"captured_at": at})["snapshot"]
        return record_capture(c, {
            "source_key": OPTIONS["source_key"], "name": "r", "revision": revision, "digest": snapshot["content_digest"], "modified_at": None,
            "captured_at": at, "parent_key": None, "lineage": [], "access_class": "restricted",
        })

    assert record(synthetic_register(), "rev_1", 4)["status"] == "added"
    assert record(synthetic_register(), "rev_1", 5)["status"] == "duplicate"
    corrected = synthetic_register()
    corrected[0]["rows"][1]["cells"][3]["v"] = "corrected"
    assert record(corrected, "rev_2", 6)["status"] == "corrected"
    assert [h["supersedes"] for h in history_of(c, OPTIONS["source_key"])] == [None, 0]
    assert record(synthetic_register(rows_per_tab=5), "rev_1", 7)["reason"] == "revision_content_conflict"


def test_same_content_under_two_keys_stays_two_sources_until_a_reviewer_decides_and_a_split_never_guesses() -> None:
    c = create_catalog()
    record = lambda k, d: record_capture(c, {"source_key": k, "revision": None, "digest": d, "captured_at": "2026-01-04T00:00:00Z"})
    record("a", "d1")
    assert record("b", "d1")["same_content_as"] == ["a"]
    assert resolve_key(c, "a")["keys"] == ["a"]
    decide_alias(c, source_key="a", others=["b"], decision="same", reviewer="r1", at="2026-01-05T00:00:00Z")
    assert resolve_key(c, "b")["keys"] == ["a", "b"]
    for k, d in (("p", "d2"), ("q", "d3"), ("s", "d4")):
        record(k, d)
    decide_alias(c, source_key="s", others=["p", "q"], decision="split", reviewer="r1", at="2026-01-05T00:00:00Z")
    assert resolve_key(c, "s") == {"status": "split", "keys": ["p", "q"]}


def test_an_overlay_needs_an_independent_reviewer_and_cannot_loosen_the_public_policy() -> None:
    entry = {"disposition": "out-of-scope", "reason": "superseded", "reviewer": "reviewer-1", "reviewed_at": "2026-01-05T00:00:00Z"}
    overlay = lambda title, **o: {"schema": "dsi.tab-overlay.v1", "exported_by": "owner", "tabs": {title: {**entry, **o}}}
    assert apply_overlay(POLICY, overlay("Synthetic Tab 50"))["tabs"]["Synthetic Tab 50"]["disposition"] == "out-of-scope"
    with refused("overlay_self_review"):
        apply_overlay(POLICY, overlay("Synthetic Tab 50", reviewer=" Owner "))
    with refused("overlay_overrides_public_policy"):
        apply_overlay(POLICY, overlay("Coverage Intelligence"))


def test_the_redacted_summary_holds_no_private_title_id_or_value() -> None:
    snapshot = capture(synthetic_register())["snapshot"]
    s = json.dumps(redacted_summary(reconcile_tabs(policy=POLICY, observed=snapshot["tabs"]), POLICY, snapshot), separators=(",", ":"))
    assert not re.search(r"Synthetic Tab|SYN-|g10\d\d|src_", s)
    assert '"unreviewed_tab":88' in s


def test_an_owner_downloaded_xlsx_gives_the_same_tab_inventory_offline() -> None:
    cell = lambda c: {"f": c["f"], "v": c["v"]} if c["f"] else c["v"]
    data = make_xlsx([{"title": t["title"], "rows": [[cell(c) for c in r["cells"]] for r in t["rows"]]} for t in synthetic_register()])
    parsed = parse_restricted(name="register.xlsx", bytes=data)
    port = xlsx_port(tabs=parsed["result"]["tabs"], digest=sha256(data), modified_at=None)
    snapshot = asyncio.run(capture_workbook(port, **OPTIONS))["snapshot"]
    assert reconcile_tabs(policy=POLICY, observed=snapshot["tabs"])["totals"]["import"] == 6
    assert snapshot["tabs"][40]["formula_count"] == 1


class Folder:
    def __init__(self, tree: dict[str, Any]) -> None:
        self.tree, self.moves = tree, 0

    async def list_children(self, folder_id: str, token: str | None) -> dict[str, Any]:
        items = self.tree[folder_id]
        if callable(items):
            self.moves += 1
            items = items(self.moves)
        return {"items": items, "next": None}


def test_a_folder_inventory_is_stable_keeps_lineage_and_exposes_no_drive_id() -> None:
    file = lambda id, name: {"id": id, "name": name, "kind": "file", "revision": "1"}
    folder = lambda name: {"id": "SUB", "name": name, "kind": "folder"}
    read = lambda tree: asyncio.run(capture_folder(Folder(tree), "root", hmac_key=KEY, captured_at=OPTIONS["captured_at"]))
    s = read({"root": [folder("sub"), file("F1", "a.md")], "SUB": [file("F2", "b.md"), folder("loop")]})
    assert s["file_count"] == 4 and '"F2"' not in json.dumps(s)
    assert len(next(f for f in s["files"] if f["name"] == "b.md")["lineage"]) == 2
    with refused("mixed_snapshot"):
        read({"root": lambda n: [{"id": "F1", "name": f"v{n}", "kind": "file"}]})


@pytest.mark.skipif(not WEBSITE, reason="set DSI_WEBSITE_REPO to a website checkout")
def test_the_synthetic_export_passes_the_websites_own_importer() -> None:
    contract = json.loads((Path(WEBSITE) / "tools/intel/contracts/master-register.v2.json").read_text("utf-8"))
    c = capture(synthetic_register())
    b = to_upstream_bundle(
        reconciliation=reconcile_tabs(policy=POLICY, observed=c["snapshot"]["tabs"]), rows=c["rows"], exported_at="2026-01-04T00:00:00Z",
        exported_by="synthetic", contract_tabs=list(contract["sheets"]),
    )
    code = (
        'import { readFileSync } from "node:fs"; const { root, contract, manifest, bytes, files } = JSON.parse(readFileSync(0, "utf8"));'
        "const un = (s) => new Uint8Array(Buffer.from(s, 'base64')); const up = await import(`${root}/tools/intel/lib/register.mjs`);"
        "const b = { manifest, manifestBytes: un(bytes), files: new Map(files.map(([n, d]) => [n, un(d)])) };"
        "process.stdout.write(JSON.stringify(up.planImport(await up.loadExport(b, contract), contract)));"
    )
    b64 = lambda x: base64.b64encode(x).decode()
    given = {"root": WEBSITE, "contract": contract, "manifest": b["manifest"], "bytes": b64(b["manifestBytes"]), "files": [[n, b64(d)] for n, d in b["files"].items()]}
    r = subprocess.run(["node", "--no-warnings", "--input-type=module", "-e", code], input=json.dumps(given).encode(), capture_output=True, check=True)
    plan = json.loads(r.stdout)
    assert plan["refused"] is False
    assert [d for d in plan["deviations"] if d["severity"] == "blocking"] == []
    assert sum(len(s["accepted"]) for s in plan["sheets"]) == 24


# Cases from the independent review of this module.


def test_register_exits_with_1_until_every_tab_is_reviewed_and_the_snapshot_is_accepted(tmp_path: Path) -> None:
    home, names, who = tmp_path / "home", list(POLICY["tabs"]), {"reviewer": "second-person", "reviewed_at": "2026-01-05T00:00:00Z"}
    (home / "research").mkdir(parents=True)

    def rows(n: str) -> list[list[str]]:
        need = POLICY["required_headers"].get(n)
        return [list(dict.fromkeys([POLICY["tabs"][n]["id_column"], *need])) if need else ["X"], ["a", "b", "c"]]

    def go(titles: list[str], **overlay: Any) -> dict[str, Any]:
        (home / "research" / "tab-overlay.json").write_text(json.dumps({"schema": "dsi.tab-overlay.v1", "exported_by": "owner", "tabs": {}, **overlay}))
        (tmp_path / "r.xlsx").write_bytes(make_xlsx([{"title": n, "rows": rows(n)} for n in titles]))
        code, _, report = command(home, "register", tmp_path / "r.xlsx")
        return {"exit": code, **report}

    own = lambda n: {n: {"disposition": "hold", "reason": "private", **who}}
    accept = lambda r, **o: {"content_digest": r["content_digest"], **who, **o}
    mine, yours = {"tabs": own("Mine")}, {"tabs": own("Yours")}
    first = go([*names, "Mine"], **mine)
    assert (first["exit"], first["baseline_reconciles"], first["accepted_baseline"]) == (1, False, False)
    assert go([*names, "Mine"], **mine, accepts=accept(first))["exit"] == 0
    renamed = go([*names, "Yours"], **yours)
    assert (renamed["exit"], renamed["reasons"]["renamed_tab"]) == (1, 1)
    assert go([*names, "Yours"], **yours)["exit"] == 1
    with refused("overlay_self_review"):
        go([*names, "Yours"], **yours, accepts=accept(renamed, reviewer=" Owner"))
    assert go([*names, "Yours"], **yours, accepts=accept(renamed))["exit"] == 0
    assert go(names, **yours)["totals"]["missing"] == 1


def test_a_malformed_overlay_cannot_replace_the_register_baseline(tmp_path: Path) -> None:
    home, book = tmp_path / "home", tmp_path / "register.xlsx"
    book.write_bytes(make_xlsx([{"title": "Synthetic tab", "rows": [["ID"], ["SYN-1"]]}]))
    _, _, report = command(home, "register", book)
    overlay = {
        "schema": "dsi.tab-overlay.v1", "exported_by": "owner", "tabs": {"Synthetic tab": {}},
        "accepts": {"content_digest": report["content_digest"], "reviewer": "reviewer", "reviewed_at": "2026-01-05T00:00:00Z"},
    }
    (home / "research" / "tab-overlay.json").write_text(json.dumps(overlay), "utf-8")
    original = (home / "research" / "research-catalog.json").read_bytes()
    with refused("overlay_malformed"):
        command(home, "register", book)
    assert not (home / "research" / "register-baseline.json").exists()
    assert (home / "research" / "research-catalog.json").read_bytes() == original


def test_a_reclassified_source_a_withdrawn_alias_and_new_formulas_are_all_seen() -> None:
    c = create_catalog()
    record = lambda k, **o: record_capture(c, {
        "source_key": k, "name": k, "revision": "1", "digest": "d1", "captured_at": "2026-01-01T00:00:00Z", "access_class": "programme-internal", **o,
    })["status"]
    record("a")
    record("b")
    assert record("a", access_class="withheld") == "reclassified"
    assert record("a", access_class="withheld") == "duplicate"
    d = {"source_key": "a", "others": ["b"], "reviewer": "owner", "at": "2026-01-02T00:00:00Z"}
    decide_alias(c, **d, decision="same")
    assert resolve_key(c, "a")["keys"] == ["a", "b"]
    decide_alias(c, **d, decision="distinct")
    assert resolve_key(c, "a")["keys"] == ["a"]
    with refused("alias_self_review"):
        decide_alias(c, **d, decision="same", proposer=" Owner")

    def tab(f: str | None) -> dict[str, Any]:
        head = [{"c": i, "v": v, "f": None, "t": "text"} for i, v in enumerate(POLICY["required_headers"]["Evidence Log"], 1)]
        return describe_tab({"title": "Evidence Log", "index": 0}, [{"r": 1, "cells": head}, {"r": 2, "cells": [{"c": 1, "v": "1", "f": f, "t": "text"}]}])

    r = reconcile_tabs(policy=POLICY, observed=[tab("A2")], previous=[tab(None)])
    assert "formulas_changed" in line_of(r, "Evidence Log")["reasons"]
