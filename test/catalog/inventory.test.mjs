import test from "node:test";
import assert from "node:assert/strict";
import fs from "node:fs";
import path from "node:path";
import { checkRequired, compareInventories, draftManifest, redactedInventory, takeInventory } from "../../intake/catalog/inventory.mjs";
import { reconcileTabs } from "../../intake/catalog/reconcile.mjs";
import { captureWorkbook } from "../../intake/catalog/snapshot.mjs";
import { syntheticPort, syntheticRegister } from "../../intake/catalog/synthetic.mjs";
import * as command from "../../src/intake/command.mjs";
import { importExport, listCandidates } from "../../src/intake/importer.mjs";
import { openStore } from "../../src/intake/store.mjs";
import { bytes, key, tmpStore } from "../intake/support/export.mjs";

const AT = "2026-01-10T00:00:00Z", REQUIRED = JSON.parse(fs.readFileSync(new URL("../../intake/catalog/required-exports.v1.json", import.meta.url), "utf8")), POLICY = JSON.parse(fs.readFileSync(new URL("../../intake/catalog/tab-policy.v1.json", import.meta.url), "utf8"));
const inv = (o) => takeInventory(new Map(Object.entries(o).map(([k, v]) => [k, bytes(v)])), { captured_at: AT }), hmacKey = new Uint8Array(32).fill(7);
const lineOf = (r, id) => r.lines.find((l) => l.id === id), MASTER = "DeFi Scoring _ Local AI Intelligence Master Register.xlsx";

test("every export and topic of the list is well formed, and a topic without a public title says so", () => {
  assert.equal(new Set(REQUIRED.exports.map((e) => e.id)).size, REQUIRED.exports.length); assert.ok(REQUIRED.exports.every((e) => e.topics.every((t) => REQUIRED.topics.includes(t)) && e.issues.length && /^2026-12-\d\d$/.test(e.modified_on)));
  assert.ok(!/https?:|docs\.google|drive\.google/.test(JSON.stringify(REQUIRED)));
  const r = checkRequired(REQUIRED, inv({})); assert.equal(r.complete, false); assert.ok(r.lines.every((l) => l.status === "missing"));
  assert.deepEqual(r.topics.filter((t) => t.status === "no_title_known").map((t) => t.topic), ["blockchain-infrastructure", "node-rpc-research"]);
});
test("a title is found after a download changed its punctuation, and its revision stays unconfirmed", () => {
  const r = checkRequired(REQUIRED, inv({ [`a/${MASTER}`]: "x", "other.txt": "y" })); assert.equal(lineOf(r, "master-register").status, "found_revision_unconfirmed"); assert.equal(r.other_files, 1);
  assert.equal(lineOf(checkRequired(REQUIRED, inv({ [MASTER.replace("xlsx", "pdf")]: "x" })), "master-register").status, "unusable_format");
  assert.equal(lineOf(checkRequired(REQUIRED, inv({ [`a/${MASTER}`]: "x", [`b/${MASTER}`]: "y" })), "master-register").status, "ambiguous");
  assert.equal(lineOf(checkRequired(REQUIRED, inv({ [`Copy of ${MASTER}`]: "x" })), "master-register").status, "missing", "a similar title is not the title");
});
test("two inventories give one status for each file, and a move is only a proposal", () => {
  const c = compareInventories(inv({ "a.md": "1", "b.md": "2", "c.md": "3", "d.md": "4" }), inv({ "a.md": "1", "b.md": "changed", "moved.md": "3", "new.md": "9", "twin.md": "9" }));
  assert.deepEqual(c.counts, { unchanged: 1, changed: 1, possible_rename: 1, added: 2, missing: 1 }); assert.deepEqual(c.duplicates, [["new.md", "twin.md"]]); assert.equal(c.lines.find((l) => l.path === "moved.md").from, "c.md");
  assert.equal(compareInventories(null, inv({ "a.md": "1" })).counts.added, 1);
});
test("a draft manifest opens nothing: an import of it stores no text", (t) => {
  const files = new Map([["a.md", bytes("Readable text.")], ["heldout/x.md", bytes("An answer.")]]), i = takeInventory(files, { captured_at: AT }), { manifest } = draftManifest(i, { hmacKey, export_id: "folder-1", exported_at: AT, exported_by: "owner" });
  assert.ok(manifest.members.every((m) => m.disposition === "hold" && m.access_class === "restricted")); assert.equal(manifest.members[1].eval_holdout, true);
  const store = openStore(path.join(tmpStore(t), "research")), r = importExport({ store, manifestBytes: bytes(JSON.stringify(manifest)), files, imported_at: AT });
  assert.equal(r.counts.held, 2); assert.deepEqual(listCandidates(store), []); assert.equal(fs.readdirSync(path.join(store.root, "objects")).length, 0);
});
test("the public report has no path, digest or unknown title", () => {
  const i = inv({ "PRIVATE-NAME.md": "x", [MASTER]: "y" }), s = JSON.stringify(redactedInventory(checkRequired(REQUIRED, i), compareInventories(null, i)));
  assert.ok(!s.includes("PRIVATE") && !/[0-9a-f]{64}/.test(s) && !s.includes(MASTER));
});
test("the command keeps the paths private, compares with the last run and imports with a separate manifest", async (t) => {
  const dir = tmpStore(t), out = [], io = { out: (s) => out.push(s), err: () => {} }, folder = path.join(dir, "folder"), before = process.env.DSI_HOME; process.env.DSI_HOME = path.join(dir, "home");
  t.after(() => { if (before === undefined) delete process.env.DSI_HOME; else process.env.DSI_HOME = before; });
  fs.mkdirSync(folder); fs.writeFileSync(path.join(folder, "PRIVATE-NAME.md"), "PRIVATE-TEXT"); fs.writeFileSync(path.join(folder, "manifest.json"), "{}");
  assert.equal(await command.run(["inventory", folder, "--exported-by", "owner"], io), 1); assert.equal(JSON.parse(out[0]).files.added, 2);
  assert.equal(await command.run(["inventory", folder, "--exported-by", "owner"], io), 1); assert.equal(JSON.parse(out[1]).files.unchanged, 2);
  assert.equal(await command.run(["import", folder, "--manifest", path.join(dir, "home", "research", "draft-manifest.json")], io), 0); assert.ok(!out.join("").includes("PRIVATE"));
  await assert.rejects(command.run(["inventory", folder], io), { code: "invalid_arguments" }); await assert.rejects(command.run(["register", "x.xlsx", "--manifest", "y"], io), { code: "invalid_arguments" });
});
test("changed values of a tab are recorded without a review, and 95 tabs stay 95 lines", async () => {
  const cap = (tabs) => captureWorkbook(syntheticPort(tabs), { source_key: key("r"), captured_at: AT }).then((x) => x.snapshot.tabs), a = syntheticRegister(), b = structuredClone(a); b[0].rows[1].cells[3].v = "another value";
  const r = reconcileTabs({ policy: POLICY, observed: await cap(b), previous: await cap(a) }); assert.equal(r.lines.length, 95); assert.deepEqual(r.lines.filter((l) => l.reasons.includes("values_changed")).map((l) => [l.title, l.review_required, l.disposition]), [["Evidence Log", false, "import"]]);
});
