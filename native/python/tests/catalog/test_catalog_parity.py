"""The research catalogue against the legacy implementation, on generated tabs, folders and histories."""

from __future__ import annotations

import asyncio
import json
import random
from typing import Any

from catalog.catalog_support import KEY, POLICY, REQUIRED, capture
from intake.intake_legacy import b64, node
from legacy import needs_legacy

from dsi_intelligence.core.errors import DsiError
from dsi_intelligence.core.kit import evaluation_path
from dsi_intelligence.intake.catalog.catalog import catalog_digest, create_catalog, decide_alias, record_capture, resolve_key
from dsi_intelligence.intake.catalog.inventory import check_required, compare_inventories, draft_manifest, redacted_inventory, take_inventory
from dsi_intelligence.intake.catalog.reconcile import accepted_by, apply_overlay, reconcile_tabs, redacted_summary
from dsi_intelligence.intake.catalog.snapshot import capture_folder, describe_tab
from dsi_intelligence.intake.catalog.synthetic import synthetic_register
from dsi_intelligence.intake.catalog.upstream_bundle import to_upstream_bundle
from dsi_intelligence.intake.jstext import stringify

pytestmark = needs_legacy
TITLES = [*POLICY["tabs"], "Mine", " Mine ", "e\u0301", "é", "😀", "\u00a0X\ufeff", "x\x85", "\uffff", "İ"]


def attempt(fn: Any) -> dict[str, Any]:
    try:
        return {"ok": fn()}
    except DsiError as e:
        return {"error": e.code}


def compare(cases: list[Any], ours: Any, code: str) -> set[str]:
    theirs = node(code, cases)
    seen = set()
    for case, t in zip(cases, theirs, strict=True):
        o = attempt(lambda case=case: ours(case))
        assert o == t, (str(case)[:800], str(o)[:800], str(t)[:800])
        seen.add(o.get("error", "ok"))
    return seen


def tab(r: random.Random, i: int) -> dict[str, Any]:
    title = r.choice(TITLES)
    names = POLICY["required_headers"].get(title) or ["ID", "V", "x"]
    head = [r.choice([n, n, n, n, n, "ID", " ", "é", "😀"]) for n in names]
    row = lambda n, values: {"r": n, "cells": [
        {"c": c, "v": v, "f": r.choice([None, None, None, None, "A1"]) if n > 1 else None, "t": r.choice(["text", "text", "number"])} for c, v in enumerate(values, 1) if c == 1 or r.random() < 0.95
    ]}
    rows = [] if r.random() < 0.05 else [row(1, head), *(row(n, [r.choice(["a", "b", "", "😀 b", " ", 'q"', "x,y", "=1"]) for _ in head]) for n in range(2, r.randrange(2, 5)))]
    return {"tab_id": r.choice([None, f"t{i}", f"t{i}", f"t{r.randrange(4)}"]), "title": title, "index": i, "hidden": r.random() < 0.1, "rows": rows}


def test_tabs_reconcile_the_same_with_and_without_a_baseline_and_an_overlay() -> None:
    r = random.Random(1)
    entry = lambda: {"disposition": r.choice(["import", "hold", "out-of-scope", "x"] if r.random() < 0.1 else ["import", "hold", "out-of-scope"]), "reason": r.choice(["ok"] * 9 + [""]), "id_column": "ID",
                     "reviewer": r.choice(["r"] * 9 + [" OWNER"]), "reviewed_at": r.choice(["2026-01-05T00:00:00Z"] * 9 + ["x"]), **r.choice([{}, {"hidden_reviewed": True}])}
    cases = []
    for _ in range(3000):
        tabs = [tab(r, i) for i in range(r.randrange(1, 9))]
        before = [t for t in tabs if r.random() < 0.8] + [tab(r, 20 + i) for i in range(r.randrange(3))]
        before = [{**t, "title": r.choice(TITLES)} if r.random() < 0.2 else t for t in before]
        overlay = r.choice([None, {"schema": "dsi.tab-overlay.v1", "exported_by": r.choice(["owner"] * 9 + [" "]), "tabs": {t: entry() for t in r.sample(TITLES[len(POLICY["tabs"]) :] if r.random() < 0.9 else TITLES, 3)}}])
        if overlay and r.random() < 0.5:
            overlay["accepts"] = r.choice([{"content_digest": "d", "reviewer": "r", "reviewed_at": "2026-01-05T00:00:00Z"}, {"content_digest": "e", "reviewer": "r", "reviewed_at": "2026-01-05T00:00:00Z"}, {}, None, {"content_digest": "d", "reviewer": "Owner ", "reviewed_at": "2026-01-05T00:00:00Z"}])
        cases.append({"policy": POLICY, "tabs": tabs, "before": r.choice([None, before]), "overlay": overlay})
    code = """const { describeTab } = await at("intake/catalog/snapshot.mjs"); const c = await at("intake/catalog/reconcile.mjs"); const { toUpstreamBundle } = await at("intake/catalog/upstream-bundle.mjs");
    say(given.map(({ policy, tabs, before, overlay }) => attempt(() => { const observed = tabs.map((t) => describeTab(t, t.rows)), previous = before && before.map((t) => describeTab(t, t.rows));
      const rec = c.reconcileTabs({ policy: c.applyOverlay(policy, overlay), observed, previous });
      const b = attempt(() => { const u = toUpstreamBundle({ reconciliation: rec, rows: new Map(tabs.map((t) => [t.index, t.rows])), exported_at: "2026-01-01T00:00:00Z", exported_by: "s", contract_tabs: Object.keys(policy.tabs) }); return [Buffer.from(u.manifestBytes).toString("base64"), [...u.files].map(([n, d]) => [n, Buffer.from(d).toString("base64")])]; });
      return [observed, rec, c.redactedSummary(rec, policy, { tabs: observed }), attempt(() => c.acceptedBy(overlay, { content_digest: "d" })), b]; })));"""

    def ours(c: dict[str, Any]) -> list[Any]:
        observed = [describe_tab(t, t["rows"]) for t in c["tabs"]]
        previous = c["before"] and [describe_tab(t, t["rows"]) for t in c["before"]]
        rec = reconcile_tabs(policy=apply_overlay(c["policy"], c["overlay"]), observed=observed, previous=previous)

        def bundle() -> list[Any]:
            rows = {t["index"]: t["rows"] for t in c["tabs"]}
            u = to_upstream_bundle(reconciliation=rec, rows=rows, exported_at="2026-01-01T00:00:00Z", exported_by="s", contract_tabs=list(c["policy"]["tabs"]))
            return [b64(u["manifestBytes"]), [[n, b64(d)] for n, d in u["files"].items()]]

        return [observed, rec, redacted_summary(rec, c["policy"], {"tabs": observed}), attempt(lambda: accepted_by(c["overlay"], {"content_digest": "d"})), attempt(bundle)]

    assert {"ok", "overlay_malformed", "overlay_self_review", "overlay_overrides_public_policy"} <= compare(cases, ours, code)


def test_folders_and_required_exports_compare_the_same() -> None:
    r = random.Random(2)
    titles = [e["title"] for e in REQUIRED["exports"]]
    name = lambda: r.choice([
        lambda: r.choice(titles).replace("—", r.choice(["—", "_", "-", ""])) + r.choice([".docx", ".xlsx", ".md", ".PDF", "", ".zip", ".csv"]), lambda: r.choice(titles).upper(),
        lambda: r.choice(["a", "é", "e\u0301", "😀", "\uffff", "../x", "a\\b", "holdout/x", "evals/y", "İ", "ﬁ", "x "]) + r.choice([".md", ".txt", ""]),
    ])()
    folder = lambda: {r.choice(["", "d/", "D/é/"]) + name(): r.choice(["1", "2", "3", "x" * 9]) for _ in range(r.randrange(9))}
    cases = [{"required": REQUIRED, "a": folder(), "b": folder()} for _ in range(3000)]
    code = """const i = await at("intake/catalog/inventory.mjs"); const at0 = "2026-01-10T00:00:00Z"; const key = new Uint8Array(32).fill(7);
    const take = (f) => i.takeInventory(new Map(Object.entries(f).map(([k, v]) => [k, new Uint8Array(Buffer.from(v))])), { captured_at: at0 });
    say(given.map(({ required, a, b }) => attempt(() => { const x = take(a), y = take(b), change = i.compareInventories(x, y), report = i.checkRequired(required, y);
      return [x, change, i.compareInventories(null, y).counts, report, i.redactedInventory(report, change), attempt(() => { const d = i.draftManifest(y, { hmacKey: key, export_id: "f-1", exported_at: at0, exported_by: "o" }); return [JSON.stringify(d.manifest), d.unsafe_paths ?? d.unsafePaths ?? null]; })]; })));"""

    def ours(c: dict[str, Any]) -> list[Any]:
        at = "2026-01-10T00:00:00Z"
        x, y = (take_inventory({k: v.encode() for k, v in c[k0].items()}, captured_at=at) for k0 in ("a", "b"))
        change, report = compare_inventories(x, y), check_required(c["required"], y)

        def draft() -> list[Any]:
            d = draft_manifest(y, hmac_key=KEY, export_id="f-1", exported_at=at, exported_by="o")
            members = d["manifest"]["members"]
            held = {m["sha256"] for m in members if evaluation_path(m["path"])}
            for m in members:
                # A copy of evaluation material is marked here and not in the legacy version. Nothing else differs.
                assert (m.get("eval_holdout") is True) == (m["sha256"] in held)
                if not evaluation_path(m["path"]) and m.pop("eval_holdout", None):
                    copies.append(m["path"])
            return [stringify(d["manifest"]), d["unsafe_paths"]]

        return [x, change, compare_inventories(None, y)["counts"], report, redacted_inventory(report, change), attempt(draft)]

    copies: list[str] = []
    compare(cases, ours, code)
    assert copies


def test_a_history_of_captures_and_decisions_ends_in_the_same_catalogue() -> None:
    r = random.Random(3)
    keys = ["a", "b", "c", "😀", "\uffff"]

    def step() -> list[Any]:
        if r.random() < 0.6:
            return ["capture", {"source_key": r.choice(keys), "name": r.choice("nm"), "revision": r.choice([None, "1", "2"]), "digest": r.choice(["d1", "d2", "d3"]), "modified_at": None,
                                "captured_at": f"2026-01-0{r.randrange(1, 9)}T00:00:00Z", "parent_key": None, "lineage": [], "access_class": r.choice(["public", "withheld"])}]
        return ["decide", {"source_key": r.choice(keys), "others": r.sample(keys, r.randrange(3)), "decision": r.choice(["same", "distinct", "split", "x"]), "reviewer": r.choice(["r", "r", "Owner"]),
                           "at": "2026-01-05T00:00:00Z", "proposer": r.choice([None, "owner"])}]

    cases = [[step() for _ in range(25)] for _ in range(1200)]
    code = """const c = await at("intake/catalog/catalog.mjs"); say(given.map((steps) => { const k = c.createCatalog(); const out = steps.map(([w, x]) => attempt(() => w === "capture" ? c.recordCapture(k, x) : c.decideAlias(k, x)));
      return { ok: [out, k, c.catalogDigest(k), ["a", "b", "c", "😀", "\\uffff"].map((n) => c.resolveKey(k, n))] }; }));"""

    def ours(steps: list[Any]) -> list[Any]:
        c = create_catalog()
        out = [attempt(lambda w=w, x=x: record_capture(c, x) if w == "capture" else decide_alias(c, **x)) for w, x in steps]
        return [out, c, catalog_digest(c), [resolve_key(c, k) for k in keys]]

    compare(cases, ours, code)


class Tree:
    def __init__(self, tree: dict[str, Any]) -> None:
        self.tree = tree

    async def list_children(self, folder_id: str, token: str | None) -> dict[str, Any]:
        at, items = int(token or 0), self.tree.get(folder_id, [])
        return {"items": items[at : at + 2], "next": str(at + 2) if at + 2 < len(items) else None}


def test_captures_of_a_workbook_and_of_folders_have_the_same_digest() -> None:
    r = random.Random(4)
    snapshots = [capture(synthetic_register(tabs=n))["snapshot"] for n in (1, 40, 95)]
    code = """const { captureWorkbook, sourceKey } = await at("intake/catalog/snapshot.mjs"); const { syntheticRegister, syntheticPort } = await at("intake/catalog/synthetic.mjs"); const out = [];
    for (const tabs of given) out.push((await captureWorkbook(syntheticPort(syntheticRegister({ tabs })), { source_key: sourceKey(new Uint8Array(32).fill(7), "synthetic-register"), captured_at: "2026-01-04T00:00:00Z" })).snapshot); say(out);"""
    assert node(code, [1, 40, 95]) == json.loads(json.dumps(snapshots))

    def tree() -> dict[str, Any]:
        ids = ["root", "F1", "F2", "F3"]
        return {i: [{"id": r.choice([*ids, f"x{n}"]), "name": r.choice(["a.md", "é", "e\u0301", "😀", " "]), "kind": r.choice(["file", "folder", "shortcut"]),
                     **r.choice([{}, {"revision": "1", "modified_at": "2026-01-01T00:00:00Z"}])} for n in range(r.randrange(5))] for i in ids}

    trees = [tree() for _ in range(1500)]
    code = """const { captureFolder } = await at("intake/catalog/snapshot.mjs"); const out = [];
    for (const tree of given) { const port = { listChildren: async (id, token) => { const at0 = Number(token ?? 0), items = tree[id] ?? []; return { items: items.slice(at0, at0 + 2), next: at0 + 2 < items.length ? String(at0 + 2) : null }; } };
      try { out.push({ ok: await captureFolder(port, "root", { hmacKey: new Uint8Array(32).fill(7), captured_at: "2026-01-04T00:00:00Z" }) }); } catch (e) { out.push({ error: e.code ?? String(e) }); } } say(out);"""
    seen = compare(trees, lambda t: asyncio.run(capture_folder(Tree(t), "root", hmac_key=KEY, captured_at="2026-01-04T00:00:00Z")), code)
    assert "ok" in seen
