import assert from "node:assert/strict";
import { test } from "node:test";
import { catalog, KINDS } from "../../src/planning/catalog.mjs";
import { contentDigest, fromConnector, locate, normalize, sourceProblem } from "../../src/planning/records.mjs";
import { readRepository } from "../../src/planning/repository.mjs";
import { AT, backlog, commit, indexFor, issue, pull, put, REPO, repository } from "./support.mjs";

test("malformed input is refused", () => {
  const ok = { repo: REPO, observed_at: AT, issues: { items: [], complete: true }, pulls: { items: [], complete: true } };
  assert.doesNotThrow(() => normalize(ok));
  for (const bad of [null, { ...ok, repo: "x" }, { ...ok, observed_at: "yesterday" }, { ...ok, issues: { items: [] } }, { ...ok, issues: { items: [issue(0)], complete: true } }, { ...ok, issues: { items: [issue(1, { state: "odd" })], complete: true } }]) assert.throws(() => normalize(bad), (e) => e.kind === "usage");
});
test("order and time of reading do not change the content digest, and an edit does", () => {
  const a = backlog([issue(1), issue(2)]), b = backlog([issue(2), issue(1)], [], { observed_at: "2026-06-02T00:00:00.000Z" });
  assert.equal(contentDigest(a), contentDigest(b));
  assert.notEqual(contentDigest(a), contentDigest(backlog([issue(1), issue(2, { title: "Other" })])));
});
test("a pull request with missing or unusual file names is incomplete", () => {
  const p = (files, extra) => backlog([], [pull(5, { files, ...extra })]).pulls[0];
  assert.equal(p({ items: [{ filename: "a.mjs" }], complete: true }, { changed_files: 2 }).paths_complete, false);
  assert.equal(p({ items: [{ filename: "../a.mjs" }], complete: true }).paths_complete, false);
  assert.equal(p({ items: [{ filename: "a.mjs" }], complete: true }, { changed_files: 1 }).paths_complete, true);
});
test("a locator fails after the text changed or the item is gone", () => {
  const s = backlog([issue(1)]), ref = locate(s, "issue", s.issues[0], s.issues[0].parsed.criteria[0]);
  assert.equal(sourceProblem(ref, { snapshot: s }), null);
  assert.equal(sourceProblem(ref, { snapshot: backlog([issue(1, { body: "New" })]) }), "text_changed");
  assert.equal(sourceProblem(ref, { snapshot: backlog([issue(2)]) }), "item_not_in_snapshot");
  assert.equal(sourceProblem({ ...ref, end: ref.end - 1 }, { snapshot: s }), "span_mismatch");
  assert.equal(sourceProblem({ ...ref, repo: "example/other" }, { snapshot: s }), "other_repository");
});
test("connector snapshots become an incomplete backlog, because they do not list closed items", () => {
  const snap = { schema: "dsi.github-snapshot.v1", repo: REPO, observed_at: AT, issue: { number: 1, state: "open", title: "One", body: "Text", updated_at: AT, redactions: [], truncated: false, exact: true }, pulls: [{ number: 9, title: "P", draft: false, state: "open", head_sha: "a".repeat(40), base_sha: "b".repeat(40), base_ref: "main", links: { closes: [1], refs: [] }, paths: ["a.mjs"], paths_complete: true, text_complete: true }] };
  const { snapshot } = normalize(fromConnector([snap]));
  assert.deepEqual(snapshot.gaps, ["issues_incomplete", "pulls_incomplete"]);
  assert.deepEqual(snapshot.pulls[0].links.closes, [1]);
  // A snapshot that does not say whether its text is whole counts as cut.
  const { truncated: _, ...old } = snap.issue; assert.ok(normalize(fromConnector([{ ...snap, issue: old }])).snapshot.gaps.includes("issue_text_truncated"));  
  assert.throws(() => fromConnector([snap, { ...snap, repo: "example/two" }]), (e) => e.kind === "usage");
});
test("repository facts resolve, and private paths are never read", (t) => {
  const r = repository(t, { "src/a.mjs": "export const LIMIT_A = 5;\n// TODO: later\n", "evaluation/answers.md": "# Secret\n", ".env": "K=1\n", "docs/u.md": "# Größe\n\n`LIMIT_A` is 5 é\n", "package.json": "{\"dependencies\":{\"left\":\"1.2.3\"}}\n" });
  const f = readRepository({ clone: r.dir, name: REPO, rev: r.head });
  assert.deepEqual(Object.keys(f.data.files).sort(), ["docs/u.md", "package.json", "src/a.mjs"]);
  assert.equal(f.data.dependencies[0].range, "1.2.3");
  assert.equal(f.data.debt.length, 1);
  const v = f.data.documents[0].values[0], c = f.cite("docs/u.md", v.span);
  assert.equal(c.start_line, 3);
  assert.equal(f.check(c), null);
  assert.equal(f.check({ ...c, span_sha256: "0".repeat(64) }), "span_mismatch");
  assert.equal(f.check({ ...c, commit: "1".repeat(40) }), "commit_not_available");
  assert.equal(f.digest, readRepository({ clone: r.dir, name: REPO, rev: r.head }).digest);
});
test("an index of another revision is refused", (t) => {
  const r = repository(t, { "a.mjs": "export {};\n" }), f = readRepository({ clone: r.dir, name: REPO, rev: r.head }), index = indexFor(f);
  assert.doesNotThrow(() => readRepository({ clone: r.dir, name: REPO, rev: r.head, index }));
  const next = commit(r.dir, "Next", [put("b.mjs", "export {};\n")]);
  assert.throws(() => readRepository({ clone: r.dir, name: REPO, rev: next, index }), (e) => e.kind === "drift");
});
test("the catalog names every kind and separates unknown from empty", (t) => {
  const r = repository(t, { "a.mjs": "export {};\n" }), f = readRepository({ clone: r.dir, name: REPO, rev: r.head }), s = backlog([issue(1)]);
  const none = catalog(s), some = catalog(s, f), all = catalog(s, readRepository({ clone: r.dir, name: REPO, rev: r.head, index: indexFor(f) }));
  assert.deepEqual(Object.keys(none), [...KINDS]);
  assert.deepEqual([none.file.known, none.requirement.records.length], [false, 1]);
  assert.deepEqual([some.symbol.known, some.symbol.reason, some.debt.known], [false, "code_index_not_supplied", true]);
  assert.deepEqual([all.symbol.known, all.symbol.records.length], [true, 0]);
  assert.equal(all.ci.reason, "no_checks_supplied");
});
