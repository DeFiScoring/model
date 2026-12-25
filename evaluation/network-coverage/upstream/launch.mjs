// Starts code that reads pinned website modules.
//
// Files come from Git objects at a locked commit and must match their digests.
// The child gets an empty environment and Node's permission model: it can read
// only the listed paths, and it cannot write or start a process. Node 22's model
// does not cover connections, so a preloaded guard refuses those. The guard
// stops ordinary Node calls. It is not a boundary against hostile code, which
// is why only digest-checked files run.
import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { listTree, readBlobs, resolveCommit } from "../../../src/git/objects.mjs";
import { sha256 } from "../../../src/lib/canonical.mjs";

const GUARD = fileURLToPath(new URL("../../../test/support/no-network.mjs", import.meta.url));

/** Writes the locked files ({ path: sha256 }) to a temporary directory for the duration of `use`. */
export function withPinned(repo, commit, files, use) {
  const dir = mkdtempSync(join(tmpdir(), "dsi-pinned-"));
  try {
    const tree = new Map(listTree(repo, resolveCommit(repo, commit)).map((e) => [e.path, e.oid])), list = Object.entries(files);
    if (list.some(([p]) => !tree.has(p))) throw new Error("drift: file missing");
    const blobs = readBlobs(repo, list.map(([p]) => tree.get(p)));
    for (const [p, want] of list) { const body = blobs.get(tree.get(p)); if (sha256(body) !== want) throw new Error(`drift: ${p}`); mkdirSync(join(dir, dirname(p)), { recursive: true }); writeFileSync(join(dir, p), body); }
    return use(dir);
  } finally { rmSync(dir, { recursive: true, force: true }); }
}
export function runLimited(script, args, { read = [], input = "" } = {}) {
  const r = spawnSync(process.execPath, ["--permission", ...[GUARD, script, ...read].map((p) => `--allow-fs-read=${p}`), "--no-warnings", "--import", GUARD, script, ...args], { input, encoding: "utf8", maxBuffer: 2 ** 29, env: {}, timeout: 120_000 });
  if (r.status !== 0) throw new Error("limited process failed");
  return JSON.parse(r.stdout);
}
