import test from "node:test";
import assert from "node:assert/strict";
import { main } from "../../src/cli/dsi.mjs";
import { evaluate, randomScenario, runScenario } from "../../src/operations/evaluation/run.mjs";
import { SCENARIOS } from "../../src/operations/evaluation/scenarios.mjs";

test("random mixes and the baseline are counted apart from the scripted workflows", async () => {
  const r = await evaluate({ variants: 0, random: 2, baseline: 2 });
  assert.deepEqual([r.workflows, r.as_expected.of, r.completed_when_expected.of, r.random_mixes.workflows, r.baseline.workflows, r.baseline.retries, r.baseline.completed], [2, 0, 0, 2, 2, 0, 2]);
});

test("the same seed gives the same history, hash for hash", async () => {
  for (const s of [SCENARIOS.find((x) => x.id === "comment-unknown"), randomScenario(5)]) { const [a, b] = [await runScenario(s, 1), await runScenario(s, 1)]; assert.equal(a.head, b.head); }
});

test("the oracle rejects a completion without grounds", async () => {
  const s = SCENARIOS.find((x) => x.id === "clean");
  await runScenario(s, 0, { keep: ({ world: w, view: v }) => {
    assert.deepEqual(w.untrue(v), []);
    const without = (f) => { const all = w.signed; w.signed = all.filter((x) => !f(x)); const r = w.untrue(v); w.signed = all; return r; };
    assert.deepEqual(without((x) => x.by === "reviewer.ada"), ["no_valid_code_review"]); assert.deepEqual(without((x) => x.by === "reviewer.cyn"), ["no_valid_security_review"]); assert.deepEqual(without((x) => x.by === "owner.ola"), ["no_human_approval"]);
    w.shown.set(`${v.head} Check`, "skipped"); assert.deepEqual(w.untrue(v), ["ci_Check"]);
    w.github.world.move("main", "0".repeat(40)); assert.ok(w.untrue(v).includes("base_moved"));
  } });
});

test("the command line", async () => {
  const run = async (...argv) => { let out = "", err = ""; const code = await main(["operations", ...argv], { out: (s) => { out += s; }, err: (s) => { err += s; } }); return { code, out, err }; };
  const s = await run("states"); assert.equal(s.code, 0); assert.equal(Object.keys(JSON.parse(s.out).states).length, 22);
  const e = await run("evaluate", "--variants", "0", "--random", "2"); assert.equal(e.code, 0); assert.equal(JSON.parse(e.out).workflows, 2);
  assert.equal((await run("evaluate", "--variants", "0", "--random", "0")).code, 1, "no workflow is not a pass");
  for (const bad of [[], ["merge"], ["evaluate", "--variants", "-1"], ["evaluate", "--force"], ["ci"], ["ci", "--input", "/nonexistent"]]) assert.equal((await run(...bad)).code, 2, bad.join(" "));
});
