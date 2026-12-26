import { readFileSync } from "node:fs";
import { parseArgs } from "node:util";
import { pretty } from "../lib/canonical.mjs";
import { EXIT, fail } from "../lib/errors.mjs";
import { analyze, gate } from "./ci.mjs";
import { ConnectedWorld } from "./evaluation/connected.mjs";
import { evaluate, regressions } from "./evaluation/run.mjs";
import { World } from "./evaluation/world.mjs";
import { PRECONDITIONS, STATES, TRANSITIONS } from "./states.mjs";

export const name = "operations";
export const summary = "Simulated engineering lifecycle: dsi operations <states|evaluate|ci>. It reaches no real service";

const integer = (v, code, max) => { const n = Number(v); if (!/^\d{1,6}$/.test(v) || n > max) fail("usage", code); return n; };
function json(file) { try { return JSON.parse(readFileSync(file, "utf8")); } catch { return fail("usage", "unreadable_json"); } }

export async function run([what, ...argv], io) {
  if (what === "states") {
    parseArgs({ args: argv, options: {} });
    io.out(pretty({ states: STATES, transitions: TRANSITIONS, preconditions: Object.keys(PRECONDITIONS) }));
    return EXIT.ok;
  }
  if (what === "evaluate") {
    const { values: o } = parseArgs({ args: argv, options: { previous: { type: "string" }, authority: { type: "string", default: "mock" }, variants: { type: "string", default: "2" }, random: { type: "string", default: "100" }, first: { type: "string", default: "0" }, baseline: { type: "string", default: "20" } } });
    if (!["mock", "test"].includes(o.authority)) fail("usage", "expected_mock_or_test");
    const before = o.previous ? json(o.previous) : null;
    const report = await evaluate({ WorldType: o.authority === "test" ? ConnectedWorld : World, variants: integer(o.variants, "invalid_variants", 100), random: integer(o.random, "invalid_random", 100_000), first: integer(o.first, "invalid_first", 999_999), baseline: integer(o.baseline, "invalid_baseline", 1000) });
    const compared = o.previous ? regressions(report, before) : null;
    io.out(pretty(compared ? { ...report, compared } : report));
    const good = (!compared || (compared.comparable && !compared.worse.length)) && report.workflows > 0 && !report.wrong.length && !report.unauthorized_effects && !report.duplicate_effects && !report.orphaned_effects && !report.completed_without_grounds && report.audit.effects_recorded.n === report.audit.effects_recorded.of;
    return good ? EXIT.ok : EXIT.failed;
  }
  if (what === "ci") {
    // Reads a recorded verdict and logs. It prints no log text.
    const { values: o } = parseArgs({ args: argv, options: { input: { type: "string" } } });
    const f = json(o.input ?? fail("usage", "input_required"));
    if (!/^[0-9a-f]{40}$/.test(f?.head ?? "") || !Array.isArray(f.required) || !Array.isArray(f.logs ?? [])) fail("usage", "invalid_input");
    const g = gate(f.ci, { head: f.head, required: f.required });
    io.out(pretty({ gate: g, analysis: g.accepted ? null : analyze({ ci: f.ci, gate: g, logs: f.logs ?? [], tree: f.tree ?? [], waited: f.waited === true }) }));
    return g.accepted ? EXIT.ok : EXIT.failed;
  }
  return fail("usage", "expected_states_evaluate_or_ci");
}
