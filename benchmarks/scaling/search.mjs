// Time and memory of `dsi ask` on made-up repositories of several sizes (#13, #32).
//   node benchmarks/scaling/search.mjs [FILES ...]            made-up repositories, 500 2000 6000 by default
//   node benchmarks/scaling/search.mjs --website DIR --revision SHA --home DSI_HOME   an existing clone and index
//
// Each number is a whole process, as a person runs it: start, load, search, verify from Git, print.
import { execFileSync, spawn } from "node:child_process";
import { mkdirSync, mkdtempSync, readdirSync, rmSync, statSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";
import { digest, pretty } from "../../src/lib/canonical.mjs";
import { percentile } from "../../src/telemetry/economics.mjs";

const CHILD = fileURLToPath(new URL("./search-child.mjs", import.meta.url));
const TERMS = "cache reserve oracle price stale limit borrow supply market index record health factor ledger event window bridge vault epoch quorum relay shard digest cursor batch replay".split(" ");
const QUESTIONS = ["How does the cache treat a stale price?", "Which limit does the borrow market use for the reserve factor?", "Where does the ledger replay an event after a relay failure?", "What does `cacheReserve11` return?", "How is the oracle window chosen for a vault epoch?"];

export function corpus(n, seed = 11) {
  let s = seed; const r = (k) => (s = (Math.imul(s, 1103515245) + 12345) & 0x7fffffff) % k, w = () => TERMS[r(TERMS.length)], cap = (x) => x[0].toUpperCase() + x.slice(1), out = {};
  for (let i = 0; i < n; i++) {
    let body = "";
    for (let j = 0; j < 6; j++) { const a = w(), b = w(); body += `/** The ${w()} ${w()} of a ${w()} when the ${w()} is ${w()}. */\nexport function ${a}${cap(b)}${r(400)}(${w()}Id, ${w()}) {\n  const ${w()}_${w()} = ${r(1000)};\n  if (!${a}) throw new Error("${w()} ${w()} missing");\n  return { ${b}: ${r(90)}, ${w()}${cap(w())}: "${w()}" };\n}\n\n`; }
    out[`src/${w()}/${w()}${i}.js`] = body;
  }
  return out;
}
const git = (dir, ...a) => execFileSync("git", ["-C", dir, ...a], { encoding: "utf8", env: { PATH: process.env.PATH, HOME: "/nonexistent", GIT_CONFIG_NOSYSTEM: "1", GIT_AUTHOR_NAME: "S", GIT_AUTHOR_EMAIL: "s@example.invalid", GIT_COMMITTER_NAME: "S", GIT_COMMITTER_EMAIL: "s@example.invalid", GIT_AUTHOR_DATE: "2026-01-01T00:00:00Z", GIT_COMMITTER_DATE: "2026-01-01T00:00:00Z" } }).trim();

const child = (job) => new Promise((resolve, reject) => {
  const t0 = performance.now(), p = spawn(process.execPath, ["--no-warnings", CHILD, JSON.stringify(job)], { stdio: ["ignore", "pipe", "inherit"] }); let out = "";
  p.stdout.on("data", (b) => { out += b; });
  p.on("close", (code) => (code === 0 ? resolve({ ...JSON.parse(out), wall_ms: performance.now() - t0 }) : reject(new Error(`child ${code}`))));
});
const round = (x) => Math.round(x), stats = (rows, k = "wall_ms") => ({ runs: rows.length, p50_ms: round(percentile(rows.map((r) => r[k]), 50)), p95_ms: round(percentile(rows.map((r) => r[k]), 95)), peak_mb: round(Math.max(...rows.map((r) => r.peak_bytes)) / 1e6) });

export async function measure({ clone, repo, revision, home, warm = 20, cold = 3, whole = 3 }) {
  const cache = path.join(home, "code-index", `${repo.replace("/", "__")}.search`), job = { clone, repo, revision, home }, q = (i) => [QUESTIONS[i % QUESTIONS.length]], rows = { whole: [], cold: [], warm: [] };
  let differ = 0;
  // One after the other, because two at once would share the processor.
  for (let i = 0; i < whole; i++) rows.whole.push(await child({ ...job, questions: q(i), use_cache: false }));
  for (let i = 0; i < cold; i++) { rmSync(cache, { recursive: true, force: true }); rows.cold.push(await child({ ...job, questions: q(i) })); }
  for (let i = 0; i < warm; i++) rows.warm.push(await child({ ...job, questions: q(i) }));
  for (let i = 0; i < whole; i++) for (const r of [rows.cold[i], rows.warm[i]]) if (r && r.answers !== rows.whole[i].answers) differ++;
  const many = await child({ ...job, questions: Array.from({ length: 50 }, (_, i) => QUESTIONS[i % QUESTIONS.length]) });
  const phases = {};
  for (const r of rows.warm) for (const [k, v] of Object.entries(r.timing)) (phases[k] ??= []).push(v);
  return {
    files: rows.warm[0].files, passages: rows.warm[0].passages, answers_that_differ: differ,
    without_word_index: stats(rows.whole), first_question: stats(rows.cold), later_question: stats(rows.warm), same_process: { runs: many.each_ms.length - 5, p50_ms: round(percentile(many.each_ms.slice(5), 50)), p95_ms: round(percentile(many.each_ms.slice(5), 95)), peak_mb: round(many.peak_bytes / 1e6) },
    later_question_phases_p50_ms: Object.fromEntries(Object.entries(phases).map(([k, v]) => [k, round(percentile(v, 50))])),
    word_index_bytes: readdirSync(cache).reduce((s, f) => s + statSync(path.join(cache, f)).size, 0),
  };
}

if (import.meta.main ?? process.argv[1]?.endsWith("benchmarks/scaling/search.mjs")) {
  const { values: v, positionals } = parseArgs({ allowPositionals: true, options: { website: { type: "string" }, revision: { type: "string" }, home: { type: "string" } } });
  const out = { schema: "dsi.search-bench.v1", machine: { cpu: os.cpus()[0]?.model ?? null, cpus: os.availableParallelism(), node: process.version }, model: null, rows: [] };
  if (v.website) out.rows.push({ corpus: "website", revision: v.revision, ...await measure({ clone: path.resolve(v.website), repo: "DeFiScoring/website", revision: v.revision, home: path.resolve(v.home) }) });
  else for (const n of positionals.length ? positionals.map(Number) : [500, 2000, 6000]) {
    const root = mkdtempSync(path.join(os.tmpdir(), "dsi-bench-"));
    try {
      const clone = path.join(root, "repo"), home = path.join(root, "home"), repo = "example/product";
      mkdirSync(clone); git(clone, "init", "-q", "-b", "main");
      for (const [f, text] of Object.entries(corpus(n))) { mkdirSync(path.dirname(path.join(clone, f)), { recursive: true }); writeFileSync(path.join(clone, f), text); }
      git(clone, "add", "-A"); git(clone, "commit", "-q", "-m", "made up");
      const revision = git(clone, "rev-parse", "HEAD");
      mkdirSync(path.join(home, "research"), { recursive: true });
      writeFileSync(path.join(home, "research", "exclusion.v1.json"), '{"version":"bench","ids":[],"digests":[],"families":[]}');
      await child({ clone, repo, revision, home, index: true });
      out.rows.push({ corpus: "made up", ...await measure({ clone, repo, revision, home }) });
    } finally { rmSync(root, { recursive: true, force: true }); }
  }
  process.stdout.write(pretty({ ...out, digest: digest(out) }));
}
