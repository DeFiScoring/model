import test from "node:test";
import assert from "node:assert/strict";
import { existsSync } from "node:fs";
import path from "node:path";
import { changedPaths, isAncestor, listTree, readBlobs, resolveCommit } from "../../src/git/objects.mjs";
import { syntheticRepo } from "../support/repo.mjs";

test("reads trees and blobs of a pinned commit, whatever the work tree holds", (t) => {
  const r = syntheticRepo(t);
  const a = r.commit({ "z.txt": "one\n", "dir/é file.txt": "two", "empty": "", "link": { link: "/etc/passwd" } });
  const b = r.commit({ "z.txt": "changed\n", "empty": null });
  r.put("z.txt", "uncommitted");
  const tree = listTree(r.dir, a);
  assert.deepEqual(tree.map((e) => [e.path, e.mode]), [["dir/é file.txt", "100644"], ["empty", "100644"], ["link", "120000"], ["z.txt", "100644"]]);
  const blobs = readBlobs(r.dir, tree.map((e) => e.oid));
  assert.deepEqual(tree.map((e) => blobs.get(e.oid).toString()), ["two", "", "/etc/passwd", "one\n"]);
  assert.deepEqual(changedPaths(r.dir, a, b), [{ status: "D", path: "empty" }, { status: "M", path: "z.txt" }]);
  assert.equal(isAncestor(r.dir, a, b), true);
  assert.equal(isAncestor(r.dir, b, a), false);
});

test("refuses option-like, unknown and missing objects", (t) => {
  const r = syntheticRepo(t);
  r.commit({ a: "1" });
  assert.throws(() => resolveCommit(r.dir, "--all"), { code: "bad_revision" });
  assert.throws(() => resolveCommit(r.dir, "0".repeat(40)), { code: "unknown_revision" });
  assert.throws(() => readBlobs(r.dir, ["0".repeat(40)]), { code: "object_missing" });
  assert.throws(() => readBlobs(r.dir, ["x\n"]), { code: "bad_object_id" });
});

test("never runs repository-configured programs", (t) => {
  const r = syntheticRepo(t);
  const a = r.commit({ ".gitattributes": "* diff=evil filter=evil\n", "a.txt": "1" });
  const b = r.commit({ "a.txt": "2" });
  const canary = path.join(r.dir, "canary");
  for (const k of ["diff.evil.textconv", "diff.evil.command", "diff.external", "filter.evil.smudge", "core.fsmonitor", "core.pager"]) r.git("config", k, `touch ${canary}; true`);
  listTree(r.dir, a);
  changedPaths(r.dir, a, b);
  readBlobs(r.dir, listTree(r.dir, b).map((e) => e.oid));
  assert.equal(existsSync(canary), false);
});
