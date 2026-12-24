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
import { openStore } from "./store.mjs";

export const name = "intake";
export const summary = "Offline research intake: intake register FILE.xlsx | intake import EXPORT_DIR";

const POLICY = new URL("../../intake/catalog/tab-policy.v1.json", import.meta.url);
const read = (f) => { try { return new Uint8Array(fs.readFileSync(f)); } catch { return fail("usage", "input_unreadable"); } };

/** Reads every file below an export directory except its manifest. A link is refused. */
function readExport(base) {
  const files = new Map();
  const walk = (dir) => {
    for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
      const f = path.join(dir, e.name), rel = path.relative(base, f).split(path.sep).join("/");
      if (e.isDirectory()) walk(f);
      else if (!e.isFile()) fail("refused", "export_special_file");
      else if (rel !== "manifest.json") files.set(rel, read(f));
    }
  };
  try { walk(base); } catch (e) { if (e.code === "ENOENT" || e.code === "ENOTDIR") fail("usage", "input_unreadable"); throw e; }
  return files;
}

async function register(root, file, now) {
  const at = (n) => path.join(root, n);
  const json = (n) => (fs.existsSync(at(n)) ? JSON.parse(fs.readFileSync(at(n), "utf8")) : null);
  const save = (n, v) => fs.writeFileSync(at(n), pretty(v), { mode: 0o600 });
  if (!fs.existsSync(at("source-key.bin"))) fs.writeFileSync(at("source-key.bin"), randomBytes(32), { mode: 0o600, flag: "wx" });
  const bytes = read(file), parsed = parseRestricted({ name: "register.xlsx", bytes });
  if (!parsed.ok) fail("refused", parsed.code);
  const { snapshot } = await captureWorkbook(xlsxPort({ tabs: parsed.result.tabs, digest: sha256(bytes), modified_at: null }), { source_key: sourceKey(read(at("source-key.bin")), "master-register"), captured_at: now, access_class: "restricted" });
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
  const { positionals: [action, input, ...rest] } = parseArgs({ args: argv, allowPositionals: true });
  if (!["register", "import"].includes(action) || !input || rest.length) fail("usage", "unknown_action", "register FILE.xlsx or import EXPORT_DIR");
  const now = new Date().toISOString(), store = openStore(storeDir("research"));
  if (action === "register") {
    const { report, ok } = await register(store.root, input, now);
    io.out(pretty(report));
    return ok ? EXIT.ok : EXIT.failed;
  }
  const base = path.resolve(input);
  io.out(pretty(importExport({ store, manifestBytes: read(path.join(base, "manifest.json")), files: readExport(base), imported_at: now })));
  return EXIT.ok;
}
