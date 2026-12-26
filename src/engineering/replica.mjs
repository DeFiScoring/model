// A disposable copy of a synthetic repository at one commit, and a restricted way to run its tests.
// #14 owns real isolation. Until it is qualified, only repositories under example/ may run here.
import { spawnSync } from "node:child_process";
import { mkdirSync, mkdtempSync, realpathSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { compare, sha256 } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { listTree, readBlobs, resolveCommit } from "../git/objects.mjs";

const REPORTER = realpathSync(fileURLToPath(new URL("./reporter.mjs", import.meta.url)));
const LIMITS = Object.freeze({ files: 2000, bytes: 20_000_000, timeoutMs: 20000, output: 4_000_000 });

/** The files of a commit as Map path → text, from Git objects. A symlink or submodule refuses the replica. */
export function readTree(repo, rev) {
  const commit = resolveCommit(repo, rev);
  const entries = listTree(repo, commit);
  if (entries.length > LIMITS.files || entries.reduce((n, e) => n + (e.bytes ?? 0), 0) > LIMITS.bytes) fail("refused", "replica_too_large");
  if (entries.some((e) => !e.validPath || e.type !== "blob" || e.mode === "120000" || /(?:^|\/)(?:\.{1,2}|\.git)(?:\/|$)|[\u0000-\u001f\\]/i.test(e.path))) fail("refused", "replica_has_unsafe_entry");
  const blobs = readBlobs(repo, entries.map((e) => e.oid));
  return { commit, files: new Map(entries.map((e) => [e.path, blobs.get(e.oid).toString("utf8")])), blobs: new Map(entries.map((e) => [e.path, e.oid])), modes: new Map(entries.map((e) => [e.path, e.mode])) };
}

let network;
// In its own process namespace the code can also signal nobody outside.
const SPACES = [["-rnpf", "--kill-child"], ["-rn"]];
/** Whether a child can run in an empty network namespace here. Reported in every receipt. */
function networkPrefix() {
  network ??= SPACES.find((s) => spawnSync("unshare", [...s, "true"], { timeout: 5000, stdio: "ignore" }).status === 0) ?? false;
  return network ? ["unshare", ...network, "--"] : [];
}
export const environment = () => ({ platform: process.platform, runtime: `node ${process.versions.node}`, isolation: "process", network: networkPrefix().length ? "denied" : "unverified" });

/** Writes files to a new private directory, calls fn, and always removes the directory. */
export function withReplica(name, files, fn) {
  if (!name.startsWith("example/")) fail("refused", "replica_not_synthetic", "real code needs the qualified runner of #14");
  const dir = realpathSync(mkdtempSync(path.join(tmpdir(), "dsi-replica-")));
  try {
    for (const [p, text] of files) {
      const full = path.join(dir, p);
      if (!full.startsWith(dir + path.sep)) fail("refused", "replica_has_unsafe_entry");
      mkdirSync(path.dirname(full), { recursive: true });
      writeFileSync(full, text, { flag: "wx" });
    }
    return fn(dir);
  } finally { rmSync(dir, { recursive: true, force: true }); }
}

/**
 * Runs one test file. The child reads the replica only. Node denies it writes, processes, workers and addons.
 * @returns {{ file, state: "passed"|"failed"|"broken", reason, argv, exit_code, tests, output_digest }}
 *   `broken` means that the run gave no trustworthy result. It is never a pass and never a code failure.
 */
export function runTestFile(dir, file, { timeoutMs = LIMITS.timeoutMs } = {}) {
  const argv = ["node", "--permission", `--allow-fs-read=${dir}`, `--allow-fs-read=${REPORTER}`, "--disable-warning=ExperimentalWarning", `--test-reporter=${REPORTER}`, file];
  const full = [...networkPrefix(), process.execPath, ...argv.slice(1)];
  const r = spawnSync(full[0], full.slice(1), { cwd: dir, env: { TZ: "UTC", LC_ALL: "C", NODE_ENV: "test" }, timeout: timeoutMs, killSignal: "SIGKILL", maxBuffer: LIMITS.output, stdio: ["ignore", "pipe", "pipe"] });
  const out = r.stdout?.toString("utf8") ?? "";
  // The directory name is random. Remove it so that equal results have equal digests.
  const clean = (s) => (s === null ? null : s.replaceAll(`file://${dir}/`, "").replaceAll(`${dir}/`, ""));
  const rows = [];
  for (const l of out.split("\n")) if (l.startsWith('{"type":"test:')) { try { rows.push(JSON.parse(l)); } catch { /* A test can print a line like this. The summary check below decides. */ } }
  const summary = rows.filter((x) => x.type === "test:summary").at(-1)?.counts;
  const tests = rows.filter((x) => x.type !== "test:summary").map((x) => ({
    name: x.name, state: x.skipped ? "skipped" : x.type === "test:pass" ? "passed" : "failed",
    error: x.error && { ...x.error, message: clean(x.error.message), stack: clean(x.error.stack), ...(x.error.causes ? { causes: x.error.causes.map((c) => ({ code: c.code, stack: clean(c.stack) })) } : {}) },
  })).sort((a, b) => compare(a.name, b.name));
  const failed = tests.filter((t) => t.state === "failed").length;
  const passed = tests.filter((t) => t.state === "passed").length;
  let state = "broken";
  let reason = null;
  if (r.error?.code === "ETIMEDOUT") reason = "timeout";
  else if (r.error) reason = "could_not_run";
  else if (r.signal) reason = "killed";
  else if (!summary) reason = "no_summary";
  else if ((r.status === 0) !== (failed === 0)) reason = "exit_code_disagrees";
  else if (!tests.length || (!passed && !failed)) reason = "nothing_ran";
  else state = failed ? "failed" : "passed";
  return { file, state, reason, argv: argv.map((a) => a.replaceAll(dir, ".").replaceAll(REPORTER, "reporter.mjs")), exit_code: r.status, tests, stderr: clean(r.stderr?.toString("utf8").slice(0, 4000) ?? ""), output_digest: sha256(JSON.stringify([state, reason, tests.map((t) => [t.name, t.state, t.error?.code, t.error?.message])])) };
}
/** Runs a script of this application on code of the replica, with the same limits as a test. Returns its output, or null. */
export function runScript(dir, file, { timeoutMs = LIMITS.timeoutMs } = {}) {
  const full = [...networkPrefix(), process.execPath, "--permission", `--allow-fs-read=${dir}`, "--no-warnings", file];
  const r = spawnSync(full[0], full.slice(1), { cwd: dir, env: { TZ: "UTC", LC_ALL: "C", NODE_ENV: "test" }, timeout: timeoutMs, killSignal: "SIGKILL", maxBuffer: LIMITS.output, stdio: ["ignore", "pipe", "ignore"] });
  return r.error || r.signal ? null : r.stdout.toString("utf8");
}
export const runTests = (dir, files, options) => files.map((f) => runTestFile(dir, f, options));
