// Mutation check: do the tests fail when the code is wrong?
//
//   node test/domain/replay/mutation/mutate.mjs [--per-file N] [--seed N] [--file TEXT] [--tests TEXT] [--again FILE] [area ...]
//
// Copies the checkout's src, test, evaluation and contracts folders to temporary
// directories, applies one small change at a time there and runs that area's
// tests. --file keeps only the source files whose path contains TEXT.
// --tests runs only the test files whose name contains TEXT. That is faster and can only leave more survivors, so repeat
// those with --again and all tests. --again repeats only the survivors in an earlier
// result, for code that has not changed since. The checkout is never edited. Survivors are printed, not hidden: each
// is either a missing test or an equivalent change, and a person decides.
import { cpSync, mkdtempSync, readFileSync, readdirSync, rmSync, symlinkSync, writeFileSync, existsSync } from "node:fs";
import { spawn } from "node:child_process";
import { availableParallelism, tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { prng } from "../../../../src/domain/replay/lib/prng.mjs";

const root = fileURLToPath(new URL("../../../../", import.meta.url));
const RULES = [[/ < /g, " <= "], [/ <= /g, " < "], [/ > /g, " >= "], [/ >= /g, " > "], [/ === /g, " !== "], [/ !== /g, " === "], [/ && /g, " || "], [/ \|\| /g, " && "], [/ \+ /g, " - "], [/ - /g, " + "],
  [/\bR\.min\b/g, "R.max"], [/\bR\.max\b/g, "R.min"], [/\bR\.add\b/g, "R.sub"], [/\bR\.sub\b/g, "R.add"], [/\bR\.floor\b/g, "R.ceil"], [/\bR\.ceil\b/g, "R.floor"], [/\bMath\.min\b/g, "Math.max"], [/\bMath\.max\b/g, "Math.min"], [/"half_up"/g, '"floor"'], [/"floor"/g, '"ceil"'], [/"ceil"/g, '"floor"'], [/\btrue\b/g, "false"], [/\bfalse\b/g, "true"], [/\bcontinue;/g, ";"]];
const blank = (s) => s.replace(/[^\n]/g, " ");
/** Text with comments and strings blanked, so a change never lands in prose. Offsets are kept. */
const codeOnly = (s) => s.replace(/\/\*[\s\S]*?\*\/|(?<![:"'`])\/\/[^\n]*/g, blank).replace(/`(?:[^`\\]|\\.)*`/g, blank);
export function mutants(text) {
  const code = codeOnly(text), out = [];
  for (const [re, to] of RULES) for (const m of code.matchAll(re)) out.push({ at: m.index, from: m[0], to, line: text.slice(0, m.index).split("\n").length });
  return out;
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const args = process.argv.slice(2), at = args.indexOf("--file"), only = at < 0 ? "" : args.splice(at, 2)[1], pick = args.indexOf("--tests"), chosen = pick < 0 ? "" : args.splice(pick, 2)[1], redo = args.indexOf("--again"), again = redo < 0 ? null : new Set(JSON.parse(readFileSync(args.splice(redo, 2)[1], "utf8")).survivors), named = (path, m) => `${path}:${m.line} ${m.from.trim()} -> ${m.to.trim()}`, opt = (k, d) => { const i = args.indexOf(k); return i < 0 ? d : Number(args.splice(i, 2)[1]); }, per = opt("--per-file", 12), seed = opt("--seed", 1), areas = args.length ? args : ["assurance", "chains", "lending", "replay", "risk"], jobs = [];
  for (const a of areas) for (const f of readdirSync(join(root, "src/domain", a), { recursive: true }).filter((x) => x.endsWith(".mjs") && x.includes(only)).sort()) { const path = join("src/domain", a, f), all = mutants(readFileSync(join(root, path), "utf8")).filter((m) => !again || again.has(named(path, m))); for (const m of prng(seed).shuffle(all).slice(0, per)) jobs.push({ area: a, path, ...m }); }
  const run = (cwd, area) => new Promise((done) => { let late = false; const dir = join(cwd, "test/domain", area), files = readdirSync(dir).filter((x) => x.endsWith(".test.mjs") && x !== "purity.test.mjs" && x.includes(chosen)).map((x) => join(dir, x)); if (!files.length) return done("no_tests"); const p = spawn(process.execPath, ["--test", "--test-reporter=tap", "--test-concurrency=1", ...files], { cwd, stdio: ["ignore", "pipe", "ignore"], detached: true, env: { PATH: process.env.PATH } }), stop = () => { try { process.kill(-p.pid, "SIGKILL"); } catch { /* already gone */ } }, t = setTimeout(() => { late = true; stop(); }, 60_000); p.stdout.on("data", (d) => { if (/^\s*not ok /m.test(String(d))) stop(); }); /* one failure is enough; the whole group, because a looping mutant outlives its runner */ p.on("exit", (c) => { clearTimeout(t); done(late ? "timeout" : c); }); });
  const survivors = [], timeouts = [], started = jobs.length; let killed = 0, broken = false;
  await Promise.all(Array.from({ length: availableParallelism() }, async () => {
    const dir = mkdtempSync(join(tmpdir(), "dsi-mutate-"));
    try {
      for (const d of ["src", "test", "evaluation", "contracts", "package.json"]) cpSync(join(root, d), join(dir, d), { recursive: true }); if (existsSync(join(root, "node_modules"))) symlinkSync(join(root, "node_modules"), join(dir, "node_modules"));
      const sound = async () => { for (const a of areas) if (!broken && (await run(dir, a)) !== 0) { broken = true; console.error(`unchanged code fails in ${a}`); } }; // or every kill is meaningless
      await sound(); for (let j; !broken && (j = jobs.shift());) { const p = join(dir, j.path), text = readFileSync(p, "utf8"); writeFileSync(p, text.slice(0, j.at) + j.to + text.slice(j.at + j.from.length)); const c = await run(dir, j.area), name = named(j.path, j); if (c === 0) { survivors.push(name); console.error(`survived ${name}`); } else if (c === "timeout") timeouts.push(name); else killed++; writeFileSync(p, text); }
      await sound();
    } finally { rmSync(dir, { recursive: true, force: true }); }
  }));
  console.log(JSON.stringify({ seed, per_file: per, mutants: started, killed, timed_out: timeouts.length, survived: survivors.length, baseline_passes: !broken, survivors: survivors.sort() }, null, 1)); process.exitCode = broken ? 2 : 0;
}
