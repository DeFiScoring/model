// The real connector output, from synthetic GitHub answers to findings and proposed changes.
import assert from "node:assert/strict";
import { test } from "node:test";
import { createClient } from "../../src/connectors/github/client.mjs";
import { collect } from "../../src/connectors/github/snapshot.mjs";
import { proposeChanges } from "../../src/planning/changes.mjs";
import { fromConnector, normalize } from "../../src/planning/records.mjs";
import { reconcile } from "../../src/planning/reconcile.mjs";
import { readRepository } from "../../src/planning/repository.mjs";
import { buildSpec, specProblems } from "../../src/planning/spec.mjs";
import * as fake from "../connectors/github/fake.mjs";
import { AT, backlog, indexFor, issue, kinds, repository } from "./support.mjs";

const END = "\n\nDepends on none.\nOwned paths · `src/area/`\n\n## Acceptance criteria\n\n- [ ] The parser is tested.";
async function through(body, pulls = []) {
  const w = fake.world({ issue: { ...fake.world().issue, body }, pulls }), one = await collect(createClient({ repo: fake.REPO, transport: fake.transport(w) }), { issue: 7 });
  const { snapshot } = normalize(fromConnector([one.snapshot])), { report } = reconcile(snapshot);
  return { snapshot, report, missing: report.findings.filter((f) => f.kind.startsWith("missing_")).map((f) => f.status), changes: proposeChanges(snapshot, report).changes };
}

test("text that the connector cut is never called missing, and gets no exact diff", async () => {
  const whole = await through(`Steps.${END}`); assert.deepEqual([whole.missing, whole.snapshot.gaps.includes("issue_text_truncated")], [[], false]);
  const long = await through(`${"word ".repeat(7000)}${END}`); assert.deepEqual(long.missing, [], "35,000 characters are read to the end");
  const cut = await through(`${"word ".repeat(14000)}${END}`); assert.ok(cut.missing.length >= 3 && cut.missing.every((s) => s === "unknown"), cut.missing.join()); assert.ok(cut.snapshot.gaps.includes("issue_text_truncated"));
  for (const c of cut.changes.changes) { assert.notEqual(c.body, "in_diff"); assert.deepEqual(c.append, []); }
});

test("text that the connector cleaned gets no exact diff", async () => {
  const plain = await through("Steps only."); assert.equal(plain.changes.changes[0].body, "in_diff");
  for (const body of [`Steps only. password=${"hunter"}22`, "Steps only.\r\nMore.", "Steps <!-- note --> only."]) { const r = await through(body); assert.equal(r.snapshot.issues[0].altered, true, JSON.stringify(body)); assert.equal(r.changes.changes[0].body, "not_exact_so_append_only"); }
});

test("a cut pull request is a gap in the backlog", async () => {
  assert.ok((await through(`Steps.${END}`, [fake.pull(1, { body: "x ".repeat(33000) })])).snapshot.gaps.includes("pull_text_truncated"));
});

test("a criterion that names only a renamed symbol goes to a person", (t) => {
  const r = repository(t, { "src/tax.mjs": "export function calculateDuty() {}\n" }), bare = readRepository({ clone: r.dir, name: "example/ledger", rev: r.head });
  const facts = readRepository({ clone: r.dir, name: "example/ledger", rev: r.head, index: indexFor(bare, { symbols: [{ path: "src/tax.mjs", name: "calculateDuty", kind: "function", span: { start_byte: 0, end_byte: 10, start_line: 1, end_line: 1 } }] }) });
  const ask = (name) => { const s = backlog([issue(14, { body: issue(14).body.replace("Result 14 is tested.", `\`${name}()\` rounds down.`) })]), { report } = reconcile(s, facts); return { found: kinds(report, "missing_named_part"), changes: proposeChanges(s, report).changes.changes }; };
  const old = ask("computeDuty"); assert.deepEqual(old.found.map((f) => [f.status, f.route, f.detail.names]), [["unknown", "human_review", ["computeDuty"]]]); assert.deepEqual(old.changes, [], "it says nothing against the issue");
  assert.deepEqual(ask("calculateDuty").found, []);
});

test("each member of a cycle and of a collision is marked for review", () => {
  const on = (n, dep, area = n) => issue(n, { body: issue(n).body.replace("Depends on none.", `Depends on #${dep}.`).replace(`src/area${n}/`, `src/area${area}/`) });
  const s = backlog([on(5, 6), on(6, 7), on(7, 5)]), { report } = reconcile(s); assert.equal(kinds(report, "circular_dependency").length, 1);
  assert.deepEqual(proposeChanges(s, report).changes.changes.map((c) => c.issue), [5, 6, 7]);
  const same = backlog([issue(1), issue(2, { body: issue(2).body.replace("src/area2/", "src/area1/") })]); assert.deepEqual(proposeChanges(same, reconcile(same).report).changes.changes.map((c) => c.issue), [1, 2]);
});

test("a report names the time that its age limits used", () => {
  const s = backlog([issue(1)]), at = "2026-08-01T00:00:00.000Z", a = reconcile(s), b = reconcile(s, null, { at }); assert.deepEqual([a.report.inputs.read_at, b.report.inputs.read_at], [AT, at]); assert.equal(reconcile(s, null, { at }).digest, b.digest);
});

test("a specification says who owns the change, how it is released and what cannot be undone", () => {
  const s = backlog([issue(3)]), { spec } = buildSpec({ issue: 3, kind: "d1_migration", targets: ["migrations/1.sql"] }, { snapshot: s, report: reconcile(s).report });
  assert.deepEqual(specProblems(spec, { snapshot: s }), []); assert.equal(spec.sections.ownership[0].basis, "cited"); assert.ok(spec.sections.rollout.some((x) => x.basis === "unknown")); assert.match(spec.sections.reversibility[0].text, /does not undo a migration/);
});

test("other words for a duplicate or a replacement are found, and the same words about code are not", () => {
  const found = (line) => { const s = backlog([issue(14), issue(15, { body: `${line}\n\n${issue(15).body}` })]); return s.issues.find((x) => x.number === 15).parsed.relations.map((r) => [r.kind, r.number]); };
  for (const s of ["Superseded by **#14**.", "Replaced by #14", "This issue was replaced by #14.", "Obsolete, see #14"]) assert.deepEqual(found(s), [["superseded_by", 14]], s);
  for (const s of ["Obsoleted by #14", "Superseded by GH-14", "Superseded: #14", "Closed in favour of #14", "In favor of #14.", "#14 supersedes this issue.", "This is now obsolete, see #14", "Now obsolete see #14", "Has been replaced by #14", "Moved to #14", "Status: superseded by #14", "[#14](https://github.com/example/ledger/issues/14) replaces this."]) assert.deepEqual(found(s), [["superseded_by", 14]], s);
  for (const s of ["This issue is superseded by #14 and should be closed.", "Superseded by #14, so this can be closed.", "Update: superseded by #14.", "Superseded by #14 in May.", "In May we decided that this is superseded by #14."]) assert.deepEqual(found(s), [["superseded_by", 14]], s);
  for (const s of ["This should be closed, it was superseded by #14.", "When we split the work, this was superseded by #14."]) assert.deepEqual(found(s), [["superseded_by", 14]], s);
  for (const s of ["This can be closed as a duplicate of #14.", "Same UTF-8 crash, duplicate of #14.", "Duplicate of #14, this can be closed.", "Duplicate of #14 and should be closed."]) assert.deepEqual(found(s), [["duplicate_of", 14]], s);
  for (const s of ["Moved to #14: only the discussion about colours.", "The old parser is slow. #14 replaces it.", "~~Superseded by #14~~"]) assert.deepEqual(found(s), [], s);
  for (const s of ["If this is superseded by #14, close it.", "Is this superseded by #14?", "This may be superseded by #14.", "> Superseded by #14", "ADR-3 is superseded by #14.", "Not superseded by #14.", "The files moved to #14.", "#14 does not replace this.", "#14 replaces this parser.", "Superseded by GH-14x", "May be a duplicate of #14.", "It should be the same as #14."]) assert.deepEqual(found(s), [], s);
  for (const s of ["Superseded in favour of #14", "Superseded in favor of #14.", "This issue is superseded in favour of #14.", "Folded into #14", "This was merged into #14.", "Use #14 instead", "Please use #14 instead.", "Closing, use #14 instead.", "See #14 instead", "This issue was made obsolete by #14.", "Made obsolete by #14", "Rendered obsolete by #14", "Superseded in part by #14.", "This is partly superseded by #14.", "Consolidated into #14.", "This work moved to #14.", "Tracked in #14 instead.", "No longer needed because of #14.", "This issue is no longer needed because of #14."]) assert.deepEqual(found(s), [["superseded_by", 14]], s);
  for (const s of ["Use #14 as the model.", "The reader could use #14 instead.", "Do not use #14 instead.", "The parser was folded into #14.", "Folded into #14 are only the tests.", "If this is folded into #14, close it.", "Not superseded in favour of #14.", "Use #14 instead?", "Use #14 instead of the old parser.", "Tracked in #14.", "The cache is no longer needed because of #14.", "The work on colours moved to #14.", "Not superseded in part by #14."]) assert.deepEqual(found(s), [], s);
  for (const s of ["dup of #14", "Dupe: #14", "Same as #14"]) assert.deepEqual(found(s), [["duplicate_of", 14]], s);
  for (const s of ["The old store was replaced by #14.", "It is not the same as #14.", "Same as #14, but for the queue.", "The format is the same as #14 uses."]) assert.deepEqual(found(s), [], s);
});
