// Scenario records. A record holds everything needed to run a
// scenario again and get the same digest.
import { refusal } from "../replay/lib/refuse.mjs";
import { digest, deepFreeze } from "../replay/lib/canonical.mjs";
import { cascade } from "./cascade.mjs";
import { clear, iterate } from "./contagion.mjs";
import { simulatedBreach } from "./hypotheses.mjs";
import { assessStress } from "./laboratory.mjs";
import { compareStresses } from "./comparison.mjs";

export { sensitivity } from "./sensitivity.mjs";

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
