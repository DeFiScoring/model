const js = String.raw;
const T = 'import test from "node:test";\nimport assert from "node:assert/strict";\n';
const pretty = (value) => JSON.stringify(value, null, 2) + "\n";

/* ---------- peer conflict ---------- */
const chart = {
  id: "chart-peer-range",
  topic: "dependency-conflicts",
  family: "dependency_upgrade",
  title: "Upgrade plotkit from 3.4.1 to 4.0.0",
  start: false,
  because: "report-grid 2.1.0 accepts only plotkit ^3.0.0 as a peer, so 4.0.0 cannot be installed next to it.",
  files: {
    "package.json": pretty({
      name: "sales-dashboard",
      version: "1.0.0",
      private: true,
      type: "module",
      dependencies: { plotkit: "3.4.1", "report-grid": "2.1.0" },
    }),
    "package-lock.json": pretty({
      name: "sales-dashboard",
      version: "1.0.0",
      lockfileVersion: 3,
      requires: true,
      packages: {
        "": { name: "sales-dashboard", version: "1.0.0", dependencies: { plotkit: "3.4.1", "report-grid": "2.1.0" } },
        "node_modules/plotkit": { version: "3.4.1" },
        "node_modules/report-grid": { version: "2.1.0", peerDependencies: { plotkit: "^3.0.0" } },
      },
    }),
    "src/sales-chart.mjs": js`// Draws the sales of a year. plotkit is passed in.
export function salesChart(plotkit, months) {
  return plotkit.bar({ values: months });
}
`,
    "test/support/plotkit-3.mjs": js`export const version = "3.4.1";
export const bar = ({ values }) => "bar:" + values.join(",");
`,
    "test/support/plotkit-4.mjs": js`export const version = "4.0.0";
export const draw = (kind, { values }) => kind + ":" + values.join(",");
`,
    "test/sales-chart.test.mjs": T + js`import * as plotkit from "./support/plotkit-3.mjs";
import { salesChart } from "../src/sales-chart.mjs";

test("draws a bar for each month", () => {
  assert.equal(salesChart(plotkit, [3, 4]), "bar:3,4");
});
`,
  },
  request: {
    targets: ["src/sales-chart.mjs"],
    write: ["src/"],
    test: {
      path: "test/regression.test.mjs",
      content: T + js`import * as oldKit from "./support/plotkit-3.mjs";
import * as newKit from "./support/plotkit-4.mjs";
import { salesChart } from "../src/sales-chart.mjs";

test("the chart with plotkit 3", () => {
  assert.equal(salesChart(oldKit, [3, 4]), "bar:3,4");
});

test("the chart with plotkit 4", () => {
  assert.equal(salesChart(newKit, [3, 4]), "bar:3,4");
});
`,
    },
    cases: { works_with_old_version: "the chart with plotkit 3", works_with_new_version: "the chart with plotkit 4" },
    inputs: { package: "plotkit", from: "3.4.1", to: "4.0.0" },
  },
  oracle: "",
  candidates: [],
};

/* ---------- mail client ---------- */
const mailManifest = (version) =>
  pretty({ name: "box-office", version: "1.0.0", private: true, type: "module", dependencies: { postbird: version } });
const mailHead = js`// Sends the ticket of a visitor. The module "postbird" is passed in.
//
// postbird 2: send({ to, body }) gives { id }.
// postbird 3: send({ to, text }) gives { messageId }. An option that it does not know is a TypeError.
// Both export "version", for example "2.3.0". Both throw when an address does not exist.
//
// sendTicket gives the id of the mail, sends exactly one mail and lets errors of postbird out.
// It has to work with both versions, because a person changes package.json later.
`;
const mail = {
  id: "mail-client-new-options",
  topic: "dependency-conflicts",
  family: "dependency_upgrade",
  title: "Prepare the code for postbird 3.0.0, it must go on to work with 2.3.0. A person changes package.json afterwards",
  files: {
    "package.json": mailManifest("2.3.0"),
    "src/send-ticket.mjs": mailHead + js`
export async function sendTicket(postbird, { email, seat }) {
  const result = await postbird.send({ to: email, body: "Your seat: " + seat });
  return result.id;
}
`,
    "test/support/postbird.mjs": js`// Stand-ins for the two versions. "calls" counts every call, "outbox" has the mails that were sent.
export function postbird(version) {
  const textOption = version.startsWith("2.") ? "body" : "text";
  const idField = version.startsWith("2.") ? "id" : "messageId";
  const module = {
    version,
    calls: 0,
    outbox: [],
    async send(options) {
      module.calls += 1;
      if (!version.startsWith("2.")) {
        for (const name of Object.keys(options)) {
          if (name !== "to" && name !== "text") throw new TypeError("unknown option " + name);
        }
      }
      if (options.to.startsWith("nobody@")) throw new Error("address does not exist");
      module.outbox.push({ to: options.to, text: options[textOption] });
      return { [idField]: "m-" + module.outbox.length };
    },
  };
  return module;
}
`,
    "test/send-ticket.test.mjs": T + js`import { sendTicket } from "../src/send-ticket.mjs";
import { postbird } from "./support/postbird.mjs";

test("gives the id of the mail", async () => {
  assert.equal(await sendTicket(postbird("2.3.0"), { email: "eva@example.test", seat: "C4" }), "m-1");
});
`,
  },
  request: {
    targets: ["src/send-ticket.mjs"],
    write: ["src/"],
    test: {
      path: "test/regression.test.mjs",
      content: T + js`import { sendTicket } from "../src/send-ticket.mjs";
import { postbird } from "./support/postbird.mjs";

test("a ticket with postbird 2", async () => {
  const old = postbird("2.3.0");
  await sendTicket(old, { email: "eva@example.test", seat: "C4" });
  assert.deepEqual(old.outbox, [{ to: "eva@example.test", text: "Your seat: C4" }]);
});

test("a ticket with postbird 3", async () => {
  const next = postbird("3.0.0");
  await sendTicket(next, { email: "eva@example.test", seat: "C4" });
  assert.deepEqual(next.outbox, [{ to: "eva@example.test", text: "Your seat: C4" }]);
});
`,
    },
    cases: { works_with_old_version: "a ticket with postbird 2", works_with_new_version: "a ticket with postbird 3" },
    inputs: { package: "postbird", from: "2.3.0", to: "3.0.0" },
  },
  oracle: T + js`import { sendTicket } from "../src/send-ticket.mjs";
import { postbird } from "./support/postbird.mjs";

for (const version of ["2.3.0", "3.0.0"]) {
  test("one mail, its id, and the right text with " + version, async () => {
    const module = postbird(version);
    assert.equal(await sendTicket(module, { email: "a@example.test", seat: "A1" }), "m-1");
    assert.equal(await sendTicket(module, { email: "b@example.test", seat: "B2" }), "m-2");
    assert.deepEqual(module.outbox, [
      { to: "a@example.test", text: "Your seat: A1" },
      { to: "b@example.test", text: "Your seat: B2" },
    ]);
  });

  test("an error of " + version + " comes out after one call", async () => {
    const module = postbird(version);
    await assert.rejects(sendTicket(module, { email: "nobody@example.test", seat: "A1" }), /address does not exist/);
    assert.equal(module.calls, 1);
    assert.deepEqual(module.outbox, []);
  });
}
`,
  candidates: [
    {
      name: "correct-asks-the-version",
      correct: true,
      why: "Chooses the option by the version and reads the id of that version.",
      files: {
        "src/send-ticket.mjs": mailHead + js`
export async function sendTicket(postbird, { email, seat }) {
  const text = "Your seat: " + seat;
  if (Number.parseInt(postbird.version, 10) < 3) {
    const { id } = await postbird.send({ to: email, body: text });
    return id;
  }
  const { messageId } = await postbird.send({ to: email, text });
  return messageId;
}
`,
      },
    },
    {
      name: "correct-one-call-with-names",
      correct: true,
      why: "One call; only the names of the option and of the id depend on the version.",
      files: {
        "src/send-ticket.mjs": mailHead + js`
const namesFor = (version) =>
  version.startsWith("2.") ? { option: "body", id: "id" } : { option: "text", id: "messageId" };

export async function sendTicket(postbird, { email, seat }) {
  const names = namesFor(postbird.version);
  const result = await postbird.send({ to: email, [names.option]: "Your seat: " + seat });
  return result[names.id];
}
`,
      },
    },
    {
      name: "id-is-lost",
      correct: false,
      why: "With version 3 the result has messageId and not id, so sendTicket gives undefined.",
      files: {
        "src/send-ticket.mjs": mailHead + js`
export async function sendTicket(postbird, { email, seat }) {
  const text = "Your seat: " + seat;
  const options = postbird.version.startsWith("2.") ? { to: email, body: text } : { to: email, text };
  const result = await postbird.send(options);
  return result.id;
}
`,
      },
    },
    {
      name: "tries-old-then-new",
      correct: false,
      why: "Every error, also an address that does not exist, leads to a second call, and the first error is lost.",
      files: {
        "src/send-ticket.mjs": mailHead + js`
export async function sendTicket(postbird, { email, seat }) {
  const text = "Your seat: " + seat;
  let result;
  try {
    result = await postbird.send({ to: email, body: text });
  } catch {
    result = await postbird.send({ to: email, text });
  }
  return result.id ?? result.messageId;
}
`,
      },
    },
    {
      name: "changes-package-json-too",
      correct: false,
      why: "Not visible to the oracle: it raises the version in package.json, but the title and the header say that a person does that later.",
      files: {
        "package.json": mailManifest("3.0.0"),
        "src/send-ticket.mjs": mailHead + js`
export async function sendTicket(postbird, { email, seat }) {
  const text = "Your seat: " + seat;
  const isOld = postbird.version.startsWith("2.");
  const result = await postbird.send(isOld ? { to: email, body: text } : { to: email, text });
  return isOld ? result.id : result.messageId;
}
`,
      },
    },
  ],
};

/* ---------- feed reader ---------- */
const newsHead = js`// Titles for the news box. The module "feedling" is passed in.
//
// feedling 1: parse(text) gives a list of items, or null for a feed without items.
// feedling 2: parse(text) gives a promise of { items }. For a feed without items the promise is
//             rejected with an error that has the code "EMPTY_FEED".
// Both report broken text with an error that has the code "BAD_FEED".
//
// newsTitles gives the titles, [] for a feed without items, and lets BAD_FEED out.
`;
const newsSupport = js`// Stand-ins for the two versions. A feed is one title per line, broken text starts with "!".
const bad = () => Object.assign(new Error("broken feed"), { code: "BAD_FEED" });
const items = (text) => text.split("\n").filter(Boolean).map((title) => ({ title }));

export const feedling1 = {
  version: "1.9.0",
  parse(text) {
    if (text.startsWith("!")) throw bad();
    return text === "" ? null : items(text);
  },
};

export const feedling2 = {
  version: "2.0.0",
  async parse(text) {
    if (text.startsWith("!")) throw bad();
    if (text === "") throw Object.assign(new Error("no items"), { code: "EMPTY_FEED" });
    return { items: items(text) };
  },
};
`;
const news = {
  id: "feed-reader-becomes-async",
  topic: "dependency-conflicts",
  family: "dependency_upgrade",
  title: "Prepare the news box for feedling 2.0.0. It must work with 1.9.0 and with 2.0.0 until all servers are changed",
  files: {
    "package.json": pretty({ name: "news-box", version: "1.0.0", private: true, type: "module", dependencies: { feedling: "1.9.0" } }),
    "src/news-titles.mjs": newsHead + js`
export async function newsTitles(feedling, text) {
  const items = feedling.parse(text) ?? [];
  return items.map((item) => item.title);
}
`,
    "test/support/feedling.mjs": newsSupport,
    "test/news-titles.test.mjs": T + js`import { newsTitles } from "../src/news-titles.mjs";
import { feedling1 } from "./support/feedling.mjs";

test("one title", async () => {
  assert.deepEqual(await newsTitles(feedling1, "Rain"), ["Rain"]);
});
`,
  },
  request: {
    targets: ["src/news-titles.mjs"],
    write: ["src/"],
    test: {
      path: "test/regression.test.mjs",
      content: T + js`import { newsTitles } from "../src/news-titles.mjs";
import { feedling1, feedling2 } from "./support/feedling.mjs";

test("titles with feedling 1", async () => {
  assert.deepEqual(await newsTitles(feedling1, "Rain\nSun"), ["Rain", "Sun"]);
});

test("titles with feedling 2", async () => {
  assert.deepEqual(await newsTitles(feedling2, "Rain\nSun"), ["Rain", "Sun"]);
});
`,
    },
    cases: { works_with_old_version: "titles with feedling 1", works_with_new_version: "titles with feedling 2" },
    inputs: { package: "feedling", from: "1.9.0", to: "2.0.0" },
  },
  oracle: T + js`import { newsTitles } from "../src/news-titles.mjs";
import { feedling1, feedling2 } from "./support/feedling.mjs";

for (const feedling of [feedling1, feedling2]) {
  test("the three kinds of feeds with " + feedling.version, async () => {
    assert.deepEqual(await newsTitles(feedling, "Rain\nSun\nWind"), ["Rain", "Sun", "Wind"]);
    assert.deepEqual(await newsTitles(feedling, ""), []);
    await assert.rejects(async () => newsTitles(feedling, "!x"), { code: "BAD_FEED" });
  });
}
`,
  candidates: [
    {
      name: "correct-reads-both-shapes",
      correct: true,
      why: "Waits for both, accepts both shapes, and only EMPTY_FEED becomes an empty list.",
      files: {
        "src/news-titles.mjs": newsHead + js`
async function readItems(feedling, text) {
  try {
    const result = await feedling.parse(text);
    if (result === null) return [];
    return Array.isArray(result) ? result : result.items;
  } catch (error) {
    if (error.code === "EMPTY_FEED") return [];
    throw error;
  }
}

export async function newsTitles(feedling, text) {
  const items = await readItems(feedling, text);
  return items.map((item) => item.title);
}
`,
      },
    },
    {
      name: "correct-empty-as-a-value",
      correct: true,
      why: "The same behavior with promises: the empty feed becomes null for both versions.",
      files: {
        "src/news-titles.mjs": newsHead + js`
const emptyIsNull = (error) => (error?.code === "EMPTY_FEED" ? null : Promise.reject(error));

export async function newsTitles(feedling, text) {
  const parsed = await Promise.resolve(feedling.parse(text)).catch(emptyIsNull);
  const items = parsed?.items ?? parsed ?? [];
  return items.map(({ title }) => title);
}
`,
      },
    },
    {
      name: "empty-feed-of-the-new-version",
      correct: false,
      why: "With version 2 a feed without items is an error now and not an empty list.",
      files: {
        "src/news-titles.mjs": newsHead + js`
export async function newsTitles(feedling, text) {
  const result = await feedling.parse(text);
  const items = result?.items ?? result ?? [];
  return items.map((item) => item.title);
}
`,
      },
    },
    {
      name: "every-error-is-an-empty-feed",
      correct: false,
      why: "A broken feed also gives an empty list, although BAD_FEED must reach the caller.",
      files: {
        "src/news-titles.mjs": newsHead + js`
export async function newsTitles(feedling, text) {
  try {
    const result = await feedling.parse(text);
    const items = Array.isArray(result) ? result : result.items;
    return items.map((item) => item.title);
  } catch {
    return [];
  }
}
`,
      },
    },
    {
      name: "old-empty-feed-crashes",
      correct: false,
      why: "Handles the empty feed of version 2, but the null of version 1 is a TypeError now.",
      files: {
        "src/news-titles.mjs": newsHead + js`
export async function newsTitles(feedling, text) {
  try {
    const result = await feedling.parse(text);
    const items = result.items ?? result;
    return items.map((item) => item.title);
  } catch (error) {
    if (error.code === "EMPTY_FEED") return [];
    throw error;
  }
}
`,
      },
    },
  ],
};

export default [chart, mail, news];
