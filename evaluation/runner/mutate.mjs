#!/usr/bin/env node
// Do the tests of the evaluation code fail when that code is wrong?
//   node evaluation/runner/mutate.mjs [--per-file N] [--seed TEXT] [PATH_PART ...]
// Makes one small change at a time in temporary copies and runs the tests of
// that file. A survivor is a missing test or a change without effect; a person
// decides which. The sample is seeded, so a report can be repeated.
import { execFileSync, spawn } from "node:child_process";
import { cpSync, mkdtempSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { availableParallelism, tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { compare, seal, sha256Hex } from "../../src/validation/kernel/canonical.mjs";
import { rng } from "../../src/validation/kernel/prng.mjs";

const ROOT = fileURLToPath(new URL("../..", import.meta.url)), P = "evaluation/protocol", R = "evaluation/runner", T = "test/evaluation";
export const TARGETS = Object.freeze({
  [`${P}/stages.mjs`]: [`${T}/stages.test.mjs`], [`${P}/record.mjs`]: [`${T}/stages.test.mjs`], [`${P}/zones.mjs`]: [`${T}/zones.test.mjs`],
  [`${P}/gates.mjs`]: [`${T}/gates.test.mjs`], [`${P}/holdout.mjs`]: [`${T}/gates.test.mjs`, `${T}/protocol.test.mjs`], [`${P}/contamination.mjs`]: [`${T}/protocol.test.mjs`, `${T}/gates.test.mjs`],
  [`${R}/run.mjs`]: [`${T}/runner/runner.test.mjs`, `${T}/runner/programme.test.mjs`], [`${R}/score.mjs`]: [`${T}/runner/runner.test.mjs`], [`${R}/report.mjs`]: [`${T}/runner/runner.test.mjs`],
  [`${R}/members.mjs`]: [`${T}/runner/programme.test.mjs`], [`${R}/measures.mjs`]: [`${T}/runner/programme.test.mjs`], [`${R}/role-suite.mjs`]: [`${T}/runner/programme.test.mjs`], [`${R}/workflows.mjs`]: [`${T}/runner/programme.test.mjs`],
  "evaluation/learning/experiment.mjs": [`${T}/learning/learning.test.mjs`], "evaluation/learning/rights.mjs": [`${T}/learning/learning.test.mjs`],
  "src/validation/thresholds/reference.mjs": ["test/validation/thresholds/thresholds.test.mjs"], "src/validation/thresholds/check.mjs": ["test/validation/thresholds/thresholds.test.mjs"],
  "src/validation/monitoring/agent-drift.mjs": ["test/validation/monitoring/agent-drift.test.mjs"],
});
const RULES = [[/ < /g, " <= "], [/ <= /g, " < "], [/ > /g, " >= "], [/ >= /g, " > "], [/ === /g, " !== "], [/ !== /g, " === "], [/ && /g, " || "], [/ \|\| /g, " && "], [/ \+ /g, " - "], [/ - /g, " + "], [/ \* /g, " / "], [/\bMath\.min\b/g, "Math.max"], [/\bMath\.max\b/g, "Math.min"], [/\btrue\b/g, "false"], [/\bfalse\b/g, "true"], [/\.every\(/g, ".some("], [/\.some\(/g, ".every("]];
const blank = (s) => s.replace(/[^\n]/g, " ");
/** Text with comments and quoted strings blanked, so that a change never lands in prose. Offsets stay. */
const codeOnly = (s) => s.replace(/\/\*[\s\S]*?\*\/|(?<![:"'`\\])\/\/[^\n]*/g, blank).replace(/"(?:[^"\\\n]|\\.)*"/g, blank);
export function mutants(text) { const code = codeOnly(text), out = []; for (const [re, to] of RULES) for (const m of code.matchAll(re)) out.push({ at: m.index, from: m[0], to, line: text.slice(0, m.index).split("\n").length }); return out; }

function runTests(cwd, files) {
  return new Promise((done) => {
    const p = spawn(process.execPath, ["--import", "./test/support/no-network.mjs", "--test", "--test-reporter=tap", "--test-concurrency=1", ...files], { cwd, stdio: ["ignore", "pipe", "ignore"], detached: true, env: { PATH: process.env.PATH } });
    const stop = () => { try { process.kill(-p.pid, "SIGKILL"); } catch { /* already gone */ } }; let late = false, failed = false;
    const timer = setTimeout(() => { late = true; stop(); }, 60_000);
    p.stdout.on("data", (d) => { if (/^\s*not ok /m.test(String(d))) { failed = true; stop(); } }); // one failure is enough
    p.on("exit", (c) => { clearTimeout(timer); done(late ? "timed_out" : failed || c !== 0 ? "killed" : "survived"); });
  });
}
export async function mutate({ per_file = 8, seed = "mutation/1", only = [] } = {}) {
  const targets = Object.entries(TARGETS).filter(([f]) => !only.length || only.some((o) => f.includes(o))), jobs = targets.flatMap(([path, tests]) => rng(`${seed}:${path}`).shuffle(mutants(readFileSync(join(ROOT, path), "utf8"))).slice(0, per_file).map((m) => ({ path, tests, ...m }))), n = jobs.length, results = [], unchanged = [...new Set(targets.flatMap(([, t]) => t))];
  await Promise.all(Array.from({ length: Math.max(1, availableParallelism() - 1) }, async () => {
    const dir = mkdtempSync(join(tmpdir(), "dsi-mutate-"));
    try {
      for (const d of ["src", "test", "evaluation", "contracts", "package.json"]) cpSync(join(ROOT, d), join(dir, d), { recursive: true }); symlinkSync(join(ROOT, "node_modules"), join(dir, "node_modules"));
      execFileSync("git", ["-C", dir, "init", "-q"]); writeFileSync(join(dir, ".gitignore"), "node_modules\n"); // the exposure test lists the files of its repository
      for (let j; (j = jobs.shift());) { const p = join(dir, j.path), text = readFileSync(p, "utf8"); writeFileSync(p, text.slice(0, j.at) + j.to + text.slice(j.at + j.from.length)); results.push({ file: j.path, line: j.line, change: `${j.from.trim()} to ${j.to.trim()}`, result: await runTests(dir, j.tests) }); writeFileSync(p, text); }
      for (let f; (f = unchanged.shift());) results.push({ file: f, line: 0, change: "none", result: await runTests(dir, [f]) });
    } finally { rmSync(dir, { recursive: true, force: true }); }
  }));
  const base = results.filter((r) => r.line === 0), real = results.filter((r) => r.line > 0), count = (k) => real.filter((r) => r.result === k).length;
  // Unchanged code has to pass in the same copies. Otherwise every kill is meaningless.
  return seal({ schema: "dsi.mutation-report/1", seed, per_file, code_digest: sha256Hex(targets.map(([f]) => sha256Hex(readFileSync(join(ROOT, f)))).join()), mutants: n, killed: count("killed"), timed_out: count("timed_out"), survived: count("survived"), baseline_passes: base.length > 0 && base.every((r) => r.result === "survived"), baseline_failures: base.filter((r) => r.result !== "survived").map((r) => r.file).sort(compare), survivors: real.filter((r) => r.result === "survived").sort((a, b) => compare(`${a.file}:${a.line}:${a.change}`, `${b.file}:${b.line}:${b.change}`)) });
}
if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const args = process.argv.slice(2), take = (k, d) => { const i = args.indexOf(k); return i < 0 ? d : args.splice(i, 2)[1]; }, per_file = Number(take("--per-file", 8)), seed = take("--seed", "mutation/1");
  const r = await mutate({ per_file, seed, only: args }); console.log(JSON.stringify(r, null, 1)); process.exitCode = r.baseline_passes ? 0 : 2;
}
