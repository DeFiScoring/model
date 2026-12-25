import { readFileSync } from "node:fs";
import { parseArgs } from "node:util";
import { canonical } from "../../lib/canonical.mjs";
import { EXIT, fail } from "../../lib/errors.mjs";
import { longBaseline, longReplay } from "./bench.mjs";
import { runScenario, score, summarize } from "./evaluate.mjs";
import { recordProblem, time } from "./observation.mjs";
import { FAMILIES, scenario } from "./synthetic.mjs";

export const name = "anomalies";
export const summary = "Offline anomaly replay: families | run FAMILY [--seed S] | replay FILE | bench [--events N] [--restarts N] [--baseline]";
const MAX_BYTES = 256 * 1024 * 1024;

/** Prints one JSON line per verdict or restatement. Reads one local file at most and sends nothing. */
export function run(argv, io) {
  const { values, positionals: [action, target, ...rest] } = parseArgs({ args: argv, allowPositionals: true, options: { seed: { type: "string", default: "dev-1" }, events: { type: "string", default: "100000" }, restarts: { type: "string", default: "0" }, baseline: { type: "boolean", default: false } } });
  if (rest.length) fail("usage", "too_many_arguments");
  if (action === "families" && !target) { io.out(`${Object.keys(FAMILIES).join("\n")}\n`); return EXIT.ok; }
  if (action === "bench" && !target) {
    const events = Number(values.events), restarts = Number(values.restarts);
    if (!Number.isSafeInteger(events) || events < 1_000 || events > 5_000_000 || !Number.isSafeInteger(restarts) || restarts < 0 || restarts > 100) fail("usage", "bad_event_count");
    const { engine: _engine, ...result } = values.baseline ? longBaseline({ events }) : longReplay({ events, restarts });
    io.out(`${JSON.stringify(result, null, 1)}\n`); return EXIT.ok;
  }
  if (action !== "run" && action !== "replay") fail("usage", "unknown_action");
  if (!target) fail("usage", "missing_argument");
  const x = action === "run" ? scenario({ family: target, seed: values.seed, start: "2026-01-10T00:00:00Z" }) : read(target), result = runScenario(x);
  for (const e of result.events) io.out(`${canonical(e)}\n`);
  io.err(`${JSON.stringify({ digest: result.digest, stats: result.stats, ...(x.labels.length ? { score: summarize([score(x, result)]).overall } : {}) })}\n`);
  return EXIT.ok;
}
function read(file) {
  let x;
  try { const bytes = readFileSync(file); if (bytes.length > MAX_BYTES) fail("refused", "file_too_large"); x = JSON.parse(bytes.toString("utf8")); } catch (e) { if (e.kind) throw e; fail("usage", "unreadable_tape"); }
  if (!Array.isArray(x?.records) || [x.start, x.end, x.calibration?.from, x.calibration?.to].some((t) => Number.isNaN(time(t))) || !Array.isArray(x.labels ?? [])) fail("usage", "bad_tape");
  const bad = x.records.findIndex((r) => recordProblem(r) !== null);
  if (bad >= 0) fail("usage", "bad_anomaly_record", `record ${bad}: ${recordProblem(x.records[bad])}`);
  return { family: "file", seed: "file", ...x, labels: x.labels ?? [] };
}
