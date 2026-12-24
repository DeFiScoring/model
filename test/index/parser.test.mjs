import test from "node:test";
import assert from "node:assert/strict";
import { extractFacts } from "../../src/index/facts.mjs";
import { queryTables } from "../../src/index/sql.mjs";
import { JS_CASES, SQL_CASES } from "./parser-cases.mjs";

const sorted = (list) => [...new Set(list)].sort();
const EXT = { javascript: "js", typescript: "ts", tsx: "tsx" };

for (const c of JS_CASES) test(`parser: ${c.name}`, () => {
  const f = extractFacts(`a.${EXT[c.language]}`, c.language, Buffer.from(c.text));
  assert.deepEqual(f.errors, []);
  assert.deepEqual(sorted(f.symbols.map((s) => s.name)), sorted(c.symbols));
  assert.deepEqual(sorted(f.imports.map((i) => i.specifier)), sorted(c.imports));
  assert.deepEqual(sorted(f.exports.map((x) => x.name)), sorted(c.exports));
  assert.deepEqual(sorted(f.calls.filter((x) => x.status === "known").map((x) => `${x.from}->${x.callee.join(".")}`)), sorted(c.calls));
});

for (const c of SQL_CASES) test(`SQL: ${c.name}`, () => {
  const f = extractFacts("migrations/0001.sql", "sql", Buffer.from(c.text));
  assert.deepEqual(f.schema.map((x) => `${x.op}:${x.table}`), c.facts);
});

test("damaged source yields a recorded error, not a failure or a silent pass", () => {
  assert.ok(extractFacts("a.js", "javascript", Buffer.from("export function ok() {}\nfunction (((\n")).errors.length);
  assert.equal(extractFacts("a.js", "javascript", Buffer.from([0xff, 0xfe, 0x41])).unreadable, "not-utf8");
  assert.deepEqual(extractFacts("migrations/a.sql", "sql", Buffer.from("CREATE TABLE")).schema.map((s) => s.op), ["unreadable"]);
});

test("query tables: prose, computed names, engine tables and row-value sources", () => {
  assert.equal(queryTables("Select one of these from the list"), null);
  assert.equal(queryTables("update your settings"), null);
  assert.deepEqual(queryTables("SELECT * FROM \uFFFC WHERE a = 1"), { tables: [], computed_table: true });
  assert.deepEqual(queryTables("SELECT name FROM sqlite_master, json_each(?)").tables, []);
  assert.deepEqual(queryTables("UPDATE a SET x = 1 WHERE EXISTS (SELECT 1 FROM b, c AS d WHERE 1)").tables.map((t) => `${t.mode}:${t.table}`), ["write:a", "read:b", "read:c"]);
});
