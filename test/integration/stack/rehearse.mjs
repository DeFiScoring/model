// Merges a manifest in a private clone and runs the repository's own checks on the result.
// The source repository is only read. The clone has no remote, so nothing can be pushed from it.
import { execFileSync, spawn } from "node:child_process";
import { existsSync, globSync, mkdirSync, readdirSync, readFileSync, readlinkSync, statSync } from "node:fs";
import path from "node:path";
import { compare, digest, sha256 } from "../../../src/lib/canonical.mjs";
import { fail } from "../../../src/lib/errors.mjs";
import { manifestProblem } from "./graph.mjs";

// Fixed identity and time, so the same manifest gives the same merge commits.
const GIT_ENV = {
  PATH: process.env.PATH, HOME: "/nonexistent", GIT_CONFIG_NOSYSTEM: "1", GIT_CONFIG_GLOBAL: "/dev/null", GIT_TERMINAL_PROMPT: "0", GIT_ALLOW_PROTOCOL: "file", LC_ALL: "C",
  GIT_AUTHOR_NAME: "Rehearsal", GIT_AUTHOR_EMAIL: "rehearsal@example.invalid", GIT_AUTHOR_DATE: "2026-01-01T00:00:00Z",
  GIT_COMMITTER_NAME: "Rehearsal", GIT_COMMITTER_EMAIL: "rehearsal@example.invalid", GIT_COMMITTER_DATE: "2026-01-01T00:00:00Z",
};
const gitIn = (dir) => (...args) => execFileSync("git", ["-C", dir, "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false", ...args], { env: GIT_ENV, encoding: "utf8", stdio: ["ignore", "pipe", "pipe"], maxBuffer: 1 << 28 }).trim();
const lines = (s) => s.split("\n").filter(Boolean);

/** (older, newer) → true, false, or null when this clone does not have one of the commits. Git answers no with exit code 1. */
export const ancestry = (repo) => (older, newer) => { try { gitIn(repo)("merge-base", "--is-ancestor", older, newer); return true; } catch (e) { return e.status === 1 ? false : null; } };

/** Paths that a pull request changes compared with its own base. */
function ownPaths(git, node) { return lines(git("diff", "--name-only", "--no-renames", `${git("merge-base", node.base_tip, node.tip)}..${node.tip}`)); }

/** Paths that more than one independent pull request changes. */
export function overlaps(repo, manifest) {
  const git = gitIn(repo);
  const by = new Map();
  for (const n of manifest.pulls) for (const p of ownPaths(git, n)) by.set(p, [...(by.get(p) ?? []), n.number]);
  return [...by].filter(([, v]) => v.length > 1).map(([p, v]) => ({ path: p, pulls: v.sort((a, b) => a - b) })).sort((a, b) => compare(a.path, b.path));
}

/** Clones and merges in the given order. A pull request with a conflict is left out, and everything above it is blocked. */
export function combine(source, dir, manifest, order = manifest.order) {
  const problem = manifestProblem(manifest);
  if (problem) fail("drift", problem);
  if (existsSync(dir)) fail("refused", "work_directory_exists");
  mkdirSync(path.dirname(dir), { recursive: true });
  gitIn(source)("clone", "--quiet", "--shared", "--no-checkout", "--no-tags", source, dir);
  const git = gitIn(dir);
  git("remote", "remove", "origin");
  for (const oid of [manifest.root.tip, ...manifest.pulls.map((p) => p.tip)]) { try { git("cat-file", "-e", `${oid}^{commit}`); } catch { fail("unavailable", "commit_not_fetched", oid); } }
  git("checkout", "--quiet", "--detach", manifest.root.tip);
  const by = new Map(manifest.pulls.map((p) => [p.number, p]));
  const lost = new Set();
  const merges = order.map((number) => {
    const n = by.get(number);
    const row = { number, tip: n.tip, base_tip: n.base_tip };
    if (n.depends_on.some((d) => lost.has(d))) { lost.add(number); return { ...row, outcome: "blocked", conflicts: [], tree: null }; }
    try { git("merge", "--quiet", "--no-ff", "--no-edit", "-m", `rehearse #${number}`, n.tip); } catch {
      const conflicts = lines(git("diff", "--name-only", "--diff-filter=U")).sort(compare);
      if (!conflicts.length) fail("internal", "merge_failed_without_conflict", `#${number}`);
      git("merge", "--abort");
      lost.add(number);
      return { ...row, outcome: "conflict", conflicts, tree: null };
    }
    return { ...row, outcome: "merged", conflicts: [], tree: git("rev-parse", "HEAD^{tree}") };
  });
  return { merges, combined: { commit: git("rev-parse", "HEAD"), tree: git("rev-parse", "HEAD^{tree}") } };
}

/** The resident size of a process and all its descendants, in bytes. Linux only; null elsewhere. */
function familyRss(root) {
  if (process.platform !== "linux") return null;
  const parent = new Map();
  const rss = new Map();
  for (const pid of readdirSync("/proc")) {
    if (!/^\d+$/.test(pid)) continue;
    try {
      const s = readFileSync(`/proc/${pid}/stat`, "utf8");
      const f = s.slice(s.lastIndexOf(")") + 2).split(" ");
      parent.set(Number(pid), Number(f[1]));
      rss.set(Number(pid), Number(f[21]) * 4096);
    } catch { /* it ended */ }
  }
  let sum = 0;
  for (const pid of parent.keys()) { for (let p = pid; p > 1; p = parent.get(p)) if (p === root) { sum += rss.get(pid); break; } }
  return sum;
}

/** Runs one program from an argument list with only the environment it is given. Output is kept in memory and never copied to a report. */
export function run(argv, { cwd, env, timeout_ms = 600_000 }) {
  return new Promise((resolve) => {
    const started = performance.now();
    const child = spawn(argv[0], argv.slice(1), { cwd, env, stdio: ["ignore", "pipe", "pipe"], detached: true });
    const out = [];
    let err = "";
    let peak = 0;
    let bytes = 0;
    let timed_out = false;
    const stop = () => { try { process.kill(-child.pid, "SIGKILL"); } catch { /* it ended */ } };
    const poll = setInterval(() => { peak = Math.max(peak, familyRss(child.pid) ?? 0); }, 200);
    const timer = setTimeout(() => { timed_out = true; stop(); }, timeout_ms);
    child.stdout.on("data", (b) => { bytes += b.length; if (bytes < 1 << 26) out.push(b); });
    child.stderr.on("data", (b) => { err = (err + b).slice(-4000); });
    const end = (exit_code) => { clearInterval(poll); clearTimeout(timer); resolve({ exit_code, timed_out, stdout: Buffer.concat(out).toString("utf8"), stderr: err, wall_ms: Math.round(performance.now() - started), peak_rss_bytes: peak || null }); };
    child.on("error", () => end(null));
    child.on("close", end);
  });
}

/** Counts and names from TAP. Messages and stack traces are dropped, because they can hold data. */
export function readTap(text) {
  // The runner writes its totals last. A test can print a line of the same form before them.
  const n = (k) => Number([...text.matchAll(new RegExp(`^# ${k} (\\d+)$`, "gm"))].at(-1)?.[1] ?? NaN);
  const counts = { passed: n("pass"), failed: n("fail"), skipped: n("skipped"), todo: n("todo"), cancelled: n("cancelled") };
  if (Object.values(counts).some(Number.isNaN)) return null;
  const at = [];
  const failed = [];
  const skipped = [];
  const passed = [];
  for (const line of text.split("\n")) {
    const open = /^( *)# Subtest: (.*)$/.exec(line);
    if (open) { at.length = open[1].length / 4; at.push(open[2]); continue; }
    const end = /^( *)(not )?ok \d+ - (.*?)(?: # (SKIP|TODO).*)?$/.exec(line);
    if (!end) continue;
    const name = [...at.slice(0, end[1].length / 4), end[3]].join(" > ").replace(/[^\x20-\x7e]/g, "?").slice(0, 200);
    if (end[4] === "SKIP") skipped.push(name);
    // A test also fails when a part of it does. Only the part is named.
    else if (!end[2] && end[4] === undefined && !end[1]) passed.push(name);
    else if (end[2] && end[4] !== "TODO" && !failed.some((f) => f.startsWith(`${name} > `))) failed.push(name);
  }
  return { counts, failed: failed.sort(compare), skipped: skipped.sort(compare), passed: passed.sort(compare) };
}
export const testOutcome = (r, tap) => (r.timed_out || !tap || r.exit_code !== 0 || tap.counts.failed || tap.counts.cancelled ? "failed" : "passed");

/** One digest over names, link targets and bytes of an installed tree. An install without dependencies makes no directory. */
export function treeDigest(dir) {
  const rows = [];
  let bytes = 0;
  for (const e of existsSync(dir) ? readdirSync(dir, { recursive: true, withFileTypes: true }) : []) {
    const file = path.join(e.parentPath, e.name);
    const rel = path.relative(dir, file);
    if (e.isSymbolicLink()) rows.push([rel, "link", readlinkSync(file)]);
    else if (e.isFile()) { const b = readFileSync(file); bytes += b.length; rows.push([rel, "file", sha256(b)]); }
  }
  return { digest: digest(rows.sort((a, b) => compare(a[0], b[0]))), files: rows.length, bytes };
}

const JAIL = /^test\/(?:isolation|review|ops)\//;
export const FLOWS = "test/integration/stack/flows.test.mjs";
/** Every test file exactly once: the ones that share the kernel jail, the end-to-end scenarios, and the rest. */
export function testGroups(dir) {
  const all = globSync("test/**/*.test.mjs", { cwd: dir }).map((f) => f.split(path.sep).join("/")).sort(compare);
  return { isolation: all.filter((f) => JAIL.test(f)), flows: all.filter((f) => f === FLOWS), tests: all.filter((f) => !JAIL.test(f) && f !== FLOWS) };
}

const ENTRY = [FLOWS, "test/integration/stack/killed-writer.mjs", "test/support/no-network.mjs"];
/**
 * The files that decide whether a scenario passed: the scenarios, the program that is loaded before them, and every
 * test file that they reach. A pull request could replace one of them, and then a pass would say nothing.
 */
export function scenarioFiles(root) {
  const seen = new Map(), queue = [...ENTRY];
  while (queue.length) {
    const file = queue.shift(); if (seen.has(file)) continue;
    const full = path.join(root, file), bytes = existsSync(full) ? readFileSync(full) : null; seen.set(file, bytes && sha256(bytes));
    for (const m of bytes?.toString("utf8").matchAll(/["'](\.{1,2}\/[^"'\n]{1,200})["']/g) ?? []) { const to = path.posix.join(path.posix.dirname(file), m[1]); if (to.startsWith("test/") && existsSync(path.join(root, to)) && statSync(path.join(root, to)).isFile()) queue.push(to); }
  }
  return [...seen].sort((a, b) => compare(a[0], b[0]));
}
export const scenarioDigest = (root) => digest(scenarioFiles(root));

const major = (v) => v.replace(/^v/, "").split(".").map(Number);
const VERSION = /^(>=|<=|>|<|\^)?(\d+)(?:\.(\d+))?(?:\.(\d+))?$/;
/** The forms of a Node range that package files here use. A form that it does not know is not satisfied. */
export function satisfies(version, range) {
  const v = major(version);
  const one = (p) => {
    if (p === "*") return true;
    const m = VERSION.exec(p);
    if (!m) return false;
    const w = [Number(m[2]), Number(m[3] ?? 0), Number(m[4] ?? 0)];
    const d = v[0] - w[0] || v[1] - w[1] || v[2] - w[2];
    if (m[1] === undefined) return v[0] === w[0] && (m[3] === undefined || v[1] === w[1]) && (m[4] === undefined || v[2] === w[2]);
    return { ">=": d >= 0, "<=": d <= 0, ">": d > 0, "<": d < 0, "^": d >= 0 && v[0] === w[0] }[m[1]];
  };
  return String(range).split("||").some((alt) => { const parts = alt.trim().replace(/([<>]=?)\s+/g, "$1").split(/\s+/); return parts.every(one); });
}
/** The strictest lower bound of a set of ranges, and whether one version can satisfy them all. */
export function floorOf(ranges) {
  const lows = ranges.flatMap((r) => String(r).split(/\s+/).filter((p) => p.startsWith(">=")).map((p) => { const [a, b = 0, c = 0] = major(p.slice(2)); return `${a}.${b}.${c}`; }));
  const best = lows.sort((x, y) => { const a = major(x); const b = major(y); return b[0] - a[0] || b[1] - a[1] || b[2] - a[2]; })[0] ?? null;
  return { floor: best, compatible: best !== null && ranges.every((r) => satisfies(best, r)) };
}
export const enginesOf = (repo, oid) => { try { return JSON.parse(gitIn(repo)("show", `${oid}:package.json`)).engines?.node ?? null; } catch { return null; } };
