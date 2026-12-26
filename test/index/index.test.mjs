import test from "node:test";
import assert from "node:assert/strict";
import { appendFileSync, existsSync, readdirSync } from "node:fs";
import path from "node:path";
import { syntheticRepo, tempDir } from "../support/repo.mjs";
import { buildIndex, updateIndex } from "../../src/index/index.mjs";
import { cite, findSymbols, impact, requireRevision, resolveCitation } from "../../src/index/query.mjs";
import { DEFAULT_POLICY, compilePolicy } from "../../src/index/policy.mjs";
import { loadIndex, saveIndex } from "../../src/index/store.mjs";
import { measure } from "../../src/index/measure.mjs";
import { main } from "../../src/cli/dsi.mjs";

const NAME = "example/app";
const BASE = {
  "package.json": '{"scripts":{"test":"node test/run.mjs"}}',
  "migrations/0001_scores.sql": "CREATE TABLE scores (id TEXT, value TEXT);\nCREATE TABLE old_scores (id TEXT);\n",
  "src/store.js": 'export async function latest(db, id) {\n  return db.prepare("SELECT value FROM scores WHERE id = ?").bind(id).first();\n}\nexport const legacy = (db) => db.prepare("SELECT id FROM old_scores").all();\n',
  "src/handler.js": 'import { latest } from "./store.js";\n// Größe 😀 before the symbol shifts byte offsets\nexport async function handleScore(request, env) {\n  return Response.json(await latest(env.DB, "a"));\n}\n',
  "src/router.js": 'import { handleScore } from "./handler.js";\nexport const ROUTES = [{ method: "GET", path: "/api/v1/scores/{id}", handler: "handleScore" }];\nexport const go = (r, e) => handleScore(r, e);\n',
  "src/lazy.js": 'export async function load(name) {\n  const m = await import("./plugin.js");\n  return m.run(await import(`./plugins/${name}.js`));\n}\n',
  "src/plugin.js": "export const run = (x) => x;\n",
  "assets/client.js": 'fetch("/api/v1/scores/" + encodeURIComponent(id));\n',
  "test/run.mjs": 'import "./score.mjs";\n',
  "test/score.mjs": 'import { handleScore } from "../src/handler.js";\ntest("reads the score", () => handleScore());\n',
  "docs/adr/0001-scores.md": "# Scores\n\nSee `src/store.js` and `migrations/0001_scores.sql`.\n",
};
const has = (index, type, from, to) => index.edges.some((e) => e.type === type && from(e.from) && to(e.to));
const at = (p, s) => (n) => n.path === p && (s === undefined || n.symbol === s);
const table = (t) => (n) => n.table === t;
const route = (p) => (n) => n.route?.path === p;
const gaps = (index, reason) => index.unresolved.filter((u) => u.reason === reason);

test("resolves a client call to its route, handler, table, migration and tests", (t) => {
  const r = syntheticRepo(t);
  const { index } = buildIndex({ repo: r.dir, name: NAME, rev: r.commit(BASE) });
  assert.ok(has(index, "references-route", at("assets/client.js"), route("/api/v1/scores/{}")));
  assert.ok(has(index, "implements-route", at("src/handler.js", "handleScore"), route("/api/v1/scores/{}")));
  assert.ok(has(index, "calls", at("src/handler.js", "handleScore"), at("src/store.js", "latest")));
  assert.ok(has(index, "reads-table", at("src/store.js", "latest"), table("scores")));
  assert.ok(has(index, "migrates", at("migrations/0001_scores.sql"), table("scores")));
  assert.ok(has(index, "tested-by", at("src/handler.js", "handleScore"), at("test/score.mjs")));
  assert.ok(has(index, "cites", at("docs/adr/0001-scores.md"), at("src/store.js")));
  const i = impact(index, "src/store.js#latest");
  // The runner imports the test, so it is affected too.
  assert.deepEqual(i.tests.map((x) => x.path).sort(), ["test/run.mjs", "test/score.mjs"]);
  assert.ok(i.routes.some((x) => x.path === "/api/v1/scores/{}"));
  assert.ok(i.sources.some((x) => x.path === "assets/client.js"));
  assert.ok(!impact(index, "src/plugin.js").tests.length);
});

test("a dynamic import resolves when its path is a literal and is a named gap when it is computed", (t) => {
  const r = syntheticRepo(t);
  const { index } = buildIndex({ repo: r.dir, name: NAME, rev: r.commit(BASE) });
  assert.ok(has(index, "imports", at("src/lazy.js"), at("src/plugin.js")));
  assert.deepEqual(gaps(index, "computed-specifier").map((u) => u.from.path), ["src/lazy.js"]);
});

test("a duplicate symbol is reported and never chosen", (t) => {
  const r = syntheticRepo(t);
  const { index } = buildIndex({ repo: r.dir, name: NAME, rev: r.commit({
    "a.js": "export const pick = 1;\n", "b.js": "export const pick = 2;\n",
    "all.js": 'export * from "./a.js";\nexport * from "./b.js";\n', "use.js": 'import { pick } from "./all.js";\npick();\n',
  }) });
  assert.equal(findSymbols(index, "pick").length, 2);
  assert.ok(gaps(index, "ambiguous-export").length);
  assert.ok(!has(index, "calls", at("use.js"), () => true));
});

test("symlinks, unsafe files and holdouts are excluded by metadata and never followed", (t) => {
  const r = syntheticRepo(t);
  const rev = r.commit({ ...BASE, "src/evil.js": { link: "/etc/passwd" }, "src/up.js": { link: "../../outside.js" }, "src/uses.js": 'import { x } from "./evil.js";\nx();\n', "eval/heldout/answers.js": "export const secretAnswer = 1;\n", "evaluation/tasks.js": "export const secretTask = 1;\n", "test/evaluation/tasks.test.js": "export const secretCase = 1;\n", "src/evaluation/keep.js": "export const keep = 1;\n", ".env": "TOKEN=synthetic\n", "src/bin.js": Buffer.from([0, 1, 2]) });
  const { index } = buildIndex({ repo: r.dir, name: NAME, rev });
  const reason = Object.fromEntries(index.excluded.map((e) => [e.path, e.reason]));
  assert.deepEqual([reason["src/evil.js"], reason["src/up.js"], reason["eval/heldout/answers.js"], reason[".env"]], ["symlink", "symlink", "restricted-heldout", "secret-file"]);
  assert.deepEqual([reason["evaluation/tasks.js"], reason["test/evaluation/tasks.test.js"], reason["src/evaluation/keep.js"]], ["restricted-heldout", "restricted-heldout", undefined]);
  assert.equal(reason["src/bin.js"], "binary");
  assert.ok(!JSON.stringify(index).includes("secretAnswer"));
  assert.ok(gaps(index, "excluded-symlink").some((u) => u.from.path === "src/uses.js"));
  assert.throws(() => cite(r.dir, index, "src/evil.js", { start: 0, end: 1 }), /path_not_indexed/);
});

const RENAMED_ROUTE = BASE["src/router.js"].replace("/scores/", "/ratings/");
const STEPS = [
  ["API rename", { "src/router.js": RENAMED_ROUTE }],
  ["symbol rename", { "src/store.js": BASE["src/store.js"].replace("latest", "newest") }],
  ["moved test", { "test/score.mjs": null, "test/api/score.mjs": BASE["test/score.mjs"].replace("../src", "../../src") }],
  ["dropped table", { "migrations/0002_drop.sql": "DROP TABLE old_scores;\n" }],
  ["deleted migration", { "migrations/0001_scores.sql": null }],
  ["file replaced by a symlink", { "src/plugin.js": null }],
  ["symlink appears", { "src/plugin.js": { link: "store.js" } }],
  ["restored", { "src/plugin.js": null, "src/store.js": BASE["src/store.js"], "migrations/0001_scores.sql": BASE["migrations/0001_scores.sql"] }],
];

test("incremental and full builds agree at every revision, including a jump back", (t) => {
  const r = syntheticRepo(t);
  const revs = [r.commit(BASE)];
  let cur = buildIndex({ repo: r.dir, name: NAME, rev: revs[0] });
  for (const [name, files] of STEPS) {
    revs.push(r.commit(files, name));
    cur = updateIndex(cur, { repo: r.dir, rev: revs.at(-1) });
    const full = buildIndex({ repo: r.dir, name: NAME, rev: revs.at(-1) });
    assert.equal(cur.digest, full.digest, name);
    assert.deepEqual(cur.facts, full.facts, name);
    assert.ok(cur.stats.reused > 0 && cur.stats.parsed <= Object.keys(files).length, name);
  }
  assert.equal(updateIndex(cur, { repo: r.dir, rev: revs[0] }).digest, buildIndex({ repo: r.dir, name: NAME, rev: revs[0] }).digest);
});

test("an API rename leaves the old reference as a gap and invalidates its dependents", (t) => {
  const r = syntheticRepo(t);
  const a = buildIndex({ repo: r.dir, name: NAME, rev: r.commit(BASE) });
  const b = updateIndex(a, { repo: r.dir, rev: r.commit({ "src/router.js": RENAMED_ROUTE }) });
  assert.ok(gaps(b.index, "no-such-route").some((u) => u.from.path === "assets/client.js"));
  assert.ok(!has(b.index, "references-route", at("assets/client.js"), () => true));
  assert.deepEqual(b.delta.changed, ["src/router.js"]);
  assert.ok(b.delta.invalidated.includes("assets/client.js"));
  assert.ok(!b.delta.invalidated.includes("src/plugin.js"));
});

test("a moved test and a deleted migration leave no stale node or edge", (t) => {
  const r = syntheticRepo(t);
  const a = buildIndex({ repo: r.dir, name: NAME, rev: r.commit(BASE) });
  const moved = updateIndex(a, { repo: r.dir, rev: r.commit(STEPS[2][1]) });
  assert.ok(!JSON.stringify(moved.index.edges).includes('"test/score.mjs"'));
  assert.deepEqual(impact(moved.index, "src/handler.js").tests.map((x) => x.path), ["test/api/score.mjs"]);
  assert.deepEqual(moved.delta.removed, ["test/score.mjs"]);
  const gone = updateIndex(a, { repo: r.dir, rev: r.commit({ "migrations/0001_scores.sql": null }) });
  assert.ok(gaps(gone.index, "table-undefined").some((u) => u.from.path === "src/store.js" && u.target === "scores"));
  assert.ok(gone.delta.invalidated.includes("src/store.js"));
  const dropped = buildIndex({ repo: r.dir, name: NAME, rev: r.commit({ "migrations/0001_scores.sql": BASE["migrations/0001_scores.sql"], "migrations/0002_drop.sql": "DROP TABLE old_scores;\n" }) });
  assert.ok(gaps(dropped.index, "table-dropped").some((u) => u.target === "old_scores"));
});

test("every span in the index round-trips to source bytes, including non-ASCII text", (t) => {
  const r = syntheticRepo(t);
  const rev = r.commit(BASE);
  const { index } = buildIndex({ repo: r.dir, name: NAME, rev });
  const spans = [...index.symbols.map((s) => [s.path, s.span]), ...index.edges.map((e) => [e.source, e.span]), ...index.unresolved.map((u) => [u.from.path, u.span])];
  assert.ok(spans.length > 30);
  for (const [p, span] of spans) {
    if (!index.files[p]) assert.fail(p);
    const c = cite(r.dir, index, p, span);
    assert.equal(c.start_line, span.line, JSON.stringify([p, span]));
    assert.equal(c.end_line, span.end_line);
    const back = resolveCitation(r.dir, NAME, c);
    assert.ok(back.ok, back.reason);
    assert.equal(back.text, Buffer.from(BASE[p]).subarray(span.start, span.end).toString());
  }
  const s = findSymbols(index, "handleScore")[0];
  const c = cite(r.dir, index, s.path, s.span);
  assert.match(resolveCitation(r.dir, NAME, c).text, /^export async function handleScore/);
  assert.equal(resolveCitation(r.dir, NAME, { ...c, span_sha256: "0".repeat(64) }).reason, "span_mismatch");
  assert.equal(resolveCitation(r.dir, NAME, { ...c, start_line: c.start_line + 1 }).reason, "line_mismatch");
  assert.equal(resolveCitation(r.dir, "example/other", c).reason, "other_repository");
});

test("a stale revision, a damaged index and a changed extractor are refused", (t) => {
  const r = syntheticRepo(t);
  const a = buildIndex({ repo: r.dir, name: NAME, rev: r.commit(BASE) });
  const next = r.commit({ "src/plugin.js": "export const run = 1;\n" });
  assert.throws(() => requireRevision(a.index, next), { code: "index_revision_mismatch" });
  assert.throws(() => updateIndex({ ...a, digest: "0".repeat(64) }, { repo: r.dir, rev: next }), { code: "index_corrupt" });
  const facts = structuredClone(a.facts);
  facts["src/handler.js"].calls = [];
  assert.throws(() => updateIndex({ ...a, facts }, { repo: r.dir, rev: next }), { code: "index_corrupt" });
  const other = structuredClone(a);
  other.index.extractor.digest = "0".repeat(64);
  assert.throws(() => updateIndex(other, { repo: r.dir, rev: next }), { code: "index_not_reusable" });
  assert.throws(() => updateIndex(a, { repo: r.dir, rev: next, policy: { ...DEFAULT_POLICY, max_bytes: 5 } }), { code: "index_not_reusable" });
  const dir = tempDir(t);
  saveIndex(dir, other); assert.throws(() => loadIndex(dir, NAME, a.index.commit), { code: "index_not_reusable" });
  const file = saveIndex(dir, a);
  assert.deepEqual(loadIndex(dir, NAME, a.index.commit).index, a.index);
  assert.deepEqual(readdirSync(path.dirname(file)), [path.basename(file)]);
  appendFileSync(file, " ");
  assert.throws(() => loadIndex(dir, NAME, a.index.commit), { code: "index_corrupt" });
  assert.throws(() => loadIndex(dir, NAME, next), { code: "index_missing" });
  assert.throws(() => loadIndex(dir, "../..", next), { code: "bad_index_key" });
});

test("nothing in the indexed revision runs", (t) => {
  const r = syntheticRepo(t);
  const mark = path.join(tempDir(t), "ran");
  const evil = `require("fs").writeFileSync(${JSON.stringify(mark)}, "");`;
  r.commit({ ...BASE, "package.json": JSON.stringify({ scripts: { preinstall: `touch ${mark}` } }), "eslint.config.cjs": evil, "src/evil.cjs": evil, ".gitattributes": "*.js filter=evil\n" });
  r.git("config", "filter.evil.smudge", `touch ${mark}`);
  buildIndex({ repo: r.dir, name: NAME, rev: r.git("rev-parse", "HEAD") });
  assert.ok(!existsSync(mark));
});

const build = (t, files) => { const r = syntheticRepo(t); return buildIndex({ repo: r.dir, name: NAME, rev: r.commit(files) }).index; };
const tests = (index, start, o) => impact(index, start, o).tests.map((x) => x.path);

test("a name that is read, passed or used as a type reaches its tests, and a shadowed name does not", (t) => {
  const index = build(t, {
    "src/a.js": "const RATE = 2, OTHER = 3;\nconst conv = (x) => x * RATE;\nconst UNUSED = 1;\nexport function price(list) {\n  const OTHER = 1;\n  return list.map(conv).concat({ OTHER });\n}\nexport { UNUSED as spare };\n",
    "src/t.ts": "interface Row { id: string }\nexport function first(rows: Row[]): string { return rows[0].id; }\n",
    "test/a.test.js": 'import { price } from "../src/a.js";\nimport { first } from "../src/t.ts";\ntest("a", () => { price([1]); first([]); });\n',
  });
  for (const name of ["src/a.js#RATE", "src/a.js#conv", "src/t.ts#Row"]) assert.deepEqual(tests(index, name), ["test/a.test.js"], name);
  for (const name of ["src/a.js#OTHER", "src/a.js#UNUSED"]) assert.deepEqual(tests(index, name), [], name);
  assert.ok(has(index, "uses", at("src/a.js", "price"), at("src/a.js", "conv")));
});

test("impact follows a long chain to its end, and a depth limit says what it left out", (t) => {
  const files = { "src/m0.js": "export const v = 1;\n", "test/end.test.js": 'import "../src/m9.js";\n' };
  for (let i = 1; i < 10; i++) files[`src/m${i}.js`] = `import "./m${i - 1}.js";\n`;
  const index = build(t, files);
  assert.deepEqual([tests(index, "src/m0.js"), impact(index, "src/m0.js").cut], [["test/end.test.js"], 0]);
  const short = impact(index, "src/m0.js", { maxDepth: 3 });
  assert.deepEqual([short.tests, short.sources.length, short.cut], [[], 3, 1]);
});

test("a command or a decision record that names a missing file is a gap", (t) => {
  const index = build(t, {
    "package.json": '{"scripts":{"test":"node test/gone.mjs","ok":"node scripts/here.mjs"}}', "scripts/here.mjs": "",
    ".github/workflows/ci.yml": "jobs:\n  a:\n    steps:\n      - run: node scripts/absent.mjs\n      - run: npm run test\n",
    "docs/adr/0002-x.md": "Uses `migrations/0009_gone.sql`.\n", "docs/guide.md": "For example `src/imagined.js`.\n",
  });
  assert.deepEqual(gaps(index, "no-such-file").map((u) => [u.from.path, u.type, u.target]).sort(), [
    [".github/workflows/ci.yml", "runs", "scripts/absent.mjs"], [".github/workflows/ci.yml", "runs", "test/gone.mjs"],
    ["docs/adr/0002-x.md", "cites", "migrations/0009_gone.sql"], ["package.json", "runs", "test/gone.mjs"],
  ]);
});

test("an update names files whose links changed although nobody edited them", (t) => {
  const client = { "assets/c.js": 'fetch("/api/x/z");\n', ".github/workflows/ci.yml": "jobs:\n  a:\n    steps:\n      - run: npm run go\n", "src/imp.js": 'import "./later.js";\n', "src/still.js": "export const s = 1;\n", "package.json": '{"scripts":{"go":"node src/still.js"}}', "src/r.js": "export const z = 1;\n" };
  const cases = [
    ["script removed", { "package.json": '{"scripts":{}}' }, ".github/workflows/ci.yml"],
    ["script retargeted", { "package.json": '{"scripts":{"go":"node src/r.js"}}' }, ".github/workflows/ci.yml"],
    ["first route", { "src/r.js": 'export const z = [{ method: "GET", path: "/api/y", handler: "h" }];\n' }, "assets/c.js"],
    ["target becomes a link", { "src/later.js": { link: "still.js" } }, "src/imp.js"],
  ];
  for (const [name, change, file] of cases) {
    const r = syntheticRepo(t), a = buildIndex({ repo: r.dir, name: NAME, rev: r.commit(client) }), b = updateIndex(a, { repo: r.dir, rev: r.commit(change) });
    assert.ok(b.delta.invalidated.includes(file), name);
    assert.ok(!b.delta.invalidated.includes("package.json") || name.startsWith("script"), name);
  }
});

test("a request object is not a route, and a literal dynamic import is one edge", (t) => {
  const index = build(t, { "src/c.js": 'export const go = (f) => f({ method: "POST", path: "/api/orders" });\nexport const lazy = () => import("./d.js");\n', "src/d.js": "export const d = 1;\n" });
  assert.deepEqual([index.routes, index.edges.map((e) => e.type)], [[], ["imports"]]);
  assert.ok(gaps(index, "no-routes-indexed").some((u) => u.target === "/api/orders"));
});

test("submodules, large files, odd names and imports outside the repository are named, never followed", (t) => {
  const r = syntheticRepo(t);
  r.commit({ "src/a.js": 'import "../../outside.js";\nimport "../lib/sub/x.js";\nconst twice = 1;\nfunction twice() {}\ntwice();\nexport const n = () => twice;\n', "src/big.js": `// ${"x".repeat(1_048_576)}\n`, ["__proto__"]: "x", "test/r.test.js": 'const routes = [{ method: "GET", path: "/api/fake", handler: "h" }];\n' });
  r.git("update-index", "--add", "--cacheinfo", `160000,${"1".repeat(40)},lib/sub`); r.git("commit", "-q", "-m", "submodule");
  const { index } = buildIndex({ repo: r.dir, name: NAME, rev: r.git("rev-parse", "HEAD").trim() }), reason = new Map(index.excluded.map((e) => [e.path, e.reason]));
  assert.deepEqual(["lib/sub", "src/big.js", "__proto__"].map((p) => reason.get(p)), ["submodule", "oversize", "unsafe-path"]);
  assert.equal(gaps(index, "outside-repository").length, 1);
  assert.deepEqual(gaps(index, "duplicate-symbol").map((u) => u.type).sort(), ["calls", "uses"]);
  assert.deepEqual(index.routes, [], "a table in a test does not define a route");
  for (const name of ["constructor", "__proto__", "toString"]) { assert.throws(() => impact(index, name), { code: "path_not_indexed" }); assert.throws(() => cite(r.dir, index, name, { start: 0, end: 1 }), { code: "path_not_indexed" }); }
});

test("values and comments of an indexed file are not stored", (t) => {
  const marker = "SYNTHETIC-SECRET-MARKER";
  const index = build(t, { "src/a.js": `// ${marker}\nexport const key = "${marker}";\nconst o = { password: "${marker}" };\nkey.includes("${marker}");\n`, "docs/a.md": `text ${marker}\n`, "package.json": `{"scripts":{"x":"echo ${marker}"}}` });
  assert.ok(!JSON.stringify(index).includes(marker));
});

test("measure counts wrong and missed edges and refuses another revision", (t) => {
  const r = syntheticRepo(t);
  const { index } = buildIndex({ repo: r.dir, name: NAME, rev: r.commit(BASE) });
  const slices = { schema: "dsi.index-slices.v1", repo: NAME, commit: index.commit, slices: [{ name: "s", groups: [{ name: "g", type: "imports", grain: "file", select: { to: ["src/handler.js"] }, expected: [["src/router.js", "src/handler.js"], ["src/absent.js", "src/handler.js"]] }] }] };
  const m = measure(index, slices);
  assert.deepEqual([m.total.matched, m.total.extra, m.total.missed, m.total.precision, m.total.recall], [1, 1, 1, 0.5, 0.5]);
  assert.deepEqual(m.slices[0].groups[0].missed_edges, ["src/absent.js -> src/handler.js"]);
  assert.throws(() => measure(index, { ...slices, commit: "0".repeat(40) }), { code: "index_revision_mismatch" });
});

test("the CLI builds, updates and answers from a private store", async (t) => {
  const r = syntheticRepo(t);
  const [a, b] = [r.commit(BASE), r.commit({ "src/router.js": RENAMED_ROUTE })];
  const before = process.env.DSI_HOME;
  process.env.DSI_HOME = tempDir(t);
  t.after(() => { if (before === undefined) delete process.env.DSI_HOME; else process.env.DSI_HOME = before; });
  const run = async (rev, action, ...rest) => { let out = ""; let err = ""; const code = await main(["index", action, "--repo", r.dir, "--name", NAME, "--rev", rev, ...rest], { out: (s) => { out += s; }, err: (s) => { err += s; } }); return { code, err, out: out && JSON.parse(out) }; };
  assert.equal((await run(a, "impact", "src/store.js")).code, 6);
  assert.equal((await run(a, "build")).code, 0);
  const u = await run(b, "update", "--from", a);
  assert.equal(u.out.parsed, 1);
  assert.equal(u.out.digest, buildIndex({ repo: r.dir, name: NAME, rev: b }).digest);
  assert.equal((await run(b, "find", "handleScore")).out.symbols[0].citation.commit, b);
  assert.equal((await run(b, "find", "nothingHere")).code, 5);
  assert.deepEqual((await run(b, "impact", "src/store.js")).out.tests.map((x) => x.path).sort(), ["test/run.mjs", "test/score.mjs"]);
  assert.equal((await run(b, "cite", "src/plugin.js:0-6")).out[0].start_line, 1);
  assert.equal((await run(b, "impact", "absent.js")).code, 2);
  assert.equal((await run(b, "nope")).code, 2);
});

test("a loaded index is frozen and checked once, and a changed copy is still refused", (t) => {
  const repo = syntheticRepo(t); repo.commit({ "src/a.js": "export const a = 1;\n" }); const dir = tempDir(t), one = buildIndex({ repo: repo.dir, name: "example/app", rev: "HEAD" }); saveIndex(dir, one);
  const loaded = loadIndex(dir, "example/app", one.index.commit); assert.throws(() => { loaded.index.files["src/a.js"].blob = "x"; }, TypeError); assert.throws(() => { loaded.facts["src/b.js"] = {}; }, TypeError); assert.throws(() => { loaded.digest = "x"; }, TypeError);
  repo.commit({ "src/a.js": "export const a = 2;\n" }); assert.equal(updateIndex(loaded, { repo: repo.dir, rev: "HEAD" }).digest, buildIndex({ repo: repo.dir, name: "example/app", rev: "HEAD" }).digest);
  const copy = structuredClone(loaded); copy.facts["src/a.js"].symbols = []; assert.throws(() => updateIndex(copy, { repo: repo.dir, rev: "HEAD" }), { code: "index_corrupt" });
});

test("other spellings of held-out directories are left out too", () => {
  const p = compilePolicy(), why = (path) => p.excluded({ validPath: true, mode: "100644", type: "blob", path, bytes: 1 });
  for (const path of ["holdouts/a.mjs", "pkg/held_out/a.mjs", "HeldOut/a.mjs", "test/holdout/a.mjs", "docs/answer_key.md"]) assert.equal(why(path), "restricted-heldout", path);
  for (const path of ["src/holdouts.mjs", "src/withheld/output.mjs"]) assert.equal(why(path), null, path);
});

test("a file named like a built-in property is a file, in a full build and in an update", (t) => {
  const r = syntheticRepo(t), names = ["constructor", "toString", "hasOwnProperty", "valueOf"], odd = Object.fromEntries(names.map((n) => [n, "plain\n"]));
  const first = r.commit({ "src/a.js": "export const a = 1;\n" }), second = r.commit(odd), third = r.commit(Object.fromEntries(names.map((n) => [n, null])));
  const one = buildIndex({ repo: r.dir, name: "example/app", rev: first }), two = updateIndex(one, { repo: r.dir, rev: second }), three = updateIndex(two, { repo: r.dir, rev: third });
  assert.equal(two.digest, buildIndex({ repo: r.dir, name: "example/app", rev: second }).digest); assert.deepEqual(two.delta.changed, [...names].sort()); assert.deepEqual(three.delta.removed, [...names].sort());
  for (const n of names) assert.deepEqual([two.index.files[n].role, two.index.files[n].tests], [null, 0]);
});

test("an impact answer says how many steps the confidence limit left out", (t) => {
  const r = syntheticRepo(t), rev = r.commit({ "src/a.js": "export function a() { return 1; }\n", "src/b.js": 'import { a } from "./a.js";\nexport function b() { return a(); }\n' }), { index } = buildIndex({ repo: r.dir, name: "example/app", rev });
  const all = impact(index, "src/a.js", { minConfidence: 0 }), strict = impact(index, "src/a.js", { minConfidence: 1 });
  assert.equal(all.cut_confidence, 0); assert.ok(all.reached.length > strict.reached.length); assert.ok(strict.cut_confidence > 0); assert.equal(strict.cut, 0);
});

test("other usual places of evaluation answers are not indexed, and code about evaluation is", () => {
  const { excluded } = compilePolicy(), why = (path) => excluded({ path, mode: "100644", type: "blob", bytes: 1, validPath: true });
  for (const p of ["evals/a.js", "eval/a.js", "test/evals/a.js", "pkg/evaluation/a.js", "packages/core/evals/a.js", "src/answers/a.json", "x/answer_key/a.json", "x/answer_key.json", "x/answer-key-2.json", "x/answer-keys"]) assert.equal(why(p), "restricted-heldout", p);
  for (const p of ["src/evaluation/keep.js", "src/evaluator.js", "src/answers.js", "src/answer-keyboard.js", "src/eval.js"]) assert.equal(why(p), null, p);
});

// Session 02 reviewed this index without having written it, removed 28 guards one by one, and found eight that no test missed.
test("an imported name with two definitions in one file is a gap and gets no call", (t) => {
  const r = syntheticRepo(t);
  const { index } = buildIndex({ repo: r.dir, name: NAME, rev: r.commit({ "two.js": "function go() { return 1; }\nfunction go() { return 2; }\nexport { go };\n", "use.js": 'import { go } from "./two.js";\ngo();\n' }) });
  assert.ok(gaps(index, "duplicate-symbol").some((u) => u.from.path === "use.js"));
  assert.ok(!has(index, "calls", at("use.js"), () => true));
});

test("exports that lead in a circle and a table with a computed name are gaps", (t) => {
  const r = syntheticRepo(t);
  const { index } = buildIndex({ repo: r.dir, name: NAME, rev: r.commit({
    "a.js": 'export { go } from "./b.js";\n', "b.js": 'export { go } from "./a.js";\n', "use.js": 'import { go } from "./a.js";\ngo();\n',
    "src/any.js": "export const all = (db, name) => db.prepare(`SELECT id FROM ${name}`).all();\n",
  }) });
  assert.ok(gaps(index, "export-cycle").some((u) => u.from.path === "use.js"));
  assert.ok(gaps(index, "computed-table").some((u) => u.from.path === "src/any.js"));
});

test("a path that leaves its directory is not read, and a fixture does not count as tested code", (t) => {
  const p = compilePolicy(DEFAULT_POLICY), blob = (file) => p.excluded({ path: file, validPath: true, type: "blob", mode: "100644", bytes: 1 });
  for (const file of ["../a.js", "src/../a.js", "src/./a.js", "src/a\u0000.js", "src\\a.js"]) assert.equal(blob(file), "unsafe-path", JSON.stringify(file));
  assert.equal(blob("src/..a.js"), null);
  const r = syntheticRepo(t);
  const { index } = buildIndex({ repo: r.dir, name: NAME, rev: r.commit({ "test/fixtures/data.js": "export const data = () => 1;\n", "test/a.test.mjs": 'import { data } from "./fixtures/data.js";\ndata();\n' }) });
  assert.ok(has(index, "calls", at("test/a.test.mjs"), at("test/fixtures/data.js", "data")));
  assert.ok(!index.edges.some((e) => e.type === "tested-by"));
});

test("a citation keeps to the bytes of its file and of its blob", (t) => {
  const r = syntheticRepo(t), rev = r.commit(BASE), { index } = buildIndex({ repo: r.dir, name: NAME, rev }), size = Buffer.byteLength(BASE["src/plugin.js"]);
  for (const range of [{ start: -1, end: 3 }, { start: 0, end: size + 1 }, { start: 3, end: 3 }]) assert.throws(() => cite(r.dir, index, "src/plugin.js", range), (e) => e.code === "bad_range");
  const c = cite(r.dir, index, "src/plugin.js", { start: 0, end: size });
  assert.equal(resolveCitation(r.dir, NAME, c).ok, true);
  assert.deepEqual([resolveCitation(r.dir, NAME, { ...c, blob: index.files["src/store.js"].blob }).ok, resolveCitation(r.dir, NAME, { ...c, end_byte: size + 5 }).ok], [false, false]);
});

test("a removed migration reaches the readers of a table that another migration still defines", (t) => {
  const r = syntheticRepo(t), more = "migrations/0002_more.sql";
  const a = buildIndex({ repo: r.dir, name: NAME, rev: r.commit({ ...BASE, [more]: "ALTER TABLE scores ADD COLUMN note TEXT;\n" }) });
  const b = updateIndex(a, { repo: r.dir, rev: r.commit({ [more]: null }) });
  assert.deepEqual(b.delta.changed, [more]);
  assert.ok(b.delta.invalidated.includes("src/store.js"));
});
