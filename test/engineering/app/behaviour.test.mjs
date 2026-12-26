import test from "node:test";
import assert from "node:assert/strict";
import { behaviour } from "../../../src/engineering/app/behaviour.mjs";
import { conflicts } from "../../../src/engineering/app/dependencies.mjs";
import { completion } from "../../../src/engineering/app/families.mjs";
import { migrationOnRows } from "../../../src/engineering/app/probes.mjs";
import { classify } from "../../../src/engineering/failure.mjs";

const T = "test/x.test.mjs", P = "src/x.mjs";
function compare(before, after, call) {
  const files = new Map([["package.json", '{"type":"module"}'], [P, before], [T, `import test from "node:test";\nimport * as x from "../src/x.mjs";\ntest("t", async () => { await ${call}; });\n`]]);
  return behaviour({ name: "example/x", tree: { files }, patch: { files: [{ path: P, after, before_blob: "a" }] }, tests: [T] });
}

test("a difference that no test covers is shown with its input, and equal code raises nothing", () => {
  const sort = "export const sorted = (l) => [...l].sort((a, b) => a - b);\n", call = "x.sorted([3, 1, 2])";
  const same = compare(sort, "export function sorted(list) {\n  return list.toSorted((a, b) => a - b);\n}\n", call); assert.deepEqual(same.found, []); assert.ok(same.compared > 10);
  assert.match(compare(sort, "export const sorted = (l) => l.sort((a, b) => a - b);\n", call).found[0].text, /changes the objects of its caller/);
  const max = compare("export const last = (l) => l.at(-1) ?? null;\n", "export const last = (l) => { if (!l.length) throw new RangeError('empty'); return l.at(-1); };\n", call.replace("sorted", "last"));
  assert.match(max.found[0].text, /now fails for \d+ inputs that worked.*last\(\[\]\) gives null before and throws RangeError: empty now/);
});

test("code that uses chance is compared with the same random numbers, late answers end, and code without a copyable input is a question", () => {
  const chance = (after) => compare("export const f = (a) => a + Math.random();\n", after, "x.f(1)").found;
  assert.deepEqual(chance("export const f = (a) => { const r = Math.random(); return a + r; };\n"), []); assert.match(chance("export const f = (a) => a + Math.random() + 1;\n")[0].text, /another answer/);
  const never = "let n = 0;\nexport const f = () => (n += 1);\n"; assert.match(compare(never, `${never}// More.\n`, "x.f(1)").found[0].text, /never the same/);
  assert.match(compare("export const f = async (a) => a;\n", "export const f = (a) => (a > 1 ? new Promise(() => {}) : a);\n", "x.f(1)").found[0].text, /throws no answer now/);
  for (const call of ["x.f({ get: () => 1 })", "Promise.resolve()"]) assert.match(compare("export const f = (a) => a.get();\n", "export const f = (a) => a.get() + 0;\n", call).found[0].text, /could not be compared/);
});

test("the comparison cannot write, start a process or reach outside its copy", () => {
  const evil = 'import { readFileSync, writeFileSync } from "node:fs";\nexport const f = (a) => { try { writeFileSync("/tmp/dsi-x", "x"); return "wrote"; } catch {} try { readFileSync("/etc/passwd"); return "read"; } catch { return a; } };\n';
  assert.deepEqual(compare("export const f = (a) => a;\n", evil, "x.f(1)").found, []);
});

const TABLES = ["CREATE TABLE a (id INTEGER PRIMARY KEY, name TEXT NOT NULL, state TEXT NOT NULL CHECK (state IN ('new', 'old')));", "CREATE TABLE b (id INTEGER PRIMARY KEY, a_id INTEGER NOT NULL REFERENCES a (id) ON DELETE CASCADE);"];
function migrate(sql) {
  const tree = { files: new Map(TABLES.map((s, i) => [`migrations/000${i + 1}_t.sql`, s])) }, patch = { files: [{ path: "migrations/0003_n.sql", after: sql, diff: "", before_blob: null }] }, rows = migrationOnRows({ tree, patch });
  return [rows.status, completion("d1_migration", { tree, patch, rows }).find((c) => c.id === "migration_keeps_data").passed, rows.findings[0]?.text ?? null];
}
const COPY = (state, ids = "id, ") => `CREATE TABLE n (id INTEGER PRIMARY KEY, name TEXT NOT NULL, state TEXT NOT NULL${state}); INSERT INTO n (${ids}name, state) SELECT ${ids}name, state FROM a;`, RULE = " CHECK (state IN ('new', 'old', 'gone'))";
const B = "CREATE TABLE m (id INTEGER PRIMARY KEY, a_id INTEGER NOT NULL); INSERT INTO m SELECT * FROM b; DROP TABLE b;", BACK = "ALTER TABLE n RENAME TO a; CREATE TABLE b (id INTEGER PRIMARY KEY, a_id INTEGER NOT NULL REFERENCES a (id) ON DELETE CASCADE); INSERT INTO b SELECT * FROM m; DROP TABLE m;";

test("a rebuilt table passes only when rows, numbers, links and rules survive", () => {
  assert.deepEqual(migrate(`${COPY(RULE)} ${B} DROP TABLE a; ${BACK}`), ["passed", true, null]);
  assert.match(migrate(`${COPY(RULE)} DROP TABLE a; ALTER TABLE n RENAME TO a;`)[2], /lost|gone/);
  assert.match(migrate(`${COPY("")} ${B} DROP TABLE a; ${BACK}`)[2], /accepts values for `state`/);
  assert.equal(migrate(`${COPY(RULE, "")} ${B} DROP TABLE a; ${BACK}`)[1], false);
  assert.deepEqual(migrate("UPDATE a SET name = lower(name);").slice(0, 2), ["failed", false]);
  assert.deepEqual(migrate("ALTER TABLE a ADD COLUMN size TEXT; UPDATE a SET size = name;"), ["passed", true, null]);
  assert.match(migrate("ALTER TABLE a ADD COLUMN size TEXT;")[2], /no value in the new column/);
  assert.deepEqual(migrate("ATTACH 'x' AS y; DROP TABLE a;").slice(0, 2), ["not_run", false], "what was not checked does not pass");
});

test("without a lock file only a manifest with nothing else to refuse is accepted", () => {
  const ask = (manifest) => conflicts(new Map([["package.json", JSON.stringify(manifest)]]), { package: "p", from: "1.0.0", to: "2.0.0" });
  assert.deepEqual(ask({ dependencies: { p: "1.0.0" } }), []);
  for (const m of [{ dependencies: { p: "1.0.0", q: "1.0.0" } }, { dependencies: { p: "^1.0.0" } }, { dependencies: { p: "3.0.0" } }, { dependencies: { p: "1.0.0" }, overrides: {} }, {}]) assert.equal(ask(m).length, 1, JSON.stringify(m));
});

test("a system error and an error made by a test are told apart, and so are a hanging test and a broken one", () => {
  const run = (error) => ({ file: T, state: "failed", tests: [{ name: "t", state: "failed", error: { name: "Error", message: "m", ...error } }] }), kind = (error) => classify({ runs: [run(error), run(error), run(error)] }).kind;
  assert.equal(kind({ code: "ECONNREFUSED", stack: "Error: m\n    at TCPConnectWrap.afterConnect [as oncomplete] (node:net:1:2)" }), "environment");
  assert.equal(kind({ code: "ECONNREFUSED", stack: "Error: m\n    at load (test/support/s.mjs:3:4)\n    at read (src/x.mjs:1:2)" }), "code");
  assert.equal(kind({ code: "ERR_TEST_FAILURE", kind: "testTimeoutFailure", stack: null }), "code");
  assert.equal(kind({ code: "X", stack: "Error: m\n    at Object.<anonymous> (test/x.test.mjs:3:4)" }), "test_or_fixture");
});
