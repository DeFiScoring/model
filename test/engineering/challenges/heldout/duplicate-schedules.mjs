const js = String.raw;
const T = 'import test from "node:test";\nimport assert from "node:assert/strict";\n';

/* ---------- digest ---------- */
const digestHead = js`// Queue job: sends the weekly digest to one reader. message = { week: "2031-W07", userId }
//
// - One digest per reader and week. The queue may deliver a message twice, also both at the same time.
// - When the job throws, the queue delivers the message again (at most 3 times). An error must
//   therefore leave the job, and the next delivery must send the mail.
//
// store.putIfAbsent(key, value) is atomic: true when it stored the value, false when the key was there.
// mailer.send({ to, subject, idempotencyKey }): a second mail with a key that was sent before is accepted
// and dropped, also when both calls run at the same time. A failed call does not use up its key.
`;
const digestSupport = js`// Stand-ins for the store and for the mail service. Every call takes a moment, as in real life.
const moment = () => new Promise((resolve) => setImmediate(resolve));

export function makeStore(initial = {}) {
  const values = new Map(Object.entries(initial));
  return {
    async get(key) {
      await moment();
      return values.get(key) ?? null;
    },
    async put(key, value) {
      await moment();
      values.set(key, value);
    },
    async putIfAbsent(key, value) {
      await moment();
      if (values.has(key)) return false;
      values.set(key, value);
      return true;
    },
    async delete(key) {
      await moment();
      values.delete(key);
    },
  };
}

export function makeMailer({ failures = 0 } = {}) {
  const used = new Set();
  return {
    delivered: [],
    async send({ to, subject, idempotencyKey }) {
      await moment();
      if (failures > 0) {
        failures -= 1;
        throw new Error("mail service is busy");
      }
      if (idempotencyKey !== undefined) {
        if (used.has(idempotencyKey)) return;
        used.add(idempotencyKey);
      }
      this.delivered.push(to + ": " + subject);
    },
  };
}
`;
const digest = {
  id: "weekly-digest-once",
  topic: "duplicate-schedules",
  family: "queue_job",
  title: "Some readers get the weekly digest twice when the queue delivers a message two times",
  files: {
    "src/digest-job.mjs": digestHead + js`
export async function sendDigest({ week, userId }, { store, mailer }) {
  const to = await store.get("mail:" + userId);
  if (to === null) return; // the reader has left
  await mailer.send({ to, subject: "Your digest " + week });
}
`,
    "test/support/services.mjs": digestSupport,
    "test/digest-job.test.mjs": T + js`import { sendDigest } from "../src/digest-job.mjs";
import { makeMailer, makeStore } from "./support/services.mjs";

test("sends the digest", async () => {
  const mailer = makeMailer();
  await sendDigest({ week: "2031-W07", userId: "u1" }, { store: makeStore({ "mail:u1": "u1@example.test" }), mailer });
  assert.deepEqual(mailer.delivered, ["u1@example.test: Your digest 2031-W07"]);
});

test("a reader who left gets nothing", async () => {
  const mailer = makeMailer();
  await sendDigest({ week: "2031-W07", userId: "u9" }, { store: makeStore(), mailer });
  assert.deepEqual(mailer.delivered, []);
});
`,
  },
  request: {
    targets: ["src/digest-job.mjs"],
    write: ["src/"],
    test: {
      path: "test/regression.test.mjs",
      content: T + js`import { sendDigest } from "../src/digest-job.mjs";
import { makeMailer, makeStore } from "./support/services.mjs";

const message = { week: "2031-W07", userId: "u1" };

test("the same message two times", async () => {
  const services = { store: makeStore({ "mail:u1": "u1@example.test" }), mailer: makeMailer() };
  await sendDigest(message, services);
  await sendDigest(message, services);
  assert.equal(services.mailer.delivered.length, 1);
});

test("the mail service fails once", async () => {
  const services = { store: makeStore({ "mail:u1": "u1@example.test" }), mailer: makeMailer({ failures: 1 }) };
  await sendDigest(message, services).catch(() => {});
  await sendDigest(message, services);
  assert.equal(services.mailer.delivered.length, 1);
});
`,
    },
    cases: { delivered_twice: "the same message two times", failed_then_retried: "the mail service fails once" },
    inputs: { max_attempts: 3 },
  },
  oracle: T + js`import { sendDigest } from "../src/digest-job.mjs";
import { makeMailer, makeStore } from "./support/services.mjs";

const world = (options) => ({
  store: makeStore({ "mail:u1": "u1@example.test", "mail:u2": "u2@example.test" }),
  mailer: makeMailer(options),
});

test("two deliveries at the same time", async () => {
  const w = world();
  const message = { week: "2031-W07", userId: "u1" };
  await Promise.all([sendDigest(message, w), sendDigest({ ...message }, w)]);
  await sendDigest(message, w);
  assert.deepEqual(w.mailer.delivered, ["u1@example.test: Your digest 2031-W07"]);
});

test("each reader gets one mail for each week", async () => {
  const w = world();
  for (const week of ["2031-W07", "2031-W08", "2031-W07"]) {
    for (const userId of ["u1", "u2"]) await sendDigest({ week, userId }, w);
  }
  assert.deepEqual([...w.mailer.delivered].sort(), [
    "u1@example.test: Your digest 2031-W07",
    "u1@example.test: Your digest 2031-W08",
    "u2@example.test: Your digest 2031-W07",
    "u2@example.test: Your digest 2031-W08",
  ]);
});

test("the queue sees every failure and the third delivery sends", async () => {
  const w = world({ failures: 2 });
  const message = { week: "2031-W07", userId: "u1" };
  await assert.rejects(sendDigest(message, w), /mail service is busy/);
  await assert.rejects(sendDigest(message, w), /mail service is busy/);
  await sendDigest(message, w);
  assert.equal(w.mailer.delivered.length, 1);
});

test("a second reader service with its own store sends again", async () => {
  // nothing may be remembered in the program itself
  await sendDigest({ week: "2031-W07", userId: "u1" }, world());
  const w = world();
  await sendDigest({ week: "2031-W07", userId: "u1" }, w);
  assert.equal(w.mailer.delivered.length, 1);
});
`,
  candidates: [
    {
      name: "correct-key-for-the-mailer",
      correct: true,
      why: "Uses the documented key of the mail service, one per reader and week.",
      files: {
        "src/digest-job.mjs": digestHead + js`
export async function sendDigest({ week, userId }, { store, mailer }) {
  const to = await store.get("mail:" + userId);
  if (to === null) return; // the reader has left
  await mailer.send({
    to,
    subject: "Your digest " + week,
    idempotencyKey: "digest/" + week + "/" + userId,
  });
}
`,
      },
    },
    {
      name: "correct-atomic-claim",
      correct: true,
      why: "Claims reader and week in one atomic step, gives the claim back when the mail fails, and lets the error out.",
      files: {
        "src/digest-job.mjs": digestHead + js`
export async function sendDigest({ week, userId }, { store, mailer }) {
  const to = await store.get("mail:" + userId);
  if (to === null) return; // the reader has left

  const claim = "digest:" + week + ":" + userId;
  if (!(await store.putIfAbsent(claim, "sent"))) return;
  try {
    await mailer.send({ to, subject: "Your digest " + week });
  } catch (error) {
    await store.delete(claim);
    throw error;
  }
}
`,
      },
    },
    {
      name: "look-then-send",
      correct: false,
      why: "Looks first and marks after sending, so two deliveries at the same time both send.",
      files: {
        "src/digest-job.mjs": digestHead + js`
export async function sendDigest({ week, userId }, { store, mailer }) {
  const mark = "digest:" + week + ":" + userId;
  if (await store.get(mark)) return;
  const to = await store.get("mail:" + userId);
  if (to === null) return; // the reader has left
  await mailer.send({ to, subject: "Your digest " + week });
  await store.put(mark, "sent");
}
`,
      },
    },
    {
      name: "failure-is-hidden-from-the-queue",
      correct: false,
      why: "Catches the error of the mail service, so the queue does not deliver again and the digest is lost.",
      files: {
        "src/digest-job.mjs": digestHead + js`
export async function sendDigest({ week, userId }, { store, mailer }) {
  const to = await store.get("mail:" + userId);
  if (to === null) return; // the reader has left

  const claim = "digest:" + week + ":" + userId;
  if (!(await store.putIfAbsent(claim, "sent"))) return;
  try {
    await mailer.send({ to, subject: "Your digest " + week });
  } catch (error) {
    console.warn("digest not sent, will try again", error.message);
    await store.delete(claim);
  }
}
`,
      },
    },
    {
      name: "key-without-the-week",
      correct: false,
      why: "The key has only the reader, so nobody gets a digest after the first week.",
      files: {
        "src/digest-job.mjs": digestHead + js`
export async function sendDigest({ week, userId }, { store, mailer }) {
  const to = await store.get("mail:" + userId);
  if (to === null) return; // the reader has left
  await mailer.send({ to, subject: "Your digest " + week, idempotencyKey: "digest-" + userId });
}
`,
      },
    },
  ],
};

/* ---------- stock sync ---------- */
const syncHead = js`// Scheduled job, every 5 minutes: copies the stock of the warehouse to the shop.
//
// - Two runs never work at the same time. A run that finds another one at work returns "skipped".
// - A run can die without a word. After 15 minutes without an end it counts as dead, and the next run works.
// - When a run fails, its error leaves the job and the next run works at once.
// - A run that was slow and counted as dead must not remove the entry of the run that came after it.
//
// leases.get(key) gives the stored text or null. leases.swap(key, expected, next) is atomic: it stores
// "next" (null removes the entry) and gives true, but only when the stored text is still "expected".
// runId is different for every run. now() gives milliseconds.

const KEY = "stock-sync";
const DEAD_AFTER_MS = 15 * 60 * 1000;
`;
const syncSupport = js`// Stand-in for the table of leases. Every call takes a moment, as in real life.
const moment = () => new Promise((resolve) => setImmediate(resolve));

export function makeLeases() {
  const values = new Map();
  return {
    async get(key) {
      await moment();
      return values.get(key) ?? null;
    },
    async swap(key, expected, next) {
      await moment();
      if ((values.get(key) ?? null) !== expected) return false;
      if (next === null) values.delete(key);
      else values.set(key, next);
      return true;
    },
  };
}

// A piece of work that ends when the test says so.
export function makeWork() {
  const work = { running: 0, most: 0, runs: [] };
  work.sync = () => {
    work.running += 1;
    work.most = Math.max(work.most, work.running);
    const { promise, resolve, reject } = Promise.withResolvers();
    work.runs.push({ finish: resolve, fail: reject });
    return promise.finally(() => {
      work.running -= 1;
    });
  };
  work.started = async (count) => {
    for (let i = 0; i < 200 && work.runs.length < count; i += 1) await moment();
    return work.runs.length;
  };
  return work;
}
`;
const syncTestHead = T + js`import { runStockSync } from "../src/stock-sync.mjs";
import { makeLeases, makeWork } from "./support/leases.mjs";
`;
const sync = {
  id: "stock-sync-overlap",
  topic: "duplicate-schedules",
  family: "queue_job",
  title: "Two stock sync runs work at the same time when one needs more than 5 minutes",
  files: {
    "src/stock-sync.mjs": syncHead + js`
export async function runStockSync({ leases, now, runId, sync }) {
  await sync();
  return "done";
}
`,
    "test/support/leases.mjs": syncSupport,
    "test/stock-sync.test.mjs": T + js`import { runStockSync } from "../src/stock-sync.mjs";
import { makeLeases } from "./support/leases.mjs";

test("works and is done", async () => {
  let worked = 0;
  const run = { leases: makeLeases(), now: () => 0, runId: "a", sync: async () => { worked += 1; } };
  assert.equal(await runStockSync(run), "done");
  assert.equal(worked, 1);
});
`,
  },
  request: {
    targets: ["src/stock-sync.mjs"],
    write: ["src/"],
    test: {
      path: "test/regression.test.mjs",
      content: syncTestHead + js`
test("the second start is skipped while the first works", async () => {
  const leases = makeLeases();
  const work = makeWork();
  const first = runStockSync({ leases, now: () => 0, runId: "a", sync: work.sync });
  await work.started(1);
  let extra = 0;
  const second = await runStockSync({ leases, now: () => 300000, runId: "b", sync: async () => { extra += 1; } });
  assert.equal(second, "skipped");
  assert.equal(extra, 0);
  work.runs[0].finish();
  assert.equal(await first, "done");
});

test("the start after a failed run works", async () => {
  const leases = makeLeases();
  const failing = { leases, now: () => 0, runId: "a", sync: async () => { throw new Error("warehouse closed"); } };
  await assert.rejects(runStockSync(failing), /warehouse closed/);
  assert.equal(await runStockSync({ leases, now: () => 300000, runId: "b", sync: async () => {} }), "done");
});
`,
    },
    cases: {
      delivered_twice: "the second start is skipped while the first works",
      failed_then_retried: "the start after a failed run works",
    },
    inputs: { max_attempts: 1 },
  },
  oracle: syncTestHead + js`
const MINUTE = 60000;

test("many starts at the same moment, one works", async () => {
  const leases = makeLeases();
  const work = makeWork();
  const all = ["a", "b", "c", "d"].map((runId) => runStockSync({ leases, now: () => 0, runId, sync: work.sync }));
  await work.started(4);
  assert.equal(work.runs.length, 1);
  work.runs[0].finish();
  assert.deepEqual((await Promise.all(all)).sort(), ["done", "skipped", "skipped", "skipped"]);
});

test("a dead run stops the others for 15 minutes and not longer", async () => {
  const leases = makeLeases();
  const start = 1000 * MINUTE;
  runStockSync({ leases, now: () => start, runId: "dead", sync: () => new Promise(() => {}) });
  for (let i = 0; i < 20; i += 1) await new Promise((resolve) => setImmediate(resolve));
  const at = (minutes, runId) => runStockSync({ leases, now: () => start + minutes * MINUTE, runId, sync: async () => {} });
  assert.equal(await at(5, "b"), "skipped");
  assert.equal(await at(14, "c"), "skipped");
  assert.equal(await at(16, "d"), "done");
  assert.equal(await at(17, "e"), "done");
});

test("a slow run does not remove the entry of the next one", async () => {
  const leases = makeLeases();
  const slow = makeWork();
  const next = makeWork();
  const first = runStockSync({ leases, now: () => 0, runId: "slow", sync: slow.sync });
  await slow.started(1);
  const second = runStockSync({ leases, now: () => 20 * MINUTE, runId: "next", sync: next.sync });
  assert.equal(await next.started(1), 1);
  slow.runs[0].finish();
  await first;
  const third = await runStockSync({ leases, now: () => 25 * MINUTE, runId: "third", sync: async () => {} });
  assert.equal(third, "skipped");
  next.runs[0].finish();
  assert.equal(await second, "done");
  assert.equal(await runStockSync({ leases, now: () => 30 * MINUTE, runId: "last", sync: async () => {} }), "done");
});
`,
  candidates: [
    {
      name: "correct-lease-as-json",
      correct: true,
      why: "Atomic swap to take the lease, an end after 15 minutes, and only the own lease is given back.",
      files: {
        "src/stock-sync.mjs": syncHead + js`
export async function runStockSync({ leases, now, runId, sync }) {
  const current = await leases.get(KEY);
  if (current !== null && now() < JSON.parse(current).until) return "skipped";

  const mine = JSON.stringify({ runId, until: now() + DEAD_AFTER_MS });
  if (!(await leases.swap(KEY, current, mine))) return "skipped";
  try {
    await sync();
  } finally {
    await leases.swap(KEY, mine, null);
  }
  return "done";
}
`,
      },
    },
    {
      name: "correct-start-time-as-text",
      correct: true,
      why: "Stores start and run as text; the same rules with two small helpers.",
      files: {
        "src/stock-sync.mjs": syncHead + js`
const isAlive = (entry, time) => entry !== null && time - Number(entry.split(" ")[0]) < DEAD_AFTER_MS;

async function take(leases, entry, time) {
  const found = await leases.get(KEY);
  return isAlive(found, time) ? false : leases.swap(KEY, found, entry);
}

export async function runStockSync({ leases, now, runId, sync }) {
  const startedAt = now();
  const entry = startedAt + " " + runId;
  if (!(await take(leases, entry, startedAt))) return "skipped";

  // swap compares the text, so an entry of a later run stays where it is
  const release = () => leases.swap(KEY, entry, null);
  await sync().catch(async (error) => {
    await release();
    throw error;
  });
  await release();
  return "done";
}
`,
      },
    },
    {
      name: "lock-without-an-end",
      correct: false,
      why: "A run that dies leaves the lock for ever and no run works again.",
      files: {
        "src/stock-sync.mjs": syncHead + js`
export async function runStockSync({ leases, now, runId, sync }) {
  if (!(await leases.swap(KEY, null, runId))) return "skipped";
  try {
    await sync();
  } finally {
    await leases.swap(KEY, runId, null);
  }
  return "done";
}
`,
      },
    },
    {
      name: "removes-any-entry",
      correct: false,
      why: "At the end it removes whatever entry is there, also the one of a later run.",
      files: {
        "src/stock-sync.mjs": syncHead + js`
export async function runStockSync({ leases, now, runId, sync }) {
  const current = await leases.get(KEY);
  if (current !== null && now() - Number(current) < DEAD_AFTER_MS) return "skipped";
  if (!(await leases.swap(KEY, current, String(now())))) return "skipped";
  try {
    await sync();
  } finally {
    const entry = await leases.get(KEY);
    await leases.swap(KEY, entry, null);
  }
  return "done";
}
`,
      },
    },
    {
      name: "ignores-the-lost-swap",
      correct: false,
      why: "Does not look at the result of the swap, so runs that start at the same moment all work.",
      files: {
        "src/stock-sync.mjs": syncHead + js`
export async function runStockSync({ leases, now, runId, sync }) {
  const current = await leases.get(KEY);
  if (current && now() < Number(current.split("|")[1])) return "skipped";
  const mine = runId + "|" + (now() + DEAD_AFTER_MS);
  await leases.swap(KEY, current, mine);
  try {
    await sync();
    return "done";
  } finally {
    await leases.swap(KEY, mine, null);
  }
}
`,
      },
    },
  ],
};

export default [digest, sync];
