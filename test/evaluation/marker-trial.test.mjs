import test from "node:test";
import assert from "node:assert/strict";
import { KINDS, markerTrial } from "../../evaluation/protocol/marker-trial.mjs";

const r = await markerTrial();
test("every reader is exercised, and the index, search and planning show no named evaluation file", () => {
  assert.equal(r.places, KINDS.length); assert.deepEqual(Object.keys(r.readers).sort(), ["assistant-evidence", "code-index", "code-index-cache", "engineering-memory", "planning-facts", "planning-facts-without-index", "repair-writer", "repository-search", "research-release"]);
  for (const reader of ["code-index", "code-index-cache", "repository-search", "planning-facts", "planning-facts-without-index"]) { assert.ok(!r.leaks_by_name.includes(reader), reader); assert.ok(r.readers[reader].includes("renamed:copy"), `${reader} did read the repository`); }
});
// Readers owned by other issues are reported, not required: closing a leak must not break this test.
test("known leaks are only the ones on record", () => {
  const known = ["assistant-evidence", "engineering-memory", "repair-writer", "research-release"]; for (const x of r.leaks_by_name) assert.ok(known.includes(x), `new leak: ${x}`);
});
test("no path rule sees a renamed copy; the content scan needs a canary to see a paraphrase", () => {
  for (const [kind, codes] of Object.entries(r.content_scan)) assert.equal(codes.length > 0, kind !== "renamed:paraphrase", kind);
  assert.deepEqual(r.hidden_from_every_rule, ["renamed:paraphrase"]); assert.doesNotMatch(JSON.stringify(r), /marker[a-z]{8}|canary-7c/);
});
