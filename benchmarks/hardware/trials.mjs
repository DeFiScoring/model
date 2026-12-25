// Trial matrix, refusal rules and the benchmark runner (#6).
import { readFileSync } from "node:fs";
import { createLoopbackProvider } from "../../src/inference/providers/loopback.mjs";
import { newScope, runInScope } from "../../src/inference/scope.mjs";
import { resolveInside, sha256File } from "../../src/inference/preflight.mjs";
import { startSidecar } from "../../src/inference/sidecar.mjs";
import { digest } from "../../src/lib/canonical.mjs";
import { fail } from "../../src/lib/errors.mjs";
import { percentile } from "../../src/telemetry/economics.mjs";
import { fit } from "./manifest.mjs";

export const CONTEXTS = Object.freeze([8192, 32768]);
export const REQUESTS = Object.freeze([1, 2]);
export const TELEMETRY = Object.freeze(["peak_memory", "swap", "energy"]);
const RUNTIMES = Object.freeze({ unified: ["mlx-lm", "llama.cpp"], discrete: ["llama.cpp", "vllm"], hosted: ["vllm"], unknown: [] });
const HEX64 = /^[0-9a-f]{64}$/;

/**
 * Why a trial may not start. An empty list means it may.
 * accept_unknown lists telemetry the operator agrees to record as unknown.
 */
export function refusals(c, host, workload, { runtime, telemetry = [], accept_unknown = [] } = {}) {
  const out = [];
  if (c.feasibility_only) out.push("feasibility_only");
  if (c.licence.reviewed !== true || !c.licence.spdx || !c.licence.obligations) out.push("terms_incomplete");
  if (!/^[0-9a-f]{40}$/.test(c.upstream.revision ?? "")) out.push("revision_unknown");
  if (!c.files.length || c.files.some((f) => !HEX64.test(f.sha256 ?? "") || !Number.isSafeInteger(f.size_bytes))) out.push("weights_digest_unknown");
  if (![c.tokenizer_sha256, c.template_sha256].every((d) => HEX64.test(d ?? ""))) out.push("template_or_tokenizer_unknown");
  // Only llama.cpp loads GGUF here. The runner checks one weight file, so a split model would be only partly verified.
  if (runtime !== "llama.cpp" && c.files.some((f) => f.path.endsWith(".gguf"))) out.push("weights_format_mismatch");
  if (c.files.length > 1) out.push("split_weights_not_supported");
  if (c.runtimes[runtime] !== "source") out.push("runtime_support_unknown");
  if (host.kind === "hosted") out.push("hosted_transfer_not_approved");
  const f = fit(c, host, workload);
  if (f.fits !== true) out.push(`headroom_${f.reason}`);
  for (const t of TELEMETRY) if (!telemetry.includes(t) && !accept_unknown.includes(t)) out.push(`telemetry_absent_${t}`);
  return out.sort();
}

/** Every planned trial with its refusals. Nothing here is a result. */
export function plan(candidates, hosts, options = {}) {
  const rows = [];
  for (const host of hosts) for (const c of candidates) for (const runtime of [...RUNTIMES[host.kind], ...(host.kind === "hosted" ? [] : ["transformers"])]) {
    for (const context_tokens of CONTEXTS) for (const requests of REQUESTS) {
      const why = refusals(c, host, { context_tokens, requests }, { runtime, ...options });
      rows.push({ kind: "proposed", candidate: c.id, host: host.id, runtime, context_tokens, requests, status: why.length ? "refused" : "ready", refusals: why });
    }
  }
  return rows;
}

/** Proposed and measured rows are separate tables. Mixing them is an error. */
export function table(kind, rows) {
  if (!["proposed", "measured"].includes(kind)) fail("usage", "unknown_table");
  if (rows.some((r) => r.kind !== kind)) fail("refused", "proposed_and_measured_rows_mixed");
  if (kind === "measured" && rows.some((r) => r.synthetic !== false)) fail("refused", "synthetic_row_in_measured_table");
  if (kind === "measured") for (const r of rows) {
    if (!HEX64.test(r.identity?.weights_sha256 ?? "") || !HEX64.test(r.identity?.runtime_sha256 ?? "") || !r.host || seal(r).digest !== r.digest) fail("refused", "measured_row_without_identity");
  }
  return Object.freeze({ kind, rows });
}
export const seal = (row) => { const { digest: _old, ...r } = row; return { ...r, digest: digest(r) }; };

/** Linux only. Elsewhere memory is unknown until an operator supplies a reader. */
export function procMemory(pid) {
  try {
    const s = readFileSync(`/proc/${pid}/status`, "utf8");
    const kb = (k) => { const m = new RegExp(`^${k}:\\s+(\\d+) kB`, "m").exec(s); return m ? Number(m[1]) * 1024 : null; };
    return { peak_bytes: kb("VmHWM"), swap_bytes: kb("VmSwap") };
  } catch { return { peak_bytes: null, swap_bytes: null }; }
}

const filler = (seed, chars) => { let s = `${seed} `; for (let i = 0; s.length < chars; i++) s += `item ${i} is a synthetic line. `; return s.slice(0, chars); };

/**
 * Runs one trial on this machine and returns one measured row.
 * target: { dialect, binary, binary_sha256, model_root, model_file, weights_sha256, alias, socket | port, extra }
 * energy: { start(), stop() -> { wh, method } | null }. Without it energy stays unknown.
 * accepted_tasks stays null here: only an independent review can set it.
 */
export async function runTrial({ target, host, context_tokens, requests, max_output_tokens = 128, warm_runs = 5, energy = null, memory = procMemory, synthetic = false, startup_ms }) {
  const row = {
    kind: "measured", synthetic, host, runtime: target.dialect, context_tokens, requests, max_output_tokens,
    identity: { weights_sha256: target.weights_sha256, runtime_sha256: target.binary_sha256, alias: target.alias }, page_cache: "not_controlled",
    outcome: "completed", error: null, load_ms: null, prompt_tokens: null, cold: null, warm: null, peak_bytes: null, swap_bytes: null, energy_wh: null, energy_method: null, accepted_tasks: null, energy_per_accepted_wh: null,
  };
  const launch = () => startSidecar({ ...target, context_tokens, parallel: requests, startup_ms });
  const wants = Math.max(1, context_tokens - max_output_tokens);
  const once = async (sc, seed, chars, out = max_output_tokens) => {
    const p = createLoopbackProvider({ id: "trial", dialect: target.dialect, endpoint: sc.endpoint, model: { id: target.alias, context_tokens, max_output_tokens } });
    const scope = newScope(), t0 = performance.now();
    await runInScope(scope, () => p.generate({ messages: [{ role: "user", content: filler(seed, chars) }], max_output_tokens: out, temperature: 0 }));
    const e = scope.evidence;
    return { tokens_in: e.tokens_in, tokens_out: e.tokens_out, ttft_ms: e.ttft_ms, wall_ms: performance.now() - t0 };
  };
  const round = (sc, n, chars) => Promise.all(Array.from({ length: requests }, (_, i) => once(sc, `run ${n} slot ${i}`, chars)));
  const summary = (runs) => {
    const decode = runs.map((r) => (r.tokens_out > 1 && r.wall_ms > r.ttft_ms ? ((r.tokens_out - 1) * 1000) / (r.wall_ms - r.ttft_ms) : null));
    const at = (xs, p) => percentile(xs, p);
    return { runs: runs.length, ttft_ms_p50: at(runs.map((r) => r.ttft_ms), 50), ttft_ms_p95: at(runs.map((r) => r.ttft_ms), 95), decode_tokens_per_s_p50: at(decode, 50), wall_ms_p50: at(runs.map((r) => r.wall_ms), 50), wall_ms_p95: at(runs.map((r) => r.wall_ms), 95) };
  };
  let sc = null;
  try {
    const file = resolveInside(target.model_root, target.model_file);
    if (!file || (await sha256File(file)) !== target.weights_sha256) fail("drift", "weights_digest_mismatch");
    /* The prompt is sized on a separate start, so the cold run really is the first request. */
    sc = await launch();
    let chars = 400;
    const probe = await once(sc, "size", chars, 1), probe2 = await once(sc, "size", chars * 2, 1);
    chars = Math.max(1, Math.floor(chars + ((wants * 0.97 - probe.tokens_in) * chars) / Math.max(1, probe2.tokens_in - probe.tokens_in)));
    await sc.stop();
    sc = await launch();
    row.load_ms = sc.cold_load_ms;
    if (energy) await energy.start();
    const cold = await round(sc, 0, chars);
    const warm = [];
    for (let n = 1; n <= warm_runs; n++) warm.push(...await round(sc, n, chars));
    const used = energy ? await energy.stop() : null;
    if (used && Number.isFinite(used.wh)) { row.energy_wh = used.wh; row.energy_method = used.method; }
    row.prompt_tokens = cold[0].tokens_in;
    row.cold = summary(cold); row.warm = summary(warm);
    Object.assign(row, memory(sc.pid));
  } catch (e) {
    row.outcome = row.load_ms === null ? "load_failed" : "run_failed";
    row.error = typeof e?.code === "string" ? e.code : "error";
  } finally { await sc?.stop(); }
  return seal(row);
}

/** Adds review results. Zero accepted tasks leaves the unit cost undefined, not zero. */
export function withReviews(row, accepted) {
  if (!Number.isSafeInteger(accepted) || accepted < 0) fail("usage", "bad_count");
  return seal({ ...row, accepted_tasks: accepted, energy_per_accepted_wh: accepted > 0 && row.energy_wh !== null ? row.energy_wh / accepted : null });
}
