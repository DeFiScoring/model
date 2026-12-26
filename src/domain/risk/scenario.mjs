// Scenario records and sensitivity. A record holds everything needed to run a
// scenario again and get the same digest.
import { refusal } from "../replay/lib/refuse.mjs";
import { digest, deepFreeze, compare } from "../replay/lib/canonical.mjs";
import * as R from "../replay/lib/rational.mjs";
import { cascade } from "./cascade.mjs";
import { clear, iterate } from "./contagion.mjs";
import { simulatedBreach } from "./hypotheses.mjs";
import { assessStress } from "./laboratory.mjs";
import { compareStresses } from "./comparison.mjs";

const RUNNERS = Object.freeze({ "cascade/1": (i) => cascade(i), "stress/1": (i) => assessStress(i.stress, { points: i.points }), "stress-comparison/1": (i) => compareStresses(i.level), "clearing/1": (i) => clear(i), "clearing-bounds/1": (i) => iterate(i.network, i.limits), "simulated-breach/1": (i, seed) => simulatedBreach({ ...i.parameters, seed }, i.gate) });
const SEEDED = new Set(["simulated-breach/1"]);
const HEX = /^[0-9a-f]{64}$/;

export function runScenario({ id, method, evidence, seed = null, assumptions, input }) {
  if (!Object.hasOwn(RUNNERS, method)) throw refusal(RangeError, "unknown_method", method);
  if (typeof id !== "string" || !id || !Array.isArray(evidence) || !evidence.length || evidence.some((e) => !HEX.test(e.digest) || !Number.isSafeInteger(e.revision))) throw new TypeError("versioned_evidence_required");
  if (new Set(evidence.map((e) => e.digest)).size !== evidence.length) throw new TypeError("evidence_listed_twice");
  if (!Array.isArray(assumptions) || !assumptions.length || assumptions.some((a) => typeof a !== "string" || !a)) throw new TypeError("assumptions_required");
  if (SEEDED.has(method) ? !Number.isSafeInteger(seed) : seed !== null) throw new TypeError(SEEDED.has(method) ? "seed_required" : "method_uses_no_seed");
  const spec = { id, method, evidence, seed, assumptions, input }, result = RUNNERS[method](input, seed);
  return deepFreeze({ schema: "dsi-scenario-record/1", spec: structuredClone(spec), spec_digest: digest(spec), result, result_digest: digest(result) });
}
/** Run a stored record again. Reproduced means that both digests match. */
export function reproduce(record) { const r = runScenario(record.spec); return { reproduced: r.spec_digest === record.spec_digest && r.result_digest === record.result_digest && digest(record.result) === record.result_digest, spec_digest: r.spec_digest, result_digest: r.result_digest }; }

/**
 * One-at-a-time and corner sensitivity of an exact metric.
 * ranges: { name: [low, base, high] } decimal strings; metric(values) -> decimal string or null.
 */
export function sensitivity(metric, ranges) {
  const names = Object.keys(ranges).sort(compare); if (!names.length || names.length > 10) throw new RangeError("one_to_ten_parameters");
  for (const n of names) { const [a, b, c] = ranges[n].map(R.parse); if (R.lt(b, a) || R.lt(c, b)) throw refusal(RangeError, "range_not_ordered", n); }
  const at = (over) => metric({ ...Object.fromEntries(names.map((n) => [n, ranges[n][1]])), ...over }), base = at({});
  const single = names.map((n) => { const low = at({ [n]: ranges[n][0] }), high = at({ [n]: ranges[n][2] }); return { parameter: n, at_low: low, at_high: high, swing: low === null || high === null ? null : R.toString(R.absr(R.sub(R.parse(high), R.parse(low)))) }; })
    .sort((a, b) => (a.swing === null ? -1 : b.swing === null ? 1 : R.cmp(R.parse(b.swing), R.parse(a.swing))) || compare(a.parameter, b.parameter));
  const corners = Array.from({ length: 2 ** names.length }, (_, m) => at(Object.fromEntries(names.map((n, i) => [n, ranges[n][(m >> i) & 1 ? 2 : 0]])))), known = corners.filter((c) => c !== null).map(R.parse);
  return deepFreeze({ base, single, corners: { evaluated: corners.length, undefined: corners.length - known.length, lowest: known.length ? R.toString(known.reduce(R.min)) : null, highest: known.length ? R.toString(known.reduce(R.max)) : null }, caution: "Corners bound the metric only where it is monotone in every parameter." });
}
