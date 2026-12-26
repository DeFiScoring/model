// Candidate and host sheets, and the deterministic memory budget (#6).
import { readFileSync } from "node:fs";
import { fail } from "../../src/lib/errors.mjs";

export const STATES = Object.freeze(["measured", "estimated", "unknown"]);
export const RESOURCES = Object.freeze(["weights_bytes", "kv_bytes_per_token", "max_context_tokens"]);
export const HOST_RESOURCES = Object.freeze(["memory_bytes", "usable_fraction", "bandwidth_bytes_per_s", "price_usd", "active_watts", "idle_watts"]);
/** Planning assumption for runtime buffers and graph memory, until a trial measures it. */
export const RUNTIME_OVERHEAD = Object.freeze({ fixed_bytes: 1_000_000_000, share_of_weights: 0.05, state: "estimated", how: "assumption" });

const HEX64 = /^[0-9a-f]{64}$/;
const pos = (n) => typeof n === "number" && Number.isFinite(n) && n > 0;

/** A quantity is a value with a state. A measured one must name its receipt, so an estimate cannot pass as one. */
export function checkQuantity(q, at) {
  if (!q || !STATES.includes(q.state)) return [`${at}: state`];
  if (q.state === "unknown") return q.v === null ? [] : [`${at}: unknown with a value`];
  const out = pos(q.v) ? [] : [`${at}: value`];
  if (q.state === "measured" && !HEX64.test(q.receipt_digest ?? "")) out.push(`${at}: measured without a receipt`);
  if (q.state === "estimated" && !["vendor", "secondary", "derived", "assumption"].includes(q.how)) out.push(`${at}: estimate without a basis`);
  if (q.state === "estimated" && q.receipt_digest !== undefined) out.push(`${at}: estimate with a receipt`);
  return out;
}

export function checkCandidate(c) {
  const out = [];
  for (const k of RESOURCES) out.push(...checkQuantity(c[k], `${c.id}.${k}`));
  if (c.kv_fixed_bytes_per_request) out.push(...checkQuantity(c.kv_fixed_bytes_per_request, `${c.id}.kv_fixed_bytes_per_request`));
  for (const k of ["total", "active"]) out.push(...checkQuantity(c.parameters?.[k], `${c.id}.parameters.${k}`));
  if (!pos(c.quant?.nominal_bits)) out.push(`${c.id}.quant`);
  if (typeof c.licence?.reviewed !== "boolean") out.push(`${c.id}.licence`);
  const total = c.parameters?.total?.v, weights = c.weights_bytes?.v;
  if (pos(total) && c.parameters.active?.v > total) out.push(`${c.id}: active exceeds total parameters`);
  /* Every parameter is resident, whether or not a token activates it. */
  if (pos(total) && pos(weights) && pos(c.quant?.nominal_bits) && (weights * 8) / total < c.quant.nominal_bits * 0.95) out.push(`${c.id}: weights_smaller_than_total_parameters`);
  return out;
}
export const checkHost = (h) => [...(h.machine ? [] : [`${h.id}: machine`]), ...HOST_RESOURCES.flatMap((k) => checkQuantity(h[k], `${h.id}.${k}`))];

function load(file, key, check) {
  const doc = JSON.parse(readFileSync(new URL(file, import.meta.url), "utf8"));
  const bad = doc[key].flatMap(check);
  if (new Set(doc[key].map((x) => x.id)).size !== doc[key].length) bad.push("duplicate id");
  if (bad.length) fail("usage", "invalid_sheet", bad.slice(0, 5).join("; "));
  return doc;
}
export const loadCandidates = () => load("candidates.v1.json", "candidates", checkCandidate);
export const loadHosts = () => load("hosts.v1.json", "hosts", checkHost);

/** Memory for one loaded model: all weights, one KV cache per request at full context, and runtime overhead. */
export function footprint(c, { context_tokens, requests }) {
  if (!Number.isSafeInteger(context_tokens) || context_tokens < 1 || !Number.isSafeInteger(requests) || requests < 1) fail("usage", "bad_workload");
  const bad = checkCandidate(c);
  if (bad.length) return { ok: false, reason: bad.some((b) => b.endsWith("weights_smaller_than_total_parameters")) ? "sized_from_active_parameters" : "invalid_candidate" };
  if (!pos(c.weights_bytes.v)) return { ok: false, reason: "weights_unknown" };
  /* Without the total nobody can see whether the size was worked out from the active parameters only. */
  if (!pos(c.parameters.total.v)) return { ok: false, reason: "total_parameters_unknown" };
  /* A sheet without this field says that the model has no fixed part. One that calls it unknown has a part of unknown size. */
  const fixed = c.kv_fixed_bytes_per_request === undefined ? 0 : c.kv_fixed_bytes_per_request.v;
  const kv = pos(c.kv_bytes_per_token.v) && fixed !== null ? (c.kv_bytes_per_token.v * context_tokens + fixed) * requests : null;
  const overhead = Math.ceil(RUNTIME_OVERHEAD.fixed_bytes + c.weights_bytes.v * RUNTIME_OVERHEAD.share_of_weights);
  const known = c.weights_bytes.v + overhead + (kv ?? 0);
  return { ok: true, weights_bytes: c.weights_bytes.v, kv_bytes: kv, overhead_bytes: overhead, total_bytes: kv === null ? null : known, at_least_bytes: known, state: "estimated" };
}

/**
 * Whether a candidate fits on one machine. Memory of separate machines never adds up,
 * so a list of hosts is refused.
 */
export function fit(c, host, workload) {
  if (Array.isArray(host)) return { fits: false, reason: "independent_machines_cannot_pool" };
  const f = footprint(c, workload);
  if (!f.ok) return { fits: false, reason: f.reason };
  if (!pos(host.memory_bytes.v) || !pos(host.usable_fraction.v)) return { fits: null, reason: "host_memory_unknown", footprint: f };
  const budget = Math.floor(host.memory_bytes.v * host.usable_fraction.v);
  if (f.at_least_bytes > budget) return { fits: false, reason: "over_budget", budget_bytes: budget, headroom_bytes: budget - f.at_least_bytes, footprint: f };
  if (f.total_bytes === null) return { fits: null, reason: "kv_unknown", budget_bytes: budget, footprint: f };
  if (c.max_context_tokens.v === null) return { fits: null, reason: "context_limit_unknown", budget_bytes: budget, footprint: f };
  if (workload.context_tokens > c.max_context_tokens.v) return { fits: false, reason: "context_over_model_limit", budget_bytes: budget, footprint: f };
  return { fits: true, reason: "fits", budget_bytes: budget, headroom_bytes: budget - f.total_bytes, footprint: f };
}
