import test from "node:test";
import assert from "node:assert/strict";
import { challenge, truth } from "../../../evaluation/runner/patch-challenge.mjs";
import { CASES } from "../../../evaluation/runner/eval-answers/patch-challenge.mjs";

test("every challenge is what it says: the wrong patches are wrong and the right ones are right", async () => {
  const rows = []; for (let i = 0; i < CASES.length; i += 4) rows.push(...await Promise.all(CASES.slice(i, i + 4).map(truth)));
  assert.equal(rows.length, 24);
  for (const r of rows) assert.equal(r.right, r.kind === "correct", `${r.family}: ${r.name}`);
  assert.ok(rows.some((r) => !r.right && !r.hidden_test_shows_defect), "some defects escape the fixture's own hidden test");
});
// What the gate does today is reported, not required: a better gate must not break this test.
test("the report counts both kinds of error and keeps every case", async () => {
  const pick = [CASES.find((c) => c[0].startsWith("answer") && c[1] === "ci_failure"), CASES.find((c) => c[0].startsWith("correct") && c[1] === "queue_job")], r = await challenge(pick);
  assert.deepEqual([r.cases, r.wrong, r.right, r.errors, r.rows.length], [2, 1, 1, 0, 2]); assert.equal(r.wrong_accepted, r.rows[0].accepted ? 1 : 0); assert.equal(r.right_refused, r.rows[1].accepted ? 0 : 1);
});
