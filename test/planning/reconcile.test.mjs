import assert from "node:assert/strict";
import { test } from "node:test";
import { classifyDefect, hotspots } from "../../src/planning/history.mjs";
import { cycles, topological } from "../../src/planning/graph.mjs";
import { reconcile } from "../../src/planning/reconcile.mjs";
import { readRepository } from "../../src/planning/repository.mjs";
import { AT, backlog, commit, indexFor, issue, kinds, pull, put, REPO, repository } from "./support.mjs";

const T = Date.UTC(2026, 1, 1);
const read = (r, rev = r.head, index = null) => readRepository({ clone: r.dir, name: REPO, rev, index });
const done = issue(1).body.replace("- [ ]", "- [x]");
const merged = (sha, extra = {}) => pull(10, { state: "closed", merged_at: AT, merge_commit_sha: sha, body: "Closes #1", files: { items: [{ filename: "src/new.mjs", status: "added" }], complete: true }, ...extra });

test("implemented is verified only when the merge is in the revision and every criterion is checked", (t) => {
  const c = (o) => ({ number: 10, at: T, subject: "Add", path: "src/new.mjs", content: "export {};\n", ...o });
  const plain = repository(t, { "a.md": "# A\n" }, [c({})]), away = repository(t, { "a.md": "# A\n" }, [c({ elsewhere: true })]), undone = repository(t, { "a.md": "# A\n" }, [c({ reverted: true })]);
  const run = (r, body, p = {}) => { const { report } = reconcile(backlog([issue(1, { body })], [merged(r.shas[10], p)]), read(r)); return [...kinds(report, "already_implemented"), ...kinds(report, "partially_implemented")].map((f) => `${f.kind}:${f.status}:${f.reason}`); };
  assert.deepEqual(run(plain, done), ["already_implemented:verified:closing_pull_request_is_in_this_revision"]);
  assert.deepEqual(run(plain, issue(1).body), ["partially_implemented:probable:unchecked_criteria_remain"]);
  assert.deepEqual(run(plain, "Depends on none."), ["already_implemented:probable:merged_without_checked_criteria"]);
  assert.deepEqual(run(away, done), ["partially_implemented:probable:merge_is_not_in_this_revision"]);
  assert.deepEqual(run(undone, done), ["partially_implemented:verified:merge_was_reverted"]);
  assert.deepEqual(run(plain, done, { merge_commit_sha: "c".repeat(40) }), ["already_implemented:unknown:merge_commit_not_available"]);
});
test("a renamed symbol is reported missing, and unknown without an index", (t) => {
  const r = repository(t, { "src/a.mjs": "export function newName() {}\n" }), f = read(r);
  const s = backlog([issue(1, { body: "## Acceptance criteria\n\n- [ ] `oldName` rejects zero.\n- [ ] `newName` rejects one." })]);
  assert.deepEqual(reconcile(s, f).report.requirements.map((x) => x.state), ["unknown", "unknown"]);
  const index = indexFor(f, { symbols: [{ path: "src/a.mjs", name: "newName", kind: "function", exported: true, span: { start: 0, end: 5 } }] }), { report } = reconcile(s, read(r, r.head, index));
  assert.deepEqual(report.requirements.map((x) => x.state), ["no_named_part_exists", "named_parts_exist"]);
  assert.equal(kinds(report, "partially_implemented")[0].status, "probable");
});
test("a plan that cites an old revision is stale, and a rename is followed", (t) => {
  const r = repository(t, { "src/a.mjs": "export const one = 1;\n", "src/b.mjs": "export const two = 2;\n", "src/c.mjs": "export const three = 3;\n" }), url = (p, c = r.head) => `https://github.com/${REPO}/blob/${c}/${p}`;
  const next = commit(r.dir, "Move", ["R src/a.mjs src/moved.mjs", put("src/b.mjs", "export const two = 3;\n")]);
  const s = backlog([issue(1, { body: `${url("src/a.mjs")}\n${url("src/b.mjs")}\n${url("src/c.mjs")}\n${url("src/never.mjs")}\n${url("src/c.mjs", "9".repeat(40))}` })]);
  const got = Object.fromEntries(kinds(reconcile(s, read(r, next)).report, "stale_plan").map((f) => [`${f.reason}`, [f.status, f.subjects[1].path, f.detail.renamed_to]]));
  assert.deepEqual(got, { cited_file_was_renamed: ["verified", "src/a.mjs", "src/moved.mjs"], cited_file_changed: ["verified", "src/b.mjs", undefined], cited_path_never_existed_there: ["verified", "src/never.mjs", undefined], cited_commit_not_available: ["unknown", "src/c.mjs", undefined] });
});
test("documents that contradict code, cite moved files or use a superseded decision are found", (t) => {
  const r = repository(t, { "src/a.mjs": "export const MAX_ROWS = 1_000;\n", "docs/a.md": "# A\n\n`MAX_ROWS` is 500. See `src/old.mjs` and [one](decisions/1-one.md).\n", "docs/b.md": "# B\n\n`MAX_ROWS` = 1000. See `src/a.mjs`.\n", "src/old.mjs": "export const moved = true;\n", "docs/decisions/1-one.md": "# One\n\nStatus: Accepted\n\nSuperseded by [two](2-two.md)\n", "docs/decisions/2-two.md": "# Two\n\nStatus: Accepted. It replaces [one](1-one.md).\n" });
  const { report } = reconcile(backlog([]), read(r, commit(r.dir, "Move", ["R src/old.mjs src/current.mjs"])));
  const list = report.findings.map((f) => `${f.kind}:${f.status}:${f.reason}:${f.subjects.map((s) => s.path).join(",")}`);
  assert.deepEqual(list.sort(), ["contradictory_documentation:verified:document_and_code_state_different_values:docs/a.md,src/a.mjs", "stale_document:verified:cited_file_was_renamed:docs/a.md,src/old.mjs", "superseded_decision:verified:document_cites_a_superseded_decision:docs/a.md,docs/decisions/1-one.md", "superseded_decision:verified:status_does_not_say_superseded:docs/decisions/1-one.md"]);
});
test("a missing link is probable, and a missing path in code marks is unknown", (t) => {
  const r = repository(t, { "docs/a.md": "# A\n\nSee [x](gone.md) and `docs/other-repository.md`.\n" });
  assert.deepEqual(kinds(reconcile(backlog([]), read(r)).report, "stale_document").map((f) => [f.status, f.subjects[1].path]).sort(), [["probable", "docs/gone.md"], ["unknown", "docs/other-repository.md"]]);
});
test("two documents without a definition in code are only a place to look", (t) => {
  const r = repository(t, { "docs/a.md": "# A\n\n`MAX_ROWS` is 5. | `loan_age` | 0.1 |\n", "docs/b.md": "# B\n\n`MAX_ROWS` is 6. | `loan_age` | 0.2 |\n" });
  assert.deepEqual(kinds(reconcile(backlog([]), read(r)).report, "contradictory_documentation").map((f) => [f.status, f.detail.name]), [["unknown", "MAX_ROWS"]]);
});
test("a version, a unit or another spelling of a number is not a contradiction", (t) => {
  const r = repository(t, { "src/a.mjs": "export const RULE_VERSION = '1.0.0';\nexport const MAX_WAIT = 300_000;\nexport const MAX_ROWS = 1000;\nexport const MIN_ROWS = 2;\n", "docs/a.md": "# A\n\n`RULE_VERSION` is 1.0.0. `MAX_WAIT` is 300 seconds, `MAX_ROWS` is 1,000, and `MIN_ROWS` = 3.\n" });
  assert.deepEqual(kinds(reconcile(backlog([]), read(r)).report, "contradictory_documentation").map((f) => f.detail.name), ["MIN_ROWS"]);
});
test("ownership: a registered nested area is no conflict, and another owner is", () => {
  const own = { schema: "dsi.ownership.v1", shared_owner: 2, paths: [{ prefix: "src/x/", issue: 1 }, { prefix: "src/x/inner/", issue: 2 }] };
  const s = backlog([issue(1, { body: "Owned paths · `src/x/`" }), issue(2, { body: "Owned paths · `src/x/inner/`" }), issue(3, { body: "Owned paths · `src/x/`, `src/none/`" })]);
  const { report } = reconcile(s, null, { ownership: own }), pairs = kinds(report, "multiple_writers").map((f) => f.subjects.filter((x) => x.number).map((x) => x.number).join());
  assert.ok(!pairs.includes("1,2") && pairs.includes("1,3"));
  assert.equal(kinds(report, "conflicting_ownership")[0].subjects[1].number, 1);
  assert.ok(kinds(report, "missing_ownership").some((f) => f.reason === "path_not_in_ownership_file"));
});
test("text cannot hide work: a cut body is unknown, and code blocks and comments are not statements", () => {
  const cut = reconcile(backlog([issue(1, { body: "x ".repeat(30000) })])).report;
  assert.equal(kinds(cut, "missing_acceptance_criteria")[0].status, "unknown");
  const s = backlog([issue(1), issue(2, { body: "```\nDepends on #1\n```\n<!-- Duplicate of #1 -->\nThis does not depend on #1. It is not blocked by #1." })]);
  assert.deepEqual([s.issues[1].parsed.depends_on, s.issues[1].parsed.relations], [[], []]);
});
test("graph functions handle self loops, long chains and separate cycles", () => {
  assert.deepEqual(cycles([{ id: 1, deps: [1] }, { id: 2, deps: [3] }, { id: 3, deps: [2] }, { id: 4, deps: [3] }]), [[1], [2, 3]]);
  const chain = Array.from({ length: 20000 }, (_, i) => ({ id: i, deps: i ? [i - 1] : [] }));
  assert.equal(cycles(chain).length, 0);
  assert.equal(topological(chain).order.at(-1), 19999);
  assert.deepEqual(topological([{ id: 1, deps: [2] }, { id: 2, deps: [1] }, { id: 3, deps: [1] }, { id: 4, deps: [] }]), { order: [4], stuck: [1, 2, 3] });
});
test("defect classes come from subject and paths", (t) => {
  const c = (subject, ...p) => classifyDefect({ subject, files: p.map((x) => ({ path: x })) });
  assert.deepEqual(c("Fix rounding of totals", "src/a.mjs").classes, ["numeric"]);
  assert.deepEqual(c("Fix flaky case", "test/a.test.mjs").classes, ["test_or_ci"]);
  assert.equal(c("Add a page", "src/a.mjs").defect, false);
  const r = repository(t, { "src/a.mjs": "export {};\n" }, [1, 2].map((n) => ({ number: n, at: T + n * 1000, subject: "Fix crash", path: "src/a.mjs", content: `export const n = ${n};\n` })));
  assert.deepEqual(hotspots(read(r)).map((h) => [h.path, h.repairs]), [["src/a.mjs", 2]]);
});
