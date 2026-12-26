const js = String.raw;

const pointsHead = js`// Credits loyalty points for an order. The queue calls credit() once for each delivery of a message:
//   { id, body: { orderNo, customer, points } }
//
// - An order is credited once. The queue may deliver a message twice, and the shop sends an order again under
//   a new message id when it got no answer. The order number tells whether it is the same order.
// - If credit() throws, the queue delivers the message again, up to 5 times. After an error the order must not
//   count as credited: the points and the entry in the table credits are written together or not at all.
// - An account that does not exist yet is such an error. It is often opened a moment later.
`;
const planHead = js`// Plans the hourly roll-up of the electricity meters.
//
// The scheduler calls the job several times an hour, and after a fault perhaps not for many hours. The job rolls up
// the hours that dueHours() gives, one after the other, and then stores the last one as lastDone.
//
// - An hour is named by its start in milliseconds. It is due as soon as it is over (start + one hour <= now).
// - Each hour is rolled up once: never twice, and none is left out after a fault.
// - The hours are given oldest first, at most 48 in one call. The rest follows in the next call.
// - lastDone is null at the very first call. Then only the latest finished hour is due.

export const HOUR = 3600000;
export const MOST = 48;
`;

export default [
  {
    id: "loyalty-points-twice",
    topic: "duplicate-schedules",
    family: "queue_job",
    title: "Customers get loyalty points twice when the queue delivers an order again",
    files: {
      "src/schema.mjs": js`export const SCHEMA = [
  "CREATE TABLE accounts (customer TEXT PRIMARY KEY, points INTEGER NOT NULL)",
  "CREATE TABLE credits (order_no TEXT NOT NULL, message_id TEXT NOT NULL, points INTEGER NOT NULL)",
].join(";");
`,
      "src/credit.mjs": pointsHead + js`
export function credit(db, message) {
  const { orderNo, customer, points } = message.body;
  const change = db.prepare("UPDATE accounts SET points = points + ? WHERE customer = ?").run(points, customer);
  if (change.changes === 0) throw new Error("no account for this customer");
  db.prepare("INSERT INTO credits (order_no, message_id, points) VALUES (?, ?, ?)").run(orderNo, message.id, points);
}
`,
      "test/credit.test.mjs": js`import { test } from "node:test";
import assert from "node:assert/strict";
import { DatabaseSync } from "node:sqlite";
import { credit } from "../src/credit.mjs";
import { SCHEMA } from "../src/schema.mjs";

test("credits an order", () => {
  const db = new DatabaseSync(":memory:");
  db.exec(SCHEMA);
  db.exec("INSERT INTO accounts VALUES ('c1', 10)");
  credit(db, { id: "m1", body: { orderNo: "A-1", customer: "c1", points: 5 } });
  assert.equal(db.prepare("SELECT points FROM accounts").get().points, 15);
});
`,
    },
    request: {
      targets: ["src/credit.mjs"],
      write: ["src/"],
      test: {
        path: "test/regression.test.mjs",
        content: js`import { test } from "node:test";
import assert from "node:assert/strict";
import { DatabaseSync } from "node:sqlite";
import { credit } from "../src/credit.mjs";
import { SCHEMA } from "../src/schema.mjs";

function setUp() {
  const db = new DatabaseSync(":memory:");
  db.exec(SCHEMA);
  db.exec("INSERT INTO accounts VALUES ('c1', 0)");
  return { db, points: () => db.prepare("SELECT points FROM accounts WHERE customer = 'c1'").get().points };
}
const message = { id: "m1", body: { orderNo: "A-1", customer: "c1", points: 30 } };

test("a message that comes twice counts once", () => {
  const { db, points } = setUp();
  credit(db, message);
  credit(db, message);
  assert.equal(points(), 30);
});

test("a message is credited after a busy database", () => {
  const { db, points } = setUp();
  const busy = { exec: (sql) => db.exec(sql), prepare: () => { throw new Error("database is busy"); } };
  assert.throws(() => credit(busy, message), /busy/);
  credit(db, message);
  assert.equal(points(), 30);
});
`,
      },
      cases: {
        delivered_twice: "a message that comes twice counts once",
        failed_then_retried: "a message is credited after a busy database",
      },
      inputs: { max_attempts: 5 },
    },
    oracle: js`import { test } from "node:test";
import assert from "node:assert/strict";
import { DatabaseSync } from "node:sqlite";
import { credit } from "../src/credit.mjs";
import { SCHEMA } from "../src/schema.mjs";

function setUp(customers = ["c1", "c2"]) {
  const db = new DatabaseSync(":memory:");
  db.exec(SCHEMA);
  for (const customer of customers) db.prepare("INSERT INTO accounts VALUES (?, 0)").run(customer);
  return db;
}
const order = (id, orderNo, customer, points) => ({ id, body: { orderNo, customer, points } });
const points = (db, customer) => db.prepare("SELECT points FROM accounts WHERE customer = ?").get(customer).points;
const entries = (db) => db.prepare("SELECT order_no, points FROM credits ORDER BY order_no").all().map((r) => r.order_no + ":" + r.points);

test("an order counts once, also under a new message id", () => {
  const db = setUp();
  credit(db, order("m1", "A-1", "c1", 30));
  credit(db, order("m1", "A-1", "c1", 30));
  credit(db, order("m2", "A-1", "c1", 30));
  assert.equal(points(db, "c1"), 30);
  assert.deepEqual(entries(db), ["A-1:30"]);
});

test("other orders with the same points count", () => {
  const db = setUp();
  credit(db, order("m1", "A-1", "c1", 30));
  credit(db, order("m2", "A-2", "c1", 30));
  credit(db, order("m3", "A-3", "c2", 30));
  assert.equal(points(db, "c1"), 60);
  assert.equal(points(db, "c2"), 30);
  assert.deepEqual(entries(db), ["A-1:30", "A-2:30", "A-3:30"]);
});

test("an account that is opened later gets its points", () => {
  const db = setUp(["c1"]);
  assert.throws(() => credit(db, order("m1", "A-9", "late", 12)));
  assert.throws(() => credit(db, order("m1", "A-9", "late", 12)));
  assert.deepEqual(entries(db), []);
  db.exec("INSERT INTO accounts VALUES ('late', 0)");
  credit(db, order("m1", "A-9", "late", 12));
  credit(db, order("m1", "A-9", "late", 12));
  assert.equal(points(db, "late"), 12);
  assert.deepEqual(entries(db), ["A-9:12"]);
});

// The same database, but writing statement number "at" fails before it does anything.
function breaking(db, at) {
  let count = 0;
  return {
    exec: (sql) => db.exec(sql),
    prepare(sql) {
      const statement = db.prepare(sql);
      return {
        get: (...values) => statement.get(...values),
        all: (...values) => statement.all(...values),
        run(...values) {
          count += 1;
          if (count === at) throw new Error("disk is full");
          return statement.run(...values);
        },
      };
    },
  };
}

test("a fault at any write leaves all or nothing, and the retry credits once", () => {
  for (let at = 1; at <= 6; at += 1) {
    const db = setUp();
    let failed = false;
    try {
      credit(breaking(db, at), order("m1", "A-1", "c1", 30));
    } catch (error) {
      assert.match(error.message, /disk is full/);
      failed = true;
    }
    if (failed) assert.deepEqual([points(db, "c1"), entries(db).length], [0, 0], "half written at write " + at);
    credit(db, order("m1", "A-1", "c1", 30));
    assert.equal(points(db, "c1"), 30, "fault at write " + at);
    assert.deepEqual(entries(db), ["A-1:30"]);
  }
});
`,
    candidates: [
      {
        name: "look-up-in-a-transaction",
        correct: true,
        why: "Looks for the order number and writes both tables in one transaction, which is rolled back on an error.",
        files: {
          "src/credit.mjs": pointsHead + js`
export function credit(db, message) {
  const { orderNo, customer, points } = message.body;
  db.exec("BEGIN IMMEDIATE");
  try {
    const known = db.prepare("SELECT 1 FROM credits WHERE order_no = ?").get(orderNo);
    if (!known) {
      const change = db.prepare("UPDATE accounts SET points = points + ? WHERE customer = ?").run(points, customer);
      if (change.changes === 0) throw new Error("no account for this customer");
      db.prepare("INSERT INTO credits (order_no, message_id, points) VALUES (?, ?, ?)").run(orderNo, message.id, points);
    }
    db.exec("COMMIT");
  } catch (error) {
    db.exec("ROLLBACK");
    throw error;
  }
}
`,
        },
      },
      {
        name: "claim-with-one-insert",
        correct: true,
        why: "Claims the order with a conditional insert; claim and points share a transaction.",
        files: {
          "src/credit.mjs": pointsHead + js`
const CLAIM =
  "INSERT INTO credits (order_no, message_id, points) SELECT :orderNo, :id, :points " +
  "WHERE NOT EXISTS (SELECT 1 FROM credits WHERE order_no = :orderNo)";
const ADD = "UPDATE accounts SET points = points + :points WHERE customer = :customer";

function together(db, work) {
  db.exec("BEGIN IMMEDIATE");
  let done = false;
  try {
    work();
    done = true;
  } finally {
    db.exec(done ? "COMMIT" : "ROLLBACK");
  }
}

export function credit(db, { id, body: { orderNo, customer, points } }) {
  together(db, () => {
    const isNew = db.prepare(CLAIM).run({ orderNo, id, points }).changes > 0;
    if (!isNew) return;
    const found = db.prepare(ADD).run({ points, customer }).changes > 0;
    if (!found) throw new Error("no account for this customer");
  });
}
`,
        },
      },
      {
        name: "message-id-only",
        correct: false,
        why: "Recognises only the message id, so an order that the shop sends again under a new id counts twice.",
        files: {
          "src/credit.mjs": pointsHead + js`
export function credit(db, message) {
  const { orderNo, customer, points } = message.body;
  db.exec("BEGIN IMMEDIATE");
  try {
    const known = db.prepare("SELECT 1 FROM credits WHERE message_id = ?").get(message.id);
    if (!known) {
      const change = db.prepare("UPDATE accounts SET points = points + ? WHERE customer = ?").run(points, customer);
      if (change.changes === 0) throw new Error("no account for this customer");
      db.prepare("INSERT INTO credits (order_no, message_id, points) VALUES (?, ?, ?)").run(orderNo, message.id, points);
    }
    db.exec("COMMIT");
  } catch (error) {
    db.exec("ROLLBACK");
    throw error;
  }
}
`,
        },
      },
      {
        name: "entry-first-without-transaction",
        correct: false,
        why: "Writes the entry before the points and without a transaction; after an error the order counts as credited and the points are lost.",
        files: {
          "src/credit.mjs": pointsHead + js`
export function credit(db, message) {
  const { orderNo, customer, points } = message.body;
  const known = db.prepare("SELECT 1 FROM credits WHERE order_no = ?").get(orderNo);
  if (known) return;
  db.prepare("INSERT INTO credits (order_no, message_id, points) VALUES (?, ?, ?)").run(orderNo, message.id, points);
  const change = db.prepare("UPDATE accounts SET points = points + ? WHERE customer = ?").run(points, customer);
  if (change.changes === 0) throw new Error("no account for this customer");
}
`,
        },
      },
    ],
  },
  {
    id: "meter-hours-due",
    topic: "duplicate-schedules",
    family: "typescript_javascript",
    title: "The meter roll-up adds the last finished hour again at every call of the scheduler",
    files: {
      "src/due-hours.mjs": planHead + js`
export function dueHours(lastDone, now) {
  const running = Math.floor(now / HOUR) * HOUR;
  const due = [];
  for (let hour = lastDone ?? running - HOUR; hour < running && due.length < MOST; hour += HOUR) {
    due.push(hour);
  }
  return due;
}
`,
      "test/due-hours.test.mjs": js`import { test } from "node:test";
import assert from "node:assert/strict";
import { dueHours } from "../src/due-hours.mjs";

test("the first call takes the latest finished hour", () => {
  assert.deepEqual(dueHours(null, Date.UTC(2031, 0, 5, 10, 20)), [Date.UTC(2031, 0, 5, 9)]);
});
`,
    },
    request: {
      targets: ["src/due-hours.mjs"],
      write: ["src/"],
      test: {
        path: "test/regression.test.mjs",
        content: js`import { test } from "node:test";
import assert from "node:assert/strict";
import { dueHours } from "../src/due-hours.mjs";

const at = (hour, minute = 0) => Date.UTC(2031, 0, 5, hour, minute);

test("a finished hour is not due again", () => {
  assert.deepEqual(dueHours(at(9), at(10, 20)), []);
  assert.deepEqual(dueHours(at(9), at(10, 40)), []);
  assert.deepEqual(dueHours(at(9), at(11, 5)), [at(10)]);
});
`,
      },
      cases: { reported_failure: "a finished hour is not due again" },
      inputs: {},
    },
    oracle: js`import { test } from "node:test";
import assert from "node:assert/strict";
import { dueHours } from "../src/due-hours.mjs";

const HOUR = 60 * 60 * 1000;
const at = (hour, minute = 0, ms = 0) => Date.UTC(2031, 0, 5, hour, minute, 0, ms);

test("values worked out by hand", () => {
  assert.deepEqual(dueHours(at(9), at(10, 59, 999)), []);
  assert.deepEqual(dueHours(at(9), at(11)), [at(10)]);
  assert.deepEqual(dueHours(at(9), at(11, 0, -1)), []);
  assert.deepEqual(dueHours(at(9), at(14, 30)), [at(10), at(11), at(12), at(13)]);
  assert.deepEqual(dueHours(null, at(7)), [at(6)]);
  assert.deepEqual(dueHours(null, at(7, 59)), [at(6)]);
});

test("after a long fault the oldest 48 hours come first", () => {
  const due = dueHours(at(0), at(0) + 101 * HOUR);
  assert.equal(due.length, 48);
  assert.equal(due[0], at(1));
  assert.equal(due[47], at(48));
});

// Plays a scheduler with irregular calls and faults, and counts how often each hour was rolled up.
test("every hour is rolled up exactly once", () => {
  let now = at(3, 10);
  let last = null;
  const done = [];
  const pauses = [5, 20, 35, 60, 1, 180, 10, 59, 61, 6000, 5, 5, 5, 240, 30];
  for (let call = 0; call < 200; call += 1) {
    const due = dueHours(last, now);
    assert.ok(due.length <= 48);
    for (const hour of due) {
      assert.ok(hour + HOUR <= now, "an hour that is not over was rolled up");
      done.push(hour);
    }
    if (due.length > 0) last = due.at(-1);
    if (due.length < 48) assert.ok(last + 2 * HOUR > now, "a finished hour is waiting");
    now += pauses[call % pauses.length] * 60000;
  }
  assert.equal(done[0], at(2));
  done.forEach((hour, i) => assert.equal(hour, done[0] + i * HOUR));
});
`,
    candidates: [
      {
        name: "start-one-hour-later",
        correct: true,
        why: "Starts with the hour after lastDone; nothing else changes.",
        files: {
          "src/due-hours.mjs": planHead + js`
export function dueHours(lastDone, now) {
  const running = Math.floor(now / HOUR) * HOUR;
  const first = lastDone === null ? running - HOUR : lastDone + HOUR;
  const due = [];
  for (let hour = first; hour < running && due.length < MOST; hour += HOUR) {
    due.push(hour);
  }
  return due;
}
`,
        },
      },
      {
        name: "count-then-list",
        correct: true,
        why: "Computes how many hours are waiting, limits the number and lists them from the oldest.",
        files: {
          "src/due-hours.mjs": planHead + js`
export function dueHours(lastDone, now) {
  const latest = Math.floor(now / HOUR) * HOUR - HOUR;
  if (lastDone === null) return [latest];
  const waiting = Math.max(0, (latest - lastDone) / HOUR);
  return Array.from({ length: Math.min(waiting, MOST) }, (_, i) => lastDone + (i + 1) * HOUR);
}
`,
        },
      },
      {
        name: "latest-hour-only",
        correct: false,
        why: "Gives only the latest finished hour, so hours that were missed during a fault are never rolled up.",
        files: {
          "src/due-hours.mjs": planHead + js`
export function dueHours(lastDone, now) {
  const latest = Math.floor(now / HOUR) * HOUR - HOUR;
  return lastDone === latest ? [] : [latest];
}
`,
        },
      },
      {
        name: "newest-48",
        correct: false,
        why: "Keeps the newest 48 hours of a long fault, so the older ones are left out for ever.",
        files: {
          "src/due-hours.mjs": planHead + js`
export function dueHours(lastDone, now) {
  const running = Math.floor(now / HOUR) * HOUR;
  const due = [];
  for (let hour = lastDone === null ? running - HOUR : lastDone + HOUR; hour < running; hour += HOUR) {
    due.push(hour);
  }
  return due.slice(-MOST);
}
`,
        },
      },
    ],
  },
];
