// Scores one method on one set and prints JSON.
//   node test/domain/anomalies/score.mjs --set evaluation --method mad
// Sets: dev, evaluation (first frozen set), confirmation (second), third and fourth.
// Methods: mad, iqr, std, ewma, fixed (spread estimators of the same classifier) and simple (one main feed, fixed limits).
import { parseArgs } from "node:util";
import { digest } from "../../../src/lib/canonical.mjs";
import { fixedThreshold, leadTime, runScenario, score, summarize } from "../../../src/domain/anomalies/evaluate.mjs";
import { FAMILIES, scenario } from "../../../src/domain/anomalies/synthetic.mjs";

const { values: a } = parseArgs({ options: { set: { type: "string", default: "dev" }, method: { type: "string", default: "mad" }, misses: { type: "boolean", default: false } } });
const load = async (name) => { const m = await import(`./evaluation/${name}.mjs`); return { CASES: m[`${name.toUpperCase()}_CASES`], evaluationScenario: m[`${name}Scenario`] }; };
const { CASES, evaluationScenario } = a.set === "evaluation" ? await import("./evaluation/families.mjs") : ["confirmation", "third", "fourth"].includes(a.set) ? await load(a.set) : { CASES: Object.keys(FAMILIES).flatMap((family) => ["dev-1", "dev-2", "dev-3", "dev-4", "dev-5"].map((seed) => ({ family, seed }))), evaluationScenario: (c) => scenario({ ...c, start: "2026-01-10T00:00:00Z" }) };
const scores = [], simple = [], outputs = [];
for (const c of CASES) {
  const x = evaluationScenario(c), run = a.method === "simple" ? fixedThreshold(x) : runScenario(x, { estimator: a.method });
  scores.push(score(x, run)); simple.push(a.method === "simple" ? scores.at(-1) : score(x, fixedThreshold(x))); outputs.push(run.digest);
}
const out = { schema: "dsi.anomaly-evaluation/1", set: a.set, method: a.method, output_digest: digest(outputs), ...summarize(scores), lead_over_simple: a.method === "simple" ? null : leadTime(scores, simple) };
if (a.misses) out.misses = { labels: scores.flatMap((s) => s.labels).filter((l) => !l.detected || l.wrong || (l.corrected_ticks && l.corrected_ticks.right < l.corrected_ticks.n)), alarms: scores.flatMap((s) => s.alarms).filter((x) => !x.right) };
process.stdout.write(`${JSON.stringify(out, null, 1)}\n`);
