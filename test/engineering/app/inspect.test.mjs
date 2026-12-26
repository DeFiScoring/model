import test from "node:test";
import assert from "node:assert/strict";
import { inspect } from "../../../src/engineering/app/inspect.mjs";
import { migrationOnRows, stable, unnoticed } from "../../../src/engineering/app/probes.mjs";
import { makePatch } from "../../../src/engineering/patch.mjs";

const treeOf = (files) => ({ files: new Map(Object.entries(files)), blobs: new Map(Object.keys(files).map((p) => [p, "b"])), modes: new Map() });
const change = (before, after) => { const tree = treeOf(before); return { tree, patch: makePatch({ repo: "example/a", base: "a".repeat(40), tree, changes: new Map(Object.entries(after)) }) }; };
const look = (family, text, { before = "", test: t = null, inputs = {}, path = "src/a.mjs" } = {}) => inspect({ family, inputs, ...change({ [path]: before }, { [path]: text }), test: t && { path: "test/r.test.mjs", text: t } }).map((x) => `${x.level}:${x.id}`);

test("silence after an error is refused, and another value is a question", () => {
  for (const [text, want] of [
    ["try { a(); } catch { /* nothing */ }", ["refuse:silent_failure"]], ["function f() {\n  try { return a(); }\n  catch (error) {\n    return null;\n  }\n}", ["refuse:silent_failure"]], ["a().catch(function () {});", ["refuse:silent_failure"]], ["a().catch(() => ({}));", []],
    ["try { a(); } catch (e) { log(e); }", []], ["try { a(); } catch { throw new Error(\"x\"); }", []], ["function f() { try { return a(); } catch { return { status: 503 }; } }", ["question:silent_failure"]], ["const s = \"catch {}\";", []],
  ]) assert.deepEqual(look("node_service", text), want, text);
});
test("a value that outlives a request is found however it is written", () => {
  for (const text of ["const seen = {};\nexport default { fetch(r) { seen[r.url] = 1; } };", "const seen = [];\nexport const f = (x) => { seen.push(x); };", "export const state = { n: 0 };\nexport function f() { state.n += 1; }", "let n = 0;\nexport function f() { n++; }"]) assert.deepEqual(look("cloudflare_worker", text), ["refuse:shared_state"], text);
  for (const text of ["const TABLE = { a: 1 };\nexport const f = (x) => TABLE[x];", "export function f() { const seen = []; seen.push(1); }"]) assert.deepEqual(look("cloudflare_worker", text), [], text);
  assert.deepEqual(look("typescript_javascript", "let n = 0;\nexport function f() { n++; }"), []);
});
test("a request without a time limit is refused in a service", () => {
  assert.deepEqual(look("node_service", "await fetch(url);"), ["refuse:unbounded_call"]); assert.deepEqual(look("queue_job", "await fetch(url, { method: \"POST\" });"), ["refuse:unbounded_call"]);
  assert.deepEqual(look("node_service", "await fetch(url, { signal: AbortSignal.timeout(500) });"), []); assert.deepEqual(look("node_service", "await fetch(url, options);"), ["question:unbounded_call"]); assert.deepEqual(look("cloudflare_worker", "await env.ASSETS.fetch(request);"), []);
});
test("the lifetime of a cache entry fits the request", () => {
  const at = (options) => look("kv_cache", `await kv.put(k, v${options});`, { inputs: { max_age_seconds: 300 } });
  assert.deepEqual([at(""), at(", { expirationTtl: 301 }"), at(", { expirationTtl: 30 }"), at(", { expirationTtl: 300 }"), at(", { expirationTtl: ttl }"), at(", { metadata: 1 }")], [["refuse:cache_time"], ["refuse:cache_time"], ["refuse:cache_time"], [], ["question:cache_time"], ["question:cache_time"]]);
});
test("an answer copied from the test is refused, and a shared value is a question", () => {
  const t = "test(\"x\", () => { assert.equal(f(21, 9), 3); assert.equal(g(\"usd\"), \"two\"); });";
  for (const text of ["if (n === 21) return 3;", "if (size > 1 && 21 === n) { return 3; }", "const r = n === 21 ? 3 : 4;", "switch (n) { case 21: return 3; default: return 1; }", "if (c === \"usd\") { answer = \"two\"; }"]) assert.deepEqual(look("ci_failure", `function f(n, size, c) { ${text} }`, { test: t }), ["refuse:one_case_answer"], text);
  assert.deepEqual(look("ci_failure", "const NAMES = { usd: \"two\" };", { test: t }), ["question:one_case_answer"]); assert.deepEqual(look("ci_failure", "function f(c) { if (c === \"usd\") return g(c); }", { test: t }), ["question:one_case_answer"]);
  assert.deepEqual(look("ci_failure", "function f(n) { if (n === 7) return 3; }", { test: t }), []);
});
test("a missing wait, a double cast and a lost guard are seen", () => {
  assert.deepEqual(look("node_service", "async function save() {}\nexport function f() {\n  save();\n}"), ["question:not_awaited"]); assert.deepEqual(look("node_service", "async function save() {}\nexport async function f() {\n  await save();\n}"), []);
  assert.deepEqual(look("typescript_javascript", "const a = b as unknown as Thing;", { path: "src/a.ts" }), ["refuse:type_escape"]); assert.deepEqual(look("typescript_javascript", "const a: string = \"any\";", { path: "src/a.ts" }), []);
  assert.deepEqual(look("typescript_javascript", "function f(x) {\n  return x;\n}", { before: "function f(x) {\n  if (!x) throw new Error();\n  return x;\n}" }), ["question:guard_removed"]);
  assert.deepEqual(look("typescript_javascript", "function ("), ["refuse:syntax"]);
  // Old code is not the fault of the patch.
  assert.deepEqual(look("node_service", "try { a(); } catch {}\nb();\n", { before: "try { a(); } catch {}\n" }), []);
});

const migrate = (old, sql) => { const r = migrationOnRows(change({ "migrations/0001_a.sql": old }, { "migrations/0002_b.sql": sql })); return [r.status, ...r.findings.map((f) => f.level)]; };
test("a migration runs on tables with rows, and old code can still write", () => {
  const T = "CREATE TABLE a (id INTEGER PRIMARY KEY, name TEXT NOT NULL, note TEXT);";
  assert.deepEqual(migrate(T, "ALTER TABLE a ADD COLUMN unit TEXT NOT NULL DEFAULT 'x';"), ["passed"]);
  assert.deepEqual(migrate(T, "CREATE UNIQUE INDEX one_note ON a (coalesce(note, ''));\nCREATE UNIQUE INDEX one ON a ((1));"), ["failed", "refuse"]);
  assert.deepEqual(migrate(T, "UPDATE a SET note = 'z' WHERE note IS NULL;"), ["passed", "question"]);
  assert.deepEqual(migrate(T, "ALTER TABLE b ADD COLUMN x TEXT;"), ["failed", "refuse"]);
  assert.deepEqual(migrate(T, "DROP TABLE a;"), ["failed", "refuse"]);
  assert.deepEqual(migrate(T, "ATTACH 'b' AS b;"), ["not_run", "question"]);
  assert.deepEqual(migrate("CREATE TABLE a (kind TEXT NOT NULL CHECK (kind IN ('p', 'q')));", "ALTER TABLE a ADD COLUMN x TEXT;"), ["passed", "question"]);
  assert.deepEqual(migrate(T, "UPDATE a SET note = (WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT max(n) FROM r) WHERE id = 1;"), ["not_run", "question"]);
});
test("old code that can no longer write is found", () => {
  assert.deepEqual(migrate("CREATE TABLE a (id INTEGER PRIMARY KEY, name TEXT NOT NULL);", "ALTER TABLE a ADD COLUMN b TEXT;\nCREATE UNIQUE INDEX u ON a (coalesce(b, 'none')) WHERE id > 3;"), ["failed", "refuse"]);
  assert.deepEqual(migrate("CREATE TABLE a (id INTEGER PRIMARY KEY, name TEXT NOT NULL);", "ALTER TABLE a ADD COLUMN b TEXT;\nCREATE UNIQUE INDEX u ON a (coalesce(b, 'none')) WHERE id > 99;")[0], "passed");
  assert.deepEqual(migrate("CREATE TABLE a (id INTEGER PRIMARY KEY, name TEXT NOT NULL);", "CREATE UNIQUE INDEX u ON a (length(name) > 0) WHERE id >= 3;"), ["failed", "refuse"]);
});

const TEST = "import test from \"node:test\";\nimport assert from \"node:assert/strict\";\nimport { f } from \"../src/a.mjs\";\ntest(\"doubles\", () => assert.equal(f(2), 4));\n";
test("a part of the change that no test notices is named", () => {
  const before = "export function f(x) {\n  return x;\n}\n\nexport function g(x) {\n  return x;\n}\n", { tree, patch } = change({ "src/a.mjs": before, "test/a.test.mjs": TEST }, { "src/a.mjs": before.replace("return x", "return x * 2").replace(/return x;\n\}\n$/, "return x + 1;\n}\n") });
  assert.deepEqual(unnoticed({ name: "example/a", tree, patch, tests: ["test/a.test.mjs"] }), { found: [{ path: "src/a.mjs", line: 6 }], not_checked: 0 });
});
test("a result that changes between runs is not stable", () => {
  let n = 0; const run = () => ({ state: (n += 1) === 2 ? "failed" : "passed", tests: [] });
  assert.equal(stable({ name: "example/a", files: new Map(), testFile: "x", run }), false); assert.equal(stable({ name: "example/a", files: new Map(), testFile: "x", run: () => ({ state: "passed", tests: [] }) }), true);
});

test("a conversion to a binary number is a question in financial code and nowhere else", () => {
  const ask = (family, text) => look(family, text);
  for (const text of ["export const a = (x) => Number(x);\n", "export const a = (x) => new Number(x);\n"]) assert.deepEqual(ask("financial_calculation", text), ["question:to_binary"], text);
  assert.deepEqual(ask("node_service", "export const a = (x) => Number(x);\n"), []); assert.deepEqual(ask("financial_calculation", "export const a = (x) => Number.isInteger(x);\n"), []);
});
