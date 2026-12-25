// Time to reproduce a seeded failure and to repair it: node test/engineering/measure.mjs [EXTRA_MODULES] [RUNS]
import assert from "node:assert/strict";
import { diagnose, repair } from "../../src/engineering/repair.mjs";
import { print, timed, withFixtures } from "../support/measure.mjs";
import { BROKEN, seeded } from "./fixture.mjs";

// Each extra module has a test, and each test reaches the defective module. So a larger size means more affected tests.
const extra = (n) => Object.fromEntries(Array.from({ length: n }, (_, i) => i).flatMap((i) => [
  [`src/extra${i}.mjs`, `import { buildNarrative } from "./narrative.mjs";\nexport const text${i} = (s) => buildNarrative({ model: "m" }, s).text;\n`],
  [`test/extra${i}.test.mjs`, `import test from "node:test";\nimport assert from "node:assert/strict";\nimport { text${i} } from "../src/extra${i}.mjs";\ntest("text ${i}", () => assert.equal(text${i}("a"), "a."));\n`],
]));
const sample = (n) => withFixtures(async (t) => {
  const { args } = seeded(t, BROKEN, extra(n));
  const reproduce = await timed(() => diagnose(args));
  assert.equal(reproduce.value.classification.kind, "code");
  const whole = await timed(() => repair(args));
  assert.equal(whole.value.status, "verified");
  return { reproduce: reproduce.ms, "reproduce and repair": whole.ms };
});
await print({ name: "failing test to verified patch", unit: "extra modules with a test", size: 10, runs: 3, sample });
