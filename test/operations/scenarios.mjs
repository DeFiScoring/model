// One test per scripted workflow. Two files run the two variants at the same time.
import test from "node:test";
import assert from "node:assert/strict";
import { runScenario } from "../../src/operations/evaluation/run.mjs";
import { SCENARIOS } from "../../src/operations/evaluation/scenarios.mjs";

export function scenarioTests(variant) {
  for (const s of SCENARIOS) test(`${s.group}: ${s.id}, variant ${variant}`, async () => {
    const r = await runScenario(s, variant);
    assert.deepEqual({ path: r.path, end: r.state, ...(r.incomplete ? { incomplete: r.incomplete } : {}) }, s.expect);
    assert.equal(r.right, true, JSON.stringify([r.denied, r.untrue]));
    assert.deepEqual([r.audit.unauthorized, r.audit.duplicates, r.audit.orphans, r.audit.chain_ok, r.untrue], [[], [], [], true, []]);
    if (!r.adopted) assert.deepEqual(r.audit.unrecorded, []);
  });
}
