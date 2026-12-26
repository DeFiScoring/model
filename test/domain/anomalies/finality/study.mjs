// Compares settings of the finality rule on the development scenarios.
//   node test/domain/anomalies/finality/study.mjs [--seeds 6] [--config finality_missed=2] [--checkout DIR]
// --checkout runs the classifier of another checkout, so an older rule can be
// measured on the same tapes. Prints JSON.
import { join, resolve } from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";
import { parseArgs } from "node:util";
import { digest } from "../../../../src/lib/canonical.mjs";
import { score } from "../../../../src/domain/anomalies/evaluate.mjs";
import { KINDS, RHYTHMS, finalityScenario } from "./families.mjs";

const { values: a } = parseArgs({ options: { seeds: { type: "string", default: "6" }, config: { type: "string", multiple: true, default: [] }, checkout: { type: "string", default: fileURLToPath(new URL("../../../../", import.meta.url)) } } });
const { runScenario } = await import(pathToFileURL(join(resolve(a.checkout), "src/domain/anomalies/evaluate.mjs")).href), config = Object.fromEntries(a.config.map((c) => c.split("=")).map(([k, v]) => [k, Number(v)])), families = {}, outputs = [];
const total = { incidents: 0, found: 0, incident_ticks: 0, right_ticks: 0, abstained_in_incidents: 0, quiet_ticks: 0, false_alarm_ticks: 0, abstained_in_quiet: 0 };
for (const rhythm of Object.keys(RHYTHMS)) for (const kind of KINDS) {
  const f = { incidents: 0, found: 0, delay_ticks: [], incident_ticks: 0, right_ticks: 0, abstained_in_incidents: 0, quiet_ticks: 0, false_alarm_ticks: 0, abstained_in_quiet: 0 };
  for (let k = 0; k < Number(a.seeds); k++) {
    const x = finalityScenario({ rhythm, kind, seed: `finality-${k}` }), r = runScenario(x, config), s = score(x, r); outputs.push(r.digest);
    for (const l of s.labels) { f.incidents++; f.incident_ticks += l.ticks; f.right_ticks += l.right; f.abstained_in_incidents += l.abstained; if (l.detected) { f.found++; f.delay_ticks.push(l.latency_ticks); } }
    f.quiet_ticks += s.quiet.ticks; f.false_alarm_ticks += s.quiet.alarmed; f.abstained_in_quiet += s.quiet.abstained;
  }
  f.delay_ticks.sort((p, q) => p - q); for (const n of Object.keys(total)) total[n] += f[n];
  families[`${rhythm}.${kind}`] = { ...f, delay_ticks: f.delay_ticks.length ? { median: f.delay_ticks[(f.delay_ticks.length - 1) >> 1], max: f.delay_ticks.at(-1) } : null };
}
process.stdout.write(`${JSON.stringify({ schema: "dsi.finality-study/1", config, seeds: Number(a.seeds), output_digest: digest(outputs), total, families }, null, 1)}\n`);
