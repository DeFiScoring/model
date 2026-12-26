// Runs the repository's own checks on a combined tree and turns what happened into a report.
import { cpSync, existsSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, rmSync, statSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { compare, digest, sha256 } from "../../../src/lib/canonical.mjs";
import { fail } from "../../../src/lib/errors.mjs";
import { audit } from "./audit.mjs";
import { topological } from "./graph.mjs";
import { joints } from "./joints.mjs";
import { combine, enginesOf, floorOf, overlaps, readTap, run, satisfies, scenarioFiles, testGroups, testOutcome, treeDigest } from "./rehearse.mjs";
import { seal } from "./report.mjs";

// Only the install step may reach a registry, so only it gets the proxy settings of this machine.
const INSTALL_ENV = ["HTTPS_PROXY", "https_proxy", "NO_PROXY", "no_proxy", "NODE_EXTRA_CA_CERTS", "npm_config_cafile", "NPM_CONFIG_CAFILE"];
const pick = (keys) => Object.fromEntries(keys.filter((k) => process.env[k]).map((k) => [k, process.env[k]]));
const sizeOf = (dir) => readdirSync(dir, { recursive: true, withFileTypes: true }).filter((e) => e.isFile()).reduce((n, e) => n + statSync(path.join(e.parentPath, e.name)).size, 0);

export async function runChecks(dir, { work, website = null, node = process.execPath }) {
  const home = path.join(work, "home");
  mkdirSync(home, { recursive: true });
  // Nothing is inherited. A token or a setting of the person who runs this cannot reach code from a branch.
  const env = { PATH: `${path.dirname(node)}:/usr/bin:/bin:/usr/sbin:/sbin`, HOME: home, LC_ALL: "C.UTF-8", CI: "1", NO_COLOR: "1" };
  const checks = [];
  const measures = [];
  const did = (id, outcome, r, extra = {}) => { checks.push({ id, outcome, exit_code: r?.exit_code ?? null, ...extra }); if (r) measures.push({ id, wall_ms: r.wall_ms, peak_rss_bytes: r.peak_rss_bytes }); return outcome === "passed"; };
  const pass = (r) => (r.exit_code === 0 && !r.timed_out ? "passed" : "failed");
  const version = (await run([node, "--version"], { cwd: dir, env })).stdout.trim();

  // Cold: an empty cache. Cached: the same install with no network at all. Both have to give the same bytes.
  const lockFile = path.join(dir, "package-lock.json");
  const before = sha256(readFileSync(lockFile));
  // A branch could switch install scripts on again in .npmrc. The environment wins over that file.
  const npmEnv = { ...env, ...pick(INSTALL_ENV), npm_config_cache: path.join(work, "npm-cache"), npm_config_ignore_scripts: "true", npm_config_audit: "false", npm_config_fund: "false", npm_config_update_notifier: "false" };
  const cold = await run(["npm", "ci"], { cwd: dir, env: npmEnv });
  const first = pass(cold) === "passed" ? treeDigest(path.join(dir, "node_modules")) : null;
  const cached = first ? await run(["npm", "ci", "--offline"], { cwd: dir, env: npmEnv }) : null;
  const second = cached && pass(cached) === "passed" ? treeDigest(path.join(dir, "node_modules")) : null;
  const stable = first !== null && second !== null && first.digest === second.digest && sha256(readFileSync(lockFile)) === before;
  const installed = did("install", stable ? "passed" : "failed", cold, { tree_digest: first?.digest ?? null, files: first?.files ?? 0, bytes: first?.bytes ?? 0 });
  const install = { cold_ms: cold.wall_ms, cached_ms: cached?.wall_ms ?? null, cache_bytes: existsSync(npmEnv.npm_config_cache) ? sizeOf(npmEnv.npm_config_cache) : 0, installed_bytes: first?.bytes ?? 0 };
  const found = audit(dir);
  if (!installed) return { version, checks, measures, install, found };

  // The lock file follows from package.json: writing it again from the cache changes nothing.
  const again = path.join(work, "relock");
  mkdirSync(again, { recursive: true });
  for (const f of ["package.json", "package-lock.json", ".npmrc"]) if (existsSync(path.join(dir, f))) cpSync(path.join(dir, f), path.join(again, f));
  const relock = await run(["npm", "install", "--package-lock-only", "--offline"], { cwd: again, env: npmEnv });
  did("lock-reproducible", pass(relock) === "passed" && sha256(readFileSync(path.join(again, "package-lock.json"))) === before ? "passed" : "failed", relock, { lock_digest: before });

  const groups = testGroups(dir);
  const testEnv = { ...env, DSI_REQUIRE_ISOLATION: "1", DSI_REQUIRE_STACK: "1", ...(website ? { DSI_WEBSITE_REPO: website, DSI_WEBSITE_CHECKOUT: website } : {}) };
  const suite = async (id) => {
    if (!groups[id].length) return did(id, "not_run", null);
    const r = await run([node, "--import", "./test/support/no-network.mjs", "--test", "--test-reporter=tap", ...groups[id]], { cwd: dir, env: testEnv, timeout_ms: 1_500_000 });
    const tap = readTap(r.stdout);
    return did(id, testOutcome(r, tap), r, { files: groups[id].length, counts: tap?.counts ?? null, failed: tap?.failed ?? [], skipped: tap?.skipped ?? [], ...(id === "flows" ? { names: tap?.passed ?? [] } : {}) });
  };
  // First of all, because every later step runs code of the branches as the same user, and that code could rewrite the scenarios.
  const read = digest(scenarioFiles(dir));
  await suite("flows");
  const unchanged = read === digest(scenarioFiles(dir));

  const dsi = (...args) => run([node, "src/cli/dsi.mjs", ...args], { cwd: dir, env });
  const lint = await run([node, "node_modules/eslint/bin/eslint.js", "."], { cwd: dir, env });
  did("lint", pass(lint), lint);
  const owned = await dsi("ownership");
  did("ownership", pass(owned), owned);
  const help = await dsi("help");
  const listed = [...help.stdout.matchAll(/^ {2}([a-z][\w-]*) {2,}/gm)].map((m) => m[1]).sort(compare);
  did("commands", pass(help) === "passed" && digest(listed) === digest(found.commands) ? "passed" : "failed", help, { names: listed });

  let lock = { state: "unknown", from: null, to: null, changes: [], capabilities: [], consumers: [] };
  if (website) {
    const same = await run([node, "src/cli/dsi.mjs", "compat", "verify", "--website", website], { cwd: dir, env });
    did("compat-verify", pass(same), same);
    // Exit code 4 means drift, which is an answer and not a failure of the command.
    const d = await run([node, "src/cli/dsi.mjs", "compat", "drift", "--website", website, "--rev", "refs/remotes/origin/main"], { cwd: dir, env });
    if ([0, 4].includes(d.exit_code)) { const x = JSON.parse(d.stdout); lock = { state: x.changes.length ? "stale" : "current", ...x }; }
  } else did("compat-verify", "not_run", null);

  // One group at a time. The jail tests have real time limits, so another suite beside them makes a sound jail look broken.
  for (const id of ["tests", "isolation"]) await suite(id);
  return { version, checks, measures, install, found, lock, unchanged };
}

const HARNESS = path.resolve(import.meta.dirname, "../../..");
/** stated: the digest of scenario files that a person has read. Otherwise the files of this checkout count. */
export function compareScenarios(dir, stated) {
  const mine = new Map(scenarioFiles(HARNESS)), theirs = new Map(scenarioFiles(dir));
  return { expected: stated ?? digest([...mine]), source: stated ? "stated" : "harness", tested: digest([...theirs]), differ: [...new Set([...mine.keys(), ...theirs.keys()])].filter((f) => mine.get(f) !== theirs.get(f)).sort(compare) };
}

/** Merges, checks and seals. `source` holds every commit of the manifest. Nothing is written to it. */
export async function rehearse({ manifest, keep = false, ...at }) {
  // Programs run in other directories, so a relative path would mean another place there.
  const [source, node, workRoot] = [at.source, at.node ?? process.execPath, at.workRoot ?? os.tmpdir()].map((p) => path.resolve(p));
  const website = at.website ? path.resolve(at.website) : null;
  const work = mkdtempSync(path.join(workRoot, "dsi-stack-"));
  try {
    const started = performance.now();
    const dir = path.join(work, "combined");
    const { merges, combined } = combine(source, dir, manifest);
    const other = combine(source, path.join(work, "other-order"), manifest, topological(manifest.pulls, { last: true }));
    rmSync(path.join(work, "other-order"), { recursive: true, force: true });
    const merged_ms = Math.round(performance.now() - started);
    const engines = Object.fromEntries([["root", enginesOf(source, manifest.root.tip)], ...manifest.pulls.map((p) => [`#${p.number}`, enginesOf(source, p.tip)])]);
    if (!existsSync(path.join(dir, "package.json"))) fail("refused", "nothing_to_check");
    // Everything that is read from the tree is read before code of a branch runs in it.
    const range = enginesOf(dir, "HEAD"), connected = joints(dir), scenarios = compareScenarios(dir, at.scenarios ?? null);
    const c = await runChecks(dir, { work, website, node });
    const { problems, ...facts } = c.found;
    const checks = c.checks.sort((a, b) => compare(a.id, b.id));
    return seal({
      manifest, merges, combined, order_independent: other.combined.tree === combined.tree, overlaps: overlaps(source, manifest),
      runtime: { node: c.version, platform: `${process.platform}-${process.arch}`, engines, combined: range, ...floorOf(Object.values(engines).filter(Boolean)), satisfies: range !== null && satisfies(c.version, range) },
      lock: c.lock ?? { state: "unknown" }, joints: connected, scenarios: { ...scenarios, unchanged: c.unchanged === true }, audit: { problems, facts }, checks,
    }, { merge_ms: merged_ms, total_ms: Math.round(performance.now() - started), install: c.install, checks: c.measures.sort((a, b) => compare(a.id, b.id)) });
  } finally { if (!keep) rmSync(work, { recursive: true, force: true }); }
}

/** Slower or larger than an earlier run on the same runtime and platform. Another runtime cannot be compared. */
export function regressions(now, base, { factor = 1.5, floor_ms = 2000, floor_bytes = 64 << 20 } = {}) {
  if (now.runtime.node !== base.runtime.node || now.runtime.platform !== base.runtime.platform) fail("refused", "baseline_of_another_runtime");
  const old = new Map(base.measurements.checks.map((c) => [c.id, c]));
  const out = [];
  const test = (id, what, a, b, floor) => { if (a !== null && b !== null && b !== undefined && a > b * factor && a - b > floor) out.push({ id, what, before: b, after: a }); };
  // A check that did not run took no time, and that is no improvement.
  const present = new Set(now.measurements.checks.map((c) => c.id));
  for (const id of old.keys()) if (!present.has(id)) out.push({ id, what: "missing", before: old.get(id).wall_ms, after: null });
  for (const what of ["merge_ms", "total_ms"]) test("rehearsal", what, now.measurements[what] ?? null, base.measurements[what] ?? null, floor_ms);
  for (const c of now.measurements.checks) { const o = old.get(c.id); if (o) { test(c.id, "wall_ms", c.wall_ms, o.wall_ms, floor_ms); test(c.id, "peak_rss_bytes", c.peak_rss_bytes, o.peak_rss_bytes, floor_bytes); } }
  test("install", "cold_ms", now.measurements.install.cold_ms, base.measurements.install.cold_ms, floor_ms);
  test("install", "cached_ms", now.measurements.install.cached_ms, base.measurements.install.cached_ms, floor_ms);
  test("install", "installed_bytes", now.measurements.install.installed_bytes, base.measurements.install.installed_bytes, floor_bytes);
  return out;
}
