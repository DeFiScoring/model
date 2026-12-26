// Runs pinned website modules, and only the ones a person has approved (#10).
//
// Every requested file, and every local file it imports, must pass the import gate and match the
// compat lock. The bytes come from Git objects, are written to a private temporary directory and are
// imported from there, so a dirty or moved checkout cannot change what runs.
// The gate refuses every file today, so the gateway runs on ports.mjs instead.
import { mkdirSync, mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { importGate } from "../compat/gate.mjs";
import { readBlobs } from "../git/objects.mjs";
import { compare, sha256 } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";

export const ENTRY_POINTS = Object.freeze({
  runtime: "tools/intel/runtime/runtime.mjs",
  routing: "tools/intel/lib/routing.js",
});

const IMPORT = /(?:^|\n)\s*(?:import|export)\s(?:[^;'"]*?from\s*)?["'](\.[^"']+)["']/g;

/** Approved modules, plus the pinned commit. Throws before anything runs when one file is refused. Without `driftedPaths` nobody compared the revisions, so everything is refused. */
export async function loadUpstream(names, { repo, lock, reviews, at, driftedPaths = null }) {
  if (!repo) fail("unavailable", "website_clone_required");
  const files = new Map();
  const todo = names.map((n) => (Object.hasOwn(ENTRY_POINTS, n) ? ENTRY_POINTS[n] : fail("usage", "unknown_entry_point")));
  while (todo.length) {
    const file = todo.pop();
    if (files.has(file)) continue;
    const verdict = importGate(lock, reviews, file, { at, driftedPaths });
    if (!verdict.allowed) fail("refused", "upstream_import_refused", `${file} ${verdict.reason}`);
    const { blob, sha256: want } = lock.artifacts[file];
    const bytes = readBlobs(repo, [blob]).get(blob);
    if (sha256(bytes) !== want) fail("drift", "upstream_bytes_changed", file);
    files.set(file, bytes);
    if (/\.m?js$/.test(file)) for (const m of bytes.toString("utf8").matchAll(IMPORT)) todo.push(path.posix.join(path.posix.dirname(file), m[1]));
  }
  const root = mkdtempSync(path.join(tmpdir(), "dsi-upstream-"));
  writeFileSync(path.join(root, "package.json"), '{"type":"module"}\n');
  for (const [file, bytes] of [...files].sort(([a], [b]) => compare(a, b))) {
    mkdirSync(path.dirname(path.join(root, file)), { recursive: true });
    writeFileSync(path.join(root, file), bytes, { mode: 0o400 });
  }
  const out = { commit: lock.product.commit, root };
  for (const n of names) out[n] = await import(pathToFileURL(path.join(root, ENTRY_POINTS[n])).href);
  return out;
}
