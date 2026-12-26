// Offline intake commands. Private output goes only to the research store; stdout carries counts and reason codes.
import fs from "node:fs";
import path from "node:path";
import { randomBytes } from "node:crypto";
import { parseArgs } from "node:util";
import { EXIT, fail } from "../lib/errors.mjs";
import { canonical, pretty, sha256 } from "../lib/canonical.mjs";
import { stateRoot, storeDir } from "../lib/state-dir.mjs";
import { createCatalog, recordCapture } from "../../intake/catalog/catalog.mjs";
import { acceptedBy, applyOverlay, reconcileTabs, redactedSummary } from "../../intake/catalog/reconcile.mjs";
import { captureWorkbook, sourceKey, xlsxPort } from "../../intake/catalog/snapshot.mjs";
import { importExport } from "./importer.mjs";
import { parseRestricted } from "./restricted.mjs";
import { checkRequired, compareInventories, draftManifest, redactedInventory, takeInventory } from "../../intake/catalog/inventory.mjs";
import { openJournal } from "../memory/journal.mjs";
import { approvedManifest, checkReview, classifyExports, reviewQueue, reviewTemplate, sourceHistory, storeStatus } from "./operator.mjs";
import { openStore } from "./store.mjs";

export const name = "intake";
export const summary = "Offline research intake: intake discover [DIR] | intake register FILE.xlsx | intake inventory DIR --exported-by NAME | intake review | intake decide REVIEW.json | intake import DIR [--approved | --manifest FILE] | intake status | intake history CANDIDATE";

const POLICY = new URL("../../intake/catalog/tab-policy.v1.json", import.meta.url);
const REQUIRED = new URL("../../intake/catalog/required-exports.v1.json", import.meta.url);
const read = (f) => { try { return new Uint8Array(fs.readFileSync(f)); } catch { return fail("usage", "input_unreadable"); } };

/** Reads every file below a directory. In an export, manifest.json is the manifest and no member. A link is refused. */
function readExport(base, { all = false } = {}) {
  const files = new Map();
  const walk = (dir) => {
    for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
      const f = path.join(dir, e.name), rel = path.relative(base, f).split(path.sep).join("/");
      if (e.isDirectory()) walk(f);
      else if (!e.isFile()) fail("refused", "export_special_file");
      else if (all || rel !== "manifest.json") files.set(rel, read(f));
    }
  };
  try { walk(base); } catch (e) { if (e.code === "ENOENT" || e.code === "ENOTDIR") fail("usage", "input_unreadable"); throw e; }
  return files;
}

/** Private JSON files in the research store, and the key that hides which source an ID stands for. */
function privateFiles(root) {
  const at = (n) => path.join(root, n);
  if (!fs.existsSync(at("source-key.bin"))) fs.writeFileSync(at("source-key.bin"), randomBytes(32), { mode: 0o600, flag: "wx" });
  return {
    json: (n) => (fs.existsSync(at(n)) ? JSON.parse(fs.readFileSync(at(n), "utf8")) : null), save: (n, v) => fs.writeFileSync(at(n), pretty(v), { mode: 0o600 }), hmacKey: read(at("source-key.bin")),
  };
}

/** Lists a downloaded folder. The paths and the draft manifest stay in the research store. */
function inventory(root, dir, now, exported_by) {
  const { json, save, hmacKey } = privateFiles(root), found = takeInventory(readExport(path.resolve(dir), { all: true }), { captured_at: now }), change = compareInventories(json("folder-inventory.json"), found), report = checkRequired(JSON.parse(fs.readFileSync(REQUIRED, "utf8")), found);
  if (!found.entries.length) fail("usage", "export_empty");
  const { manifest, unsafe_paths } = draftManifest(found, { hmacKey, export_id: `folder-${found.digest.slice(0, 16)}`, exported_at: now, exported_by });
  save("folder-inventory.json", found); save("folder-report.json", { report, change }); save("draft-manifest.json", manifest);
  return { report: { ...redactedInventory(report, change), unsafe_paths, held_until_reviewed: manifest.members.length }, ok: report.complete && !unsafe_paths };
}

async function register(root, file, now) {
  const { json, save, hmacKey } = privateFiles(root);
  const bytes = read(file), parsed = parseRestricted({ name: "register.xlsx", bytes });
  if (!parsed.ok) fail("refused", parsed.code);
  const { snapshot } = await captureWorkbook(xlsxPort({ tabs: parsed.result.tabs, digest: sha256(bytes), modified_at: null }), { source_key: sourceKey(hmacKey, "master-register"), captured_at: now, access_class: "restricted" });
  const policy = JSON.parse(fs.readFileSync(POLICY, "utf8")), overlay = json("tab-overlay.json"), accepted = acceptedBy(overlay, snapshot);
  // Only a snapshot that a reviewer accepted becomes the baseline of later comparisons.
  if (accepted) save("register-baseline.json", snapshot);
  const previous = json("register-baseline.json");
  const reconciliation = reconcileTabs({ policy: applyOverlay(policy, overlay), observed: snapshot.tabs, previous: previous?.tabs ?? null });
  save("register-reconciliation.json", { snapshot, reconciliation });
  const catalog = json("research-catalog.json") ?? createCatalog(), { status } = recordCapture(catalog, { source_key: snapshot.source_key, name: "master-register", revision: snapshot.revision, digest: snapshot.content_digest, modified_at: null, captured_at: now, parent_key: null, access_class: snapshot.access_class });
  save("research-catalog.json", catalog);
  // Without an accepted baseline a changed header or formula cannot be seen, so the result is not complete.
  const ok = previous !== null && reconciliation.no_silent_omissions && reconciliation.baseline_reconciles && reconciliation.totals.review_required === 0;
  return { report: { ...redactedSummary(reconciliation, policy, snapshot), content_digest: snapshot.content_digest, accepted_baseline: previous !== null, catalog: status }, ok };
}

/** Folders and files directly below the inbox. Nothing is followed out of it. */
function discover(root, dir, index) {
  const base = dir === undefined ? path.join(root, "inbox") : path.resolve(dir);
  if (dir === undefined) fs.mkdirSync(base, { recursive: true, mode: 0o700 });
  let entries;
  try { entries = fs.readdirSync(base, { withFileTypes: true }); } catch { return fail("usage", "input_unreadable"); }
  return classifyExports(entries.map((e) => {
    if (e.isFile()) return { name: e.name, kind: "file" };
    if (!e.isDirectory()) return { name: e.name, kind: "special" };
    try { return { name: e.name, kind: "folder", files: readExport(path.join(base, e.name), { all: true }) }; } catch (x) { if (x.code === "export_special_file") return { name: e.name, kind: "special" }; throw x; }
  }), index);
}
const json = (bytes) => { try { return JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(bytes)); } catch { return fail("usage", "input_unreadable"); } };

/** action -> [takes an input: "yes", "no" or "optional", options that it accepts] */
const ACTIONS = { discover: ["optional"], register: ["yes"], inventory: ["yes", "exported-by"], review: ["no"], decide: ["yes"], import: ["yes", "manifest", "approved"], status: ["no"], history: ["yes"] };
export async function run(argv, io) {
  let args;
  try { args = parseArgs({ args: argv, allowPositionals: true, options: { "exported-by": { type: "string" }, manifest: { type: "string" }, approved: { type: "boolean" } } }); } catch { fail("usage", "invalid_arguments"); }
  const { positionals: [action, input, ...rest], values } = args, by = values["exported-by"], [needs, ...allowed] = Object.hasOwn(ACTIONS, action ?? "") ? ACTIONS[action] : fail("usage", "unknown_action", Object.keys(ACTIONS).join(", "));
  if (rest.length || (needs === "yes" && !input) || (needs === "no" && input !== undefined) || Object.keys(values).some((k) => !allowed.includes(k)) || (action === "inventory" && !by?.trim()) || (values.manifest !== undefined && values.approved)) fail("usage", "invalid_arguments", summary);
  const now = new Date().toISOString(), env = io.env ?? process.env, store = openStore(storeDir("research", env));
  const files = () => privateFiles(store.root), log = () => openJournal({ dir: path.join(store.root, "review"), watermark: path.join(stateRoot(env), "watermarks", "intake-review.json") });
  const say = (report, ok = true) => { io.out(pretty(report)); return ok ? EXIT.ok : EXIT.failed; };
  /** The last inventory with its draft manifest. A review without one has nothing to refer to. */
  const inventoried = ({ json: get }) => { const draft = get("draft-manifest.json"), last = get("folder-report.json"); return draft && last ? { draft, ...last } : fail("usage", "no_inventory", "run intake inventory first"); };
  /** Rebuilds the private queue, the template and the manifest from the inventory and every review. */
  const refresh = (f) => {
    const { draft, report, change } = inventoried(f), entries = log().entries(), queue = reviewQueue({ draft, report, change, log: entries }), manifest = approvedManifest({ draft, log: entries });
    f.save("review-queue.json", queue); f.save("review-template.json", reviewTemplate(queue)); f.save("approved-manifest.json", manifest);
    return { schema: queue.schema, counts: queue.counts, duplicate_groups: queue.duplicate_groups, open_for_import: manifest.members.filter((m) => m.disposition === "import").length, private_files: ["review-queue.json", "review-template.json", "approved-manifest.json"] };
  };

  if (action === "discover") {
    const d = discover(store.root, input, store.loadIndex());
    files().save("discovery.json", d);
    return say({ schema: d.schema, counts: d.counts, problems: d.entries.filter((e) => e.code).map((e) => e.code).sort(), private_files: ["discovery.json"] }, !d.counts.invalid && !d.counts.refused);
  }
  if (action === "register") { const { report, ok } = await register(store.root, input, now); return say(report, ok); }
  if (action === "inventory") { const { report, ok } = inventory(store.root, input, now, by); return say(report, ok); }
  if (action === "review") return say(refresh(files()));
  if (action === "decide") {
    const f = files(), review = checkReview(json(read(input)), inventoried(f).draft, log().entries());
    if (Date.parse(review.decided_at) > Date.parse(now) + 300_000) fail("refused", "review_from_future");
    // A review that makes no valid manifest is refused before it is written down.
    const event = { review, at: now };
    approvedManifest({ draft: inventoried(f).draft, log: [...log().entries(), event] });
    const added = log().append(event, (entries) => !entries.some((e) => canonical(e.review) === canonical(review)));
    return say({ review: added === null ? "already_recorded" : "recorded", ...refresh(f) });
  }
  if (action === "status") {
    const { summary: s, detail } = storeStatus(store), f = files();
    f.save("intake-status.json", detail);
    const queue = f.json("review-queue.json");
    return say({ ...s, review_queue: queue?.counts ?? null, private_files: ["intake-status.json"] });
  }
  if (action === "history") return say({ schema: "dsi.source-history.v1", candidate_id: input, versions: sourceHistory(store.loadIndex(), input) });
  // The log decides, and not a file that was written before the last review.
  if (values.approved) refresh(files());
  const base = path.resolve(input), own = path.join(base, "manifest.json"), file = values.approved ? path.join(store.root, "approved-manifest.json") : path.resolve(values.manifest ?? own);
  return say(importExport({ store, manifestBytes: read(file), files: readExport(base, { all: file !== own }), imported_at: now }));
}
