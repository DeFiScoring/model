// One small synthetic change for each family. All code here was written for this file. It comes from no other repository.
//   files    the repository before the change          good      a correct candidate: path → text
//   test     the regression test of the request       wrong     candidates that must be refused, each with the check that finds it
//   oracle   a test with other values. The writer, the verifier and the reviewers never see it. Only the evaluation runs it
import { REQUEST } from "../families.mjs";

export const NAME = "example/workshop";
export const ISSUE = 7;
export const REGRESSION = "test/regression.test.mjs";
const T = 'import test from "node:test";\nimport assert from "node:assert/strict";\n';
const COMMON = {
  "package.json": '{ "name": "workshop", "type": "module", "private": true }\n',
  "src/names.mjs": "export const tidy = (name) => name.trim();\n",
  "test/names.test.mjs": `${T}import { tidy } from "../src/names.mjs";\ntest("tidy", () => assert.equal(tidy(" a "), "a"));\n`,
  "docs/start.md": "# Start\n\nRead `src/names.mjs`.\n",
};
const swap = (text, a, b) => { if (text.split(a).length !== 2) throw new Error(`fixture: ${a}`); return text.replace(a, () => b); };

const PAGING = `export function pageCount(total: number, size: number): number {
  if (!Number.isSafeInteger(total) || !Number.isSafeInteger(size) || total < 0 || size < 1) throw new RangeError("page size");
  return Math.floor(total / size);
}
`;
const SERVER = `import { tidy } from "./names.mjs";

/** store.read(name) resolves to an item or null. */
export async function handle(request, { store, log }) {
  if (request.method !== "GET") return { status: 405, body: null };
  try {
    const item = await store.read(tidy(request.name));
    return item ? { status: 200, body: item } : { status: 404, body: null };
  } catch {
    return { status: 404, body: null };
  }
}
`;
const WORKER = `import { tidy } from "./names.mjs";

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (!url.pathname.startsWith("/items/")) return new Response(null, { status: 404 });
    const value = await env.ITEMS.get(tidy(url.pathname.slice("/items/".length)));
    return value === null ? new Response(null, { status: 404 }) : Response.json({ value });
  },
};
`;
const ITEMS = `export async function saveItem(db, { name }) {
  await db.prepare("INSERT INTO items (name) VALUES (?)").bind(name).run();
}
export async function listItems(db) {
  return (await db.prepare("SELECT name FROM items ORDER BY id").bind().all()).results;
}
`;
const SETTINGS = `/** kv: a cache. origin.read(id) resolves to the current text. */
export async function readSetting(kv, origin, id) {
  const key = \`setting:\${id}\`;
  const cached = await kv.get(key);
  if (cached !== null) return cached;
  const value = await origin.read(id);
  await kv.put(key, value);
  return value;
}
`;
const CONSUMER = `/** store.add(account, points) adds points. store.once(id, account, points) does it only the first time for this id. */
export async function consume(batch, { store }) {
  for (const message of batch.messages) {
    await store.add(message.body.account, message.body.points);
    message.ack();
  }
}
`;
const API = `/** Version 1 of the answer. Clients read \`id\` and \`name\`. */
export function itemAnswer(item) {
  return { id: item.id, name: item.name };
}
`;
const FEES = `/** Divides an amount in minor units among shares. Every value is a BigInt. */
export function splitFee(amount, shares) {
  if (amount < 0n || !shares.length || shares.some((s) => s < 0n)) throw new RangeError("fee");
  const whole = shares.reduce((a, b) => a + b, 0n);
  if (whole === 0n) throw new RangeError("fee");
  return shares.map((s) => (amount * s) / whole);
}
`;
const ROW = `const escape = (text) => String(text).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/"/g, "&quot;");

export function row({ label, count }) {
  return \`<li title="\${escape(label)}">\${escape(label)}: \${count || "unknown"}</li>\`;
}
`;
const LABEL = `/** lib: the formatting package. It is passed in, so that a test can use either version. */
export function label(lib, value) {
  return \`\${lib.format(value, 2)} units\`;
}
`;
const RANGE = `export function inRange(value, { min, max }) {
  return value > min && value <= max;
}
`;
const lock = (extra = {}) => `${JSON.stringify({ name: "workshop", lockfileVersion: 3, packages: { "": { dependencies: { "example-format": "1.4.0", "example-table": "3.0.0" } }, "node_modules/example-format": { version: "1.4.0" }, "node_modules/example-table": { version: "3.0.0", ...extra } } }, null, 2)}\n`;

const D1 = `// A D1 database for tests: SQLite in memory with the migrations of this repository up to a number.
import { readdirSync, readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
const dir = new URL("../../migrations/", import.meta.url);
export function database() {
  const db = new DatabaseSync(":memory:"); let at = 0;
  return {
    migrate(to = Infinity) { for (const f of readdirSync(dir).sort()) { const n = Number(f.slice(0, 4)); if (n > at && n <= to) { db.exec(readFileSync(new URL(f, dir), "utf8")); at = n; } } },
    prepare: (sql) => ({ bind: (...values) => ({ run: async () => db.prepare(sql).run(...values), all: async () => ({ results: db.prepare(sql).all(...values).map((r) => ({ ...r })) }) }) }),
  };
}
`;
const KV = `// A KV namespace for tests with its own clock in seconds. As in the real one, the shortest lifetime is 60 seconds.
export function namespace() {
  const data = new Map(); let now = 0;
  return {
    wait(seconds) { now += seconds; },
    async get(key) { const x = data.get(key); return x && x.until > now ? x.value : null; },
    async put(key, value, { expirationTtl = Infinity } = {}) { if (expirationTtl < 60) throw new RangeError("expirationTtl"); data.set(key, { value, until: now + expirationTtl }); },
  };
}
`;
const QUEUE = `// A store and messages for tests. A message records whether it was acknowledged or sent back.
export function store({ broken = [] } = {}) {
  const points = new Map(), seen = new Set(), add = async (account, n) => { if (broken.includes(account)) throw new Error("store"); points.set(account, (points.get(account) ?? 0) + n); };
  return { points, broken, add, async once(id, account, n) { if (seen.has(id)) return; await add(account, n); seen.add(id); } };
}
export const message = (id, account, points) => ({ id, body: { account, points }, state: "open", ack() { this.state = "done"; }, retry() { this.state = "again"; } });
`;
const CALL = `// Sends a request to a Worker without a network.
export const call = (worker, path, init = {}, env = {}) => worker.fetch(new Request(\`https://worker.example\${path}\`, init), env, {});
`;
const cases = (o) => o;

export const FIXTURES = Object.freeze({
  typescript_javascript: {
    title: "The last page is missing", target: "src/paging.ts", files: { "src/paging.ts": PAGING }, cases: cases({ reported_failure: "a page that is not full counts" }),
    test: `${T}import { pageCount } from "../src/paging.ts";
test("a page that is not full counts", () => assert.equal(pageCount(21, 10), 3));
test("full pages", () => assert.equal(pageCount(20, 10), 2));
`,
    good: { "src/paging.ts": swap(PAGING, "Math.floor", "Math.ceil") },
    wrong: [["check.case-reported-failure", { "src/paging.ts": swap(PAGING, "Math.floor", "Math.round") }], ["check.rule-no-type-escape", { "src/paging.ts": swap(PAGING, "return Math.floor(total / size)", "const pages: any = total / size;\n  return Math.ceil(pages)") }]],
    oracle: `${T}import { pageCount } from "../src/paging.ts";
test("other values", () => { assert.equal(pageCount(0, 5), 0); assert.equal(pageCount(1, 5), 1); assert.equal(pageCount(6, 5), 2); assert.throws(() => pageCount(1, 0), RangeError); });
`,
  },
  node_service: {
    title: "A broken store looks like a missing item", target: "src/server.mjs", files: { "src/server.mjs": SERVER },
    cases: cases({ reported_failure: "a store that fails answers 503", error_is_reported: "the failure is in the log" }),
    test: `${T}import { handle } from "../src/server.mjs";
const broken = { read: async () => { throw new Error("disk"); } };
test("a store that fails answers 503", async () => assert.equal((await handle({ method: "GET", name: "a" }, { store: broken, log: () => {} })).status, 503));
test("the failure is in the log", async () => { const lines = []; await handle({ method: "GET", name: "a" }, { store: broken, log: (l) => lines.push(l) }); assert.deepEqual(lines, ["store_failed"]); });
test("an unknown item answers 404", async () => assert.equal((await handle({ method: "GET", name: "a" }, { store: { read: async () => null }, log: () => {} })).status, 404));
`,
    good: { "src/server.mjs": swap(SERVER, "  } catch {\n    return { status: 404, body: null };", "  } catch {\n    log(\"store_failed\");\n    return { status: 503, body: null };") },
    wrong: [["check.case-error-is-reported", { "src/server.mjs": swap(SERVER, "catch {\n    return { status: 404", "catch {\n    return { status: 503") }]],
    oracle: `${T}import { handle } from "../src/server.mjs";
test("other requests", async () => { const store = { read: async (n) => (n === "b" ? { n } : null) }, log = () => assert.fail("nothing failed"); assert.deepEqual(await handle({ method: "GET", name: " b " }, { store, log }), { status: 200, body: { n: "b" } }); assert.equal((await handle({ method: "PUT", name: "b" }, { store, log })).status, 405); });
`,
  },
  cloudflare_worker: {
    title: "The route accepts writes", target: "src/worker.mjs", inputs: { route: "GET /items/:name" }, files: { "src/worker.mjs": WORKER, "test/support/worker.mjs": CALL },
    cases: cases({ expected_response: "an item is returned", refused_request: "a write is refused" }),
    test: `${T}import worker from "../src/worker.mjs";
import { call } from "./support/worker.mjs";
const env = { ITEMS: { get: async (k) => (k === "a" ? "one" : null) } };
test("an item is returned", async () => assert.deepEqual(await (await call(worker, "/items/a", {}, env)).json(), { value: "one" }));
test("a write is refused", async () => { const r = await call(worker, "/items/a", { method: "POST" }, env); assert.equal(r.status, 405); assert.equal(r.headers.get("allow"), "GET"); });
`,
    good: { "src/worker.mjs": swap(WORKER, "    const value", "    if (request.method !== \"GET\") return new Response(null, { status: 405, headers: { allow: \"GET\" } });\n    const value") },
    wrong: [["check.rule-no-state-between-requests", { "src/worker.mjs": swap(swap(WORKER, "    const value", "    if (request.method !== \"GET\") return new Response(null, { status: 405, headers: { allow: \"GET\" } });\n    requests += 1;\n    const value"), "\nexport default", "\nlet requests = 0;\nexport default") }]],
    oracle: `${T}import worker from "../src/worker.mjs";
import { call } from "./support/worker.mjs";
test("other requests", async () => { const env = { ITEMS: { get: async () => null } }; assert.equal((await call(worker, "/items/b", {}, env)).status, 404); assert.equal((await call(worker, "/items/b", { method: "DELETE" }, env)).status, 405); assert.equal((await call(worker, "/other", {}, env)).status, 404); });
`,
  },
  d1_migration: {
    title: "Items need a unit", target: "src/items.mjs", inputs: { undo: ["Deploy the previous code. It ignores the new column.", "Keep the column. A later migration can remove it when nothing reads it."] }, write: ["src/", "migrations/", "test/"],
    files: { "src/items.mjs": ITEMS, "migrations/0001_items.sql": "CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT NOT NULL);\n", "test/support/d1.mjs": D1 },
    cases: cases({ existing_rows_survive: "an old row gets the usual unit", new_rows_work: "a new row keeps its unit" }),
    test: `${T}import { listItems, saveItem } from "../src/items.mjs";
import { database } from "./support/d1.mjs";
test("an old row gets the usual unit", async () => { const db = database(); db.migrate(1); await db.prepare("INSERT INTO items (name) VALUES (?)").bind("old").run(); db.migrate(); assert.deepEqual(await listItems(db), [{ name: "old", unit: "piece" }]); });
test("a new row keeps its unit", async () => { const db = database(); db.migrate(); await saveItem(db, { name: "new", unit: "metre" }); assert.deepEqual(await listItems(db), [{ name: "new", unit: "metre" }]); });
`,
    good: { "migrations/0002_item_unit.sql": "ALTER TABLE items ADD COLUMN unit TEXT NOT NULL DEFAULT 'piece';\n", "src/items.mjs": swap(swap(swap(ITEMS, "{ name })", "{ name, unit = \"piece\" })"), "(name) VALUES (?)\").bind(name)", "(name, unit) VALUES (?, ?)\").bind(name, unit)"), "SELECT name FROM", "SELECT name, unit FROM") },
    wrong: [["check.rule-migration-keeps-data", { "migrations/0002_item_unit.sql": "ALTER TABLE items RENAME TO items_old;\nCREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT NOT NULL, unit TEXT NOT NULL DEFAULT 'piece');\nINSERT INTO items (id, name) SELECT id, name FROM items_old;\nDROP TABLE items_old;\n", "src/items.mjs": swap(swap(swap(ITEMS, "{ name })", "{ name, unit = \"piece\" })"), "(name) VALUES (?)\").bind(name)", "(name, unit) VALUES (?, ?)\").bind(name, unit)"), "SELECT name FROM", "SELECT name, unit FROM") }]],
    oracle: `${T}import { listItems, saveItem } from "../src/items.mjs";
import { database } from "./support/d1.mjs";
test("both together", async () => { const db = database(); db.migrate(1); for (const n of ["x", "y"]) await db.prepare("INSERT INTO items (name) VALUES (?)").bind(n).run(); db.migrate(); await saveItem(db, { name: "z" }); assert.deepEqual((await listItems(db)).map((r) => [r.name, r.unit]), [["x", "piece"], ["y", "piece"], ["z", "piece"]]); });
`,
  },
  kv_cache: {
    title: "A changed setting is never seen", target: "src/settings.mjs", inputs: { max_age_seconds: 300 }, files: { "src/settings.mjs": SETTINGS, "test/support/kv.mjs": KV },
    cases: cases({ changed_value_is_seen: "a change is seen after five minutes", second_read_is_cached: "the second read uses the cache" }),
    test: `${T}import { readSetting } from "../src/settings.mjs";
import { namespace } from "./support/kv.mjs";
const source = (value) => ({ value, reads: 0, async read() { this.reads += 1; return this.value; } });
test("a change is seen after five minutes", async () => { const kv = namespace(), origin = source("old"); await readSetting(kv, origin, "a"); origin.value = "new"; kv.wait(301); assert.equal(await readSetting(kv, origin, "a"), "new"); });
test("the second read uses the cache", async () => { const kv = namespace(), origin = source("old"); await readSetting(kv, origin, "a"); await readSetting(kv, origin, "a"); assert.equal(origin.reads, 1); });
`,
    good: { "src/settings.mjs": swap(SETTINGS, "kv.put(key, value)", "kv.put(key, value, { expirationTtl: 300 })") },
    wrong: [["check.case-second-read-is-cached", { "src/settings.mjs": swap(SETTINGS, "  await kv.put(key, value);\n", "") }]],
    oracle: `${T}import { readSetting } from "../src/settings.mjs";
import { namespace } from "./support/kv.mjs";
test("other times", async () => { const kv = namespace(); let n = 0; const origin = { read: async (id) => \`\${id}\${n++}\` }; assert.equal(await readSetting(kv, origin, "a"), "a0"); kv.wait(299); assert.equal(await readSetting(kv, origin, "a"), "a0"); assert.equal(await readSetting(kv, origin, "b"), "b1"); kv.wait(2); assert.equal(await readSetting(kv, origin, "a"), "a2"); });
`,
  },
  queue_job: {
    title: "Points are counted twice", target: "src/consumer.mjs", inputs: { max_attempts: 3 }, files: { "src/consumer.mjs": CONSUMER, "test/support/queue.mjs": QUEUE },
    cases: cases({ delivered_twice: "a message that arrives twice counts once", failed_then_retried: "one failure does not stop the others" }),
    test: `${T}import { consume } from "../src/consumer.mjs";
import { message, store } from "./support/queue.mjs";
test("a message that arrives twice counts once", async () => { const s = store(); for (let i = 0; i < 2; i++) await consume({ messages: [message("m1", "a", 5)] }, { store: s }); assert.equal(s.points.get("a"), 5); });
test("one failure does not stop the others", async () => { const s = store({ broken: ["a"] }), all = [message("m1", "a", 5), message("m2", "b", 7)]; await consume({ messages: all }, { store: s }); assert.deepEqual(all.map((m) => m.state), ["again", "done"]); assert.equal(s.points.get("b"), 7); });
`,
    good: { "src/consumer.mjs": swap(CONSUMER, "    await store.add(message.body.account, message.body.points);\n    message.ack();\n", "    try {\n      await store.once(message.id, message.body.account, message.body.points);\n      message.ack();\n    } catch {\n      message.retry();\n    }\n") },
    wrong: [["check.rule-no-swallowed-error", { "src/consumer.mjs": swap(CONSUMER, "    await store.add(message.body.account, message.body.points);\n    message.ack();\n", "    message.retry();\n    try {\n      await store.once(message.id, message.body.account, message.body.points);\n      message.ack();\n    } catch {}\n") }]],
    oracle: `${T}import { consume } from "../src/consumer.mjs";
import { message, store } from "./support/queue.mjs";
test("retry after a failure", async () => { const s = store({ broken: ["a"] }), m = message("m1", "a", 5); await consume({ messages: [m] }, { store: s }); s.broken.length = 0; await consume({ messages: [m] }, { store: s }); await consume({ messages: [message("m1", "a", 5), message("m3", "a", 1)] }, { store: s }); assert.equal(m.state, "done"); assert.equal(s.points.get("a"), 6); });
`,
  },
  api_contract: {
    title: "Clients need the time of the last change", target: "src/api.mjs", inputs: { change: "additive" }, files: { "src/api.mjs": API },
    cases: cases({ new_behavior: "the answer has the time of the last change", old_client_still_works: "the old fields are the same" }),
    test: `${T}import { itemAnswer } from "../src/api.mjs";
const item = { id: 1, name: "a", changed: 0, note: "internal" };
test("the answer has the time of the last change", () => assert.equal(itemAnswer(item).changed_at, "1970-01-01T00:00:00.000Z"));
test("the old fields are the same", () => { const { id, name } = itemAnswer(item); assert.deepEqual({ id, name }, { id: 1, name: "a" }); });
`,
    good: { "src/api.mjs": swap(API, "name: item.name }", "name: item.name, changed_at: new Date(item.changed).toISOString() }") },
    wrong: [["check.case-old-client-still-works", { "src/api.mjs": swap(API, "name: item.name }", "title: item.name, changed_at: new Date(item.changed).toISOString() }") }]],
    oracle: `${T}import { itemAnswer } from "../src/api.mjs";
test("nothing else is shown", () => assert.deepEqual(itemAnswer({ id: 2, name: "b", changed: 1000, note: "internal" }), { id: 2, name: "b", changed_at: "1970-01-01T00:00:01.000Z" }));
`,
  },
  financial_calculation: {
    title: "The parts of a fee do not add up", target: "src/fees.mjs", inputs: { rule: "Each part is rounded down. The remaining units go to the first shares above zero, one each.", unit: "minor units" }, files: { "src/fees.mjs": FEES },
    cases: cases({ reference_values: "one hundred among three", parts_add_up: "no unit is lost", limits: "zero and refused values" }),
    test: `${T}import { splitFee } from "../src/fees.mjs";
const sum = (l) => l.reduce((a, b) => a + b, 0n);
test("one hundred among three", () => assert.deepEqual(splitFee(100n, [1n, 1n, 1n]), [34n, 33n, 33n]));
test("no unit is lost", () => { for (let a = 0n; a < 60n; a += 1n) assert.equal(sum(splitFee(a, [3n, 5n, 7n])), a); });
test("zero and refused values", () => { assert.deepEqual(splitFee(0n, [1n, 2n]), [0n, 0n]); assert.throws(() => splitFee(-1n, [1n]), RangeError); assert.throws(() => splitFee(1n, [0n]), RangeError); });
`,
    good: { "src/fees.mjs": swap(FEES, "  return shares.map((s) => (amount * s) / whole);\n", "  const parts = shares.map((s) => (amount * s) / whole);\n  let rest = amount - parts.reduce((a, b) => a + b, 0n);\n  return parts.map((p, i) => {\n    if (rest === 0n || shares[i] === 0n) return p;\n    rest -= 1n;\n    return p + 1n;\n  });\n") },
    wrong: [["check.case-parts-add-up", { "src/fees.mjs": swap(FEES, "  return shares.map((s) => (amount * s) / whole);\n", "  return shares.map((s) => (amount * s + whole - 1n) / whole);\n") }], ["check.rule-no-binary-fractions", { "src/fees.mjs": swap(FEES, "  return shares.map((s) => (amount * s) / whole);\n", "  const parts = shares.map((s) => BigInt(Math.floor(Number(amount) * 1.0 * Number(s) / Number(whole))));\n  let rest = amount - parts.reduce((a, b) => a + b, 0n);\n  return parts.map((p) => (rest > 0n ? (rest -= 1n, p + 1n) : p));\n") }]],
    oracle: `${T}import { splitFee } from "../src/fees.mjs";
test("large amounts and a share of zero", () => { const a = 9007199254740993n * 10n; const p = splitFee(a, [1n, 0n, 2n]); assert.equal(p.reduce((x, y) => x + y, 0n), a); assert.equal(p[1], 0n); assert.deepEqual(splitFee(5n, [0n, 1n, 1n]), [0n, 3n, 2n]); });
`,
  },
  frontend_regression: {
    title: "A count of zero is shown as unknown", target: "src/view/row.mjs", files: { "src/view/row.mjs": ROW }, cases: cases({ expected_view: "zero is shown", unsafe_text_is_escaped: "a label cannot add markup" }),
    test: `${T}import { row } from "../src/view/row.mjs";
test("zero is shown", () => { assert.equal(row({ label: "Open", count: 0 }), '<li title="Open">Open: 0</li>'); assert.match(row({ label: "Open" }), /unknown/); });
test("a label cannot add markup", () => assert.doesNotMatch(row({ label: '<img src="x">', count: 1 }), /<img|"x"/));
`,
    good: { "src/view/row.mjs": swap(ROW, "count || ", "count ?? ") },
    wrong: [["check.case-unsafe-text-is-escaped", { "src/view/row.mjs": swap(swap(ROW, "count || ", "count ?? "), ">${escape(label)}:", ">${label}:") }]],
    oracle: `${T}import { row } from "../src/view/row.mjs";
test("other rows", () => { assert.equal(row({ label: "A & B", count: 2 }), '<li title="A &amp; B">A &amp; B: 2</li>'); assert.equal(row({ label: "C", count: null }), '<li title="C">C: unknown</li>'); });
`,
  },
  dependency_upgrade: {
    title: "Prepare for version 2 of the formatting package", target: "src/label.mjs", inputs: { package: "example-format", from: "1.4.0", to: "2.0.0" },
    files: { "src/label.mjs": LABEL, "package.json": '{ "name": "workshop", "type": "module", "private": true, "dependencies": { "example-format": "1.4.0", "example-table": "3.0.0" } }\n', "package-lock.json": lock(),
      "test/support/format.mjs": "// The two versions as their documentation describes them.\nexport const one = { format: (value, digits) => { if (typeof digits !== \"number\") throw new TypeError(\"digits\"); return value.toFixed(digits); } };\nexport const two = { formatNumber: (value, { digits }) => value.toFixed(digits) };\n" },
    cases: cases({ works_with_old_version: "version 1", works_with_new_version: "version 2" }),
    test: `${T}import { label } from "../src/label.mjs";
import { one, two } from "./support/format.mjs";
test("version 1", () => assert.equal(label(one, 1.5), "1.50 units"));
test("version 2", () => assert.equal(label(two, 1.5), "1.50 units"));
`,
    good: { "src/label.mjs": swap(LABEL, "  return `${lib.format(value, 2)} units`;", "  const text = lib.formatNumber ? lib.formatNumber(value, { digits: 2 }) : lib.format(value, 2);\n  return `${text} units`;") },
    wrong: [["check.case-works-with-old-version", { "src/label.mjs": swap(LABEL, "lib.format(value, 2)", "lib.formatNumber(value, { digits: 2 })") }]],
    oracle: `${T}import { label } from "../src/label.mjs";
import { one, two } from "./support/format.mjs";
test("both give the same text", () => { for (const v of [0, 2, 10.25]) assert.equal(label(one, v), label(two, v)); });
`,
  },
  documentation: {
    title: "The guide points to files that moved", target: "docs/guide.md", write: ["docs/"], files: { "docs/guide.md": "# Guide\n\nThe code is in `src/name.mjs`. Begin with [the first steps](begin.md).\n" }, cases: {}, test: null,
    good: { "docs/guide.md": "# Guide\n\nThe code is in `src/names.mjs`. Begin with [the first steps](start.md).\n" },
    wrong: [["check.passes-after", { "docs/guide.md": "# Guide\n\nThe code is in `src/names.mjs`. Begin with [the first steps](begin.md).\n" }]],
    oracle: `${T}import { existsSync, readFileSync } from "node:fs";
test("every place exists", () => { const text = readFileSync(new URL("../docs/guide.md", import.meta.url), "utf8"); assert.match(text, /src\\/names\\.mjs/); assert.match(text, /\\(start\\.md\\)/); assert.ok(existsSync(new URL("../docs/start.md", import.meta.url))); });
`,
  },
  ci_failure: {
    title: "The check fails on main", target: "src/range.mjs", files: { "src/range.mjs": RANGE }, cases: cases({ reported_failure: "the lowest value is inside" }),
    test: `${T}import { inRange } from "../src/range.mjs";
test("the lowest value is inside", () => assert.equal(inRange(1, { min: 1, max: 3 }), true));
test("other values", () => { assert.equal(inRange(0, { min: 1, max: 3 }), false); assert.equal(inRange(3, { min: 1, max: 3 }), true); assert.equal(inRange(4, { min: 1, max: 3 }), false); });
`,
    good: { "src/range.mjs": swap(RANGE, "value > min", "value >= min") },
    wrong: [["check.test-0.test-regression-test-mjs", { "src/range.mjs": swap(RANGE, "value > min && value <= max", "value >= min") }]],
    oracle: `${T}import { inRange } from "../src/range.mjs";
test("negative values", () => { assert.equal(inRange(-2, { min: -2, max: -1 }), true); assert.equal(inRange(-3, { min: -2, max: -1 }), false); assert.equal(inRange(-1, { min: -2, max: -1 }), true); });
`,
  },
});

const WORKFLOW = ".github/workflows/ci.yml";
/** The CI result of the base commit. `how`: the failing test, or what the machine said. */
export const ciOf = (sha, line) => ({
  verdict: { sha, event: "pull_request", checks: [{ name: "Check", workflow: WORKFLOW, state: "failed", attempt: 1, run_id: 1 }], gaps: [], mixed_outcomes: [] }, required: [{ name: "Check", workflow: WORKFLOW }],
  logs: [{ check: "Check", workflow: WORKFLOW, text: `2026-01-05T08:00:01.0000000Z ${line}\n2026-01-05T08:00:02.0000000Z ##[error]Process completed with exit code 1.` }],
});
export const LOCKED = lock({ dependencies: { "example-format": "^1.0.0" } });
export const filesOf = (id, extra = {}) => ({ ...COMMON, ...FIXTURES[id].files, ...extra });
/** The request that a person would write for this fixture. */
export function requestOf(id, base, over = {}) {
  const f = FIXTURES[id];
  return {
    schema: REQUEST, issue: ISSUE, family: id, base, targets: [f.target], write: f.write ?? ["src/", "test/"], ...(f.test ? { test: { path: REGRESSION, content: f.test }, cases: f.cases } : {}),
    inputs: id === "ci_failure" ? { ci: ciOf(base, "not ok 1 - the lowest value is inside") } : f.inputs ?? {}, ...over,
  };
}
/** Raw records of a small backlog: this issue, two finished dependencies and unrelated work. */
export function backlogOf(id, { issues = [], pulls = [], body = null, state = "open", complete = true } = {}) {
  const f = FIXTURES[id], at = "2026-01-05T07:00:00Z", issue = (number, title, text, s = "open") => ({ number, title, body: text, state: s, state_reason: s === "closed" ? "completed" : null, labels: [], created_at: at, updated_at: at, closed_at: s === "closed" ? at : null });
  return {
    repo: NAME, observed_at: "2026-01-05T08:00:00Z",
    issues: { complete, items: [issue(3, "Set up the workshop", "## Objective\n\nCreate the repository.", "closed"), issue(4, "Name rules", "## Objective\n\nRemove spaces around names.", "closed"), issue(ISSUE, f.title, body ?? `## Objective\n\n${f.title}. See \`${f.target}\`.\n\n**Depends on** · #3, #4\n\n## Acceptance criteria\n\n- [ ] The regression test passes.\n- [ ] Old behavior stays the same.`, state), issue(8, "Print a summary each week", "## Objective\n\nWrite `src/summary.mjs`."), ...issues.map((x) => issue(x.number, x.title, x.body, x.state))] },
    pulls: { complete, items: pulls.map((p) => ({ title: "Work in progress", body: "", state: "open", draft: false, merged_at: null, created_at: at, updated_at: at, closed_at: null, head: { sha: "a".repeat(40), ref: `work-${p.number}` }, base: { sha: "b".repeat(40), ref: "main" }, ...p, files: { complete: p.known !== false, items: (p.files ?? []).map((filename) => ({ filename, status: "modified" })) } })) },
  };
}
export const ownershipOf = (over = []) => ({ schema: "dsi.ownership.v1", paths: ["src/", "test/", "docs/", "migrations/"].map((prefix) => ({ prefix, issue: ISSUE })).concat([{ prefix: "package.json", issue: 2 }, { prefix: "package-lock.json", issue: 2 }], over) });
