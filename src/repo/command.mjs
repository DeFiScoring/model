import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";
import { changedPaths, gitRead, mergeBase, readBlobs, resolveCommit } from "../git/objects.mjs";
import { EXIT, fail } from "../lib/errors.mjs";
import { compare } from "../lib/canonical.mjs";
import { checkFiles, checkOwnership, ownerOf } from "./check.mjs";

export const name = "ownership";
export const summary = "Check that every staged file has an owner and no private data. --base REV lists the issues a branch touches";

export function run(argv, io) {
  const { values } = parseArgs({ args: argv, options: { base: { type: "string" } } });
  const root = fileURLToPath(new URL("../..", import.meta.url));
  const ownership = checkOwnership(JSON.parse(readFileSync(new URL("../../contracts/ownership.v1.json", import.meta.url), "utf8")));
  const index = gitRead(root, ["ls-files", "-s", "-z"]).stdout.toString("utf8").split("\0").filter(Boolean)
    .map((r) => { const [meta, path] = r.split("\t"); const [mode, oid] = meta.split(" "); return { path, mode, oid }; });
  const blobs = readBlobs(root, index.filter((f) => f.mode !== "160000").map((f) => f.oid));
  const found = checkFiles(ownership, index.map((f) => ({ ...f, text: blobs.get(f.oid)?.toString("utf8") ?? "" })));
  for (const f of found) io.out(`${f.problem}\t${f.path}\n`);
  if (values.base) {
    const head = resolveCommit(root, "HEAD");
    const base = mergeBase(root, resolveCommit(root, values.base), head) ?? fail("drift", "unrelated_base");
    const by = new Map();
    for (const c of changedPaths(root, base, head)) { const o = ownerOf(ownership, c.path); by.set(o, (by.get(o) ?? 0) + 1); }
    for (const [issue, n] of [...by].sort((a, b) => compare(a[0], b[0]))) io.out(`#${issue}\t${n} files\n`);
  }
  io.out(`${index.length} files, ${found.length} problems\n`);
  return found.length ? EXIT.failed : EXIT.ok;
}
