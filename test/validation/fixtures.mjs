// An invented scoring model and invented observations. Not a DeFi Scoring model.
import { digest, sha256Hex } from "../../src/validation/kernel/canonical.mjs";
import { buildManifest } from "../../src/validation/replay.mjs";

export const MODEL = Object.freeze({
  id: "synthetic-credit@1.0.0", scale: { min: "300", max: "850" }, rounding: "half_up",
  pillars: [
    { id: "collateral", field: "health_factor", weight: "0.6", steps: [{ op: "lt", at: "1", value: "0" }, { op: "lt", at: "1.5", value: "45" }], otherwise: "95", on_gap: { action: "withhold" } },
    { id: "size", field: "value_usd", weight: "0.4", steps: [{ op: "gte", at: "10000", value: "90" }, { op: "gte", at: "250", value: "55" }], otherwise: "15", on_gap: { action: "neutral", value: "50" } },
  ],
  adjustments: [{ id: "very_safe", field: "health_factor", op: "gt", at: "2", delta: "50", on_gap: "skip" }, { id: "concentrated", field: "top_share", op: "gt", at: "0.8", delta: "-40", on_gap: "skip" }],
  bands: [{ key: "A", floor: "735" }, { key: "B", floor: "647" }, { key: "C", floor: "300" }],
});
export const CODE = "synthetic source text of the scoring function";
export const UNITS = { health_factor: "0.0001", value_usd: "0.01", top_share: "0.001" };
export const FIELDS = { health_factor: { unit: "ratio", max_age_s: 86400 }, value_usd: { unit: "USD" }, top_share: { unit: "ratio" } };
export const METRICS = { score: { kind: "score" }, grade: { kind: "grade" }, state: { kind: "state" }, coverage: { kind: "ratio", unit: "ratio", abs: "0", rel: "0" } };

/** A second calculation in integers, written without the table engine. */
export function reference(_m, { inputs }) {
  const dec = (s, places) => { const r = /^(\d+)\/(\d+)$/.exec(String(s)); if (r) { const n = BigInt(r[1]) * 10n ** BigInt(places); if (n % BigInt(r[2])) throw new Error("precision"); return n / BigInt(r[2]); } const [w, f = ""] = String(s).split("."); if (f.length > places) throw new Error("precision"); return BigInt(w + f.padEnd(places, "0")); };
  const id = "synthetic-credit@1.0.0";
  if (inputs.health_factor === undefined) return { model: id, state: "withheld", score: null, grade: null, coverage: inputs.value_usd === undefined ? "0" : "2/5" };
  const hf = dec(inputs.health_factor, 6), usd = inputs.value_usd === undefined ? null : dec(inputs.value_usd, 2), top = inputs.top_share === undefined ? null : dec(inputs.top_share, 6);
  const a = hf < 1_000_000n ? 0n : hf < 1_500_000n ? 45n : 95n, b = usd === null ? 50n : usd >= 1_000_000n ? 90n : usd >= 25_000n ? 55n : 15n;
  // 300 + (6a + 4b)/1000 * 550, rounded half up on integers.
  let s = (300_000n + (6n * a + 4n * b) * 550n + 500n) / 1000n;
  if (hf > 2_000_000n) s += 50n;
  if (top !== null && top > 800_000n) s -= 40n;
  s = s < 300n ? 300n : s > 850n ? 850n : s;
  return { model: id, state: "rated", score: String(s), grade: s >= 735n ? "A" : s >= 647n ? "B" : "C", coverage: usd === null ? "3/5" : "1" };
}

let n = 0;
export const obs = (entity, field, value, over = {}) => ({ id: `o${++n}`, entity, field, value, unit: FIELDS[field].unit, as_of: "2026-03-01T00:00:00Z", known_at: "2026-03-01T00:05:00Z", source: "synthetic", revision: 0, ...over });
export const COHORT = { members: [
  { entity: "alpha", eligible_from: "2025-01-01T00:00:00Z", listing_known_at: "2025-01-01T00:00:00Z", delisted_at: null, delisting_known_at: null }, { entity: "beta", eligible_from: "2025-01-01T00:00:00Z", listing_known_at: "2025-01-01T00:00:00Z", delisted_at: "2026-03-10T00:00:00Z", delisting_known_at: "2026-03-10T00:00:00Z" },
  { entity: "gone", eligible_from: "2025-01-01T00:00:00Z", listing_known_at: "2025-01-01T00:00:00Z", delisted_at: "2026-02-01T00:00:00Z", delisting_known_at: "2026-02-01T00:00:00Z" }, { entity: "later", eligible_from: "2026-04-01T00:00:00Z", listing_known_at: "2026-04-01T00:00:00Z", delisted_at: null, delisting_known_at: null },
] };
export function setup({ observations, manifest = {} } = {}) {
  observations ??= [obs("alpha", "health_factor", "2.1"), obs("alpha", "value_usd", "12000.50"), obs("alpha", "top_share", "0.8"), obs("beta", "health_factor", "1.2"), obs("beta", "value_usd", "249.99")];
  const artifacts = { code: CODE, model: structuredClone(MODEL), observations, cohort: structuredClone(COHORT) };
  const m = buildManifest({ model: { id: MODEL.id, code_digest: sha256Hex(CODE), params_digest: digest(artifacts.model), effective_from: "2026-01-01T00:00:00Z", effective_to: null }, artifacts: { observations: digest(observations), cohort: digest(artifacts.cohort) }, cohort_rule: "listed at the cutoff", as_of: "2026-03-01T12:00:00Z", known_by: "2026-03-01T12:00:00Z", fields: FIELDS, metrics: METRICS, rounding: "half_up", overrides: [], assumptions: ["synthetic data"], ...manifest });
  return { manifest: m, artifacts };
}
