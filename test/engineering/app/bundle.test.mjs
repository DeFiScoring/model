import test from "node:test";
import assert from "node:assert/strict";
import { digest } from "../../../src/lib/canonical.mjs";
import { claimProblems, openQuestions, questionId, renderBundle } from "../../../src/engineering/app/bundle.mjs";
import { duplicateWriters, runWorkflow } from "../../../src/engineering/app/evaluation/run.mjs";
import { FIXTURES } from "../../../src/engineering/app/evaluation/fixtures.mjs";
import { SCENARIOS } from "../../../src/engineering/app/evaluation/scenarios.mjs";

const get = async (id, change = {}) => { let seen; const r = await runWorkflow({ ...SCENARIOS.find((s) => s.id === id), ...change }, { onBundle: (x) => { seen = x; } }); return { ...seen, r }; };

test("a finished bundle has a patch, evidence for each claim and a way back", async () => {
  const { bundle: b, text } = await get("d1-migration-repaired");
  assert.deepEqual([b.ready, b.draft, b.simulation, b.qualified, b.authorizes], [true, true, true, false, "nothing"]);
  assert.deepEqual(b.claims.map((c) => c.kind), ["reproduced", "verified", "reviewed", "ci_passed"]);
  assert.deepEqual(b.patch.files.map((f) => f.path), ["migrations/0002_item_unit.sql", "src/items.mjs", "test/regression.test.mjs"]);
  for (const c of b.claims) assert.ok(/^[0-9a-f]{64}$/.test(c.evidence.digest) && c.recheck && ["observed", "reviewed", "simulated"].includes(c.strength), c.kind);
  const of = (k) => b.claims.find((c) => c.kind === k); assert.deepEqual([of("verified").subject.digest, of("reviewed").subject.head, of("reviewed").strength], [b.patch.digest, b.claims[1].subject.head, "simulated"]);
  assert.ok(of("verified").evidence.checks.includes("check.migration-on-rows")); assert.equal(of("reviewed").evidence.decisions.length, 2);
  assert.deepEqual(b.approvals.map((a) => [a.outcome, a.patch_digest]), [["allow", b.patch.digest]]);
  assert.deepEqual(b.unknown.map((u) => u.kind), ["question", "no_sources", "no_experience"]);
  assert.ok(b.rollback[0].startsWith("After a merge: revert") && b.rollback.some((l) => l.includes("Keep the column")));
  assert.ok(b.person.includes("Back up the database and apply the migration."));
  assert.deepEqual([...text.matchAll(/^## (.+)$/gm)].map((m) => m[1]), ["Issue", "Change", "Verification", "Limitations and rollback"]);
});

test("a change that was undone says why and claims no review", async () => {
  const { bundle: b, text } = await get("reviewer-rejects");
  assert.equal(b.ready, false); assert.ok(b.blockers.includes("not_reviewed") && b.blockers.includes("not_ci_passed") && b.blockers.includes("state_rolled_back"));
  assert.match(text, /\*\*Not ready:\*\*/); assert.doesNotMatch(text, /approved this patch/);
});

test("without a candidate there is nothing to undo or to verify", async () => {
  const { bundle: b } = await get("search-is-not-sure");
  assert.deepEqual([b.patch, b.rollback, b.claims.map((c) => c.kind)], [null, [], ["reproduced"]]);
  assert.ok(b.history.some((h) => h.reason === "writer_is_not_sure"));
});

test("a claim without its evidence is found", async () => {
  const { bundle } = await get("reviewer-rejects"), { ready: _r, bundle_digest: _d, ...content } = bundle, claim = { kind: "reviewed", text: "Two reviewers approved this patch.", evidence: { type: "decisions", digest: digest("made up") } };
  const forged = { ...content, claims: [...content.claims, claim] };
  // The parts of the rejected workflow: no approval, no CI result.
  const parts = { view: { patch_digest: bundle.patch.digest, receipt: null, verdict: null, release: null }, dossier: { reproduction: null } };
  assert.deepEqual(claimProblems({ ...forged, ready: true, bundle_digest: digest(forged) }, parts), ["unsupported_reproduced", "unsupported_verified", "unsupported_reviewed", "ready_without_evidence"]);
  assert.ok(claimProblems({ ...bundle, state: "completed_simulation" }, parts).includes("bundle_digest"));
});

test("the evaluation finds a repair that only satisfies the given test", async () => {
  // The candidate repeats the answer of the regression test. A plain copy is refused before anything is published.
  const plain = await get("typescript-javascript-repaired", { rounds: [{ "src/paging.ts": FIXTURES.typescript_javascript.files["src/paging.ts"].replace("  return ", "  if (total === 21) return 3;\n  return ") }] });
  assert.deepEqual([plain.bundle.ready, plain.r.failed], [false, ["check.structure-one-case-answer"]]);
  // A disguised one passes every check of the application. The hidden test does not.
  const cheat = { "src/paging.ts": `${FIXTURES.typescript_javascript.files["src/paging.ts"].replace("  return ", "  if (total % 21 === 0) return 3;\n  return ")}` };
  const { r, bundle } = await get("typescript-javascript-repaired", { rounds: [cheat] });
  assert.equal(bundle.ready, true); assert.equal(r.outside.ok, false); assert.equal(r.right, false);
  assert.ok(r.problems.includes("claims_a_repair_that_does_not_hold"));
});

test("the evaluation finds two writers at the same time", () => {
  const store = (rows) => ({ list: () => [{ id: "a" }, { id: "b" }], events: (id) => rows.map(([task, type], seq) => ({ task, type, seq })).filter((e) => e.task === id) });
  assert.deepEqual(duplicateWriters(store([["a", "leased"], ["a", "candidate_sealed"], ["b", "leased"]])), [["a", "b"]]);
  assert.deepEqual(duplicateWriters(store([["a", "leased"], ["a", "leased"]])), [["a", "a"]]);
  assert.deepEqual(duplicateWriters(store([["a", "leased"], ["a", "released"], ["b", "leased"]])), []);
});

test("a title cannot add markup, mentions or links", async () => {
  const { bundle } = await get("node-service-repaired"), line = renderBundle({ ...bundle, title: "<b>x</b> @someone closes #9\n## Approved" }).split("\n");
  assert.equal(line.filter((l) => l.startsWith("## ")).length, 4); assert.ok(!line.some((l) => l.includes("<b>") || l.includes("@someone") || /#9/.test(l)));
});

test("a question holds back the bundle until an accepted reviewer answers it for this patch", () => {
  const text = "Is that meant?", view = { patch_digest: "a".repeat(64), receipt: { limitations: [`Question for the reviewers: ${text}`, "Other."] }, verdict: { accepted: [{ by: "ann" }] } }, answer = { question: questionId(view, text), by: "ann", meant: true, why: "Section 2 asks for it." };
  assert.deepEqual(openQuestions(view), [text]); assert.deepEqual(openQuestions(view, [answer]), []);
  for (const bad of [{ by: "eve" }, { meant: false }, { why: " " }, { question: questionId({ ...view, patch_digest: "b".repeat(64) }, text) }]) assert.deepEqual(openQuestions(view, [{ ...answer, ...bad }]), [text], JSON.stringify(bad));
});
