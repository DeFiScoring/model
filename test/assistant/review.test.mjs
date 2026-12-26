import test from "node:test";
import assert from "node:assert/strict";
import { problems } from "../../src/contracts/index.mjs";
import { ask } from "../../src/assistant/ask.mjs";
import { createGitEvidence } from "../../src/assistant/evidence.mjs";
import { applyReviews, reviewPacket } from "../../src/assistant/review.mjs";
import { samples } from "../support/samples.mjs";
import { syntheticRepo } from "../support/repo.mjs";

const NOW = "2026-06-01T00:00:00.000Z";
const NAMES = { "person.reader": "reader", "person.reader.work": "reader", "person.writer": "model-operator", "model.local": "model-operator", "model.challenger": "m2", "model.third": "m3" };
async function answer(t) {
  const r = syntheticRepo(t), revision = r.commit({ "docs/a.md": "Entries expire after 300 seconds.\nA miss returns null.\n" });
  const ctx = { started_at: NOW, clock: () => NOW, revision_time: "2026-01-01T00:00:00.000Z", environment: samples.receipt.environment };
  const query = { question: "How do entries expire?", repo: "example/product", revision, release: "none" };
  const claims = [{ text: "An entry lasts for 300 seconds.", quote: "expire after 300 seconds", evidence: ["E1"] }, { text: "Null stands for a miss.", quote: "A miss returns null.", evidence: ["E1"] }];
  const a = await ask(query, { source: createGitEvidence({ clone: r.dir, repo: query.repo, scope: ["docs/"], now: NOW }), infer: async () => ({ ok: true, json: { claims, uncertainty: [], missing: [] }, run: {}, tool_proposals: [] }), ctx });
  const packet = reviewPacket(a);
  const decide = (n, outcome, who, o = {}) => ({ schema: "dsi.decision.v1", id: `decision.${n}.${who.id}.${outcome}`, kind: "review", subject: { kind: "evidence", digest: packet.items[n].subject }, outcome, reason: "read_the_lines", decided_by: who, policy_digest: null, evidence_ids: [], decided_at: NOW, expires_at: "2026-07-01T00:00:00.000Z", ...o });
  // Each decision comes with the subject of the claim that was reviewed, as a caller hands it over.
  const apply = (ds, o = {}) => applyReviews(a, o.authenticate === null ? ds : ds.map((d) => ("envelope" in d ? d : { subject: d.subject?.digest ?? packet.items[0].subject, envelope: d })), { at: NOW, query, ctx, authenticate: (d) => d, identity_of: (n) => NAMES[n] ?? null, ...o });
  return { a, packet, decide, apply };
}
const person = { id: "person.reader", role: "independent-code-reviewer", kind: "human" }, model = { id: "model.challenger", role: "independent-code-reviewer", kind: "model" };

test("a reviewer gets the claim and its lines, and no opinion of anyone else", async (t) => {
  const f = await answer(t);
  assert.deepEqual(f.packet.items.map((i) => i.claim), f.a.claims.map((c) => c.text));
  assert.ok(f.packet.items.every((i) => i.citations.length === 1 && !JSON.stringify(i).includes("model.local")));
});

test("a person settles a claim, and the receipt passes only when every claim is settled", async (t) => {
  const f = await answer(t);
  const one = f.apply([f.decide(0, "allow", person)]);
  assert.deepEqual([one.claims.map((c) => c.support), one.receipt.result], [["reviewed", "needs_review"], "incomplete"]);
  const both = f.apply([f.decide(0, "allow", person), f.decide(1, "allow", person)]);
  assert.deepEqual([both.claims_to_review, both.receipt.result, problems("receipt", both.receipt)], [0, "passed", []]);
});

test("agreement of a second model proves nothing, and its objection counts", async (t) => {
  const f = await answer(t);
  const yes = f.apply([f.decide(0, "allow", model), f.decide(1, "allow", { ...model, id: "model.third" })]);
  assert.deepEqual([yes.claims.map((c) => [c.support, c.review.accepted_by_models]), yes.receipt.result], [[["needs_review", 1], ["needs_review", 1]], "incomplete"]);
  const no = f.apply([f.decide(0, "allow", person), f.decide(0, "deny", model)]);
  assert.deepEqual([no.claims.length, no.rejected_claims.at(-1).reason], [1, "reviewer_objected"]);
  const all = f.apply([f.decide(0, "deny", model), f.decide(1, "deny", model)]);
  assert.deepEqual([all.status, all.answered_by, all.receipt.result], ["abstained", null, "failed"]);
});

test("an unsigned, late, foreign or self-made review settles nothing", async (t) => {
  const f = await answer(t);
  assert.deepEqual(f.apply([f.decide(0, "allow", person)], { authenticate: null }).claims[0].support, "needs_review");
  const bad = [f.decide(0, "allow", { ...person, id: "model.local" }), f.decide(0, "allow", person, { subject: { kind: "evidence", digest: "0".repeat(64) } }), f.decide(0, "allow", person, { decided_at: "2026-04-01T00:00:00.000Z", expires_at: "2026-05-01T00:00:00.000Z" }), { nonsense: true }, f.decide(0, "allow", person, { kind: "gate" })];
  const a = f.apply(bad);
  assert.deepEqual(a.refused_reviews.map((x) => x.reason), ["reviewer_is_author", "other_subject", "outside_its_time", "decision_not_valid", "not_a_review"]);
  assert.equal(a.claims[0].support, "needs_review");
  const forged = f.apply([f.decide(0, "allow", person)], { authenticate: () => { throw new Error("bad signature"); } });
  assert.deepEqual([forged.refused_reviews[0].reason, forged.claims[0].support], ["decision_not_valid", "needs_review"]);
});

test("names of one person count once, an author cannot review under a second name, and an unknown name is refused", async (t) => {
  const f = await answer(t), as = (id) => ({ ...person, id });
  const twice = f.apply([f.decide(0, "allow", person), f.decide(0, "allow", as("person.reader.work"))]);
  assert.deepEqual([twice.claims[0].support, twice.claims[0].review.accepted_by_people], ["reviewed", 1]);
  // The objection counts, whichever name it came under.
  assert.equal(f.apply([f.decide(0, "deny", as("person.reader.work")), f.decide(0, "allow", person)]).rejected_claims.at(-1).reason, "reviewer_objected");
  const bad = f.apply([f.decide(0, "allow", as("person.writer")), f.decide(0, "allow", as("person.nobody"))]);
  assert.deepEqual([bad.refused_reviews.map((x) => x.reason), bad.claims[0].support], [["reviewer_is_author", "reviewer_unknown"], "needs_review"]);
  assert.equal(f.apply([f.decide(0, "allow", person)], { author_ids: ["model.unlisted"] }).refused_reviews[0].reason, "author_unknown");
  assert.throws(() => f.apply([], { identity_of: null }), { code: "identities_required" });
});

test("the signature is checked for the claim that was reviewed, and a decision cannot be moved to another claim", async (t) => {
  const f = await answer(t), seen = [], [first, second] = f.packet.items.map((i) => i.subject);
  f.apply([f.decide(1, "allow", person)], { authenticate: (d, c) => { seen.push([c.purpose, c.subject]); return d; } });
  assert.deepEqual(seen, [["claim-review", second]]);
  const moved = f.apply([{ subject: first, envelope: f.decide(1, "allow", person) }, { subject: "0".repeat(64), envelope: f.decide(0, "allow", person) }]);
  assert.deepEqual([moved.refused_reviews.map((x) => x.reason), moved.claims.map((c) => c.support)], [["other_subject", "other_subject"], ["needs_review", "needs_review"]]);
});
