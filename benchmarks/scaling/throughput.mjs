// Throughput at a fixed size and at twice the load, on one runtime (#11, #13).
//   node benchmarks/scaling/throughput.mjs [--runs N]
//
// reservations: reserve and settle through the meter, with a ledger file that is flushed to disk as in real use.
// answers: `ask` over a made-up repository with a scripted model. It measures search and checking, not a model.
import { execFileSync } from "node:child_process";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { parseArgs } from "node:util";
import { ask } from "../../src/assistant/ask.mjs";
import { createGitEvidence } from "../../src/assistant/evidence.mjs";
import { digest, pretty } from "../../src/lib/canonical.mjs";
import { percentile } from "../../src/telemetry/economics.mjs";
import { openLedger } from "../../src/telemetry/ledger.mjs";
import { createMeter } from "../../src/telemetry/meter.mjs";

const LARGE = { max_tokens: 1e12, max_wall_ms: 1e12, max_steps: 1e9 };
const temp = async (f) => { const dir = mkdtempSync(path.join(os.tmpdir(), "dsi-throughput-")); try { return await f(dir); } finally { rmSync(dir, { recursive: true, force: true }); } };

/** Tasks are open side by side, `width` at a time, so that reservations compete for the same pool. */
export const reservations = (tasks, width = 8) => temp((dir) => {
  const ledger = openLedger({ file: path.join(dir, "l.jsonl") }), meter = createMeter({ ledger, pools: { inference: { memory_bytes: 1e12, machine: "bench" } }, task_budget: LARGE, run_budget: LARGE });
  const t = performance.now();
  let done = 0;
  for (let i = 0; i < tasks; i += width) {
    const open = Array.from({ length: Math.min(width, tasks - i) }, (_, k) => meter.reserve({ task_id: `t${i + k}`, attempt: 0, model_id: "m", tokens: 100, wall_ms: 1000, shared_bytes: 1e9, own_bytes: 1e6 }));
    for (const r of open) if (r.ok && meter.settle(r.reservation_id, { outcome: "completed", tokens_in: 60, tokens_out: 20, wall_ms: 5 }).ok) done++;
  }
  const seconds = (performance.now() - t) / 1000;
  ledger.close();
  return { asked: tasks, done, seconds };
});

const NOW = "2026-01-01T00:00:00.000Z";
const git = (dir, ...a) => execFileSync("git", ["-C", dir, ...a], { encoding: "utf8", env: { PATH: process.env.PATH, HOME: "/nonexistent", GIT_CONFIG_NOSYSTEM: "1", GIT_AUTHOR_NAME: "S", GIT_AUTHOR_EMAIL: "s@example.invalid", GIT_COMMITTER_NAME: "S", GIT_COMMITTER_EMAIL: "s@example.invalid", GIT_AUTHOR_DATE: NOW, GIT_COMMITTER_DATE: NOW } }).trim();
/** An answer is verified when its citation was read again from Git and its receipt passed. */
export const answers = (questions, files = 100) => temp(async (dir) => {
  mkdirSync(path.join(dir, "config")); git(dir, "init", "-q", "-b", "main");
  for (let i = 0; i < files; i++) writeFileSync(path.join(dir, "config", `limit${i}.js`), `export const LIMIT_${i} = ${i * 7 + 1};\n`);
  git(dir, "add", "-A"); git(dir, "commit", "-q", "-m", "made up");
  const revision = git(dir, "rev-parse", "HEAD"), source = createGitEvidence({ clone: dir, repo: "example/product", scope: ["config/"], now: NOW });
  const ctx = { started_at: NOW, clock: () => NOW, revision_time: NOW, environment: { platform: "bench", runtime: "node", isolation: "none", network: "unverified" } };
  const t = performance.now();
  let done = 0;
  for (let q = 0; q < questions; q++) {
    const i = q % files, text = `LIMIT_${i} = ${i * 7 + 1}`;
    const infer = async ({ messages }) => {
      const [, label] = [...messages.at(-1).content.matchAll(/<evidence label="(E\d+)"[^>]*>\n([\s\S]*?)\n<\/evidence>/g)].find((m) => m[2].includes(`${text};`));
      return { ok: true, json: { claims: [{ text: `\`LIMIT_${i}\` is ${i * 7 + 1}.`, evidence: [label], quote: text }], uncertainty: [], missing: [] }, run: { schema: "dsi.inference-run.v1" }, tool_proposals: [] };
    };
    const a = await ask({ question: `What is the value of limit ${i}?`, repo: "example/product", revision, release: "none" }, { source, infer, ctx });
    if (a.status === "answered" && a.receipt.result === "passed") done++;
  }
  return { asked: questions, done, seconds: (performance.now() - t) / 1000 };
});

async function row(f, size, runs, per) {
  const rows = []; for (let i = 0; i < runs; i++) rows.push(await f(size));
  const rate = rows.map((r) => (r.done / r.seconds) * per);
  return { size, runs, done_each_run: [...new Set(rows.map((r) => r.done))], p50: Math.round(percentile(rate, 50)), slowest: Math.round(Math.min(...rate)), fastest: Math.round(Math.max(...rate)) };
}
export async function measure({ runs = 5, tasks = 500, questions = 30 } = {}) {
  await reservations(50); await answers(3);   // The first run also pays for compiling the code.
  const out = {
    schema: "dsi.throughput.v1", state: "measured", model: null, machine: { cpu: os.cpus()[0]?.model ?? null, cpus: os.availableParallelism(), node: process.version },
    reservations_per_second: [await row(reservations, tasks, runs, 1), await row(reservations, 2 * tasks, runs, 1)],
    verified_answers_per_minute: [await row(answers, questions, runs, 60), await row(answers, 2 * questions, runs, 60)],
    note: "The model is a script that takes no time. The answers show the cost of search, checks and receipts only.",
  };
  return { ...out, digest: digest(out) };
}
if (process.argv[1]?.endsWith("benchmarks/scaling/throughput.mjs")) {
  const { values: v } = parseArgs({ options: { runs: { type: "string", default: "5" } } });
  process.stdout.write(pretty(await measure({ runs: Number(v.runs) })));
}
