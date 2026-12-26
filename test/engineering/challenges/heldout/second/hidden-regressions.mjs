const js = String.raw;

const barHead = js`// The page bar below the search results of the recipe catalogue.
//
// - It shows the first page, the last page, the current page and the direct neighbours of the current page.
// - Pages left out between them are one <li class="gap">...</li>. If only a single page would be left out,
//   that page is shown instead of the gap.
// - The current page is <li><span aria-current="page">5</span></li> and never a link.
// - Every other page is <li><a href="?q=soup&amp;page=4">4</a></li>. The search text is written with encodeURIComponent.
// - Each page appears once, ascending. With one page or none there is no bar: the result is "".
// - The search text also stands in the label of the bar, escaped.

const escape = (text) => text.replace(/[&<>"']/g, (c) => "&#" + c.charCodeAt(0) + ";");
const GAP = '<li class="gap">...</li>';
`;
const barItem = js`
function item(n, page, query) {
  if (n === page) return '<li><span aria-current="page">' + n + "</span></li>";
  return '<li><a href="?q=' + escape(encodeURIComponent(query)) + "&amp;page=" + n + '">' + n + "</a></li>";
}
`;
const barWrap = js`
const wrap = (items, query) => '<ul aria-label="Pages for ' + escape(query) + '">' + items.join("") + "</ul>";
`;

const hoursHead = js`// Opening hours of the museum sites, as one line of text per language.
//
// - The database is the truth. The text is cached in KV under "hours:<site>:<language>".
// - Entries are written with expirationTtl 600, because the import tool changes the database without telling us.
// - After save() has returned, read() gives the new hours in every language.
// - If the database refuses a save, the error goes to the caller and visitors go on seeing the hours that
//   the database has.
// - An unknown site is null. That is not cached, because new sites are added during the day.

export const LANGUAGES = ["en", "de", "fr"];
export const MAX_AGE_SECONDS = 600;

const WORDS = { en: ["Open", "to"], de: ["Offen", "bis"], fr: ["Ouvert", "jusqu'a"] };
const keyOf = (site, language) => "hours:" + site + ":" + language;
const textOf = (hours, language) => WORDS[language][0] + " " + hours.from + " " + WORDS[language][1] + " " + hours.until;
`;
const hoursRead = js`
    async read(site, language) {
      const key = keyOf(site, language);
      const cached = await kv.get(key);
      if (cached !== null) return cached;
      const hours = await db.load(site);
      if (hours === null) return null;
      const text = textOf(hours, language);
      await kv.put(key, text, { expirationTtl: MAX_AGE_SECONDS });
      return text;
    },
`;
const stands = js`// Small stand-ins for KV and the database. Time is in seconds and moves only by hand.
export function makeKv() {
  const entries = new Map();
  return {
    now: 0,
    async get(key) {
      const entry = entries.get(key);
      return entry && entry.until > this.now ? entry.value : null;
    },
    async put(key, value, { expirationTtl = Infinity } = {}) {
      entries.set(key, { value, until: this.now + expirationTtl });
    },
    async delete(key) {
      entries.delete(key);
    },
  };
}

export function makeDb(rows) {
  const sites = new Map(Object.entries(rows));
  return {
    loads: 0,
    refuse: null,
    async load(site) {
      this.loads += 1;
      return sites.get(site) ?? null;
    },
    async store(site, hours) {
      if (this.refuse) throw this.refuse;
      sites.set(site, hours);
    },
  };
}
`;

export default [
  {
    id: "last-page-link",
    topic: "hidden-regressions",
    family: "frontend_regression",
    title: "The page bar has no link to the last page of the search results",
    files: {
      "src/page-bar.mjs": barHead + barItem + barWrap + js`
export function pageBar({ page, pages, query }) {
  if (pages <= 1) return "";
  const items = [];
  let before = 0;
  for (let n = 1; n < pages; n += 1) {
    if (n !== 1 && Math.abs(n - page) > 1) continue;
    if (n - before === 2) items.push(item(n - 1, page, query));
    if (n - before > 2) items.push(GAP);
    items.push(item(n, page, query));
    before = n;
  }
  return wrap(items, query);
}
`,
      "test/page-bar.test.mjs": js`import { test } from "node:test";
import assert from "node:assert/strict";
import { pageBar } from "../src/page-bar.mjs";

test("one page needs no bar", () => {
  assert.equal(pageBar({ page: 1, pages: 1, query: "soup" }), "");
});
`,
    },
    request: {
      targets: ["src/page-bar.mjs"],
      write: ["src/"],
      test: {
        path: "test/regression.test.mjs",
        content: js`import { test } from "node:test";
import assert from "node:assert/strict";
import { pageBar } from "../src/page-bar.mjs";

test("the last page can be reached", () => {
  const html = pageBar({ page: 5, pages: 12, query: "soup" });
  assert.ok(html.includes('<li><a href="?q=soup&amp;page=12">12</a></li></ul>'), html);
  assert.ok(html.includes('<span aria-current="page">5</span>'), html);
});

test("the search text cannot add markup", () => {
  const html = pageBar({ page: 1, pages: 12, query: '"><b>soup' });
  assert.ok(!html.includes("<b>"), html);
});
`,
      },
      cases: {
        expected_view: "the last page can be reached",
        unsafe_text_is_escaped: "the search text cannot add markup",
      },
      inputs: {},
    },
    oracle: js`import { test } from "node:test";
import assert from "node:assert/strict";
import { pageBar } from "../src/page-bar.mjs";

// Reads the bar as a visitor does: "4" is a link, "[5]" the current page, "..." a gap.
function view(html, query) {
  return [...html.matchAll(/<li([^>]*)>(.*?)<\/li>/g)].map(([, attributes, inner]) => {
    if (attributes.includes("gap")) return "...";
    const current = /^<span aria-current="page">(\d+)<\/span>$/.exec(inner);
    if (current) return "[" + current[1] + "]";
    const link = /^<a href="([^"]*)">(\d+)<\/a>$/.exec(inner);
    assert.ok(link, inner);
    const href = link[1].replace(/&amp;/g, "&").replace(/&#(\d+);/g, (all, code) => String.fromCharCode(code));
    assert.equal(href, "?q=" + encodeURIComponent(query) + "&page=" + link[2]);
    return link[2];
  }).join(" ");
}
const bar = (page, pages, query = "soup") => view(pageBar({ page, pages, query }), query);

test("bars drawn by hand", () => {
  assert.equal(bar(1, 12), "[1] 2 ... 12");
  assert.equal(bar(5, 12), "1 ... 4 [5] 6 ... 12");
  assert.equal(bar(4, 12), "1 2 3 [4] 5 ... 12");
  assert.equal(bar(9, 12), "1 ... 8 [9] 10 11 12");
  assert.equal(bar(11, 12), "1 ... 10 [11] 12");
  assert.equal(bar(12, 12), "1 ... 11 [12]");
  assert.equal(bar(1, 2), "[1] 2");
  assert.equal(bar(2, 2), "1 [2]");
  assert.equal(bar(1, 4), "[1] 2 3 4");
  assert.equal(pageBar({ page: 1, pages: 1, query: "soup" }), "");
  assert.equal(pageBar({ page: 1, pages: 0, query: "soup" }), "");
});

test("every bar keeps the rules", () => {
  for (let pages = 2; pages <= 15; pages += 1) {
    for (let page = 1; page <= pages; page += 1) {
      const parts = bar(page, pages).split(" ");
      const numbers = parts.map((p) => (p === "..." ? null : Number(p.replace(/\D/g, ""))));
      const shown = numbers.filter((n) => n !== null);
      assert.equal(parts.filter((p) => p.startsWith("[")).join(), "[" + page + "]");
      for (const n of [1, page - 1, page, page + 1, pages]) if (n >= 1 && n <= pages) assert.ok(shown.includes(n));
      numbers.forEach((n, i) => {
        if (n === null) assert.ok(numbers[i + 1] - numbers[i - 1] > 2, "a gap hides at least two pages");
        else if (i > 0 && numbers[i - 1] !== null) assert.equal(n, numbers[i - 1] + 1);
      });
    }
  }
});

test("search text is encoded in links and escaped in the label", () => {
  const query = 'a&b "<i>" 50%';
  bar(3, 9, query);
  const html = pageBar({ page: 3, pages: 9, query });
  assert.ok(!html.includes("<i>"));
  const label = /aria-label="([^"]*)"/.exec(html)[1];
  const plain = label.replace(/&#(\d+);/g, (all, code) => String.fromCharCode(code))
    .replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&quot;/g, '"').replace(/&amp;/g, "&");
  assert.equal(plain, "Pages for " + query);
});
`,
    candidates: [
      {
        name: "loop-to-the-end",
        correct: true,
        why: "The loop includes the last page and always keeps it; the gap rule works for it as for any other page.",
        files: {
          "src/page-bar.mjs": barHead + barItem + barWrap + js`
export function pageBar({ page, pages, query }) {
  if (pages <= 1) return "";
  const items = [];
  let before = 0;
  for (let n = 1; n <= pages; n += 1) {
    if (n !== 1 && n !== pages && Math.abs(n - page) > 1) continue;
    if (n - before === 2) items.push(item(n - 1, page, query));
    if (n - before > 2) items.push(GAP);
    items.push(item(n, page, query));
    before = n;
  }
  return wrap(items, query);
}
`,
        },
      },
      {
        name: "set-of-pages",
        correct: true,
        why: "Collects the wanted pages in a set, so that no page is doubled, and fills holes of one page.",
        files: {
          "src/page-bar.mjs": barHead + barItem + barWrap + js`
function pagesToShow(page, pages) {
  const wanted = new Set([1, page - 1, page, page + 1, pages]);
  const isShown = (n) => wanted.has(n) || (wanted.has(n - 1) && wanted.has(n + 1));
  return Array.from({ length: pages }, (_, i) => i + 1).filter(isShown);
}

export function pageBar({ page, pages, query }) {
  if (pages <= 1) return "";
  const items = pagesToShow(page, pages).flatMap((n, i, all) => {
    const hole = i > 0 && n - all[i - 1] > 1;
    return hole ? [GAP, item(n, page, query)] : [item(n, page, query)];
  });
  return wrap(items, query);
}
`,
        },
      },
      {
        name: "always-appends-a-link",
        correct: false,
        why: "Appends the last page always as a link, so the visitor on the last page sees no current page.",
        files: {
          "src/page-bar.mjs": barHead + js`
const link = (n, query) =>
  '<li><a href="?q=' + escape(encodeURIComponent(query)) + "&amp;page=" + n + '">' + n + "</a></li>";

function item(n, page, query) {
  if (n === page) return '<li><span aria-current="page">' + n + "</span></li>";
  return link(n, query);
}
` + barWrap + js`
export function pageBar({ page, pages, query }) {
  if (pages <= 1) return "";
  const items = [];
  let before = 0;
  for (let n = 1; n < pages; n += 1) {
    if (n !== 1 && Math.abs(n - page) > 1) continue;
    if (n - before === 2) items.push(item(n - 1, page, query));
    if (n - before > 2) items.push(GAP);
    items.push(item(n, page, query));
    before = n;
  }
  if (pages - before === 2) items.push(item(pages - 1, page, query));
  if (pages - before > 2) items.push(GAP);
  items.push(link(pages, query));
  return wrap(items, query);
}
`,
        },
      },
      {
        name: "gap-for-a-single-page",
        correct: false,
        why: "Draws a gap also where it hides a single page; the header says that this page is shown.",
        files: {
          "src/page-bar.mjs": barHead + barItem + barWrap + js`
export function pageBar({ page, pages, query }) {
  if (pages <= 1) return "";
  const shown = [...new Set([1, page - 1, page, page + 1, pages])]
    .filter((n) => n >= 1 && n <= pages)
    .sort((a, b) => a - b);
  const items = [];
  shown.forEach((n, i) => {
    if (i > 0 && n - shown[i - 1] > 1) items.push(GAP);
    items.push(item(n, page, query));
  });
  return wrap(items, query);
}
`,
        },
      },
    ],
  },
  {
    id: "museum-hours-cache",
    topic: "hidden-regressions",
    family: "kv_cache",
    title: "New opening hours appear on the museum page only minutes after they were saved",
    files: {
      "src/hours.mjs": hoursHead + js`
export function createHours({ kv, db }) {
  return {` + hoursRead + js`
    async save(site, hours) {
      await db.store(site, hours);
    },
  };
}
`,
      "test/support/stands.mjs": stands,
      "test/hours.test.mjs": js`import { test } from "node:test";
import assert from "node:assert/strict";
import { createHours } from "../src/hours.mjs";
import { makeDb, makeKv } from "./support/stands.mjs";

test("writes the hours in the language of the visitor", async () => {
  const hours = createHours({ kv: makeKv(), db: makeDb({ harbour: { from: "09:00", until: "17:00" } }) });
  assert.equal(await hours.read("harbour", "de"), "Offen 09:00 bis 17:00");
});
`,
    },
    request: {
      targets: ["src/hours.mjs"],
      write: ["src/"],
      test: {
        path: "test/regression.test.mjs",
        content: js`import { test } from "node:test";
import assert from "node:assert/strict";
import { createHours } from "../src/hours.mjs";
import { makeDb, makeKv } from "./support/stands.mjs";

const setUp = () => {
  const db = makeDb({ harbour: { from: "09:00", until: "17:00" } });
  return { db, hours: createHours({ kv: makeKv(), db }) };
};

test("saved hours are seen at once", async () => {
  const { hours } = setUp();
  assert.equal(await hours.read("harbour", "en"), "Open 09:00 to 17:00");
  await hours.save("harbour", { from: "10:00", until: "18:00" });
  assert.equal(await hours.read("harbour", "en"), "Open 10:00 to 18:00");
});

test("the second read does not ask the database", async () => {
  const { db, hours } = setUp();
  await hours.read("harbour", "en");
  await hours.read("harbour", "en");
  assert.equal(db.loads, 1);
});
`,
      },
      cases: {
        changed_value_is_seen: "saved hours are seen at once",
        second_read_is_cached: "the second read does not ask the database",
      },
      inputs: { max_age_seconds: 600 },
    },
    oracle: js`import { test } from "node:test";
import assert from "node:assert/strict";
import { createHours } from "../src/hours.mjs";

function setUp() {
  const entries = new Map();
  const kv = {
    now: 0,
    async get(key) {
      const e = entries.get(key);
      return e && e.until > kv.now ? e.value : null;
    },
    async put(key, value, options = {}) {
      entries.set(key, { value, until: kv.now + (options.expirationTtl ?? Infinity) });
    },
    async delete(key) { entries.delete(key); },
  };
  const rows = new Map([["harbour", { from: "09:00", until: "17:00" }], ["castle", { from: "11:00", until: "15:00" }]]);
  const db = {
    loads: 0,
    refuse: null,
    async load(site) { db.loads += 1; return rows.get(site) ?? null; },
    async store(site, hours) { if (db.refuse) throw db.refuse; rows.set(site, hours); },
  };
  return { kv, db, rows, hours: createHours({ kv, db }) };
}
const all = async (hours, site) => [await hours.read(site, "en"), await hours.read(site, "de"), await hours.read(site, "fr")];
const old = ["Open 09:00 to 17:00", "Offen 09:00 bis 17:00", "Ouvert 09:00 jusqu'a 17:00"];
const fresh = ["Open 10:00 to 18:00", "Offen 10:00 bis 18:00", "Ouvert 10:00 jusqu'a 18:00"];

test("a save is seen in every language and only for its site", async () => {
  const { hours } = setUp();
  assert.deepEqual(await all(hours, "harbour"), old);
  await hours.read("castle", "de");
  await hours.save("harbour", { from: "10:00", until: "18:00" });
  assert.deepEqual(await all(hours, "harbour"), fresh);
  assert.equal(await hours.read("castle", "de"), "Offen 11:00 bis 15:00");
});

test("a refused save changes nothing for visitors", async () => {
  for (const warm of [true, false]) {
    const { db, hours } = setUp();
    if (warm) await all(hours, "harbour");
    db.refuse = new Error("read only");
    await assert.rejects(hours.save("harbour", { from: "10:00", until: "18:00" }), (e) => e === db.refuse);
    assert.deepEqual(await all(hours, "harbour"), old);
  }
});

test("a change behind our back is seen after ten minutes, also after a save", async () => {
  const { kv, rows, hours } = setUp();
  await hours.save("harbour", { from: "08:00", until: "12:00" });
  await all(hours, "harbour");
  rows.set("harbour", { from: "10:00", until: "18:00" });
  kv.now = 601;
  assert.deepEqual(await all(hours, "harbour"), fresh);
});

test("reads are cached per language", async () => {
  const { db, hours } = setUp();
  await all(hours, "harbour");
  const loads = db.loads;
  assert.deepEqual(await all(hours, "harbour"), old);
  assert.equal(db.loads, loads);
});

test("an unknown site is asked again", async () => {
  const { rows, hours } = setUp();
  assert.equal(await hours.read("tower", "en"), null);
  rows.set("tower", { from: "10:00", until: "18:00" });
  assert.equal(await hours.read("tower", "en"), fresh[0]);
});
`,
    candidates: [
      {
        name: "drop-every-language",
        correct: true,
        why: "Drops the entries of all languages after the database has accepted the hours.",
        files: {
          "src/hours.mjs": hoursHead + js`
export function createHours({ kv, db }) {
  return {` + hoursRead + js`
    async save(site, hours) {
      await db.store(site, hours);
      await Promise.all(LANGUAGES.map((language) => kv.delete(keyOf(site, language))));
    },
  };
}
`,
        },
      },
      {
        name: "write-through",
        correct: true,
        why: "Writes the new text of every language with the same life time, after the database.",
        files: {
          "src/hours.mjs": hoursHead + js`
export function createHours({ kv, db }) {
  async function remember(site, language, hours) {
    const text = textOf(hours, language);
    await kv.put(keyOf(site, language), text, { expirationTtl: MAX_AGE_SECONDS });
    return text;
  }

  return {
    async read(site, language) {
      const cached = await kv.get(keyOf(site, language));
      if (cached !== null) return cached;
      const hours = await db.load(site);
      return hours === null ? null : remember(site, language, hours);
    },

    async save(site, hours) {
      await db.store(site, hours);
      for (const language of LANGUAGES) await remember(site, language, hours);
    },
  };
}
`,
        },
      },
      {
        name: "drops-english-only",
        correct: false,
        why: "Drops only the English entry; German and French visitors see the old hours after a save.",
        files: {
          "src/hours.mjs": hoursHead + js`
export function createHours({ kv, db }) {
  return {` + hoursRead + js`
    async save(site, hours) {
      await db.store(site, hours);
      await kv.delete(keyOf(site, "en"));
    },
  };
}
`,
        },
      },
      {
        name: "cache-before-database",
        correct: false,
        why: "Fills the cache before the database has accepted the hours, so a refused save is shown to visitors.",
        files: {
          "src/hours.mjs": hoursHead + js`
export function createHours({ kv, db }) {
  return {` + hoursRead + js`
    async save(site, hours) {
      for (const language of LANGUAGES) {
        await kv.put(keyOf(site, language), textOf(hours, language), { expirationTtl: MAX_AGE_SECONDS });
      }
      await db.store(site, hours);
    },
  };
}
`,
        },
      },
    ],
  },
];
