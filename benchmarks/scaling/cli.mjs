// node benchmarks/scaling/cli.mjs report | stress | throughput
import { readFileSync } from "node:fs";
import { cpus } from "node:os";
import { pretty } from "../../src/lib/canonical.mjs";
import { footprint, loadCandidates, loadHosts, RUNTIME_OVERHEAD } from "../hardware/manifest.mjs";
import { breakEvenHours, decide, sensitivity } from "./economics.mjs";
import { makeMix, sweep } from "./replay.mjs";
import { simulate } from "./stress.mjs";

export const loadScenario = () => JSON.parse(readFileSync(new URL("scenario.v1.json", import.meta.url), "utf8"));

/** Memory bandwidth divided by the bytes read per token. No real system decodes faster than this. */
export function decodeCeiling(c, h) {
  if (h.bandwidth_bytes_per_s.v === null || c.weights_bytes.v === null) return null;
  return h.bandwidth_bytes_per_s.v / (c.weights_bytes.v * (c.parameters.active.v / c.parameters.total.v));
}
export function machineFor(h, candidates, s) {
  if (h.memory_bytes.v === null) return null;
  const models = Object.fromEntries(candidates.filter((c) => !c.feasibility_only).map((c) => {
    const f = footprint(c, { context_tokens: s.machine.context_tokens, requests: 1 });
    return [c.id, { weights_bytes: f.weights_bytes, own_bytes: f.kv_bytes + f.overhead_bytes }];
  }));
  return { memory_bytes: Math.floor(h.memory_bytes.v * h.usable_fraction.v), storage_bytes_per_s: s.machine.storage_bytes_per_s, workers: s.machine.workers, max_queue: s.machine.max_queue, models };
}
export function report(s = loadScenario(), candidates = loadCandidates().candidates, hosts = loadHosts().hosts) {
  const tasks = makeMix(s.mix), real = candidates.filter((c) => !c.feasibility_only);
  const rows = hosts.map((h) => {
    const m = machineFor(h, candidates, s), price = h.price_usd.v;
    const f = (x) => breakEvenHours({ ...x, price });
    return {
      host: h.id, kind: h.kind, memory: h.memory_bytes.state, price: h.price_usd.state,
      decode_ceiling_tokens_per_s: Object.fromEntries(real.map((c) => { const v = decodeCeiling(c, h); return [c.id, v === null ? null : Math.round(v)]; })),
      replay: m === null ? null : (({ rows: r, ...x }) => ({ ...x, levels: r.map((y) => ({ load: y.load, swaps: y.swaps, inference_wait_ms_p95: y.queues.inference.wait_ms_p95, saturated: y.saturated })) }))(sweep({ tasks, machine: m, levels: s.levels, max_wait_p95_ms: s.max_wait_p95_ms })),
      break_even: h.kind === "unified" && price !== null ? sensitivity(f, s.cost, s.cost_ranges) : null,
    };
  });
  return { schema: "dsi.scaling-report.v1", evidence: "assumed", overhead: RUNTIME_OVERHEAD, tasks: tasks.length, hosts: rows, decision: decide({ all_measured: false, quality_parity: false, bottleneck: null, current_cost: null, proposed_cost: null, service_benefit: null }) };
}
/** Times the simulation on this machine. The result describes this machine only. */
export function throughput({ params, seed }) {
  const t0 = performance.now(), r = simulate({ kind: "touch", params, seed, tolerance: 0.001, max_paths: 1 << 18 }), ms = performance.now() - t0;
  const paths = r.history.reduce((n, h) => n + h.paths, 0) + (r.reason === "path_limit" ? 0 : r.paths);
  return { state: "measured", cpu: cpus()[0]?.model ?? null, threads: 1, node: process.versions.node, path_steps: paths * r.steps, wall_ms: ms, path_steps_per_s: Math.round((paths * r.steps * 1000) / ms) };
}

if (process.argv[1]?.endsWith("benchmarks/scaling/cli.mjs")) {
  const s = loadScenario(), action = process.argv[2];
  if (action === "report") process.stdout.write(pretty(report(s)));
  else if (action === "stress") process.stdout.write(pretty(["terminal", "touch"].map((kind) => simulate({ kind, ...s.stress }))));
  else if (action === "throughput") process.stdout.write(pretty(throughput(s.stress)));
  else { process.stderr.write("usage: cli.mjs report | stress | throughput\n"); process.exitCode = 2; }
}
