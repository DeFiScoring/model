import test from "node:test";
import assert from "node:assert/strict";
import { FAMILIES, completion, requestProblems, scopeProblems, template, unsafeStatements } from "../../../src/engineering/app/families.mjs";
import { conflicts, satisfies } from "../../../src/engineering/app/dependencies.mjs";
import { referenceProblems } from "../../../src/engineering/app/documents.mjs";
import { FIXTURES, LOCKED, filesOf, requestOf } from "../../../src/engineering/app/evaluation/fixtures.mjs";
import { SCENARIOS } from "../../../src/engineering/app/evaluation/scenarios.mjs";
import { makePatch } from "../../../src/engineering/patch.mjs";
import { code } from "./kit.mjs";

const base = "a".repeat(40);
const patchOf = (before, after) => ({ tree: { files: new Map(Object.entries(before)) }, patch: makePatch({ repo: "example/x", base, tree: { files: new Map(Object.entries(before)), blobs: new Map(Object.keys(before).map((p) => [p, "b".repeat(40)])), modes: new Map() }, changes: new Map(Object.entries(after)) }) });

test("twelve families have a fixture, a wrong candidate and a hidden test", () => {
  assert.equal(Object.keys(FAMILIES).length, 12);
  assert.deepEqual(Object.keys(FIXTURES), Object.keys(FAMILIES));
  for (const f of Object.values(FIXTURES)) assert.ok(f.wrong.length && f.oracle && f.title);
  assert.ok(SCENARIOS.length >= 20 && new Set(SCENARIOS.map((s) => s.id)).size === SCENARIOS.length);
});

test("a request says everything that its family needs", () => {
  for (const [id, f] of Object.entries(FAMILIES)) {
    const r = requestOf(id, base);
    assert.deepEqual([requestProblems(r), scopeProblems(r)], [[], []], id);
    for (const k of Object.keys(f.inputs)) assert.deepEqual(requestProblems({ ...r, inputs: { ...r.inputs, [k]: undefined } }), [`input_${k}`]);
    for (const c of f.cases) assert.deepEqual(requestProblems({ ...r, cases: { ...r.cases, [c]: " " } }), [`case_${c}`]);
    assert.deepEqual(requestProblems({ ...r, inputs: { ...r.inputs, extra: 1 } }), ["unknown_input"]);
  }
  const r = requestOf("node_service", base);
  for (const [change, problem] of [[{ base: "main" }, "base_must_be_a_full_commit"], [{ issue: "7" }, "issue_required"], [{ targets: ["../x.mjs"] }, "targets_required"], [{ write: [] }, "write_scope_required"], [{ test: undefined }, "test_required"], [{ approve: true }, "unknown_field"]]) assert.deepEqual(requestProblems({ ...r, ...change }), [problem]);
  assert.deepEqual(requestProblems(null), ["not_an_engineering_request"]);
  assert.throws(() => requestProblems({ ...r, family: "toString" }), code("unsupported_family"));
});

test("each family writes only its own kind of file", () => {
  assert.deepEqual(scopeProblems({ ...requestOf("documentation", base), write: ["docs/", "src/"] }), ["outside_family_scope:src/"]);
  assert.deepEqual(scopeProblems({ ...requestOf("dependency_upgrade", base), write: ["src/", "package.json"] }), ["outside_family_scope:package.json"]);
  assert.deepEqual(scopeProblems({ ...requestOf("node_service", base), write: ["src/other.mjs"] }), ["target_outside_write_scope:src/server.mjs"]);
});

test("a template names everything and is not valid before it is filled in", () => {
  for (const [id, f] of Object.entries(FAMILIES)) {
    const t = template(id), bad = requestProblems(t.request);
    assert.ok(bad.includes("issue_required") && bad.includes("base_must_be_a_full_commit"));
    assert.deepEqual(Object.keys(t.request.inputs), Object.keys(f.inputs));
    for (const c of f.cases) assert.ok(t.request.test.content.includes(JSON.stringify(t.request.cases[c])));
  }
});

test("a migration may add, but not remove, rewrite or fail on existing rows", () => {
  for (const ok of ["CREATE TABLE a (id INTEGER);", "CREATE UNIQUE INDEX i ON a (b);", "ALTER TABLE a ADD COLUMN b TEXT;", "alter table a add column b text not null default 'DROP';", "UPDATE a SET b = 1 WHERE b IS NULL; -- DROP TABLE a", "UPDATE a SET b = coalesce(c, 'x,y') WHERE b IS NULL"]) assert.deepEqual(unsafeStatements(ok), [], ok);
  for (const bad of ["DROP TABLE a", "ALTER TABLE a DROP COLUMN b", "ALTER TABLE a RENAME TO b", "ALTER TABLE a ADD COLUMN b TEXT NOT NULL", "ALTER TABLE a ADD COLUMN b TEXT NOT NULL DEFAULT NULL", "DELETE FROM a", "UPDATE a SET b = 1", "CREATE TABLE b AS SELECT * FROM a", "PRAGMA writable_schema = 1", "/* ok */ DROP /* x */ TABLE a", "CREATE TABLE b (id INTEGER); DROP TABLE a",
    "CREATE INDEX i ON a (b) WHERE b <> '--'; DELETE FROM a", "CREATE INDEX i ON a (b) WHERE b <> '/*'; DELETE FROM a; -- */", "CREATE TABLE c (\"--\" TEXT); DELETE FROM a", "UPDATE a SET b = 'x', c = substr(c, 1, 3) WHERE b IS NULL", "UPDATE a SET c = 1 WHERE b IS NULL", "UPDATE a SET b = 1 WHERE c = 2 OR b IS NULL"]) assert.equal(unsafeStatements(bad).length, 1, bad);
});

test("each completion check finds its problem in product code and ignores tests", () => {
  const failing = (family, text, path = "src/a.mjs") => completion(family, patchOf({ [path]: "\n" }, { [path]: `${text}\n` })).filter((c) => !c.passed).map((c) => c.id);
  for (const [family, text, id] of [
    ["typescript_javascript", "const a = b as any;", "no_type_escape"], ["typescript_javascript", "// @ts-expect-error", "no_type_escape"], ["node_service", "try { a(); } catch (e) { }", "no_swallowed_error"], ["node_service", "await a().catch(() => null);", "no_swallowed_error"],
    ["cloudflare_worker", "const seen = new Map();", "no_state_between_requests"], ["queue_job", "export let count = 0;", "no_state_between_requests"], ["kv_cache", "await kv.put(k, v);", "cache_entries_expire"], ["financial_calculation", "const x = parseFloat(y);", "no_binary_fractions"],
    ["financial_calculation", "const x = y * 0.1;", "no_binary_fractions"], ["frontend_regression", "el.innerHTML = text;", "no_raw_html"],
  ]) { assert.deepEqual(failing(family, text), [id], text); assert.deepEqual(failing(family, text, "test/a.test.mjs"), [], "a test"); }
  for (const [family, text] of [["cloudflare_worker", "  const seen = new Map();"], ["kv_cache", "await kv.put(k, v, { expirationTtl: 60 });"], ["node_service", "try { a(); } catch (e) { log(e); }"], ["financial_calculation", "const x = (y * 5n) / 7n;"]]) assert.deepEqual(failing(family, text), [], text);
  // A line that was there before is not the fault of the patch.
  assert.deepEqual(completion("cloudflare_worker", patchOf({ "src/a.mjs": "let n = 0;\n" }, { "src/a.mjs": "let n = 0;\nn;\n" })).filter((c) => !c.passed), []);
  assert.deepEqual(completion("dependency_upgrade", patchOf({ "package.json": "{}" }, { "package.json": "{ }" })).filter((c) => !c.passed).map((c) => c.id), ["manifest_is_unchanged"]);
});

test("a new migration has the next number and old ones stay as they are", () => {
  const old = { "migrations/0001_a.sql": "CREATE TABLE a (id INTEGER);\n" }, bad = (after) => completion("d1_migration", patchOf(old, after)).filter((c) => !c.passed).map((c) => c.id), add = "ALTER TABLE a ADD COLUMN b TEXT;\n";
  assert.deepEqual(bad({ "migrations/0002_b.sql": add }), []);
  for (const after of [{ "migrations/0003_b.sql": add }, { "migrations/0001_b.sql": add }, { "migrations/0001_a.sql": add }, { "migrations/0002_b.sql": add, "migrations/0003_c.sql": add }, { "src/a.mjs": "1;\n" }]) assert.deepEqual(bad(after), ["migration_is_new_and_next"]);
});

test("a range that is not understood never counts as a fit", () => {
  for (const [v, r, x] of [["2.0.0", "^1.0.0", false], ["1.9.0", "^1.2.0", true], ["1.1.0", "^1.2.0", false], ["0.3.0", "^0.2.0", false], ["0.0.4", "^0.0.3", false], ["1.2.9", "~1.2.3", true], ["1.3.0", "~1.2.3", false], ["2.0.0", "^1.0.0 || ^2.0.0", true], ["2.0.0", ">=1.5.0", true], ["2.0.0", "<2", false], ["2.0.0", "1.x", null], ["2.0.0", "^1.0.0 || latest", null], ["2.0.0-rc.1", "^2.0.0", null], ["2.0.0", undefined, null], ["1.0.0", "*", true]]) assert.equal(satisfies(v, r), x, `${v} ${r}`);
  const files = new Map(Object.entries(filesOf("dependency_upgrade", { "package-lock.json": LOCKED }))), want = { package: "example-format", from: "1.4.0", to: "2.0.0" };
  assert.deepEqual(conflicts(files, want), [{ by: "example-table", range: "^1.0.0", fits: false }]);
  assert.deepEqual(conflicts(files, { ...want, to: "1.5.0" }), []);
  assert.equal(conflicts(files, { ...want, from: "1.3.0" })[0].fits, false, "another version is installed");
  assert.equal(conflicts(new Map(), want)[0].fits, null, "without a lock file nothing is known");
});

test("a reference must point to a file of the revision", () => {
  const files = new Map([["docs/a.md", "[x](b.md) [y](../src/x.mjs#L1) [web](https://example.invalid/z.md) [here](#top) `src/x.mjs` `src/y.mjs` [z](../../out.md)\n```\n`src/none.mjs`\n```\n[dir](../src/)"], ["src/x.mjs", ""]]);
  assert.deepEqual(referenceProblems(files, "docs/a.md"), [{ line: 1, target: "b.md" }, { line: 1, target: "../../out.md" }, { line: 1, target: "src/y.mjs" }]);
});
