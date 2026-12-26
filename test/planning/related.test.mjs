import assert from "node:assert/strict";
import path from "node:path";
import { test } from "node:test";
import { priorExperience } from "../../src/planning/experience.mjs";
import { relatedScores } from "../../src/planning/evaluate.mjs";
import { normalize } from "../../src/planning/records.mjs";
import { relatedIssues } from "../../src/planning/related.mjs";
import { readRepository } from "../../src/planning/repository.mjs";
import { generate } from "../../src/planning/synthetic.mjs";
import { exclusionList } from "../../src/knowledge/release/exclusion.mjs";
import { createImpactMap } from "../../src/knowledge/release/impact.mjs";
import { openMemory } from "../../src/memory/store.mjs";
import { tempDir } from "../support/repo.mjs";
import { backlog, indexFor, issue, REPO, repository } from "./support.mjs";

const code = (fn) => { try { fn(); return null; } catch (e) { return e.code; } };
const at = (number, title, body, extra = {}) => issue(number, { title, body, ...extra });

test("another wording for one place ranks before the same words about another place", () => {
  const s = backlog([
    at(1, "Ledger client gives up on the first error", "One failed call ends the job. Owned paths · `src/ledger/client.mjs`"),
    at(2, "Needs repeated attempts", "Add a growing delay.\n\nOwned paths · `src/ledger/client.mjs`"),
    at(3, "The ledger client is impatient", "It should wait."),
    at(4, "Mailer router gives up on the first error", "One failed call ends the job. Owned paths · `src/mailer/router.mjs`"),
  ]);
  const r = relatedIssues(s, 1);
  assert.deepEqual(r.candidates.map((c) => [c.number, c.reason]).sort(), [[2, "names_the_same_code"], [3, "title_describes_the_same_code"], [4, "similar_words"]]);
  assert.equal(r.candidates.at(-1).number, 4);
  assert.deepEqual([r.status, r.route, r.gaps], ["unknown", "human_review", ["connected_code_not_supplied"]]);
  assert.equal(relatedIssues(s, 1, { limit: 1 }).not_shown, 2);
});
test("code that imports the named file is connected, and only with an index", (t) => {
  const repo = repository(t, { "src/a.mjs": "export {};\n", "src/b.mjs": "import './a.mjs';\n" }), plain = readRepository({ clone: repo.dir, name: REPO, rev: repo.head });
  const s = backlog([at(1, "One", "Owned paths · `src/a.mjs`"), at(2, "Two", "Owned paths · `src/b.mjs`")]);
  const facts = readRepository({ clone: repo.dir, name: REPO, rev: repo.head, index: indexFor(plain, { edges: [{ type: "imports", from: { path: "src/b.mjs" }, to: { path: "src/a.mjs" } }] }) });
  assert.deepEqual(relatedIssues(s, 1, { facts }).candidates.map((c) => c.reason), ["names_connected_code"]);
  assert.deepEqual(relatedIssues(s, 1, { facts: plain }).candidates.map((c) => c.reason), relatedIssues(s, 1).candidates.map((c) => c.reason));
});
test("closed work and dependencies are shown as such, and missing pages are a gap", () => {
  const s = backlog([at(1, "One", "Depends on #2\n\nOwned paths · `src/a.mjs`"), at(2, "Two", "Owned paths · `src/a.mjs`", { state: "closed", state_reason: "completed", closed_at: "2026-05-30T00:00:00.000Z" })]);
  const [c] = relatedIssues(s, 1).candidates;
  assert.deepEqual([c.state, c.dependency], ["closed", true]);
  assert.ok(relatedIssues({ ...s, complete: { ...s.complete, issues: false } }, 1).gaps.includes("issues_incomplete"));
});
test("a wrong issue number or limit is refused", () => {
  const s = backlog([issue(1)]);
  assert.deepEqual([code(() => relatedIssues(s, 9)), code(() => relatedIssues(s, 1, { limit: 0 }))], ["unknown_issue", "bad_limit"]);
});
test("on development data the first five issues hold nearly every reworded original", () => {
  const g = generate({ seed: 104, issues: 600, pulls: 10, split: "development" }), r = relatedScores(normalize(g.input(null)).snapshot, g.truth);
  assert.ok(r.reworded.duplicates > 10 && r.reworded.first_5 >= 0.9 && r.copy.first_5 === 1, JSON.stringify(r));
});

const hit = (o = {}) => ({ id: "exp.a", kind: "repair", status: "current", trust: "reviewed", authenticated: true, scope: ["src/a.mjs"], counterevidence: ["Not for b."], body: { cause: { id: "cause.a" } }, receipt_digests: [], decision_digest: "d", environment_matches: null, ...o });
const port = (hits, extra = {}) => ({ lookup: () => ({ hits, history: [], withheld: 0, ambiguous: false, revocation_sequence: 3, ...extra }) });
const ask = (m) => priorExperience(m, { repo: REPO, paths: ["src/a.mjs"], as_of: "2026-02-01T00:00:00Z" });
test("only authenticated, current experience about the same files reaches a plan", () => {
  const r = ask(port([hit(), hit({ id: "exp.b", authenticated: false }), hit({ id: "exp.c", scope: ["src/z.mjs"] }), hit({ id: "exp.d", status: "reverted" })], { history: [{}], withheld: 2 }));
  assert.deepEqual([r.entries.map((e) => e.id), r.left_out], [["exp.a"], { not_authenticated: 2, other_files: 1, no_longer_valid: 1, withheld: 2 }]);
  assert.equal(ask(port([hit(), hit({ id: "exp.b", body: { cause: { id: "cause.b" } } })])).ambiguous, true);
});
test("no memory is unknown, and a wrong object is refused", () => {
  assert.deepEqual([ask(null).known, ask(null).reason, code(() => ask({}))], [false, "memory_not_supplied", "bad_memory"]);
});
test("the adapter reads the real store, and missing revocation state stops it", (t) => {
  const base = tempDir(t), open = (revocations) => openMemory({ attempts: path.join(base, "a"), verified: path.join(base, "v"), watermarks: path.join(base, "w"), impact: createImpactMap(), exclusion: exclusionList({ version: "none" }), revocations });
  assert.deepEqual([ask(open(() => ({ sequence: 1, withdrawn: [] }))).known, ask(open(() => ({ sequence: 1, withdrawn: [] }))).entries], [true, []]);
  assert.equal(code(() => ask(open(undefined))), "revocation_state_missing");
});
