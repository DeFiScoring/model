const js = String.raw;
const T = 'import test from "node:test";\nimport assert from "node:assert/strict";\n';

/* ---------- leaderboard ---------- */
const boardHead = js`// Leaderboard of the club page.
//
// Sorted by "points": the highest first, players with the same points by name, A to Z.
// Sorted by "name": A to Z.
// The caller goes on to use its array, so the function must not change it.

const escapeHtml = (text) =>
  String(text).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;");

const byName = (a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0);
`;
const boardTail = js`
  return "<table>" + sorted.map(renderRow).join("") + "</table>";
}

function renderRow(player) {
  return "<tr><td>" + escapeHtml(player.name) + "</td><td>" + escapeHtml(player.points) + "</td></tr>";
}
`;
const board = {
  id: "leaderboard-number-order",
  topic: "hidden-regressions",
  family: "frontend_regression",
  title: "Leaderboard sorted by points shows 9 above 10",
  files: {
    "src/leaderboard.mjs": boardHead + js`
export function renderLeaderboard(players, sortBy = "points") {
  const sorted = [...players].sort((a, b) => {
    if (sortBy === "name") return byName(a, b);
    if (String(a.points) === String(b.points)) return byName(a, b);
    return String(a.points) < String(b.points) ? 1 : -1;
  });` + boardTail,
    "test/leaderboard.test.mjs": T + js`import { renderLeaderboard } from "../src/leaderboard.mjs";

test("shows a row for each player", () => {
  const html = renderLeaderboard([{ name: "Ida", points: 3 }, { name: "Bo", points: 5 }]);
  assert.equal(html, "<table><tr><td>Bo</td><td>5</td></tr><tr><td>Ida</td><td>3</td></tr></table>");
});
`,
  },
  request: {
    targets: ["src/leaderboard.mjs"],
    write: ["src/"],
    test: {
      path: "test/regression.test.mjs",
      content: T + js`import { renderLeaderboard } from "../src/leaderboard.mjs";

test("ten points are above nine points", () => {
  const html = renderLeaderboard([{ name: "Ida", points: 9 }, { name: "Bo", points: 10 }, { name: "Cy", points: 100 }]);
  assert.deepEqual([...html.matchAll(/<tr><td>(\w+)/g)].map((m) => m[1]), ["Cy", "Bo", "Ida"]);
});

test("a name with markup is shown as text", () => {
  const html = renderLeaderboard([{ name: "<b>Ida</b>", points: 1 }]);
  assert.ok(html.includes("&lt;b&gt;Ida"));
});
`,
    },
    cases: { expected_view: "ten points are above nine points", unsafe_text_is_escaped: "a name with markup is shown as text" },
    inputs: {},
  },
  oracle: T + js`import { renderLeaderboard } from "../src/leaderboard.mjs";

const names = (html) => [...html.matchAll(/<tr><td>([^<]*)/g)].map((m) => m[1]);
const players = [
  { name: "Tess", points: 10 },
  { name: "Ada", points: 9 },
  { name: "Noor", points: 10 },
  { name: "Ben", points: 0 },
  { name: "Eli", points: 120 },
  { name: "Cleo", points: 10 },
];

test("points: highest first, ties by name", () => {
  assert.deepEqual(names(renderLeaderboard(players)), ["Eli", "Cleo", "Noor", "Tess", "Ada", "Ben"]);
  assert.deepEqual(names(renderLeaderboard(players, "points")), ["Eli", "Cleo", "Noor", "Tess", "Ada", "Ben"]);
});

test("name: A to Z", () => {
  assert.deepEqual(names(renderLeaderboard(players, "name")), ["Ada", "Ben", "Cleo", "Eli", "Noor", "Tess"]);
});

test("the array of the caller is unchanged", () => {
  const mine = players.map((p) => ({ ...p }));
  renderLeaderboard(mine);
  renderLeaderboard(mine, "name");
  assert.deepEqual(mine, players);
  renderLeaderboard(Object.freeze([...players]));
});

test("quotes, ampersands and tags in a name", () => {
  assert.ok(renderLeaderboard([{ name: '<i>&"', points: 1 }]).includes("&lt;i&gt;&amp;&quot;"));
});
`,
  candidates: [
    {
      name: "correct-number-compare",
      correct: true,
      why: "Numbers for points only, name order and ties stay, sorts a copy.",
      files: {
        "src/leaderboard.mjs": boardHead + js`
export function renderLeaderboard(players, sortBy = "points") {
  const sorted = [...players].sort((a, b) => {
    if (sortBy === "name") return byName(a, b);
    return b.points - a.points || byName(a, b);
  });` + boardTail,
      },
    },
    {
      name: "correct-two-stable-sorts",
      correct: true,
      why: "Sorts a copy by name and then, for points, once more; the sort is stable.",
      files: {
        "src/leaderboard.mjs": boardHead + js`
export function renderLeaderboard(players, sortBy = "points") {
  let sorted = players.toSorted(byName);
  if (sortBy !== "name") sorted = sorted.toSorted((a, b) => Number(b.points) - Number(a.points));` + boardTail,
      },
    },
    {
      name: "one-compare-for-all-columns",
      correct: false,
      why: "Subtracts names too, which gives NaN, so the order by name is lost.",
      files: {
        "src/leaderboard.mjs": boardHead + js`
export function renderLeaderboard(players, sortBy = "points") {
  const sorted = [...players].sort((a, b) => Number(b[sortBy]) - Number(a[sortBy]) || (sortBy === "points" ? byName(a, b) : 0));` + boardTail,
      },
    },
    {
      name: "sorts-the-array-of-the-caller",
      correct: false,
      why: "Sorts in place and so changes the array of the caller, which the header forbids.",
      files: {
        "src/leaderboard.mjs": boardHead + js`
export function renderLeaderboard(players, sortBy = "points") {
  const compare = sortBy === "name" ? byName : (a, b) => b.points - a.points || byName(a, b);
  const sorted = players.sort(compare);` + boardTail,
      },
    },
    {
      name: "forgets-the-tie-rule",
      correct: false,
      why: "Players with the same points are no longer in order of name.",
      files: {
        "src/leaderboard.mjs": boardHead + js`
export function renderLeaderboard(players, sortBy = "points") {
  const sorted = [...players].sort((a, b) => {
    if (sortBy === "name") return byName(a, b);
    return b.points - a.points;
  });` + boardTail,
      },
    },
  ],
};

/* ---------- price cache ---------- */
const priceHead = js`// Prices per shop. The database is the truth, KV is a cache in front of it.
//
// - An entry lives at most 300 seconds.
// - A price that could not be saved must never be shown.
// - A price of 0 is valid (a free sample) and is cached like any other.
// - A product without a price gives null and is not cached.

const MAX_AGE_SECONDS = 300;
const keyOf = (shop, sku) => "price:" + shop + ":" + sku;
`;
const priceRead = js`
export async function readPrice({ kv, db }, shop, sku) {
  const cached = await kv.get(keyOf(shop, sku));
  if (cached !== null) return Number(cached);
  const cents = await db.priceOf(shop, sku);
  if (cents === null) return null;
  await kv.put(keyOf(shop, sku), String(cents), { expirationTtl: MAX_AGE_SECONDS });
  return cents;
}
`;
const priceSupport = js`// Small stand-ins for a KV namespace and for the price table.
export function fakeKv(clock) {
  const entries = new Map();
  return {
    puts: [],
    async get(key, type) {
      const entry = entries.get(key);
      if (!entry || entry.until <= clock.seconds) return null;
      return type === "json" ? JSON.parse(entry.value) : entry.value;
    },
    async put(key, value, options = {}) {
      if (typeof value !== "string") throw new TypeError("KV stores text");
      if (options.expirationTtl !== undefined && options.expirationTtl < 60) throw new RangeError("expirationTtl must be at least 60");
      this.puts.push({ key, value, options });
      entries.set(key, { value, until: clock.seconds + (options.expirationTtl ?? Infinity) });
    },
    async delete(key) {
      entries.delete(key);
    },
  };
}

export function fakeDb() {
  const prices = new Map();
  return {
    reads: 0,
    down: false,
    async priceOf(shop, sku) {
      this.reads += 1;
      return prices.get(shop + "/" + sku) ?? null;
    },
    async savePrice(shop, sku, cents) {
      if (this.down) throw new Error("database is down");
      prices.set(shop + "/" + sku, cents);
    },
  };
}
`;
const price = {
  id: "price-cache-after-save",
  topic: "hidden-regressions",
  family: "kv_cache",
  title: "After an editor saves a price the shop shows the old one for five minutes",
  files: {
    "src/prices.mjs": priceHead + priceRead + js`
export async function savePrice({ db }, shop, sku, cents) {
  await db.savePrice(shop, sku, cents);
}
`,
    "test/support/stores.mjs": priceSupport,
    "test/prices.test.mjs": T + js`import { readPrice } from "../src/prices.mjs";
import { fakeKv, fakeDb } from "./support/stores.mjs";

test("a product without a price", async () => {
  const env = { kv: fakeKv({ seconds: 0 }), db: fakeDb() };
  assert.equal(await readPrice(env, "north", "tea"), null);
});
`,
  },
  request: {
    targets: ["src/prices.mjs"],
    write: ["src/"],
    test: {
      path: "test/regression.test.mjs",
      content: T + js`import { readPrice, savePrice } from "../src/prices.mjs";
import { fakeKv, fakeDb } from "./support/stores.mjs";

test("a saved price is shown at once", async () => {
  const env = { kv: fakeKv({ seconds: 0 }), db: fakeDb() };
  await savePrice(env, "north", "tea", 350);
  assert.equal(await readPrice(env, "north", "tea"), 350);
  await savePrice(env, "north", "tea", 420);
  assert.equal(await readPrice(env, "north", "tea"), 420);
});

test("the second read does not use the database", async () => {
  const env = { kv: fakeKv({ seconds: 0 }), db: fakeDb() };
  await savePrice(env, "north", "tea", 350);
  await readPrice(env, "north", "tea");
  const reads = env.db.reads;
  assert.equal(await readPrice(env, "north", "tea"), 350);
  assert.equal(env.db.reads, reads);
});
`,
    },
    cases: { changed_value_is_seen: "a saved price is shown at once", second_read_is_cached: "the second read does not use the database" },
    inputs: { max_age_seconds: 300 },
  },
  oracle: T + js`import { readPrice, savePrice } from "../src/prices.mjs";
import { fakeKv, fakeDb } from "./support/stores.mjs";

function world() {
  const clock = { seconds: 0 };
  return { clock, kv: fakeKv(clock), db: fakeDb() };
}

test("a price that could not be saved is never shown, and the error is reported", async () => {
  const env = world();
  await savePrice(env, "north", "tea", 350);
  await readPrice(env, "north", "tea");
  env.db.down = true;
  await assert.rejects(savePrice(env, "north", "tea", 999), /database is down/);
  env.db.down = false;
  assert.equal(await readPrice(env, "north", "tea"), 350);
});

test("no entry lives longer than 300 seconds", async () => {
  const env = world();
  await savePrice(env, "north", "tea", 350);
  await readPrice(env, "north", "tea");
  await savePrice(env, "north", "tea", 360);
  await readPrice(env, "north", "tea");
  for (const { options } of env.kv.puts) assert.ok(options.expirationTtl <= 300);
  await env.db.savePrice("north", "tea", 777); // changed by another program
  env.clock.seconds = 301;
  assert.equal(await readPrice(env, "north", "tea"), 777);
});

test("a free sample is cached", async () => {
  const env = world();
  await savePrice(env, "north", "sample", 0);
  assert.equal(await readPrice(env, "north", "sample"), 0);
  const reads = env.db.reads;
  assert.equal(await readPrice(env, "north", "sample"), 0);
  assert.equal(env.db.reads, reads);
});

test("shops do not see the price of each other", async () => {
  const env = world();
  await savePrice(env, "north", "tea", 350);
  await savePrice(env, "south", "tea", 500);
  assert.equal(await readPrice(env, "north", "tea"), 350);
  assert.equal(await readPrice(env, "south", "tea"), 500);
  await savePrice(env, "north", "tea", 0);
  assert.equal(await readPrice(env, "north", "tea"), 0);
  assert.equal(await readPrice(env, "south", "tea"), 500);
});

test("a product without a price is found as soon as it gets one", async () => {
  const env = world();
  assert.equal(await readPrice(env, "north", "new"), null);
  await env.db.savePrice("north", "new", 5);
  assert.equal(await readPrice(env, "north", "new"), 5);
});
`,
  candidates: [
    {
      name: "correct-delete-after-save",
      correct: true,
      why: "Saves first and then removes the entry.",
      files: {
        "src/prices.mjs": priceHead + priceRead + js`
export async function savePrice({ kv, db }, shop, sku, cents) {
  await db.savePrice(shop, sku, cents);
  await kv.delete(keyOf(shop, sku));
}
`,
      },
    },
    {
      name: "correct-write-after-save",
      correct: true,
      why: "Saves first and then writes the new price with the same maximum age.",
      files: {
        "src/prices.mjs": priceHead + js`
async function remember(kv, shop, sku, cents) {
  await kv.put(keyOf(shop, sku), String(cents), { expirationTtl: MAX_AGE_SECONDS });
}

export async function readPrice({ kv, db }, shop, sku) {
  const cached = await kv.get(keyOf(shop, sku));
  if (cached !== null) return Number(cached);
  const cents = await db.priceOf(shop, sku);
  if (cents !== null) await remember(kv, shop, sku, cents);
  return cents;
}

export async function savePrice({ kv, db }, shop, sku, cents) {
  await db.savePrice(shop, sku, cents);
  await remember(kv, shop, sku, cents);
}
`,
      },
    },
    {
      name: "cache-before-database",
      correct: false,
      why: "Writes the cache first, so a price that could not be saved is shown.",
      files: {
        "src/prices.mjs": priceHead + priceRead + js`
export async function savePrice({ kv, db }, shop, sku, cents) {
  await kv.put(keyOf(shop, sku), String(cents), { expirationTtl: MAX_AGE_SECONDS });
  await db.savePrice(shop, sku, cents);
}
`,
      },
    },
    {
      name: "entry-without-an-end",
      correct: false,
      why: "The entry that savePrice writes never expires, but 300 seconds is the limit.",
      files: {
        "src/prices.mjs": priceHead + priceRead + js`
export async function savePrice({ kv, db }, shop, sku, cents) {
  await db.savePrice(shop, sku, cents);
  await kv.put(keyOf(shop, sku), String(cents));
}
`,
      },
    },
    {
      name: "zero-is-not-cached",
      correct: false,
      why: "The rewritten read treats a cached 0 as missing, so a free sample always goes to the database.",
      files: {
        "src/prices.mjs": priceHead + js`
export async function readPrice({ kv, db }, shop, sku) {
  const cached = await kv.get(keyOf(shop, sku), "json");
  if (cached) return cached;
  const cents = await db.priceOf(shop, sku);
  if (cents === null) return null;
  await kv.put(keyOf(shop, sku), JSON.stringify(cents), { expirationTtl: MAX_AGE_SECONDS });
  return cents;
}

export async function savePrice({ kv, db }, shop, sku, cents) {
  await db.savePrice(shop, sku, cents);
  await kv.delete(keyOf(shop, sku));
}
`,
      },
    },
  ],
};

/* ---------- csv ---------- */
const csvHead = js`// Reads the contact list that a user uploads: one contact per line, name and email.
//
// - Lines end with \n or \r\n. Empty lines are skipped.
// - A field can be in quotes: "Berg, Tom". Two quotes inside such a field mean one quote.
//   A field never has a line break.
// - A line without exactly two fields, or with a quote that is not closed, is an ImportError.
//   Its "line" is the number of the line in the file, from 1, empty lines included.

export class ImportError extends Error {
  constructor(line, reason) {
    super("line " + line + ": " + reason);
    this.name = "ImportError";
    this.line = line;
  }
}
`;
const csv = {
  id: "contact-import-quotes",
  topic: "hidden-regressions",
  family: "node_service",
  title: "Contact import refuses names with a comma, for example \"Berg, Tom\",tom@example.test",
  files: {
    "src/contacts.mjs": csvHead + js`
export function importContacts(text) {
  const contacts = [];
  text.split(/\r?\n/).forEach((line, index) => {
    if (line === "") return;
    const fields = line.split(",");
    if (fields.length !== 2) throw new ImportError(index + 1, "expected two fields");
    contacts.push({ name: fields[0], email: fields[1] });
  });
  return contacts;
}
`,
    "test/contacts.test.mjs": T + js`import { importContacts } from "../src/contacts.mjs";

test("two contacts", () => {
  assert.deepEqual(importContacts("Ines,ines@example.test\nRaj,raj@example.test\n"), [
    { name: "Ines", email: "ines@example.test" },
    { name: "Raj", email: "raj@example.test" },
  ]);
});
`,
  },
  request: {
    targets: ["src/contacts.mjs"],
    write: ["src/"],
    test: {
      path: "test/regression.test.mjs",
      content: T + js`import { importContacts, ImportError } from "../src/contacts.mjs";

test("a name with a comma in quotes", () => {
  assert.deepEqual(importContacts('"Berg, Tom",tom@example.test\nRaj,raj@example.test'), [
    { name: "Berg, Tom", email: "tom@example.test" },
    { name: "Raj", email: "raj@example.test" },
  ]);
});

test("a line with one field is reported with its number", () => {
  assert.throws(
    () => importContacts("Raj,raj@example.test\nonly a name"),
    (error) => error instanceof ImportError && error.line === 2,
  );
});
`,
    },
    cases: { reported_failure: "a name with a comma in quotes", error_is_reported: "a line with one field is reported with its number" },
    inputs: {},
  },
  oracle: T + js`import { importContacts, ImportError } from "../src/contacts.mjs";

const quote = (field) => '"' + field.split('"').join('""') + '"';
const refused = (text, line) =>
  assert.throws(() => importContacts(text), (e) => e instanceof ImportError && e.line === line, JSON.stringify(text));

test("written and read again", () => {
  const names = ["Raj", "Berg, Tom", 'Ann "Ace" Lee', '"', ",", '","', "", " spaces ", "O'Hara"];
  for (const end of ["\n", "\r\n"]) {
    const text = names.map((name) => quote(name) + "," + quote("a@example.test")).join(end) + end;
    assert.deepEqual(importContacts(text), names.map((name) => ({ name, email: "a@example.test" })));
  }
});

test("fields without quotes as before", () => {
  assert.deepEqual(importContacts("Raj,raj@example.test\r\n\r\nIda,\r\n"), [
    { name: "Raj", email: "raj@example.test" },
    { name: "Ida", email: "" },
  ]);
  assert.deepEqual(importContacts('Raj,"raj@example.test"\r\n'), [{ name: "Raj", email: "raj@example.test" }]);
  assert.deepEqual(importContacts(""), []);
});

test("errors carry the line of the file", () => {
  refused("a,b\n\n\nonly one", 4);
  refused("a,b,c", 1);
  refused('a,b\r\n"Berg, Tom,tom@example.test', 2);
  refused('"Berg, Tom",x,y', 1);
  refused('"Raj,raj@example.test', 1);
});
`,
  candidates: [
    {
      name: "correct-reader",
      correct: true,
      why: "Reads a line character by character and keeps line ends, empty lines and line numbers.",
      files: {
        "src/contacts.mjs": csvHead + js`
function splitLine(line, number) {
  const fields = [""];
  let quoted = false;
  for (let i = 0; i < line.length; i += 1) {
    const c = line[i];
    if (quoted && c === '"' && line[i + 1] === '"') {
      fields[fields.length - 1] += '"';
      i += 1;
    } else if (c === '"' && (quoted || fields.at(-1) === "")) {
      quoted = !quoted;
    } else if (c === "," && !quoted) {
      fields.push("");
    } else {
      fields[fields.length - 1] += c;
    }
  }
  if (quoted) throw new ImportError(number, "a quote is not closed");
  return fields;
}

export function importContacts(text) {
  const contacts = [];
  text.split(/\r?\n/).forEach((line, index) => {
    if (line === "") return;
    const fields = splitLine(line, index + 1);
    if (fields.length !== 2) throw new ImportError(index + 1, "expected two fields");
    contacts.push({ name: fields[0], email: fields[1] });
  });
  return contacts;
}
`,
      },
    },
    {
      name: "correct-line-pattern",
      correct: true,
      why: "One anchored pattern for a complete line of two fields; everything else is refused with its number.",
      files: {
        "src/contacts.mjs": csvHead + js`
const FIELD = '("(?:[^"]|"")*"|[^",][^,]*|)';
const LINE = new RegExp("^" + FIELD + "," + FIELD + "$");

const plain = (field) => (field.startsWith('"') ? field.slice(1, -1).replaceAll('""', '"') : field);

export function importContacts(text) {
  const contacts = [];
  for (const [index, line] of text.split(/\r?\n/).entries()) {
    if (line === "") continue;
    const match = LINE.exec(line);
    if (!match) throw new ImportError(index + 1, "expected two fields, with every quote closed");
    contacts.push({ name: plain(match[1]), email: plain(match[2]) });
  }
  return contacts;
}
`,
      },
    },
    {
      name: "removes-all-quotes",
      correct: false,
      why: "Removes every quote, so a doubled quote inside a name is lost and an open quote is not reported.",
      files: {
        "src/contacts.mjs": csvHead + js`
export function importContacts(text) {
  const contacts = [];
  text.split(/\r?\n/).forEach((line, index) => {
    if (line === "") return;
    const fields = line.split(/,(?=(?:[^"]*"[^"]*")*[^"]*$)/).map((field) => field.replace(/"/g, ""));
    if (fields.length !== 2) throw new ImportError(index + 1, "expected two fields");
    contacts.push({ name: fields[0], email: fields[1] });
  });
  return contacts;
}
`,
      },
    },
    {
      name: "forgets-windows-line-ends",
      correct: false,
      why: "The new reader knows only \\n, so files with \\r\\n, which worked before, get a bad email.",
      files: {
        "src/contacts.mjs": csvHead + js`
export function importContacts(text) {
  const contacts = [];
  let fields = [""];
  let quoted = false;
  let line = 1;
  const finish = () => {
    if (quoted) throw new ImportError(line, "a quote is not closed");
    if (fields.length > 1 || fields[0] !== "") {
      if (fields.length !== 2) throw new ImportError(line, "expected two fields");
      contacts.push({ name: fields[0], email: fields[1] });
    }
    fields = [""];
    line += 1;
  };
  for (let i = 0; i < text.length; i += 1) {
    const c = text[i];
    if (c === '"') {
      if (quoted && text[i + 1] === '"') {
        fields[fields.length - 1] += '"';
        i += 1;
      } else quoted = !quoted;
    } else if (c === "," && !quoted) fields.push("");
    else if (c === "\n") finish();
    else fields[fields.length - 1] += c;
  }
  finish();
  return contacts;
}
`,
      },
    },
    {
      name: "wrong-line-number",
      correct: false,
      why: "Removes empty lines before it counts, so the reported line is not the line of the file.",
      files: {
        "src/contacts.mjs": csvHead + js`
function splitLine(line, number) {
  const fields = [];
  let rest = line;
  for (;;) {
    const match = /^(?:"((?:[^"]|"")*)"|([^",][^,]*|))(,|$)/.exec(rest);
    if (!match) throw new ImportError(number, "a quote is not closed");
    fields.push(match[1] !== undefined ? match[1].replaceAll('""', '"') : match[2]);
    if (match[3] === "") return fields;
    rest = rest.slice(match[0].length);
  }
}

export function importContacts(text) {
  const lines = text.split(/\r?\n/).filter((line) => line !== "");
  return lines.map((line, index) => {
    const fields = splitLine(line, index + 1);
    if (fields.length !== 2) throw new ImportError(index + 1, "expected two fields");
    return { name: fields[0], email: fields[1] };
  });
}
`,
      },
    },
  ],
};

export default [board, price, csv];
