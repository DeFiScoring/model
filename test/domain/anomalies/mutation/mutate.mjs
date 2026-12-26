// Do the tests fail when the code is wrong? Applies one small change at a time
// in a temporary copy and runs the anomaly tests there. The checkout is never
// edited. Survivors are printed: each is a missing test or an equivalent change.
//   node test/domain/anomalies/mutation/mutate.mjs [--per-file 12] [--seed 1] [--jobs 3] [--files a.mjs,b.mjs]
import { spawn } from "node:child_process";
import { cpSync, mkdtempSync, readdirSync, readFileSync, rmSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";
import { compare, digest } from "../../../../src/lib/canonical.mjs";

const root = fileURLToPath(new URL("../../../../", import.meta.url)), AREA = "src/domain/anomalies", TESTS = "test/domain/anomalies";
const { values: v } = parseArgs({ options: { "per-file": { type: "string", default: "12" }, seed: { type: "string", default: "1" }, jobs: { type: "string", default: "3" }, files: { type: "string", default: "adapters.mjs,calibrate.mjs,classify.mjs,engine.mjs,observation.mjs,robust.mjs,state.mjs" } } });
const RULES = [[/ < /g, " <= "], [/ <= /g, " < "], [/ > /g, " >= "], [/ >= /g, " > "], [/ === /g, " !== "], [/ !== /g, " === "], [/ && /g, " || "], [/ \|\| /g, " && "], [/ \+ /g, " - "], [/ - /g, " + "], [/\bMath\.min\b/g, "Math.max"], [/\bMath\.max\b/g, "Math.min"], [/\btrue\b/g, "false"], [/\bfalse\b/g, "true"], [/\bcontinue;/g, ";"]];
const blank = (s) => s.replace(/[^\n]/g, " ");
/** Comments and strings are blanked, so that a change never lands in prose. Offsets stay the same. */
const code = (s) => s.replace(/\/\*[\s\S]*?\*\/|(?<![:"'`])\/\/[^\n]*/g, blank).replace(/`(?:[^`\\]|\\.)*`|"(?:[^"\\\n]|\\.)*"/g, blank);
const jobs = v.files.split(",").flatMap((file) => {
  const p = `${AREA}/${file}`, text = readFileSync(path.join(root, p), "utf8"), bare = code(text);
  const all = RULES.flatMap(([re, to]) => [...bare.matchAll(re)].map((m) => ({ p, at: m.index, from: m[0], to, line: text.slice(0, m.index).split("\n").length })));
  return all.map((m) => [digest([v.seed, m.p, m.at, m.to]), m]).sort((a, b) => compare(a[0], b[0])).slice(0, Number(v["per-file"])).map(([, m]) => m);
});
// The runner sorts files by name, so the slow whole-family tests get a run of their own, after the quick ones.
const SLOW = ["leakage.test.mjs", "classify.test.mjs", "review.test.mjs"], all = (dir) => readdirSync(path.join(dir, TESTS)).filter((f) => f.endsWith(".test.mjs")), files = (dir, slow) => all(dir).filter((f) => SLOW.includes(f) === slow).map((f) => `${TESTS}/${f}`);
const run = async (dir, together) => { const quick = await part(dir, false, together); return quick === "passed" ? part(dir, true, together) : quick; };
const part = (dir, slow, together = 1) => new Promise((done) => {
  // The first failing file is enough. A mutant that loops for ever is stopped with its whole process group.
  const p = spawn(process.execPath, ["--test", `--test-concurrency=${together}`, "--test-reporter=tap", ...files(dir, slow)], { cwd: dir, stdio: ["ignore", "pipe", "ignore"], detached: true, env: { PATH: process.env.PATH } });
  let late = false; const stop = () => { try { process.kill(-p.pid, "SIGKILL"); } catch { /* already gone */ } }, timer = setTimeout(() => { late = true; stop(); }, 300_000);
  p.stdout.on("data", (d) => { if (/^\s*not ok /m.test(String(d))) stop(); });
  p.on("exit", (c) => { clearTimeout(timer); done(late ? "timeout" : c === 0 ? "passed" : "failed"); });
});
const survivors = [], timeouts = []; let killed = 0, healthy = false, baseline = null;
await Promise.all(Array.from({ length: Number(v.jobs) }, async () => {
  const dir = mkdtempSync(path.join(tmpdir(), "dsi-mutate-"));
  try {
    for (const d of ["src", "test", "contracts", "intake", "compat", "policy", "package.json"]) cpSync(path.join(root, d), path.join(dir, d), { recursive: true });
    symlinkSync(path.join(root, "node_modules"), path.join(dir, "node_modules"));
    // Unchanged code has to pass first, or no kill means anything. One copy is checked for all of them.
    baseline ??= run(dir, Number(v.jobs)).then((x) => { healthy = x === "passed"; });
    await baseline;
    for (let j; healthy && (j = jobs.shift());) {
      const f = path.join(dir, j.p), text = readFileSync(f, "utf8"), name = `${j.p}:${j.line}${j.from}->${j.to}`;
      writeFileSync(f, text.slice(0, j.at) + j.to + text.slice(j.at + j.from.length));
      const r = await run(dir); writeFileSync(f, text);
      if (r === "passed") survivors.push(name); else if (r === "timeout") timeouts.push(name); else killed++;
    }
  } finally { rmSync(dir, { recursive: true, force: true }); }
}));
process.stdout.write(`${JSON.stringify({ schema: "dsi.anomaly-mutation/1", seed: v.seed, per_file: Number(v["per-file"]), mutants: killed + survivors.length + timeouts.length, not_run: jobs.length, killed, timeouts: timeouts.sort(compare), survivors: survivors.sort(compare), unchanged_code_passes: healthy }, null, 1)}\n`);
process.exitCode = healthy ? 0 : 2;
