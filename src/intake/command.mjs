// Offline intake commands. Private output goes only to the research store; stdout carries counts and reason codes.
import fs from "node:fs";
import path from "node:path";
import { randomBytes } from "node:crypto";
import { parseArgs } from "node:util";
import { EXIT, fail } from "../lib/errors.mjs";
import { pretty, sha256 } from "../lib/canonical.mjs";
import { storeDir } from "../lib/state-dir.mjs";
import { createCatalog, recordCapture } from "../../intake/catalog/catalog.mjs";
import { acceptedBy, applyOverlay, reconcileTabs, redactedSummary } from "../../intake/catalog/reconcile.mjs";
import { captureWorkbook, sourceKey, xlsxPort } from "../../intake/catalog/snapshot.mjs";
import { importExport } from "./importer.mjs";
import { parseRestricted } from "./restricted.mjs";
import { checkRequired, compareInventories, draftManifest, redactedInventory, takeInventory } from "../../intake/catalog/inventory.mjs";
import { openStore } from "./store.mjs";

export const name = "intake";
export const summary = "Offline research intake: intake register FILE.xlsx | intake inventory DIR --exported-by NAME | intake import EXPORT_DIR [--manifest FILE]";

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

export async function run(argv, io) {
  let args;
  try { args = parseArgs({ args: argv, allowPositionals: true, options: { "exported-by": { type: "string" }, manifest: { type: "string" } } }); } catch { fail("usage", "invalid_arguments"); }
  const { positionals: [action, input, ...rest], values } = args, by = values["exported-by"];
  if (!["register", "inventory", "import"].includes(action) || !input || rest.length) fail("usage", "unknown_action", "register FILE.xlsx, inventory DIR or import EXPORT_DIR");
  if ((action === "inventory") !== (by !== undefined) || (values.manifest !== undefined && action !== "import") || (by !== undefined && !by.trim())) fail("usage", "invalid_arguments", "inventory needs --exported-by, and only import takes --manifest");
  const now = new Date().toISOString(), store = openStore(storeDir("research"));
  if (action === "register") {
    const { report, ok } = await register(store.root, input, now);
    io.out(pretty(report));
    return ok ? EXIT.ok : EXIT.failed;
  }
  if (action === "inventory") {
    const { report, ok } = inventory(store.root, input, now, by);
    io.out(pretty(report));
    return ok ? EXIT.ok : EXIT.failed;
  }
  const base = path.resolve(input);
  io.out(pretty(importExport({ store, manifestBytes: read(values.manifest ?? path.join(base, "manifest.json")), files: readExport(base, { all: values.manifest !== undefined && path.resolve(values.manifest) !== path.join(base, "manifest.json") }), imported_at: now })));
  return EXIT.ok;
}
