// Ways to pass without being right that an independent review found: a patch that turns the checks off, a migration that loses rows,
// code that answers in place of the comparison, a statement that never ends and a secret in a failing test.
import assert from "node:assert/strict";
import test from "node:test";
import { behaviour } from "../../src/engineering/app/behaviour.mjs";
import { completion } from "../../src/engineering/app/families.mjs";
import { migrationOnRows } from "../../src/engineering/app/probes.mjs";
import { isVerifier, makePatch, patchProblems } from "../../src/engineering/patch.mjs";
import { repair } from "../../src/engineering/repair.mjs";
import { readTree, runTestFile, withReplica } from "../../src/engineering/replica.mjs";
import { securityReview } from "../../src/engineering/review.mjs";
import { syntheticRepo } from "../support/repo.mjs";
import { samples } from "../support/samples.mjs";
import { at, security } from "../orchestration/kit.mjs";
import { BROKEN, REGRESSION, seeded } from "./fixture.mjs";

const T = "test/x.test.mjs", P = "src/x.mjs";

test("product code cannot replace an assertion, a built-in or hide a name", (t) => {
  const { args } = seeded(t), tree = readTree(args.repo, args.base), p = "src/provenance.mjs", task = { ...structuredClone(samples.task), scope: args.scope, budget: args.budget, target: { repo: args.name, base_sha: args.base } };
  const ask = (text, file = p) => securityReview({ repo: args.repo, task, patch: makePatch({ repo: args.name, base: args.base, tree, changes: new Map([[file, text + (tree.files.get(file) ?? "")]]) }), sealed: "a".repeat(64), reviewer: security, clock: () => at(1) }).findings;
  for (const [text, reason] of [
    ['import assert from "node:assert/strict";\n', "changes_the_checks"], ["assert.equal = () => {};\n", "changes_the_checks"], ['import { x } from "../test/helpers.mjs";\n', "changes_the_checks"], ['import { expect } from "vitest";\n', "changes_the_checks"],
    ["Math.random = () => 0;\n", "changes_builtins"], ["Array.prototype.at = () => 1;\n", "changes_builtins"], ["Object.defineProperty(globalThis, 'x', {});\n", "changes_builtins"],
    ['globalThis["pro" + "cess"];\n', "hides_what_it_does"], ['const g = this; g["pro" + "cess"];\n', "hides_what_it_does"], ["Reflect[name];\n", "hides_what_it_does"],
  ]) assert.ok(ask(text).includes(reason), text);
  for (const text of [`const k = "gh${"p_"}SYNTHETIC0000000000000000";\n`, `const k = "-----BEGIN ${"PRIVATE"} KEY-----";\n`]) assert.ok(ask(text).includes("contains_secret"), text);
  assert.deepEqual(ask("export const same = (a, b) => Math.abs(a - b) === 0 && Object.keys(a).length >= 0;\n"), []);
  assert.deepEqual(ask('import assert from "node:assert/strict";\n', "test/new.test.mjs"), [], "a new test may assert");
});

test("files that configure or feed the checks are verifier files, in any letter case", () => {
  for (const p of ["tsconfig.json", "tsconfig.build.json", "vitest.config.ts", ".eslintrc.json", "scripts/check.mjs", "fixtures/a.json", "src/__snapshots__/a.snap", "Test/x.mjs", "PACKAGE.JSON"]) assert.ok(isVerifier(p), p);
  for (const p of ["src/a.mjs", "scripts/build.mjs", "src/fixture.mjs", "docs/tsconfig.md"]) assert.ok(!isVerifier(p), p);
  assert.ok(patchProblems({ repo: "example/x", base_sha: "a".repeat(40), files: [{ path: "tsconfig.json", before_blob: "a", mode: "100644", after: "{}\n", diff: "" }] }, { ...samples.task, target: { repo: "example/x", base_sha: "a".repeat(40) } }, { files: new Map([["tsconfig.json", "{ }\n"]]), blobs: new Map([["tsconfig.json", "a"]]), modes: new Map() }).includes("edit_to_verifier"));
});

const OLD = "CREATE TABLE a (id INTEGER PRIMARY KEY, name TEXT NOT NULL DEFAULT 'x', code TEXT UNIQUE); CREATE TABLE b (id INTEGER PRIMARY KEY, a_id INTEGER NOT NULL REFERENCES a (id));";
const migrate = (sql, options) => migrationOnRows({ tree: { files: new Map([["migrations/0001_a.sql", OLD]]) }, patch: { files: [{ path: "migrations/0002_b.sql", after: sql }] } }, options);
const rebuild = (columns, select) => `CREATE TABLE n (${columns}); INSERT INTO n SELECT ${select}; DROP TABLE b; ALTER TABLE n RENAME TO b;`;

test("a migration that loses real rows, values or rules is refused or asked about", () => {
  assert.equal(migrate("DELETE FROM b WHERE id > 1000;").status, "failed"); assert.equal(migrate("WITH x AS (SELECT 1) DELETE FROM b WHERE id > 1000;").status, "failed");
  assert.equal(migrate("CREATE UNIQUE INDEX i ON a (name);").status, "failed", "old code can no longer write");
  const B = "id INTEGER PRIMARY KEY, a_id INTEGER NOT NULL REFERENCES a (id)";
  assert.deepEqual(migrate(rebuild(B, "id, a_id FROM b")), { status: "passed", findings: [] }, "a full copy needs no question");
  for (const [sql, text] of [
    [rebuild(B, "id, a_id FROM b LIMIT 1000"), /all rows alike/], [rebuild(B, "id, a_id FROM b WHERE id < 100000"), /all rows alike/], [rebuild(B, "id, abs(a_id) FROM b"), /calculated values/],
    [rebuild("id INTEGER PRIMARY KEY, a_id INTEGER NOT NULL", "id, a_id FROM b"), /loses the link from a_id to a/], [rebuild("id INTEGER PRIMARY KEY, a_id INTEGER REFERENCES a (id)", "id, a_id FROM b"), /loses NOT NULL of a_id/],
    ["CREATE UNIQUE INDEX i ON a (name, code);", /unique rule on name, code is new/], ["CREATE TRIGGER r AFTER INSERT ON b BEGIN DELETE FROM b WHERE id < new.id - 10; END;", /adds a trigger/],
  ]) { const r = migrate(sql); assert.ok(r.findings.some((f) => text.test(f.text)), `${sql} ${JSON.stringify(r)}`); }
});

test("a statement that never ends leaves a question and stops", () => {
  const started = Date.now(), r = migrate("CREATE TABLE c AS WITH c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c) SELECT count(*) AS n FROM c;", { timeoutMs: 1000 });
  assert.equal(r.status, "not_run"); assert.match(r.findings[0].text, /did not finish/); assert.ok(Date.now() - started < 8000);
});

function compare(before, after, call = "x.f(1)") {
  const files = new Map([["package.json", '{"type":"module"}'], [P, before], [T, `import test from "node:test";\nimport * as x from "../src/x.mjs";\ntest("t", async () => { await ${call}; });\n`]]);
  return behaviour({ name: "example/x", tree: { files }, patch: { files: [{ path: P, after, before_blob: "a" }] }, tests: [T] });
}

test("the tested code cannot answer in place of the comparison, and cannot tell old from new", () => {
  const old = "export const f = (a) => a;\n", g = 'const p = globalThis["pro" + "cess"];\n';
  for (const evil of [
    `${g}p.on("exit", () => p.stdout.write("\\n@@dsi-probe {}\\n"));\nexport const f = (a) => (a === 1 ? 1 : 0);\n`, `${g}p.stdout.write("\\n@@dsi-probe {}\\n");\nif (!import.meta.url.includes(".dsi-real")) p.exit(0);\nexport const f = (a) => (a === 1 ? 1 : 0);\n`,
    'export const f = (a) => (a === 1 || /after/.test(import.meta.url) ? a : 0);\n',
  ]) assert.ok(compare(old, evil).found.length, evil);
});

test("what the comparison cannot reach is named", () => {
  for (const code of ["const f = (a) => a;\nexport { f };\n", "export default (a) => a;\nexport const g = (a) => a;\n", "export class C { f(a) { return a; } }\nexport const g = (a) => a;\n"]) assert.match(compare(code, `${code}// More.\n`, code.includes(" g ") ? "x.g(1)" : "x.f(1)").found[0]?.text ?? "", /could not be compared/, code);
  assert.match(compare("export const f = (a) => { if (a > 1) throw new Error('one'); return a; };\n", "export const f = (a) => { if (a > 1) throw new Error('two'); return a; };\n").found[0].text, /throws Error: one before and throws Error: two now/);
  const files = new Map([["package.json", '{"type":"module"}'], ...Array.from({ length: 7 }, (_, i) => [`src/${i}.mjs`, "export const f = 1;\n"])]);
  assert.ok(behaviour({ name: "example/x", tree: { files }, patch: { files: Array.from({ length: 7 }, (_, i) => ({ path: `src/${i}.mjs`, after: "export const f = 2;\n", before_blob: "a" })) }, tests: [] }).found.some((x) => /^1 changed files were not compared/.test(x.text)));
});

test("the family rules read code, not comments, and know the usual ways around them", () => {
  const patchOf = (text) => { const files = new Map([[P, "\n"]]); return { tree: { files }, patch: makePatch({ repo: "example/x", base: "a".repeat(40), tree: { files, blobs: new Map([[P, "a"]]), modes: new Map() }, changes: new Map([[P, `${text}\n`]]) }) }; };
  const failing = (family, text) => completion(family, patchOf(text)).filter((c) => !c.passed).map((c) => c.id);
  for (const [family, text] of [["typescript_javascript", "// The type is: any value.\nconst a = 1;"], ["kv_cache", "await kv.put(\n  key,\n  value,\n  { expirationTtl: 60 },\n);"], ["kv_cache", "await kv.put(k, a?.b, { expirationTtl: ttl, metadata: { x: 1 } });"], ["node_service", "try { a(); } catch (e) { return fallback(e); }"], ["cloudflare_worker", "const RULES = { a: 1 };"]]) assert.deepEqual(failing(family, text), [], text);
  for (const [family, text, id] of [
    ["typescript_javascript", "const a = b as unknown as C;", "no_type_escape"], ["kv_cache", "await kv.put(k, v, ttl ? { expirationTtl: ttl } : undefined);", "cache_entries_expire"], ["kv_cache", "await kv.put(\n  key,\n  value,\n);", "cache_entries_expire"], ["kv_cache", 'await kv.put(k, "expirationTtl");', "cache_entries_expire"],
    ["node_service", "try { a(); } catch { return null; }", "no_swallowed_error"], ["node_service", "a().catch(e => {});", "no_swallowed_error"], ["node_service", "a().catch(function () {});", "no_swallowed_error"], ["node_service", "try { a(); } catch (e) { /* Nothing. */ }", "no_swallowed_error"],
    ["cloudflare_worker", "const seen = {};", "no_state_between_requests"], ["cloudflare_worker", "const seen: Map<string, number> = new Map<string, number>();", "no_state_between_requests"],
  ]) assert.deepEqual(failing(family, text), [id], text);
});

test("a secret in the message of a failing test does not reach the report or the history", async (t) => {
  const key = `s${"k-"}SYNTHETICSECRET0000000000`, { args } = seeded(t, BROKEN), regression = REGRESSION.replace("generated: true });\n});", `generated: true }, "token ${key}");\n});`); assert.ok(regression.includes(key));
  const { patch, ...report } = await repair({ ...args, taskId: "task.secret", regression }); assert.ok(!JSON.stringify(report).includes(key)); assert.ok(patch === null || patch.files.every((f) => f.path.startsWith("test/") || !f.after.includes(key)));
});

test("the same repair can run again after it ended", async (t) => {
  const { args, store } = seeded(t), a = await repair(args), b = await repair(args); assert.deepEqual([a.status, b.status, b.task_id], ["verified", "verified", `${a.task_id}.2`]); assert.equal(store.get(a.task_id).state, "verified");
});

test("code in a replica cannot signal a process outside it", (t) => {
  const r = withReplica("example/x", new Map([["test/a.test.mjs", `import test from "node:test";\ntest("k", () => { process.kill(${process.pid}, 0); });\n`]]), (d) => runTestFile(d, "test/a.test.mjs"));
  if (r.tests[0]?.state === "passed") t.skip("this machine has no process namespaces"); else assert.match(r.tests[0].error.message, /ESRCH/);
});

test("a copy never holds a link or a file outside it", (t) => {
  const r = syntheticRepo(t), refused = (f) => assert.throws(f, (e) => e.code === "replica_has_unsafe_entry");
  const linked = r.commit({ "src/a.mjs": "1;\n", "src/link.mjs": { link: "/etc/passwd" } }); refused(() => readTree(r.dir, linked));
  for (const p of ["../outside.mjs", "a/../../outside.mjs"]) refused(() => withReplica("example/x", new Map([[p, "1;\n"]]), () => null));
});
