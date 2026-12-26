import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import * as command from "../../src/intake/command.mjs";
import { listCandidates } from "../../src/intake/importer.mjs";
import { openStore } from "../../src/intake/store.mjs";
import { makeExport, tmpStore } from "./support/export.mjs";

/** A private home and a downloaded folder. go() runs one command and returns its exit code and output. */
function desk(t) {
  const dir = tmpStore(t), home = path.join(dir, "home"), folder = path.join(dir, "download"), research = path.join(home, "research"); fs.mkdirSync(folder);
  const put = (name, text) => fs.writeFileSync(path.join(folder, name), text), file = (n) => JSON.parse(fs.readFileSync(path.join(research, n), "utf8"));
  const go = async (...argv) => { const out = []; const code = await command.run(argv, { env: { DSI_HOME: home }, out: (s) => out.push(s) }); return { code, text: out.join(""), report: JSON.parse(out.join("")) }; };
  /** Fills in the template as a person would. */
  const decide = async (edit, who = "reviewer-one") => { await go("review"); const r = { ...file("review-template.json"), reviewer: who, decided_at: new Date().toISOString() }; r.items = r.items.map((x) => ({ ...x, reason: "looked at it", ...edit(file("review-queue.json").items.find((i) => i.source_key === x.source_key), x) })); const f = path.join(dir, "review.json"); fs.writeFileSync(f, JSON.stringify(r)); return go("decide", f); };
  return { dir, home, folder, research, put, file, go, decide, store: () => openStore(research) };
}
const open = { disposition: "import", access_class: "programme-internal", source_state: "proposed" };

test("from a download to an approved import, one file at a time", async (t) => {
  const d = desk(t); d.put("Bridge PRIVATE-NAME.md", "Bridges can halt. PRIVATE-TEXT"); d.put("Oracle.md", "Prices can be stale."); await d.go("inventory", d.folder, "--exported-by", "owner");
  assert.deepEqual((await d.go("review")).report.counts, { to_review: 2 }); await d.go("import", d.folder, "--approved"); assert.equal(listCandidates(d.store()).length, 0);
  const said = await d.decide((i) => (i.path === "Oracle.md" ? open : {})); assert.deepEqual([said.report.review, said.report.open_for_import, said.report.counts], ["recorded", 1, { opened: 1, kept_closed: 1 }]); assert.ok(!said.text.includes("PRIVATE"));
  const done = await d.go("import", d.folder, "--approved"); assert.deepEqual([done.report.counts.candidate, done.report.counts.held], [1, 1]); assert.equal(listCandidates(d.store())[0].text, "Prices can be stale.");
  assert.equal((await d.go("import", d.folder, "--approved")).report.status, "already_imported");
  const s = await d.go("status"); assert.deepEqual(s.report.by_outcome, { candidate: 1, held: 1 }); assert.deepEqual(s.report.last_import.changes, { reclassified: 1 }); assert.ok(!s.text.includes("PRIVATE"));
  const h = await d.go("history", listCandidates(d.store())[0].candidate_id); assert.deepEqual(h.report.versions.map((v) => [v.change, v.outcome]), [["added", "held"], ["reclassified", "candidate"]]);
});
test("a changed file closes itself until someone reviews the new bytes, and the old version stays", async (t) => {
  const d = desk(t); d.put("Oracle.md", "Prices can be stale."); await d.go("inventory", d.folder, "--exported-by", "owner"); await d.decide(() => open); await d.go("import", d.folder, "--approved");
  d.put("Oracle.md", "Prices can be stale for an hour."); await d.go("inventory", d.folder, "--exported-by", "owner"); assert.deepEqual((await d.go("review")).report.counts, { changed_since_review: 1 });
  await d.go("import", d.folder, "--approved"); assert.equal(listCandidates(d.store()).length, 0);
  await d.decide(() => open); await d.go("import", d.folder, "--approved"); const [c] = listCandidates(d.store()); assert.equal(c.text, "Prices can be stale for an hour."); assert.deepEqual((await d.go("history", c.candidate_id)).report.versions.map((v) => v.outcome), ["candidate", "held", "candidate"]);
});
test("closing a file again ends its text", async (t) => {
  const d = desk(t); d.put("a.md", "Text."); await d.go("inventory", d.folder, "--exported-by", "owner"); await d.decide(() => open); await d.go("import", d.folder, "--approved"); assert.equal(listCandidates(d.store()).length, 1);
  const item = d.file("review-queue.json").items[0], f = path.join(d.dir, "close.json"); fs.writeFileSync(f, JSON.stringify({ schema: "dsi.intake-review.v1", reviewer: "reviewer-two", decided_at: new Date().toISOString(), items: [{ source_key: item.source_key, sha256: item.sha256, ...open, disposition: "hold", reason: "rights withdrawn" }] }));
  await d.go("decide", f); assert.equal((await d.go("decide", f)).report.review, "already_recorded"); await d.go("import", d.folder, "--approved"); assert.equal(listCandidates(d.store()).length, 0);
});
test("a review is refused from the exporter, for other bytes, for unknown files, for the evaluation and without a reason", async (t) => {
  const d = desk(t); d.put("a.md", "Text."); fs.mkdirSync(path.join(d.folder, "holdout")); d.put("holdout/answers.md", "x"); await assert.rejects(d.go("review"), { code: "no_inventory" }); await d.go("inventory", d.folder, "--exported-by", "Owner");
  assert.ok(!(await d.go("review")).text.includes("a.md")); assert.equal(d.file("review-template.json").items.length, 1); await assert.rejects(d.decide(() => open, " owner "), { code: "self_review" });
  await assert.rejects(d.decide(() => ({ ...open, sha256: "0".repeat(64) })), { code: "review_of_other_bytes" }); await assert.rejects(d.decide(() => ({ ...open, source_key: `src_${"0".repeat(32)}` })), { code: "review_of_unknown_file" });
  await assert.rejects(d.decide(() => ({ ...open, reason: " " })), { code: "review_malformed" }); await assert.rejects(d.decide(() => ({ ...open, rights: "all" })), { code: "review_malformed" }); await assert.rejects(d.decide(() => ({ ...open, eval_holdout: true })), { code: "evaluation_material" });
  const x = d.file("review-queue.json").items.find((i) => i.evaluation_material); await assert.rejects(d.decide(() => ({ ...open, source_key: x.source_key, sha256: x.sha256 })), { code: "evaluation_material" });
  await assert.rejects(d.decide(() => ({ ...open, original_ids: "x" })), { code: "manifest_malformed" }); assert.deepEqual((await d.go("review")).report.counts, { to_review: 2 });
});
test("discovery sorts the inbox without opening it, and refuses what leads out of it", async (t) => {
  const d = desk(t), inbox = path.join(d.research, "inbox"); assert.deepEqual((await d.go("discover")).report.counts, {});
  const bundle = (n, edit = (b) => b) => { const b = edit(makeExport([{ path: "a.md", data: `Text ${n}.` }], { id: `exp-${n}` })); fs.mkdirSync(path.join(inbox, n)); fs.writeFileSync(path.join(inbox, n, "manifest.json"), b.manifestBytes); for (const [p, x] of b.files) fs.writeFileSync(path.join(inbox, n, p), x); };
  bundle("one"); bundle("two"); bundle("broken", (b) => ({ ...b, files: new Map([["a.md", "Other."]]) })); fs.mkdirSync(path.join(inbox, "raw")); fs.writeFileSync(path.join(inbox, "raw", "x.md"), "x"); fs.mkdirSync(path.join(inbox, "none")); fs.writeFileSync(path.join(inbox, "r.xlsx"), "x");
  await d.go("import", path.join(inbox, "one")); const r = await d.go("discover"); assert.equal(r.code, 1); assert.deepEqual(r.report.counts, { invalid: 1, download: 1, empty: 1, imported: 1, ready: 1, loose_file: 1 }); assert.deepEqual(r.report.problems, ["member_size_mismatch"]);
  fs.symlinkSync("/etc", path.join(inbox, "link")); assert.equal((await d.go("discover")).report.counts.refused, 1); assert.equal(d.file("discovery.json").entries.find((e) => e.name === "link").code, "export_special_file");
});
test("options that do not belong to an action are refused", async (t) => {
  const d = desk(t); for (const argv of [["import", "x", "--approved", "--manifest", "y"], ["status", "x"], ["decide"], ["review", "--approved"], ["history", "a", "b"], ["inventory", "x", "--exported-by", " "]]) await assert.rejects(d.go(...argv), { code: "invalid_arguments" });
  await assert.rejects(d.go("toString"), { code: "unknown_action" }); await assert.rejects(d.go("history", "cnd_none"), { code: "unknown_candidate" });
});
test("a reviewer who becomes the exporter, an older decision and a mark of the evaluation open nothing", async (t) => {
  const d = desk(t); d.put("a.md", "Text."); await d.go("inventory", d.folder, "--exported-by", "owner"); await d.decide(() => open); await d.go("inventory", d.folder, "--exported-by", " Reviewer-One"); assert.equal((await d.go("import", d.folder, "--approved")).report.counts.candidate ?? 0, 0); assert.deepEqual((await d.go("review")).report.counts, { to_review: 1 });
  const e = desk(t); e.put("a.md", "Text."); await e.go("inventory", e.folder, "--exported-by", "owner"); await e.go("review"); const { source_key, sha256 } = e.file("review-queue.json").items[0], send = async (o, decided_at) => { const f = path.join(e.dir, "r.json"); fs.writeFileSync(f, JSON.stringify({ schema: "dsi.intake-review.v1", reviewer: "r", decided_at, items: [{ source_key, sha256, ...open, reason: "x", ...o }] })); return (await e.go("decide", f)).report.open_for_import; };
  assert.equal(await send({ disposition: "hold" }, "2026-01-02T00:00:00Z"), 0); assert.equal(await send({}, "2026-01-01T00:00:00Z"), 0, "an older decision"); await assert.rejects(send({ disposition: "hold", eval_holdout: "true" }, "2026-01-03T00:00:00Z"), { code: "review_malformed" }); assert.equal(await send({}, "2026-01-04T00:00:00Z"), 1);
  fs.copyFileSync(path.join(e.research, "approved-manifest.json"), path.join(e.dir, "old.json")); await send({ disposition: "hold", eval_holdout: true }, "2026-01-05T00:00:00Z"); await assert.rejects(send({}, "2026-01-06T00:00:00Z"), { code: "evaluation_material" });
  fs.copyFileSync(path.join(e.dir, "old.json"), path.join(e.research, "approved-manifest.json")); await e.go("import", e.folder, "--approved"); assert.equal(listCandidates(e.store()).length, 0, "the log decides and not an old file");
});
test("discovery knows an approved download by its bytes, and sees a change after the import", async (t) => {
  const d = desk(t), folder = path.join(d.research, "inbox", "pack"), status = async () => (await d.go("discover")).report.counts; fs.mkdirSync(folder, { recursive: true }); for (const n of ["a", "b"]) fs.writeFileSync(path.join(folder, `${n}.md`), n); assert.deepEqual(await status(), { download: 1 });
  await d.go("inventory", folder, "--exported-by", "owner"); await d.decide(() => open); await d.go("import", folder, "--approved"); assert.deepEqual(await status(), { imported: 1 }); fs.writeFileSync(path.join(folder, "b.md"), "changed"); assert.deepEqual(await status(), { changed: 1 });
});
