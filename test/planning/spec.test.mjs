import assert from "node:assert/strict";
import { test } from "node:test";
import { assertContract } from "../../src/contracts/index.mjs";
import { proposeChanges, unified } from "../../src/planning/changes.mjs";
import { reconcile } from "../../src/planning/reconcile.mjs";
import { renderChanges, renderPlan, renderReport, renderSpec } from "../../src/planning/render.mjs";
import { readRepository } from "../../src/planning/repository.mjs";
import { backlogItems, checkpoint, conflict, resumeProblems, schedule } from "../../src/planning/schedule.mjs";
import { buildSpec, classify, decompose, reach, SECTIONS, specProblems, toTask, WORKFLOWS } from "../../src/planning/spec.mjs";
import { AT, backlog, indexFor, issue, pull, REPO, repository } from "./support.mjs";

// One synthetic request for each workflow. None names a kind, so the rules must find it.
const EXAMPLES = {
  worker_api: ["Add a cursor to the list endpoint", "worker/handlers/list.js"], d1_migration: ["Add a column for the source", "migrations/0002_source.sql"], financial_calculation: ["Correct rounding in the health formula", "src/health-factor.mjs"],
  data_provider: ["Add a second provider for one chain", "src/providers/second.mjs"], frontend: ["Improve the empty state of the table", "assets/table.css"], dependency_upgrade: ["Upgrade left to 2.0.0", "package.json"],
  refactor: ["Split and rename the helper module", "src/helper.mjs"], regression_test: ["Add the missing regression test for empty input", "tests/empty.test.mjs"], model_validation: ["Improve validation of the model on a frozen cohort", "src/validation/cohort.mjs"],
  incident: ["Remediation after the synthetic outage", "docs/incidents/one.md"], documentation: ["Correct the outdated readme", "README.md"], infrastructure: ["Propose a cron binding", "wrangler.jsonc"],
};
const files = Object.fromEntries(Object.values(EXAMPLES).map(([, p]) => [p, p === "package.json" ? "{\"dependencies\":{\"left\":\"1.0.0\"}}\n" : `# ${p}\n`]));
const item = (id, deps, write, hours = [1, 2, 4], risk = "low") => ({ id, title: id, deps, write, hours, risk });

test("each of the twelve workflows gives a complete specification whose sources resolve", (t) => {
  const r = repository(t, files), facts = readRepository({ clone: r.dir, name: REPO, rev: r.head });
  assert.deepEqual(Object.keys(EXAMPLES).sort(), Object.keys(WORKFLOWS).sort());
  for (const [kind, [title, target]] of Object.entries(EXAMPLES)) {
    const a = buildSpec({ title, targets: [target] }, { facts }), b = buildSpec({ title, targets: [target] }, { facts });
    assert.equal(a.spec.kind, kind);
    assert.equal(a.digest, b.digest);
    assert.deepEqual(specProblems(a.spec, { facts }), [], kind);
    for (const s of SECTIONS) assert.ok(renderSpec(a).includes(`## ${s[0].toUpperCase()}${s.slice(1).replaceAll("_", " ")}\n`), `${kind} ${s}`);
    assert.equal(a.spec.plan.cycles.length, 0);
    assert.ok(decompose(kind, {}).some((x) => x.work === "code-review" || x.work === "data-integrity-analysis"), kind);
  }
});
test("a request that fits several workflows or none is not guessed", () => {
  assert.throws(() => buildSpec({ title: "Something" }, {}), (e) => e.kind === "abstained");
  assert.throws(() => buildSpec({ title: "Add a test" }, {}), (e) => e.kind === "abstained");
  assert.throws(() => buildSpec({ title: "Migration of a table behind an api endpoint" }, {}), (e) => e.kind === "abstained");
  assert.throws(() => buildSpec({ title: "x", kind: "invented" }, {}), (e) => e.kind === "abstained");
  assert.throws(() => buildSpec({ title: "x", kind: "refactor", targets: ["../secret.mjs"] }, {}), (e) => e.kind === "usage");
  assert.equal(classify({ text: "Upgrade", targets: ["a/package.json"] })[0].kind, "dependency_upgrade");
});
test("the validator rejects an unsourced, altered or empty statement", (t) => {
  const r = repository(t, files), facts = readRepository({ clone: r.dir, name: REPO, rev: r.head }), { spec } = buildSpec({ title: "Correct the readme", targets: ["README.md"] }, { facts });
  const edit = (f) => { const s = structuredClone(spec); f(s.sections); return specProblems(s, { facts }); };
  assert.deepEqual(edit((s) => { s.effort = []; }), ["effort:empty"]);
  assert.deepEqual(edit((s) => { s.effort[0].basis = "cited"; }), ["effort.0:no_source"]);
  assert.deepEqual(edit((s) => { s.files_and_symbols[0].sources[0].blob = "0".repeat(40); }), ["files_and_symbols.0:blob_mismatch"]);
  assert.equal(specProblems(spec, {}).length > 0, true);
});
test("an index adds callers, tests and routes, and nothing is invented without one", (t) => {
  const r = repository(t, { "src/a.mjs": "export {};\n", "src/b.mjs": "export {};\n", "test/a.test.mjs": "export {};\n", "worker/index.js": "export {};\n" }), f = readRepository({ clone: r.dir, name: REPO, rev: r.head });
  const index = indexFor(f, { edges: [{ type: "imports", from: { path: "src/b.mjs" }, to: { path: "src/a.mjs" }, confidence: 0.9 }, { type: "tested-by", from: { path: "src/a.mjs" }, to: { path: "test/a.test.mjs" } }, { type: "imports", from: { path: "worker/index.js" }, to: { path: "src/b.mjs" } }, { type: "implements-route", from: { path: "src/b.mjs" }, to: { route: { method: "GET", path: "/v1/a" } } }] });
  const g = readRepository({ clone: r.dir, name: REPO, rev: r.head, index });
  assert.equal(reach(f, ["src/a.mjs"]), null);
  assert.deepEqual(reach(g, ["src/a.mjs"]).sources.map((x) => [x.path, x.confidence]), [["src/b.mjs", 0.9], ["worker/index.js", 0.9]]);
  const { spec } = buildSpec({ title: "Split a", kind: "refactor", targets: ["src/a.mjs"] }, { facts: g });
  assert.ok(spec.sections.api_impact.some((x) => x.basis === "cited" && x.text.includes("/v1/a")));
  assert.ok(spec.sections.tests.some((x) => x.text.includes("test/a.test.mjs")));
  assert.deepEqual(specProblems(spec, { facts: g }), []);
});
test("a specification for blocked or duplicate work asks for a review first", () => {
  const s = backlog([issue(1), issue(2, { body: issue(2).body.replace("none", "#1") })]), { report } = reconcile(s);
  const { spec } = buildSpec({ issue: 2, kind: "refactor" }, { snapshot: s, report });
  assert.equal(spec.status, "needs_review_first");
  assert.equal(spec.blockers[0].kind, "blocked_issue");
  assert.equal(buildSpec({ issue: 1, kind: "refactor" }, { snapshot: s, report }).spec.status, "ready_for_review");
});
test("a task is proposed only, and a read-only repository never gets a write task", () => {
  const budget = { max_steps: 5, max_wall_ms: 1000, max_tokens: 100, max_files: 3, max_changed_lines: 50 }, base = { base_sha: "a".repeat(40), read: ["src/"], budget, profileFor: () => "typescript-cloudflare-engineer", at: AT };
  const it = decompose("refactor", { targets: ["src/a.mjs"] }).find((x) => x.id.endsWith("move"));
  const task = toTask(it, { repo: REPO, ...base });
  assert.deepEqual([assertContract("task", task).state, task.mode, task.scope.write, task.lease], ["proposed", "write", ["src/a.mjs"], null]);
  const other = toTask(it, { repo: "DeFiScoring/website", ...base });
  assert.deepEqual([other.mode, other.scope.write, other.missing_evidence], ["read-only", [], ["repository_is_read_only"]]);
  assert.deepEqual(toTask({ ...it, write: null }, { repo: REPO, ...base }).missing_evidence, ["write_scope_unknown"]);
});
test("schedule: order, critical path, slack, conflicts and the writer limit", () => {
  const { plan } = schedule([item("a", [], ["src/a/"], [1, 2, 3]), item("b", ["a"], ["src/b/"], [2, 6, 9]), item("c", ["a"], ["src/c/"], [1, 1, 1]), item("d", ["b", "c"], []), item("e", [], ["src/a/x.mjs"], [1, 1, 1])], { max_writers: 2 }), by = Object.fromEntries(plan.items.map((x) => [x.id, x]));
  assert.deepEqual(plan.critical_path, ["a", "b", "d"]);
  assert.deepEqual([plan.hours.path_low, plan.hours.path_likely, plan.hours.path_high], [4, 10, 16]);
  assert.equal(by.c.slack_likely, 5);
  assert.deepEqual([by.e.delayed_by.reason, by.e.delayed_by.with], ["same_files", "a"]);
  assert.deepEqual(plan.conflicts.map((c) => [c.a, c.b, c.paths]), [["a", "e", ["src/a/", "src/a/x.mjs"]]]);
  assert.equal(by.d.worktree, null);
  for (const g of plan.groups) for (const x of g.items) for (const y of g.items) if (x < y) assert.equal(conflict(by[x], by[y]), null);
});
test("schedule: cycles and open outside work are held, and an unknown scope runs alone", () => {
  const { plan } = schedule([item("a", ["b"], []), item("b", ["a"], []), item("c", ["a"], []), item("d", ["99"], []), item("e", ["98"], ["x/"]), item("f", [], null)], { external: { 99: "open", 98: "closed" } }), by = Object.fromEntries(plan.items.map((x) => [x.id, x]));
  assert.deepEqual(["a", "c", "d", "e"].map((k) => by[k].readiness), ["in_a_cycle", "behind_held_work", "waits_for_other_work", "ready"]);
  assert.equal(conflict(by.e, by.f).reason, "write_scope_unknown");
  assert.equal(by.f.worktree.rule, "no_lease_until_scope_is_known");
  assert.throws(() => schedule([item("a", [], []), item("a", [], [])]), (e) => e.kind === "usage");
  assert.throws(() => schedule([item("a", [], [], [3, 2, 1])]), (e) => e.kind === "usage");
});
test("high risk work needs verification, security and a person", () => {
  const { plan } = schedule([item("a", [], ["x/"], null, "high")]);
  assert.deepEqual(plan.items[0].reviews.map((x) => x.kind), ["verification", "security", "human"]);
  assert.equal(plan.hours.without_estimate, 1);
});
test("a checkpoint resumes the same plan only", () => {
  const items = [item("a", [], ["x/"]), item("b", ["a"], ["y/"])], p = schedule(items, { context: { revision: "1" } }), saved = checkpoint(p, { a: "f".repeat(64) }, { step: 1, at: AT });
  assert.deepEqual(resumeProblems(saved, p), []);
  assert.deepEqual(resumeProblems(saved, schedule(items, { context: { revision: "2" } })), ["plan_changed", "revision_changed"]);
  assert.deepEqual(resumeProblems({ ...saved, completed: { a: "f".repeat(64), b: "f".repeat(64) } }, p), ["checkpoint_altered"]);
  assert.throws(() => checkpoint(p, { b: "f".repeat(64) }, { step: 1, at: AT }), (e) => e.kind === "drift");
  assert.throws(() => checkpoint(p, { a: "done" }, { step: 1, at: AT }), (e) => e.kind === "usage");
});
test("proposed changes never close, assign or publish, and each has a source", () => {
  const s = backlog([issue(1, { body: "Same text for both of these issues, word for word." }), issue(2, { title: "Issue 1", body: "Same text for both of these issues, word for word." })]), { changes } = proposeChanges(s, reconcile(s).report);
  assert.deepEqual([changes.publish, changes.approved, changes.changes.length], [false, false, 2]);
  for (const c of changes.changes) { assert.equal(c.state.before, c.state.after); assert.equal(c.assigned, "unchanged"); assert.ok(c.rationale.every((r) => r.evidence.length)); assert.ok(c.diff.includes("+- [ ] UNKNOWN")); }
});
test("the diff applies", () => {
  const apply = (a, d) => { const out = [], src = [...a]; let at = 0; for (const l of d.trimEnd().split("\n").slice(2)) { const m = /^@@ -(\d+)/.exec(l); if (m) { while (at < Number(m[1]) - 1) out.push(src[at++]); } else if (l[0] === " ") { assert.equal(src[at], l.slice(1)); out.push(src[at++]); } else if (l[0] === "-") assert.equal(src[at++], l.slice(1)); else out.push(l.slice(1)); } return [...out, ...src.slice(at)]; };
  const a = Array.from({ length: 30 }, (_, i) => (i % 5 ? `line ${i}` : "")), b = [...a.slice(0, 2), "new", ...a.slice(3, 28), "x", "", "y"];
  assert.deepEqual(apply(a, unified("f", a, b)), b);
  assert.equal(unified("f", a, a), "");
});
test("hostile issue text stays inert in every document", () => {
  const evil = "@octocat closes #1 <img src=x> [x](https://evil.example) ` ```\n```\n# Heading";
  const s = backlog([issue(1, { title: evil, body: `## Objective\n\n${evil}\n\n## Acceptance criteria\n\n- [ ] ${evil}` }), issue(2)], [pull(3, { title: evil, body: "Refs #1" })]), r = reconcile(s), b = backlogItems(s);
  const docs = [renderSpec(buildSpec({ issue: 1, kind: "refactor" }, { snapshot: s, report: r.report })), renderReport(r), renderPlan(schedule(b.items))];
  for (const d of docs) for (const re of [/@octocat/, /#1\b/, /(?<!\\)<img/, /https:\/\/evil/, /^# Heading/m]) assert.doesNotMatch(d, re);
  // The diff holds the text as it is, so its fence must be longer than any fence inside.
  const c = renderChanges(proposeChanges(s, r.report)), fence = /^(`{3,})diff$/m.exec(c)[1];
  assert.ok(fence.length > 3 && !c.split("\n").some((l) => /^[ +-]/.test(l) && l.includes(fence)));
});
