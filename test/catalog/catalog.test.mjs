import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { captureFolder, captureWorkbook, describeTab, sourceKey, xlsxPort } from "../../intake/catalog/snapshot.mjs";
import { applyOverlay, reconcileTabs, redactedSummary } from "../../intake/catalog/reconcile.mjs";
import { createCatalog, decideAlias, historyOf, recordCapture, resolveKey } from "../../intake/catalog/catalog.mjs";
import { syntheticPort, syntheticRegister } from "../../intake/catalog/synthetic.mjs";
import { toUpstreamBundle } from "../../intake/catalog/upstream-bundle.mjs";
import * as command from "../../src/intake/command.mjs";
import { tempDir } from "../support/repo.mjs";
import { parseRestricted } from "../../src/intake/restricted.mjs";
import { sha256 } from "../../src/intake/kit.mjs";
import { makeXlsx } from "../intake/support/zip.mjs";

const policy = JSON.parse(fs.readFileSync(new URL("../../intake/catalog/tab-policy.v1.json", import.meta.url)));
const KEY = new Uint8Array(32).fill(7);
const opts = { source_key: sourceKey(KEY, "synthetic-register"), captured_at: "2026-01-04T00:00:00Z" };
const capture = (tabs, o) => captureWorkbook(syntheticPort(tabs, o), opts);
const line = (r, t) => r.lines.find((l) => l.title === t);

test("95 tabs reconcile with one line each; unnamed tabs are held, not dropped", async () => {
  const { snapshot } = await capture(syntheticRegister());
  const r = reconcileTabs({ policy, observed: snapshot.tabs });
  assert.deepEqual([r.totals.observed, r.totals.lines, r.totals.import, r.totals.hold, r.totals.missing], [95, 95, 6, 89, 0]);
  assert.ok(r.baseline_reconciles && r.no_silent_omissions);
  assert.equal(r.lines.filter((l) => l.reasons.includes("unreviewed_tab")).length, 88);
});
test("94 or 96 tabs do not reconcile with the baseline", async () => {
  for (const n of [94, 96]) assert.equal(reconcileTabs({ policy, observed: (await capture(syntheticRegister({ tabs: n }))).snapshot.tabs }).baseline_reconciles, false);
});
test("a missing tab, a new tab and a rename each need review", async () => {
  const before = (await capture(syntheticRegister())).snapshot.tabs;
  const tabs = syntheticRegister();
  tabs[4].title = "Research Gaps (old)";
  const gone = tabs.pop();
  tabs.push({ ...syntheticRegister({ tabs: 96 })[95], index: 94 });
  const r = reconcileTabs({ policy, observed: (await capture(tabs)).snapshot.tabs, previous: before });
  assert.deepEqual([line(r, "Research Gaps (old)").previous_title, line(r, "Research Gaps (old)").disposition], ["Research Gaps", "hold"]);
  assert.ok(line(r, gone.title).reasons.includes("missing_tab"));
  assert.ok(line(r, "Synthetic Tab 96").reasons.includes("new_tab"));
  assert.ok(r.no_silent_omissions && !r.baseline_reconciles);
});
test("without tab ids a rename is a candidate for review, never assumed", async () => {
  const strip = (ts) => ts.map((t) => ({ ...t, tab_id: null }));
  const before = (await capture(strip(syntheticRegister()))).snapshot.tabs;
  const tabs = strip(syntheticRegister()); tabs[50].title = "Renamed";
  const l = line(reconcileTabs({ policy, observed: (await capture(tabs)).snapshot.tabs, previous: before }), "Renamed");
  assert.ok(l.review_required && l.reasons.includes("renamed_tab"));
});
test("duplicate titles and conflicting tab ids hold every tab involved", async () => {
  const tabs = syntheticRegister(); tabs[20].title = tabs[21].title; tabs[30].tab_id = tabs[31].tab_id;
  const observed = tabs.map((t) => describeTab(t, t.rows));
  const r = reconcileTabs({ policy, observed });
  assert.equal(r.lines.filter((l) => l.reasons.includes("duplicate_title")).length, 2);
  assert.equal(r.lines.filter((l) => l.reasons.includes("conflicting_tab_id")).length, 2);
});
test("a renamed header holds an import tab", async () => {
  const before = (await capture(syntheticRegister())).snapshot.tabs;
  const tabs = syntheticRegister(); tabs[0].rows[0].cells[0].v = "Entry Identifier";
  const l = line(reconcileTabs({ policy, observed: (await capture(tabs)).snapshot.tabs, previous: before }), "Evidence Log");
  assert.deepEqual([l.disposition, l.reasons], ["hold", ["header_changed", "missing_required_header"]]);
});
test("a formula change moves the formula digest and not the value digest", () => {
  const a = syntheticRegister()[40], b = structuredClone(a); b.rows[1].cells[2].f = "2+1";
  const [x, y] = [describeTab(a, a.rows), describeTab(b, b.rows)];
  assert.equal(x.values_digest, y.values_digest); assert.notEqual(x.formulas_digest, y.formulas_digest);
  assert.deepEqual(x.header[2].types, ["formula"]);
});
test("partial pagination, a truncated tab and a mid-read edit are refused", async () => {
  await assert.rejects(capture(syntheticRegister(), { dropPage: true }), { code: "partial_snapshot" });
  await assert.rejects(capture(syntheticRegister(), { truncateTab: "g1005" }), { code: "partial_snapshot" });
  await assert.rejects(capture(syntheticRegister(), { editDuringRead: true }), { code: "mixed_snapshot" });
});
test("two identical exports are one capture; a correction appends and keeps the prior evidence", async () => {
  const c = createCatalog();
  const entry = async (tabs, revision, captured_at) => { const { snapshot } = await captureWorkbook(syntheticPort(tabs, { revision }), { ...opts, captured_at }); return { source_key: opts.source_key, name: "r", revision, digest: snapshot.content_digest, modified_at: null, captured_at, parent_key: null, lineage: [], access_class: "restricted" }; };
  assert.equal(recordCapture(c, await entry(syntheticRegister(), "rev_1", "2026-01-04T00:00:00Z")).status, "added");
  assert.equal(recordCapture(c, await entry(syntheticRegister(), "rev_1", "2026-01-05T00:00:00Z")).status, "duplicate");
  const t = syntheticRegister(); t[0].rows[1].cells[3].v = "corrected";
  assert.equal(recordCapture(c, await entry(t, "rev_2", "2026-01-06T00:00:00Z")).status, "corrected");
  assert.deepEqual(historyOf(c, opts.source_key).map((h) => h.supersedes), [null, 0]);
  const clash = await entry(syntheticRegister({ rowsPerTab: 5 }), "rev_1", "2026-01-07T00:00:00Z");
  assert.equal(recordCapture(c, clash).reason, "revision_content_conflict");
});
test("same content under two keys stays two sources until a reviewer decides; a split never guesses", () => {
  const c = createCatalog(); const e = (k, d) => ({ source_key: k, revision: null, digest: d, captured_at: "2026-01-04T00:00:00Z" });
  recordCapture(c, e("a", "d1")); assert.deepEqual(recordCapture(c, e("b", "d1")).same_content_as, ["a"]);
  assert.deepEqual(resolveKey(c, "a").keys, ["a"]);
  decideAlias(c, { source_key: "a", others: ["b"], decision: "same", reviewer: "r1", at: "2026-01-05T00:00:00Z" });
  assert.deepEqual(resolveKey(c, "b").keys, ["a", "b"]);
  recordCapture(c, e("p", "d2")); recordCapture(c, e("q", "d3")); recordCapture(c, e("s", "d4"));
  decideAlias(c, { source_key: "s", others: ["p", "q"], decision: "split", reviewer: "r1", at: "2026-01-05T00:00:00Z" });
  assert.deepEqual(resolveKey(c, "s"), { status: "split", keys: ["p", "q"] });
});
test("an overlay needs an independent reviewer and cannot loosen the public policy", () => {
  const ok = { schema: "dsi.tab-overlay.v1", exported_by: "owner", tabs: { "Synthetic Tab 50": { disposition: "out-of-scope", reason: "superseded", reviewer: "reviewer-1", reviewed_at: "2026-01-05T00:00:00Z" } } };
  assert.equal(applyOverlay(policy, ok).tabs["Synthetic Tab 50"].disposition, "out-of-scope");
  const self = structuredClone(ok); self.tabs["Synthetic Tab 50"].reviewer = " Owner ";
  assert.throws(() => applyOverlay(policy, self), { code: "overlay_self_review" });
  const loosen = structuredClone(ok); loosen.tabs = { "Coverage Intelligence": { ...ok.tabs["Synthetic Tab 50"] } };
  assert.throws(() => applyOverlay(policy, loosen), { code: "overlay_overrides_public_policy" });
});
test("the redacted summary holds no private title, id or value", async () => {
  const { snapshot } = await capture(syntheticRegister());
  const s = JSON.stringify(redactedSummary(reconcileTabs({ policy, observed: snapshot.tabs }), policy, snapshot));
  assert.ok(!/Synthetic Tab|SYN-|g10\d\d|src_/.test(s)); assert.match(s, /"unreviewed_tab":88/);
});
test("an owner-downloaded XLSX gives the same tab inventory offline", async () => {
  const tabs = syntheticRegister();
  const bytes = makeXlsx(tabs.map((t) => ({ title: t.title, rows: t.rows.map((r) => r.cells.map((c) => (c.f ? { f: c.f, v: c.v } : c.v))) })));
  const p = parseRestricted({ name: "register.xlsx", bytes });
  const { snapshot } = await captureWorkbook(xlsxPort({ tabs: p.result.tabs, digest: sha256(bytes), modified_at: null }), opts);
  assert.equal(reconcileTabs({ policy, observed: snapshot.tabs }).totals.import, 6);
  assert.equal(snapshot.tabs[40].formula_count, 1);
});
test("a folder inventory is stable, keeps lineage and exposes no Drive id", async () => {
  const tree = { root: [{ id: "SUB", name: "sub", kind: "folder" }, { id: "F1", name: "a.md", kind: "file", revision: "1" }], SUB: [{ id: "F2", name: "b.md", kind: "file", revision: "1" }, { id: "SUB", name: "loop", kind: "folder" }] };
  const port = { listChildren: async (id) => ({ items: tree[id], next: null }) };
  const s = await captureFolder(port, "root", { hmacKey: KEY, captured_at: opts.captured_at });
  assert.equal(s.file_count, 4); assert.ok(!JSON.stringify(s).includes('"F2"'));
  assert.equal(s.files.find((f) => f.name === "b.md").lineage.length, 2);
  let n = 0; const moving = { listChildren: async (id) => ({ items: id === "root" ? [{ id: "F1", name: `v${n++}`, kind: "file" }] : [], next: null }) };
  await assert.rejects(captureFolder(moving, "root", { hmacKey: KEY, captured_at: opts.captured_at }), { code: "mixed_snapshot" });
});
test("the synthetic export passes the website's own importer", { skip: !process.env.DSI_WEBSITE_REPO && "set DSI_WEBSITE_REPO to a website checkout" }, async () => {
  const up = await import(`${process.env.DSI_WEBSITE_REPO}/tools/intel/lib/register.mjs`);
  const contract = JSON.parse(fs.readFileSync(`${process.env.DSI_WEBSITE_REPO}/tools/intel/contracts/master-register.v2.json`));
  const { snapshot, rows } = await capture(syntheticRegister());
  const b = toUpstreamBundle({ reconciliation: reconcileTabs({ policy, observed: snapshot.tabs }), rows, exported_at: "2026-01-04T00:00:00Z", exported_by: "synthetic", contract_tabs: Object.keys(contract.sheets) });
  const plan = up.planImport(await up.loadExport(b, contract), contract);
  assert.equal(plan.refused, false); assert.deepEqual(plan.deviations.filter((d) => d.severity === "blocking"), []);
  assert.equal(plan.sheets.reduce((n, s) => n + s.accepted.length, 0), 24);
});

// Cases from the independent review of this module.
test("register exits with 1 until every tab is reviewed and the snapshot is accepted, and a reviewed rename clears", async (t) => {
  const dir = tempDir(t), home = path.join(dir, "home"), research = path.join(home, "research"), names = Object.keys(policy.tabs), who = { reviewer: "second-person", reviewed_at: "2026-01-05T00:00:00Z" };
  const before = process.env.DSI_HOME; process.env.DSI_HOME = home; t.after(() => { if (before === undefined) delete process.env.DSI_HOME; else process.env.DSI_HOME = before; });
  const rows = (n) => [policy.required_headers[n] ? [...new Set([policy.tabs[n].id_column, ...policy.required_headers[n]])] : ["X"], ["a", "b", "c"]];
  const go = async (titles, overlay = {}) => { fs.mkdirSync(research, { recursive: true }); fs.writeFileSync(path.join(research, "tab-overlay.json"), JSON.stringify({ schema: "dsi.tab-overlay.v1", exported_by: "owner", tabs: {}, ...overlay })); const f = path.join(dir, "r.xlsx"), out = []; fs.writeFileSync(f, makeXlsx(titles.map((n) => ({ title: n, rows: rows(n) })))); const exit = await command.run(["register", f], { out: (s) => out.push(s) }); return { exit, ...JSON.parse(out.join("")) }; };
  const own = (n) => ({ tabs: { [n]: { disposition: "hold", reason: "private", ...who } } });
  const first = await go([...names, "Mine"], own("Mine")); assert.equal(first.exit, 1); assert.equal(first.baseline_reconciles, false); assert.equal(first.accepted_baseline, false);
  const accept = (r) => ({ accepts: { content_digest: r.content_digest, ...who } });
  assert.equal((await go([...names, "Mine"], { ...own("Mine"), ...accept(first) })).exit, 0);
  const renamed = await go([...names, "Yours"], own("Yours")); assert.equal(renamed.exit, 1); assert.equal(renamed.reasons.renamed_tab, 1); assert.equal((await go([...names, "Yours"], own("Yours"))).exit, 1);
  await assert.rejects(go([...names, "Yours"], { ...own("Yours"), accepts: { ...accept(renamed).accepts, reviewer: " Owner" } }), { code: "overlay_self_review" });
  assert.equal((await go([...names, "Yours"], { ...own("Yours"), ...accept(renamed) })).exit, 0); assert.equal((await go(names, own("Yours"))).totals.missing, 1);
});
test("a reclassified source, a withdrawn alias and new formulas are all seen", () => {
  const c = createCatalog(), rec = (k, o = {}) => recordCapture(c, { source_key: k, name: k, revision: "1", digest: "d1", captured_at: "2026-01-01T00:00:00Z", access_class: "programme-internal", ...o }).status;
  rec("a"); rec("b"); assert.equal(rec("a", { access_class: "withheld" }), "reclassified"); assert.equal(rec("a", { access_class: "withheld" }), "duplicate");
  const d = { source_key: "a", others: ["b"], reviewer: "owner", at: "2026-01-02T00:00:00Z" }; decideAlias(c, { ...d, decision: "same" }); assert.deepEqual(resolveKey(c, "a").keys, ["a", "b"]); decideAlias(c, { ...d, decision: "distinct" }); assert.deepEqual(resolveKey(c, "a").keys, ["a"]);
  assert.throws(() => decideAlias(c, { ...d, decision: "same", proposer: " Owner" }), { code: "alias_self_review" });
  const tab = (f) => describeTab({ title: "Evidence Log", index: 0 }, [{ r: 1, cells: policy.required_headers["Evidence Log"].map((v, i) => ({ c: i + 1, v, f: null, t: "text" })) }, { r: 2, cells: [{ c: 1, v: "1", f, t: "text" }] }]);
  assert.ok(line(reconcileTabs({ policy, observed: [tab("A2")], previous: [tab(null)] }), "Evidence Log").reasons.includes("formulas_changed"));
});
