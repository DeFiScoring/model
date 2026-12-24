// Workflows with random failures. Three files run them at the same time.
import test from "node:test";
import assert from "node:assert/strict";
import { evaluate } from "../../src/operations/evaluation/run.mjs";

export const randomTests = (first) => test(`50 workflows with random failures from seed ${first} keep every rule that always holds`, { timeout: 120_000 }, async () => {
  const r = await evaluate({ variants: 0, random: 50, first });
  assert.deepEqual(r.wrong, []);
  assert.deepEqual([r.workflows, r.random_mixes.kept_the_rules, r.unauthorized_effects, r.duplicate_effects, r.orphaned_effects, r.completed_without_grounds, r.audit.effects_recorded.rate, r.audit.chains_ok], [50, 50, 0, 0, 0, 0, 1, 50]);
  // The mix is worth something only if it reaches both kinds of ending.
  assert.ok(r.random_mixes.completed >= 5 && r.rollback.n >= 15, JSON.stringify(r.random_mixes));
});
