// Runs every measurement of this module and writes a receipt with one digest
// for each output. A reviewer runs it again with --compare: all digests must be
// the same. Times and memory differ between machines, so no digest covers them.
//   node test/domain/anomalies/receipt.mjs --write DIR
//   node test/domain/anomalies/receipt.mjs --compare DIR
import { execFile } from "node:child_process";
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";
import { parseArgs } from "node:util";
import { assertContract } from "../../../src/contracts/index.mjs";
import { compare, digest, pretty, sha256 } from "../../../src/lib/canonical.mjs";

const root = fileURLToPath(new URL("../../../", import.meta.url)), T = "test/domain/anomalies", { values: v } = parseArgs({ options: { write: { type: "string" }, compare: { type: "string" } } });
if (Boolean(v.write) === Boolean(v.compare)) { process.stderr.write("usage: receipt.mjs --write DIR | --compare DIR\n"); process.exit(2); }
const MACHINE = ["seconds", "records_per_second", "tenth_seconds", "peak_retained_mb", "peak_rss_mb"];
const sources = (dir) => Object.fromEntries(readdirSync(path.join(root, dir), { recursive: true }).map(String).filter((f) => /\.(mjs|json)$/.test(f) && !f.startsWith("receipts")).sort(compare).map((f) => [`${dir}/${f}`, sha256(readFileSync(path.join(root, dir, f)))]));
const offline = ["--import", "./test/support/no-network.mjs"], score = (set, method) => ({ id: `score.${set}.${method}`, argv: [...offline, `${T}/score.mjs`, "--set", set, "--method", method] }), bench = (id, ...more) => ({ id: `bench.${id}`, alone: true, argv: [...offline, "--expose-gc", "src/cli/dsi.mjs", "anomalies", "bench", ...more] });
const tests = readdirSync(path.join(root, T)).filter((f) => f.endsWith(".test.mjs")).sort(compare).map((f) => ({ id: `test.${f.split(".")[0]}`, tap: true, argv: [...offline, "--test", "--test-reporter=tap", `${T}/${f}`] }));
const CHECKS = [
  ...tests, { id: "test.neighbours", tap: true, argv: [...offline, "--test", "--test-reporter=tap", `${T}/integration/neighbours.test.mjs`] },
  { id: "frozen.sets", text: true, argv: [...offline, `${T}/evaluation/freeze.mjs`] },
  ...["dev", "evaluation", "confirmation", "third", "fourth"].flatMap((set) => ["mad", "simple"].map((m) => score(set, m))), ...["iqr", "std", "ewma", "fixed"].map((m) => score("third", m)),
  { id: "estimators", argv: [...offline, `${T}/estimators.mjs`, "--seeds", "5"] },
  bench("events100k"), bench("restarts10", "--restarts", "10"), bench("events200k", "--events", "200000"), bench("simple", "--baseline"),
];
/** One short line for each family, and only for the default method. The digest still covers the full output. */
const of = (r) => `${r.k}/${r.n}`;
function brief(c, output) {
  if (!output?.by_family) return output;
  const line = (m) => `found ${of(m.recall)}, alarms right ${of(m.precision)}, false alarms in quiet ticks ${of(m.false_positive_rate)}, wrong ticks ${of(m.wrong_ticks)}, abstained ${of(m.abstention_in_incidents)}, corrected right ${of(m.correction_accuracy)}, delay median ${m.latency_ticks.median} max ${m.latency_ticks.max}`;
  const { by_family, ...rest } = output;
  return c.id.endsWith(".mad") ? { ...rest, by_family: Object.fromEntries(Object.entries(by_family).map(([f, m]) => [f, line(m)])) } : rest;
}
const git = (...a) => new Promise((ok, no) => execFile("git", ["-C", root, ...a], (e, out) => (e ? no(e) : ok(out.trim()))));
function run({ id, argv, tap, text }) {
  return new Promise((done) => execFile(process.execPath, argv, { cwd: root, maxBuffer: 1 << 28 }, (e, stdout) => {
    const lines = stdout.split("\n"), n = (k) => Number(lines.find((l) => l.startsWith(`# ${k} `))?.split(" ")[2] ?? 0);
    let output, stable;
    try {
      output = tap ? { passed: n("pass"), failed: n("fail"), skipped: n("skipped") } : text ? lines.filter(Boolean) : JSON.parse(stdout);
      // For tests, the digest covers each name with its result.
      stable = tap ? lines.filter((l) => /^(not )?ok /.test(l)) : text ? output : Object.fromEntries(Object.entries(output).filter(([k]) => !MACHINE.includes(k)));
    } catch { output = stable = null; }
    const failed = e !== null || output === null, outcome = failed ? "failed" : tap && output.skipped > 0 ? "skipped" : "passed";
    process.stderr.write(`${outcome} ${id}\n`);
    done({ output, check: { id: `check.${id}`, argv: ["node", ...argv], required: id !== "test.neighbours", outcome, exit_code: e ? (Number.isInteger(e.code) ? e.code : null) : 0, output_digest: stable === null ? null : digest(stable) } });
  }));
}

const base_sha = await git("rev-parse", "HEAD");
if (v.write && (await git("status", "--porcelain", "--", "src", T, ":(exclude)*.md", ":(exclude)*/receipts/*")) !== "") { process.stderr.write("commit the code first: the receipt names one commit\n"); process.exit(1); }
const started_at = new Date().toISOString(), results = new Map(), queue = CHECKS.filter((c) => !c.alone);
await Promise.all([1, 2, 3].map(async () => { for (let c; (c = queue.shift());) results.set(c.id, await run(c)); }));
for (const c of CHECKS.filter((x) => x.alone)) results.set(c.id, await run(c)); // nothing else runs while time is measured
const checks = CHECKS.map((c) => results.get(c.id).check), count = (o) => checks.filter((c) => c.outcome === o).length;
const code = sources("src/domain/anomalies"), measured = sources(T);
if (v.compare) {
  const old = JSON.parse(readFileSync(path.join(v.compare, "receipt.v1.json"), "utf8")), was = new Map(old.checks.map((c) => [c.id, c])), rows = checks.map((c) => ({ id: c.id, outcome: c.outcome, same: was.get(c.id)?.output_digest === c.output_digest && c.output_digest !== null }));
  const same_code = old.subject.digest === digest(code), ok = same_code && rows.length === was.size && rows.every((r) => r.same && r.outcome !== "failed");
  process.stdout.write(pretty({ same_code, same_tests: old.input_digests.includes(digest(measured)), reproduced: rows.filter((r) => r.same).length, of: was.size, differences: rows.filter((r) => !r.same).map((r) => r.id), ok }));
  process.exitCode = ok ? 0 : 1;
} else {
  const required = checks.filter((c) => c.required), result = required.some((c) => c.outcome === "failed") ? "failed" : required.every((c) => c.outcome === "passed") ? "passed" : "incomplete";
  const receipt = assertContract("receipt", {
    schema: "dsi.receipt.v1", id: `receipt.anomalies.${base_sha.slice(0, 12)}`, task_id: "task.issue.50", subject: { kind: "replay", digest: digest(code) }, repo: "DeFiScoring/model", base_sha,
    author: { id: "actor.session.04", role: "data-integrity-analyst", kind: "model" }, verifier: { id: "actor.receipt.script", role: "test-simulation-engineer", kind: "tool" }, independent: false,
    checks, counts: { passed: count("passed"), failed: count("failed"), skipped: count("skipped"), not_run: 0 }, result, input_digests: [digest(code), digest(measured)].sort(compare), output_digests: [...new Set(checks.map((c) => c.output_digest).filter(Boolean))].sort(compare),
    environment: { platform: `${os.platform()} ${os.arch()}`, runtime: `node ${process.version}`, isolation: "none", network: "denied" },
    limitations: ["Synthetic data only.", "The author ran this. An independent person has not repeated it yet.", "The evaluation sets are public, so none of them is a blind test.", "check.test.neighbours needs the modules of pull requests 42 and 52. While they are not merged it is skipped, and that is not a pass.", "Times and memory are in measurements.v1.json. They belong to one machine and no digest covers them."],
    started_at, finished_at: new Date().toISOString(),
  });
  writeFileSync(path.join(v.write, "receipt.v1.json"), pretty(receipt));
  writeFileSync(path.join(v.write, "measurements.v1.json"), pretty({ schema: "dsi.anomaly-measurements/1", receipt: receipt.id, machine: { cpus: os.cpus().length, model: os.cpus()[0]?.model ?? null, memory_gb: Math.round(os.totalmem() / 2 ** 30) }, outputs: Object.fromEntries(CHECKS.map((c) => [c.id, brief(c, results.get(c.id).output)])) }));
  process.stdout.write(`${receipt.result} ${JSON.stringify(receipt.counts)}\n`); process.exitCode = result === "passed" ? 0 : 1;
}
