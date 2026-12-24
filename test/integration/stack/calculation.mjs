// Proposal for the gap between domain research (#22 to #24) and validation (#25): a replay for calculations that have
// no score. `src/validation/replay.mjs` needs score, grade and state for each entity, which is right for a scoring model
// and wrong for a clearing payment or a health factor. Nothing here makes a score up to fit. A result that has one is refused.
//
// This is not a shared contract yet. The owner of #25 decides whether to adopt it.
import { utcMillis } from "../../../src/contracts/index.mjs";
import { compare, digest } from "../../../src/lib/canonical.mjs";

export const CALCULATION_SCHEMA = "dsi.calculation-replay/1";
const KEYS = ["schema", "id", "method", "evidence_class", "as_of", "evidence", "inputs_digest", "metrics", "assumptions"];
const CLASSES = ["deterministic_calculation", "statistical_estimate", "simulation"];
const HEX = /^[0-9a-f]{64}$/;
const REASON = /^[a-z][a-z0-9_]{0,79}$/;
// Words that would make a calculation look like a product verdict. The boundary of the programme keeps those out.
const VERDICT = /(?:^|_)(?:score|grade|rating|pd|probability_of_default|recommendation)(?:_|$)/i;
/** Forbidden names at any depth, so a verdict cannot travel inside another field. */
const verdicts = (v) => (v && typeof v === "object" ? Object.entries(v).flatMap(([k, x]) => [...(!Array.isArray(v) && VERDICT.test(k) ? [k] : []), ...verdicts(x)]) : []);
const parts = (v) => { const m = /^(-?\d+)(?:\.(\d+)|\/([1-9]\d*))?$/.exec(typeof v === "string" ? v : ""); return m && (m[2] === undefined ? [BigInt(m[1]), BigInt(m[3] ?? 1)] : [BigInt(m[1] + m[2]), 10n ** BigInt(m[2].length)]); };
/** Decimal or fraction strings, compared exactly. A JavaScript number is refused, because its value depends on rounding. */
const same = (a, b) => { const [x, y] = [parts(a), parts(b)]; return x && y ? x[0] * y[1] === y[0] * x[1] : null; };

export const inputsDigest = (inputs) => digest(inputs);
export function manifestProblems(m) {
  const out = [];
  if (!m || typeof m !== "object" || digest(Object.keys(m).sort(compare)) !== digest([...KEYS].sort(compare)) || m.schema !== CALCULATION_SCHEMA) return ["manifest_shape"];
  if (!m.id || !m.method) out.push("method_not_named");
  if (!CLASSES.includes(m.evidence_class)) out.push("evidence_class");
  if (!Number.isFinite(utcMillis(m.as_of))) out.push("as_of");
  if (!Array.isArray(m.evidence) || !m.evidence.length || !m.evidence.every((e) => HEX.test(e))) out.push("evidence_not_pinned");
  if (!HEX.test(m.inputs_digest)) out.push("inputs_not_pinned");
  if (!Array.isArray(m.assumptions) || !m.assumptions.length) out.push("assumptions_undeclared");
  if (!Object.keys(m.metrics ?? {}).length) out.push("no_metrics");
  for (const [k, r] of Object.entries(m.metrics ?? {})) {
    if (VERDICT.test(k)) out.push(`verdict_not_allowed:${k}`);
    if (typeof r?.unit !== "string" || !r.unit) out.push(`unit_undeclared:${k}`);
  }
  return out.sort(compare);
}

/** A result is { state: "calculated", values } or { state: "abstained", reason }. */
function resultProblem(r, metrics) {
  const [bad] = verdicts(r);
  if (bad) return `verdict_not_allowed:${bad}`;
  if (r?.state === "abstained") return REASON.test(r.reason ?? "") && !("values" in r) ? null : "abstention_without_reason";
  if (r?.state !== "calculated") return "state";
  if (digest(Object.keys(r.values ?? {}).sort(compare)) !== digest(Object.keys(metrics).sort(compare))) return "metrics_differ_from_manifest";
  return Object.values(r.values).every((v) => parts(v)) ? null : "value_not_exact";
}

/**
 * Runs a calculation twice and compares it with a separate one, case by case. An abstention has to match too: agreeing
 * on when nothing can be said is part of the result.
 * @param inputs { case: input }
 * @param run, reference (input) → result. They must be different functions; whether they are independent work is for a reviewer.
 */
export function replayCalculation(manifest, inputs, { run, reference }) {
  const done = (blocked, rest = {}) => { const body = { schema: "dsi.calculation-report/1", manifest_digest: digest(manifest ?? null), status: blocked.length ? "blocked" : "reproduced", blocked: [...blocked].sort(compare), claims: { score: "none", qualification: "none" }, ...rest }; return { ...body, digest: digest(body) }; };
  const bad = manifestProblems(manifest);
  if (bad.length) return done(bad);
  if (inputsDigest(inputs) !== manifest.inputs_digest) return done(["inputs_changed"]);
  if (typeof run !== "function" || typeof reference !== "function" || run === reference) return done(["reference_not_separate"]);
  const cases = Object.keys(inputs).sort(compare);
  if (!cases.length) return done(["no_cases"]);
  const blocked = [];
  const results = {};
  for (const c of cases) {
    const a = run(structuredClone(inputs[c]));
    const e = reference(structuredClone(inputs[c]));
    const why = resultProblem(a, manifest.metrics) ?? (resultProblem(e, manifest.metrics) && "reference_invalid");
    if (why) { blocked.push(`result_invalid:${c}:${why}`); continue; }
    results[c] = a;
    if (digest(run(structuredClone(inputs[c]))) !== digest(a)) blocked.push(`not_deterministic:${c}`);
    if (a.state !== e.state) blocked.push(`mismatch:${c}:state`);
    else if (a.state === "abstained") { if (a.reason !== e.reason) blocked.push(`mismatch:${c}:reason`); } else for (const k of Object.keys(manifest.metrics).sort(compare)) if (!same(a.values[k], e.values[k])) blocked.push(`mismatch:${c}:${k}`);
  }
  return done(blocked, { cases: cases.length, abstained: Object.values(results).filter((r) => r.state === "abstained").length, results });
}
