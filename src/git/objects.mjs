// Read-only access to one repository's object database. It never checks out a tree,
// runs a hook, reads user Git configuration, or contacts a remote.
import { spawnSync } from "node:child_process";
import { DsiError, fail } from "../lib/errors.mjs";
import { compare } from "../lib/canonical.mjs";

const HEX40 = /^[0-9a-f]{40}$/;
const SAFE_ENV = {
  GIT_CONFIG_NOSYSTEM: "1", GIT_CONFIG_GLOBAL: "/dev/null", GIT_TERMINAL_PROMPT: "0", GIT_OPTIONAL_LOCKS: "0",
  GIT_NO_LAZY_FETCH: "1", GIT_NO_REPLACE_OBJECTS: "1", GIT_ALLOW_PROTOCOL: "", LC_ALL: "C",
};
const SAFE_CONFIG = ["-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "core.quotePath=false"];

/** Runs one Git plumbing command. Only PATH and HOME pass through from the caller's environment. */
export function gitRead(repo, args, { input, ok = [0] } = {}) {
  const r = spawnSync("git", [...SAFE_CONFIG, "-C", repo, ...args], {
    input, maxBuffer: 2 ** 30, env: { PATH: process.env.PATH, HOME: process.env.HOME, ...SAFE_ENV },
  });
  if (r.error) throw new DsiError("unavailable", "git_unavailable", r.error.code);
  if (!ok.includes(r.status)) throw new DsiError("failed", "git_failed", `${args[0]} exited ${r.status}`);
  return { status: r.status, stdout: r.stdout };
}

export function resolveCommit(repo, rev) {
  if (typeof rev !== "string" || rev === "" || rev.startsWith("-")) fail("usage", "bad_revision");
  const r = gitRead(repo, ["rev-parse", "--verify", "--quiet", "--end-of-options", `${rev}^{commit}`], { ok: [0, 1, 128] });
  const sha = r.stdout.toString("utf8").trim();
  if (r.status !== 0 || !HEX40.test(sha)) fail("drift", "unknown_revision");
  return sha;
}

/** Every entry of a commit's tree, sorted by path. Paths that are not valid UTF-8 are reported, not guessed. */
export function listTree(repo, commit) {
  const out = gitRead(repo, ["ls-tree", "-r", "-z", "--long", "--full-tree", commit]).stdout;
  const entries = [];
  const decoder = new TextDecoder("utf-8", { fatal: true });
  for (let at = 0; at < out.length;) {
    const end = out.indexOf(0, at);
    const rec = out.subarray(at, end);
    at = end + 1;
    const tab = rec.indexOf(9);
    const [mode, type, oid, size] = rec.subarray(0, tab).toString("latin1").split(/ +/);
    let path;
    let validPath = true;
    try { path = decoder.decode(rec.subarray(tab + 1)); } catch { path = rec.subarray(tab + 1).toString("latin1"); validPath = false; }
    entries.push({ path, mode, type, oid, bytes: size === "-" ? null : Number(size), validPath });
  }
  return entries.sort((a, b) => compare(a.path, b.path));
}

/** Reads many blobs in one process. Returns Map<oid, Buffer>. A missing object is an error, never a silent gap. */
export function readBlobs(repo, oids) {
  const want = [...new Set(oids)];
  const blobs = new Map();
  if (!want.length) return blobs;
  if (!want.every((o) => HEX40.test(o))) fail("usage", "bad_object_id");
  const out = gitRead(repo, ["cat-file", "--batch"], { input: `${want.join("\n")}\n` }).stdout;
  let at = 0;
  for (const oid of want) {
    const nl = out.indexOf(10, at);
    const [id, type, size] = out.subarray(at, nl).toString("latin1").split(" ");
    if (id !== oid || type !== "blob") fail("drift", "object_missing", oid);
    blobs.set(oid, out.subarray(nl + 1, nl + 1 + Number(size)));
    at = nl + 1 + Number(size) + 1;
  }
  return blobs;
}

export function isAncestor(repo, ancestor, descendant) {
  return gitRead(repo, ["merge-base", "--is-ancestor", ancestor, descendant], { ok: [0, 1] }).status === 0;
}

export function mergeBase(repo, a, b) {
  const r = gitRead(repo, ["merge-base", a, b], { ok: [0, 1] });
  return r.status === 0 ? r.stdout.toString("latin1").trim() : null;
}

/** Changed paths between two commits. Renames are off: a rename is a delete and an add. */
export function changedPaths(repo, from, to) {
  const f = gitRead(repo, ["diff-tree", "-r", "-z", "--no-renames", "--name-status", from, to]).stdout.toString("utf8").split("\0");
  const changes = [];
  for (let i = 0; i + 1 < f.length; i += 2) changes.push({ status: f[i][0], path: f[i + 1] });
  return changes.sort((a, b) => compare(a.path, b.path));
}
