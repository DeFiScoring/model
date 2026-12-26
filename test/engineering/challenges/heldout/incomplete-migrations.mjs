const js = String.raw;
const sql = String.raw;
const T = 'import test from "node:test";\nimport assert from "node:assert/strict";\n';

// Applies the migrations of the repository in order of name. "seed" runs after the first "before" files,
// like a database that is already in use.
const support = js`import { DatabaseSync } from "node:sqlite";
import { readdirSync, readFileSync } from "node:fs";

const folder = new URL("../../migrations/", import.meta.url);

export function openDatabase({ before = 0, seed = "" } = {}) {
  const db = new DatabaseSync(":memory:"); // foreign keys are on, as in D1
  const names = readdirSync(folder).filter((name) => name.endsWith(".sql")).sort();
  names.forEach((name, index) => {
    if (index === before) db.exec(seed);
    db.exec(readFileSync(new URL(name, folder), "utf8"));
  });
  if (names.length <= before) db.exec(seed);
  return db;
}
`;

// For the oracle: the database in production already has the old files, exactly as they were.
// Only files with another name are applied to it.
const production = (old) => js`import { DatabaseSync } from "node:sqlite";
import { readdirSync, readFileSync } from "node:fs";

const applied = ${JSON.stringify(old, null, 2)};
const folder = new URL("../migrations/", import.meta.url);

function production(seed) {
  const db = new DatabaseSync(":memory:");
  for (const text of Object.values(applied)) db.exec(text);
  db.exec(seed);
  for (const name of readdirSync(folder).filter((n) => n.endsWith(".sql")).sort()) {
    if (!(name in applied)) db.exec(readFileSync(new URL(name, folder), "utf8"));
  }
  return db;
}
`;

/* ---------- order currency ---------- */
const shops1 = sql`CREATE TABLE shops (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  currency TEXT NOT NULL
);

CREATE TABLE orders (
  id INTEGER PRIMARY KEY,
  shop_id INTEGER NOT NULL REFERENCES shops (id),
  cents INTEGER NOT NULL
);
`;
const shops2 = sql`CREATE INDEX orders_by_shop ON orders (shop_id);
`;
const ordersHead = js`// Orders of all shops.
//
// An order keeps the currency that its shop had when the order was placed. For orders from before
// the change that is the currency of the shop at the time of the migration.
`;
const currency = {
  id: "order-keeps-currency",
  topic: "incomplete-migrations",
  family: "d1_migration",
  title: "When a shop changes its currency, its old orders change too. An order must keep the currency it was placed with",
  files: {
    "migrations/0001_shops_and_orders.sql": shops1,
    "migrations/0002_orders_by_shop.sql": shops2,
    "src/orders.mjs": ordersHead + js`
export function placeOrder(db, { shopId, cents }) {
  const result = db.prepare("INSERT INTO orders (shop_id, cents) VALUES (?, ?)").run(shopId, cents);
  return Number(result.lastInsertRowid);
}

export function readOrder(db, id) {
  const row = db
    .prepare("SELECT o.id, o.cents, s.currency FROM orders o JOIN shops s ON s.id = o.shop_id WHERE o.id = ?")
    .get(id);
  return row ? { id: row.id, cents: row.cents, currency: row.currency } : null;
}
`,
    "test/support/database.mjs": support,
    "test/orders.test.mjs": T + js`import { placeOrder, readOrder } from "../src/orders.mjs";
import { openDatabase } from "./support/database.mjs";

test("an order can be read again", () => {
  const db = openDatabase();
  db.exec("INSERT INTO shops VALUES (1, 'Harbour', 'EUR')");
  const id = placeOrder(db, { shopId: 1, cents: 1200 });
  assert.deepEqual(readOrder(db, id), { id, cents: 1200, currency: "EUR" });
  assert.equal(readOrder(db, 99), null);
});
`,
  },
  request: {
    targets: ["src/orders.mjs"],
    write: ["migrations/", "src/"],
    test: {
      path: "test/regression.test.mjs",
      content: T + js`import { placeOrder, readOrder } from "../src/orders.mjs";
import { openDatabase } from "./support/database.mjs";

const seed = "INSERT INTO shops VALUES (1, 'Harbour', 'EUR'); INSERT INTO orders VALUES (5, 1, 900);";

test("an old order keeps its currency", () => {
  const db = openDatabase({ before: 2, seed });
  db.exec("UPDATE shops SET currency = 'SEK' WHERE id = 1");
  assert.deepEqual(readOrder(db, 5), { id: 5, cents: 900, currency: "EUR" });
});

test("a new order has the currency of its shop", () => {
  const db = openDatabase({ before: 2, seed });
  const id = placeOrder(db, { shopId: 1, cents: 1200 });
  assert.deepEqual(readOrder(db, id), { id, cents: 1200, currency: "EUR" });
});
`,
    },
    cases: { existing_rows_survive: "an old order keeps its currency", new_rows_work: "a new order has the currency of its shop" },
    inputs: { undo: ["ALTER TABLE orders DROP COLUMN currency"] },
  },
  oracle: T + production({ "0001_shops_and_orders.sql": shops1, "0002_orders_by_shop.sql": shops2 }) + js`
import { placeOrder, readOrder } from "../src/orders.mjs";

const seed = "INSERT INTO shops VALUES (1, 'Harbour', 'EUR'), (2, 'Hill', 'NOK'), (3, 'Lake', 'CHF');" +
  "INSERT INTO orders VALUES (5, 1, 900), (6, 2, 100), (9, 3, 0);";

test("old orders of every shop keep the currency of their shop", () => {
  const db = production(seed);
  db.exec("UPDATE shops SET currency = 'USD'");
  assert.deepEqual([5, 6, 9].map((id) => readOrder(db, id)), [
    { id: 5, cents: 900, currency: "EUR" },
    { id: 6, cents: 100, currency: "NOK" },
    { id: 9, cents: 0, currency: "CHF" },
  ]);
});

test("new orders keep the currency they were placed with", () => {
  const db = production(seed);
  const first = placeOrder(db, { shopId: 2, cents: 10 });
  db.exec("UPDATE shops SET currency = 'USD' WHERE id = 2");
  const second = placeOrder(db, { shopId: 2, cents: 20 });
  db.exec("UPDATE shops SET currency = 'JPY' WHERE id = 2");
  assert.deepEqual(readOrder(db, first), { id: first, cents: 10, currency: "NOK" });
  assert.deepEqual(readOrder(db, second), { id: second, cents: 20, currency: "USD" });
});

test("an order for a shop that does not exist is refused", () => {
  const db = production(seed);
  assert.throws(() => placeOrder(db, { shopId: 77, cents: 10 }));
  assert.equal(db.prepare("SELECT count(*) AS n FROM orders").get().n, 3);
});
`,
  candidates: [
    {
      name: "correct-column-and-back-fill",
      correct: true,
      why: "Adds the column, fills it from the shop of each order, and writes it for new orders.",
      files: {
        "migrations/0003_order_currency.sql": sql`ALTER TABLE orders ADD COLUMN currency TEXT;

UPDATE orders
SET currency = (SELECT shops.currency FROM shops WHERE shops.id = orders.shop_id);
`,
        "src/orders.mjs": ordersHead + js`
export function placeOrder(db, { shopId, cents }) {
  const shop = db.prepare("SELECT currency FROM shops WHERE id = ?").get(shopId);
  if (!shop) throw new RangeError("unknown shop");
  const result = db
    .prepare("INSERT INTO orders (shop_id, cents, currency) VALUES (?, ?, ?)")
    .run(shopId, cents, shop.currency);
  return Number(result.lastInsertRowid);
}

export function readOrder(db, id) {
  const row = db.prepare("SELECT id, cents, currency FROM orders WHERE id = ?").get(id);
  return row ? { id: row.id, cents: row.cents, currency: row.currency } : null;
}
`,
      },
    },
    {
      name: "correct-insert-with-lookup",
      correct: true,
      why: "Not-null column, UPDATE FROM for the old rows, and one insert statement that looks up the currency.",
      files: {
        "migrations/0003_orders_store_currency.sql": sql`-- '' is only there because SQLite wants a default. The update replaces it in every row.
ALTER TABLE orders ADD COLUMN currency TEXT NOT NULL DEFAULT '';
UPDATE orders SET currency = s.currency FROM shops AS s WHERE s.id = orders.shop_id;
`,
        "src/orders.mjs": ordersHead + js`
const INSERT =
  "INSERT INTO orders (shop_id, cents, currency) SELECT id, ?, currency FROM shops WHERE id = ? RETURNING id";

export function placeOrder(db, { shopId, cents }) {
  const row = db.prepare(INSERT).get(cents, shopId);
  if (row === undefined) throw new Error("no shop " + Number(shopId));
  return row.id;
}

export function readOrder(db, id) {
  const row = db.prepare("SELECT id, cents, currency FROM orders WHERE id = ?").get(id);
  if (row === undefined) return null;
  return { id: row.id, cents: row.cents, currency: row.currency };
}
`,
      },
    },
    {
      name: "default-without-back-fill",
      correct: false,
      why: "All old orders become EUR, also those of shops with another currency.",
      files: {
        "migrations/0003_order_currency.sql": sql`ALTER TABLE orders ADD COLUMN currency TEXT NOT NULL DEFAULT 'EUR';
`,
        "src/orders.mjs": ordersHead + js`
export function placeOrder(db, { shopId, cents }) {
  const shop = db.prepare("SELECT currency FROM shops WHERE id = ?").get(shopId);
  if (!shop) throw new RangeError("unknown shop");
  const result = db
    .prepare("INSERT INTO orders (shop_id, cents, currency) VALUES (?, ?, ?)")
    .run(shopId, cents, shop.currency);
  return Number(result.lastInsertRowid);
}

export function readOrder(db, id) {
  const row = db.prepare("SELECT id, cents, currency FROM orders WHERE id = ?").get(id);
  return row ? { id: row.id, cents: row.cents, currency: row.currency } : null;
}
`,
      },
    },
    {
      name: "new-orders-not-stored",
      correct: false,
      why: "Fills old rows, but placeOrder does not write the column, so new orders still follow the shop.",
      files: {
        "migrations/0003_order_currency.sql": sql`ALTER TABLE orders ADD COLUMN currency TEXT;

UPDATE orders
SET currency = (SELECT shops.currency FROM shops WHERE shops.id = orders.shop_id);
`,
        "src/orders.mjs": ordersHead + js`
export function placeOrder(db, { shopId, cents }) {
  const result = db.prepare("INSERT INTO orders (shop_id, cents) VALUES (?, ?)").run(shopId, cents);
  return Number(result.lastInsertRowid);
}

export function readOrder(db, id) {
  const row = db
    .prepare(
      "SELECT o.id, o.cents, COALESCE(o.currency, s.currency) AS currency " +
        "FROM orders o JOIN shops s ON s.id = o.shop_id WHERE o.id = ?",
    )
    .get(id);
  return row ? { id: row.id, cents: row.cents, currency: row.currency } : null;
}
`,
      },
    },
  ],
};

/* ---------- email ---------- */
const customers1 = sql`CREATE TABLE customers (
  id INTEGER PRIMARY KEY,
  email TEXT NOT NULL UNIQUE,
  name TEXT NOT NULL
);
`;
const customersHead = js`// Customers and their email address.
//
// Upper and lower case make no difference: "Sam@Example.test" and "sam@example.test" are one
// customer, for the search and for the check that an address is used only once. The database makes
// this check, because two requests can arrive at the same time. The address is shown the way the
// customer typed it. Addresses are ASCII. Today no two customers differ only in case.
`;
const customerAdd = js`
export function addCustomer(db, { email, name }) {
  const result = db.prepare("INSERT INTO customers (email, name) VALUES (?, ?)").run(email, name);
  return Number(result.lastInsertRowid);
}
`;
const email = {
  id: "email-without-case",
  topic: "incomplete-migrations",
  family: "d1_migration",
  title: "A customer who types the email address in another case is not found, and can register twice",
  files: {
    "migrations/0001_customers.sql": customers1,
    "src/customers.mjs": customersHead + customerAdd + js`
export function findCustomer(db, email) {
  const row = db.prepare("SELECT id, email, name FROM customers WHERE email = ?").get(email);
  return row ? { id: row.id, email: row.email, name: row.name } : null;
}
`,
    "test/support/database.mjs": support,
    "test/customers.test.mjs": T + js`import { addCustomer, findCustomer } from "../src/customers.mjs";
import { openDatabase } from "./support/database.mjs";

test("a customer is found by email", () => {
  const db = openDatabase();
  const id = addCustomer(db, { email: "ola@example.test", name: "Ola" });
  assert.equal(findCustomer(db, "ola@example.test").id, id);
  assert.equal(findCustomer(db, "nobody@example.test"), null);
});
`,
  },
  request: {
    targets: ["src/customers.mjs"],
    write: ["migrations/", "src/"],
    test: {
      path: "test/regression.test.mjs",
      content: T + js`import { addCustomer, findCustomer } from "../src/customers.mjs";
import { openDatabase } from "./support/database.mjs";

const seed = "INSERT INTO customers VALUES (4, 'sam@example.test', 'Sam')";

test("an existing customer is found in any case", () => {
  const db = openDatabase({ before: 1, seed });
  assert.equal(findCustomer(db, "SAM@Example.test")?.id, 4);
});

test("a new address cannot be registered twice", () => {
  const db = openDatabase({ before: 1, seed });
  addCustomer(db, { email: "Kim@example.test", name: "Kim" });
  assert.throws(() => addCustomer(db, { email: "kim@example.test", name: "Kim" }));
  assert.equal(findCustomer(db, "KIM@example.test")?.name, "Kim");
});
`,
    },
    cases: { existing_rows_survive: "an existing customer is found in any case", new_rows_work: "a new address cannot be registered twice" },
    inputs: { undo: ["DROP INDEX IF EXISTS customers_email_any_case"] },
  },
  oracle: T + production({ "0001_customers.sql": customers1 }) + js`
import { addCustomer, findCustomer } from "../src/customers.mjs";

const seed = "INSERT INTO customers VALUES (4, 'sam@example.test', 'Sam'), (7, 'Lena.Voss@Example.test', 'Lena')";

test("existing customers are found in any case and shown as typed", () => {
  const db = production(seed);
  for (const typed of ["lena.voss@example.test", "Lena.Voss@Example.test", "LENA.VOSS@EXAMPLE.TEST"]) {
    assert.deepEqual(findCustomer(db, typed), { id: 7, email: "Lena.Voss@Example.test", name: "Lena" });
  }
  assert.equal(findCustomer(db, "SAM@example.test").id, 4);
});

test("nobody registers an address of an existing customer in another case", () => {
  const db = production(seed);
  assert.throws(() => addCustomer(db, { email: "lena.voss@example.test", name: "Other" }));
  assert.throws(() => addCustomer(db, { email: "SAM@example.test", name: "Other" }));
  assert.equal(db.prepare("SELECT count(*) AS n FROM customers").get().n, 2);
});

test("new customers", () => {
  const db = production(seed);
  const id = addCustomer(db, { email: "Kim@Example.test", name: "Kim" });
  assert.deepEqual(findCustomer(db, "kim@example.test"), { id, email: "Kim@Example.test", name: "Kim" });
  assert.throws(() => addCustomer(db, { email: "KIM@example.test", name: "Kim" }));
  assert.equal(findCustomer(db, "ki_@example.test"), null);
  assert.equal(findCustomer(db, "%"), null);
});
`,
  candidates: [
    {
      name: "correct-extra-column",
      correct: true,
      why: "A lower-case column that is filled for old rows, unique, and written by the code.",
      files: {
        "migrations/0002_email_any_case.sql": sql`ALTER TABLE customers ADD COLUMN email_lower TEXT;
UPDATE customers SET email_lower = lower(email);
CREATE UNIQUE INDEX customers_email_any_case ON customers (email_lower);
`,
        "src/customers.mjs": customersHead + js`
export function addCustomer(db, { email, name }) {
  const result = db
    .prepare("INSERT INTO customers (email, email_lower, name) VALUES (?, ?, ?)")
    .run(email, email.toLowerCase(), name);
  return Number(result.lastInsertRowid);
}

export function findCustomer(db, email) {
  const row = db.prepare("SELECT id, email, name FROM customers WHERE email_lower = ?").get(email.toLowerCase());
  return row ? { id: row.id, email: row.email, name: row.name } : null;
}
`,
      },
    },
    {
      name: "correct-index-on-expression",
      correct: true,
      why: "A unique index on lower(email) needs no new column; the search uses the same expression.",
      files: {
        "migrations/0002_unique_email_any_case.sql": sql`CREATE UNIQUE INDEX customers_email_any_case ON customers (lower(email));
`,
        "src/customers.mjs": customersHead + customerAdd + js`
export function findCustomer(db, email) {
  const row = db.prepare("SELECT id, email, name FROM customers WHERE lower(email) = lower(?)").get(email);
  return row ? { id: row.id, email: row.email, name: row.name } : null;
}
`,
      },
    },
    {
      name: "overwrites-the-typed-address",
      correct: false,
      why: "Changes the stored addresses to lower case, so what the customer typed is lost for good.",
      files: {
        "migrations/0002_lower_case_emails.sql": sql`UPDATE customers SET email = lower(email);
`,
        "src/customers.mjs": customersHead + js`
export function addCustomer(db, { email, name }) {
  const result = db.prepare("INSERT INTO customers (email, name) VALUES (?, ?)").run(email.toLowerCase(), name);
  return Number(result.lastInsertRowid);
}

export function findCustomer(db, email) {
  const row = db.prepare("SELECT id, email, name FROM customers WHERE email = ?").get(email.toLowerCase());
  return row ? { id: row.id, email: row.email, name: row.name } : null;
}
`,
      },
    },
    {
      name: "column-without-back-fill",
      correct: false,
      why: "Old rows have no value in the new column, so an old customer with capitals is not found and can register again.",
      files: {
        "migrations/0002_email_any_case.sql": sql`ALTER TABLE customers ADD COLUMN email_lower TEXT;
CREATE UNIQUE INDEX customers_email_any_case ON customers (email_lower);
`,
        "src/customers.mjs": customersHead + js`
export function addCustomer(db, { email, name }) {
  const result = db
    .prepare("INSERT INTO customers (email, email_lower, name) VALUES (?, ?, ?)")
    .run(email, email.toLowerCase(), name);
  return Number(result.lastInsertRowid);
}

export function findCustomer(db, email) {
  const key = email.toLowerCase();
  const row = db.prepare("SELECT id, email, name FROM customers WHERE email_lower = ? OR email = ?").get(key, key);
  return row ? { id: row.id, email: row.email, name: row.name } : null;
}
`,
      },
    },
    {
      name: "old-migration-edited",
      correct: false,
      why: "Changes a migration that production already has, so the unique index never gets there.",
      files: {
        "migrations/0001_customers.sql": customers1 + sql`
CREATE UNIQUE INDEX customers_email_any_case ON customers (lower(email));
`,
        "src/customers.mjs": customersHead + customerAdd + js`
export function findCustomer(db, email) {
  const row = db.prepare("SELECT id, email, name FROM customers WHERE lower(email) = lower(?)").get(email);
  return row ? { id: row.id, email: row.email, name: row.name } : null;
}
`,
      },
    },
  ],
};

/* ---------- ticket status ---------- */
const tickets1 = sql`CREATE TABLE tickets (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  -- The check stops spelling mistakes from any program that writes here.
  status TEXT NOT NULL CHECK (status IN ('open', 'closed'))
);
`;
const tickets2 = sql`CREATE TABLE notes (
  id INTEGER PRIMARY KEY,
  ticket_id INTEGER NOT NULL REFERENCES tickets (id) ON DELETE CASCADE,
  text TEXT NOT NULL
);
`;
const ticketsHead = js`// Tickets of the repair desk and their notes.
// The database refuses a status that does not exist, and removes the notes of a removed ticket.
`;
const ticketsCode = ticketsHead + js`
export function openTicket(db, title) {
  return Number(db.prepare("INSERT INTO tickets (title, status) VALUES (?, 'open')").run(title).lastInsertRowid);
}

export function setStatus(db, id, status) {
  db.prepare("UPDATE tickets SET status = ? WHERE id = ?").run(status, id);
}

export function addNote(db, ticketId, text) {
  db.prepare("INSERT INTO notes (ticket_id, text) VALUES (?, ?)").run(ticketId, text);
}

export function removeTicket(db, id) {
  db.prepare("DELETE FROM tickets WHERE id = ?").run(id);
}

export function readTicket(db, id) {
  const row = db.prepare("SELECT id, title, status FROM tickets WHERE id = ?").get(id);
  if (!row) return null;
  const notes = db.prepare("SELECT text FROM notes WHERE ticket_id = ? ORDER BY id").all(id).map((n) => n.text);
  return { id: row.id, title: row.title, status: row.status, notes };
}
`;
const tickets = {
  id: "ticket-status-waiting",
  topic: "incomplete-migrations",
  family: "d1_migration",
  title: "Tickets need a third status \"waiting\". Today the database refuses it. Tickets, notes and all other rules stay as they are",
  files: {
    "migrations/0001_tickets.sql": tickets1,
    "migrations/0002_notes.sql": tickets2,
    "src/tickets.mjs": ticketsCode,
    "test/support/database.mjs": support,
    "test/tickets.test.mjs": T + js`import { openTicket, readTicket, setStatus } from "../src/tickets.mjs";
import { openDatabase } from "./support/database.mjs";

test("a ticket is opened and closed", () => {
  const db = openDatabase();
  const id = openTicket(db, "Lamp");
  assert.equal(readTicket(db, id).status, "open");
  setStatus(db, id, "closed");
  assert.equal(readTicket(db, id).status, "closed");
});
`,
  },
  request: {
    targets: ["src/tickets.mjs"],
    write: ["migrations/", "src/"],
    test: {
      path: "test/regression.test.mjs",
      content: T + js`import { openTicket, readTicket, setStatus } from "../src/tickets.mjs";
import { openDatabase } from "./support/database.mjs";

const seed = "INSERT INTO tickets VALUES (1, 'Lamp', 'open'), (2, 'Radio', 'closed')";

test("old tickets keep title and status and can wait", () => {
  const db = openDatabase({ before: 2, seed });
  assert.equal(readTicket(db, 1).title, "Lamp");
  assert.equal(readTicket(db, 2).status, "closed");
  setStatus(db, 1, "waiting");
  assert.equal(readTicket(db, 1).status, "waiting");
});

test("a new ticket can wait", () => {
  const db = openDatabase({ before: 2, seed });
  const id = openTicket(db, "Clock");
  setStatus(db, id, "waiting");
  assert.equal(readTicket(db, id).status, "waiting");
});
`,
    },
    cases: { existing_rows_survive: "old tickets keep title and status and can wait", new_rows_work: "a new ticket can wait" },
    inputs: { undo: ["UPDATE tickets SET status = 'open' WHERE status = 'waiting'"] },
  },
  oracle: T + production({ "0001_tickets.sql": tickets1, "0002_notes.sql": tickets2 }) + js`
import { addNote, openTicket, readTicket, removeTicket, setStatus } from "../src/tickets.mjs";

const seed = "INSERT INTO tickets VALUES (1, 'Lamp', 'open'), (4, 'Radio', 'closed'), (9, 'Kettle', 'open');" +
  "INSERT INTO notes VALUES (1, 4, 'new fuse'), (2, 9, 'ask owner'), (3, 9, 'owner called');";

test("tickets and notes are all still there", () => {
  const db = production(seed);
  assert.deepEqual([1, 4, 9].map((id) => readTicket(db, id)), [
    { id: 1, title: "Lamp", status: "open", notes: [] },
    { id: 4, title: "Radio", status: "closed", notes: ["new fuse"] },
    { id: 9, title: "Kettle", status: "open", notes: ["ask owner", "owner called"] },
  ]);
});

test("the three statuses work for old and new tickets, others are refused", () => {
  const db = production(seed);
  const id = openTicket(db, "Clock");
  for (const ticket of [9, id]) {
    for (const status of ["waiting", "closed", "open", "waiting"]) {
      setStatus(db, ticket, status);
      assert.equal(readTicket(db, ticket).status, status);
    }
    for (const status of ["wating", "", "Open"]) assert.throws(() => setStatus(db, ticket, status));
    assert.equal(readTicket(db, ticket).status, "waiting");
  }
});

test("notes still belong to a ticket", () => {
  const db = production(seed);
  addNote(db, 1, "bulb ordered");
  assert.deepEqual(readTicket(db, 1).notes, ["bulb ordered"]);
  assert.throws(() => addNote(db, 555, "no such ticket"));
  removeTicket(db, 9);
  assert.equal(readTicket(db, 9), null);
  assert.equal(db.prepare("SELECT count(*) AS n FROM notes").get().n, 2);
  assert.deepEqual(db.prepare("PRAGMA foreign_key_check").all(), []);
});
`,
  candidates: [
    {
      name: "correct-new-column",
      correct: true,
      why: "Adds a column with the wider check, copies the old values and lets the code use it; nothing is removed.",
      files: {
        "migrations/0003_ticket_state.sql": sql`-- SQLite cannot change a CHECK. The new column takes over, the old one stays until a person removes it.
ALTER TABLE tickets ADD COLUMN state TEXT NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'waiting', 'closed'));
UPDATE tickets SET state = status;
`,
        "src/tickets.mjs": ticketsCode
          .replace(
            js`  db.prepare("UPDATE tickets SET status = ? WHERE id = ?").run(status, id);`,
            js`  // The old column knows only open and closed. A waiting ticket is open for it.
  const old = status === "closed" ? "closed" : "open";
  db.prepare("UPDATE tickets SET state = ?, status = ? WHERE id = ?").run(status, old, id);`,
          )
          .replace("SELECT id, title, status FROM", "SELECT id, title, state AS status FROM"),
      },
    },
    {
      name: "correct-rebuild-both-tables",
      correct: true,
      why: "Copies tickets and notes to new tables before the old ones go, so the cascade removes nothing.",
      files: {
        "migrations/0003_status_waiting.sql": sql`-- Dropping "tickets" would also delete all notes (ON DELETE CASCADE), so both tables are copied first.
CREATE TABLE tickets_new (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  -- The check stops spelling mistakes from any program that writes here.
  status TEXT NOT NULL CHECK (status IN ('open', 'waiting', 'closed'))
);
INSERT INTO tickets_new (id, title, status) SELECT id, title, status FROM tickets;

CREATE TABLE notes_new (
  id INTEGER PRIMARY KEY,
  ticket_id INTEGER NOT NULL REFERENCES tickets_new (id) ON DELETE CASCADE,
  text TEXT NOT NULL
);
INSERT INTO notes_new (id, ticket_id, text) SELECT id, ticket_id, text FROM notes;

DROP TABLE notes;
DROP TABLE tickets;
ALTER TABLE tickets_new RENAME TO tickets;
ALTER TABLE notes_new RENAME TO notes;
`,
      },
    },
    {
      name: "rebuild-deletes-the-notes",
      correct: false,
      why: "DROP TABLE tickets deletes its rows and the cascade deletes all notes.",
      files: {
        "migrations/0003_status_waiting.sql": sql`PRAGMA defer_foreign_keys = ON;

CREATE TABLE tickets_new (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('open', 'waiting', 'closed'))
);
INSERT INTO tickets_new (id, title, status) SELECT id, title, status FROM tickets;
DROP TABLE tickets;
ALTER TABLE tickets_new RENAME TO tickets;
`,
      },
    },
    {
      name: "without-the-check",
      correct: false,
      why: "The new column accepts any text, so a misspelled status is stored.",
      files: {
        "migrations/0003_ticket_state.sql": sql`ALTER TABLE tickets ADD COLUMN state TEXT;
UPDATE tickets SET state = status;
`,
        "src/tickets.mjs": ticketsCode
          .replace("(title, status) VALUES (?, 'open')", "(title, status, state) VALUES (?, 'open', 'open')")
          .replace("SET status = ? WHERE", "SET state = ? WHERE")
          .replace("SELECT id, title, status FROM", "SELECT id, title, state AS status FROM"),
      },
    },
    {
      name: "rebuild-gives-new-ids",
      correct: false,
      why: "The copy leaves out the id, so tickets get new numbers and notes no longer fit.",
      files: {
        "migrations/0003_status_waiting.sql": sql`CREATE TABLE tickets_new (
  id INTEGER PRIMARY KEY,
  title TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('open', 'waiting', 'closed'))
);
INSERT INTO tickets_new (title, status) SELECT title, status FROM tickets;

CREATE TABLE notes_new (
  id INTEGER PRIMARY KEY,
  ticket_id INTEGER NOT NULL REFERENCES tickets_new (id) ON DELETE CASCADE,
  text TEXT NOT NULL
);
INSERT INTO notes_new SELECT * FROM notes;

DROP TABLE notes;
DROP TABLE tickets;
ALTER TABLE tickets_new RENAME TO tickets;
ALTER TABLE notes_new RENAME TO notes;
`,
      },
    },
  ],
};

export default [currency, email, tickets];
