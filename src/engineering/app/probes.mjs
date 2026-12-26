// Runs the finished patch in ways that its author did not choose. Code runs in a replica, without network and without writes.
// SQL runs in memory in a process of its own that can be stopped.
import { spawnSync } from "node:child_process";
import { fileURLToPath } from "node:url";
import { applyHunks, hunks, isVerifier } from "../patch.mjs";
import { runTestFile, withReplica } from "../replica.mjs";

export const REPEATS = 3, MAX_HUNKS = 12;
const stateOf = (r) => JSON.stringify([r.state, r.tests.map((t) => [t.name, t.state])]);

/** The regression test again, several times. A result that changes is no evidence. */
export const stable = ({ name, files, testFile, run = runTestFile }) => new Set(Array.from({ length: REPEATS }, () => withReplica(name, files, (dir) => stateOf(run(dir, testFile))))).size === 1;

/** Parts of the change that can be taken out without any test noticing. They are untested or not needed. */
export function unnoticed({ name, tree, patch, tests, run = runTestFile }) {
  const after = new Map(tree.files); for (const f of patch.files) after.set(f.path, f.after);
  const parts = patch.files.filter((f) => !isVerifier(f.path) && /\.[cm]?[jt]sx?$/.test(f.path)).flatMap((f) => { const before = tree.files.get(f.path) ?? "", list = hunks(before, f.after); return list.map((h, i) => ({ path: f.path, line: h.from + 1, text: applyHunks(before, list.filter((_, k) => k !== i)) })); });
  const results = (files) => withReplica(name, files, (dir) => tests.map((t) => stateOf(run(dir, t))).join());
  const full = parts.length ? results(after) : null;
  return { found: parts.slice(0, MAX_HUNKS).filter((p) => results(new Map([...after, [p.path, p.text]])) === full).map(({ path, line }) => ({ path, line })), not_checked: Math.max(0, parts.length - MAX_HUNKS) };
}

const ROWS = fileURLToPath(new URL("./rows.mjs", import.meta.url));
/** checkOnRows() of rows.mjs with a time limit. A statement that never ends leaves a question, not a hanging process. */
export function migrationOnRows({ tree, patch }, { timeoutMs = 10000 } = {}) {
  const sql = (p) => p.startsWith("migrations/"), input = JSON.stringify({ old: [...tree.files].filter(([p]) => sql(p)), mine: patch.files.filter((f) => sql(f.path)).map(({ path, after }) => ({ path, after })) });
  const r = spawnSync(process.execPath, ["--no-warnings", ROWS, "--stdin"], { input, env: { TZ: "UTC", LC_ALL: "C" }, timeout: timeoutMs, killSignal: "SIGKILL", maxBuffer: 4_000_000, stdio: ["pipe", "pipe", "ignore"] });
  if (r.status === 0) try { return JSON.parse(r.stdout.toString("utf8")); } catch { /* No result. */ }
  return { status: "not_run", findings: [{ level: "question", text: "The migration did not finish on tables with rows." }] };
}
