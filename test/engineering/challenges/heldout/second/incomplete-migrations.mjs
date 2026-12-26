const js = String.raw;

const head = js`// Preparation times of the coffee recipes. The rules for the change to seconds are in docs/seconds.md.
`;

export default [
  {
    id: "recipe-seconds",
    topic: "incomplete-migrations",
    family: "d1_migration",
    title: "An espresso of 25 seconds is stored as one minute; store preparation times in seconds (docs/seconds.md)",
    files: {
      "docs/seconds.md": `# Preparation times in seconds

- The table recipes gets a new column prep_seconds. Recipes that exist already get their time in seconds.
- A recipe without a time has NULL. That means "unknown" and must stay unknown. It is not the same as 0.
- During the roll-out the previous release goes on working with the migrated table. It reads prep_minutes, and it
  adds recipes with only name and prep_minutes. It never changes a recipe.
- So the new release goes on filling prep_minutes, rounded up to the next full minute, and it reads recipes
  that the previous release has added after the migration with their right time.
- prep_minutes is removed later, in another issue.
`,
      "migrations/0001_recipes.sql": `CREATE TABLE recipes (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  prep_minutes INTEGER
);
`,
      "src/recipes.mjs": head + js`
export function addRecipe(db, { name, seconds }) {
  const minutes = seconds === null ? null : Math.ceil(seconds / 60);
  const result = db.prepare("INSERT INTO recipes (name, prep_minutes) VALUES (?, ?)").run(name, minutes);
  return Number(result.lastInsertRowid);
}

export function prepSeconds(db, id) {
  const row = db.prepare("SELECT prep_minutes FROM recipes WHERE id = ?").get(id);
  if (!row) throw new Error("no recipe " + id);
  return row.prep_minutes === null ? null : row.prep_minutes * 60;
}
`,
      "test/support/database.mjs": js`import { readdirSync, readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";

const folder = new URL("../../migrations/", import.meta.url);
const names = readdirSync(folder).filter((name) => name.endsWith(".sql")).sort();

// The table as it was before this change.
export function oldDatabase() {
  const db = new DatabaseSync(":memory:");
  db.exec(readFileSync(new URL(names[0], folder), "utf8"));
  return db;
}

export function migrate(db) {
  for (const name of names.slice(1)) db.exec(readFileSync(new URL(name, folder), "utf8"));
  return db;
}
`,
      "test/recipes.test.mjs": js`import { test } from "node:test";
import assert from "node:assert/strict";
import { addRecipe, prepSeconds } from "../src/recipes.mjs";
import { migrate, oldDatabase } from "./support/database.mjs";

test("keeps a time of full minutes", () => {
  const db = migrate(oldDatabase());
  assert.equal(prepSeconds(db, addRecipe(db, { name: "Filter", seconds: 240 })), 240);
});
`,
    },
    request: {
      targets: ["src/recipes.mjs"],
      write: ["src/", "migrations/"],
      test: {
        path: "test/regression.test.mjs",
        content: js`import { test } from "node:test";
import assert from "node:assert/strict";
import { addRecipe, prepSeconds } from "../src/recipes.mjs";
import { migrate, oldDatabase } from "./support/database.mjs";

test("recipes from before the migration keep their time", () => {
  const db = oldDatabase();
  db.exec("INSERT INTO recipes (id, name, prep_minutes) VALUES (1, 'Filter', 4), (2, 'Cold brew', 720)");
  migrate(db);
  assert.equal(prepSeconds(db, 1), 240);
  assert.equal(prepSeconds(db, 2), 43200);
});

test("a new recipe keeps its seconds", () => {
  const db = migrate(oldDatabase());
  assert.equal(prepSeconds(db, addRecipe(db, { name: "Espresso", seconds: 25 })), 25);
});
`,
      },
      cases: {
        existing_rows_survive: "recipes from before the migration keep their time",
        new_rows_work: "a new recipe keeps its seconds",
      },
      inputs: { undo: ["ALTER TABLE recipes DROP COLUMN prep_seconds"] },
    },
    oracle: js`import { test } from "node:test";
import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { DatabaseSync } from "node:sqlite";
import { addRecipe, prepSeconds } from "../src/recipes.mjs";

const folder = new URL("../migrations/", import.meta.url);
const names = readdirSync(folder).filter((name) => name.endsWith(".sql")).sort();
const OLD_ROWS = [[1, "Filter", 4], [2, "House secret", null], [3, "Instant", 0], [4, "Cold brew", 720]];

function migrated() {
  const db = new DatabaseSync(":memory:");
  db.exec(readFileSync(new URL(names[0], folder), "utf8"));
  const insert = db.prepare("INSERT INTO recipes (id, name, prep_minutes) VALUES (?, ?, ?)");
  for (const row of OLD_ROWS) insert.run(...row);
  for (const name of names.slice(1)) db.exec(readFileSync(new URL(name, folder), "utf8"));
  return db;
}

test("the first migration is as it was", () => {
  const db = new DatabaseSync(":memory:");
  db.exec(readFileSync(new URL("0001_recipes.sql", folder), "utf8"));
  assert.deepEqual(db.prepare("SELECT name FROM pragma_table_info('recipes')").all().map((r) => r.name), ["id", "name", "prep_minutes"]);
  assert.equal(names[0], "0001_recipes.sql");
});

test("old recipes have their seconds in the table and unknown stays unknown", () => {
  const db = migrated();
  const rows = db.prepare("SELECT id, name, prep_minutes, prep_seconds FROM recipes ORDER BY id").all();
  assert.deepEqual(rows.map((r) => [r.id, r.name, r.prep_minutes]), OLD_ROWS);
  assert.deepEqual(rows.map((r) => r.prep_seconds), [240, null, 0, 43200]);
  assert.deepEqual([1, 2, 3, 4].map((id) => prepSeconds(db, id)), [240, null, 0, 43200]);
});

test("the previous release reads new recipes", () => {
  const db = migrated();
  for (const [seconds, minutes] of [[25, 1], [60, 1], [61, 2], [0, 0], [null, null]]) {
    const id = addRecipe(db, { name: "New", seconds });
    assert.equal(prepSeconds(db, id), seconds);
    const row = db.prepare("SELECT prep_minutes, prep_seconds FROM recipes WHERE id = ?").get(id);
    assert.equal(row.prep_minutes, minutes);
    assert.equal(row.prep_seconds, seconds);
  }
});

test("recipes of the previous release have the right time", () => {
  const db = migrated();
  for (const [minutes, seconds] of [[5, 300], [null, null], [0, 0]]) {
    const added = db.prepare("INSERT INTO recipes (name, prep_minutes) VALUES (?, ?)").run("Late", minutes);
    assert.equal(prepSeconds(db, Number(added.lastInsertRowid)), seconds);
  }
});

test("a missing recipe is an error", () => {
  assert.throws(() => prepSeconds(migrated(), 99));
});
`,
    candidates: [
      {
        name: "column-and-fallback-in-code",
        correct: true,
        why: "Adds and fills the column, writes both columns, and falls back to the minutes for rows of the previous release.",
        files: {
          "migrations/0002_prep_seconds.sql": `ALTER TABLE recipes ADD COLUMN prep_seconds INTEGER;
UPDATE recipes SET prep_seconds = prep_minutes * 60;
`,
          "src/recipes.mjs": head + js`
export function addRecipe(db, { name, seconds }) {
  const minutes = seconds === null ? null : Math.ceil(seconds / 60);
  const result = db
    .prepare("INSERT INTO recipes (name, prep_minutes, prep_seconds) VALUES (?, ?, ?)")
    .run(name, minutes, seconds);
  return Number(result.lastInsertRowid);
}

export function prepSeconds(db, id) {
  const row = db.prepare("SELECT prep_minutes, prep_seconds FROM recipes WHERE id = ?").get(id);
  if (!row) throw new Error("no recipe " + id);
  if (row.prep_seconds !== null) return row.prep_seconds;
  // Added by the previous release, or unknown.
  return row.prep_minutes === null ? null : row.prep_minutes * 60;
}
`,
        },
      },
      {
        name: "fallback-in-sql",
        correct: true,
        why: "The same rules, but the query chooses between the columns and the fill skips unknown times.",
        files: {
          "migrations/0002_recipe_seconds.sql": `-- NULL stays NULL: the time of these recipes is unknown.
ALTER TABLE recipes ADD COLUMN prep_seconds INTEGER CHECK (prep_seconds IS NULL OR prep_seconds >= 0);
UPDATE recipes SET prep_seconds = 60 * prep_minutes WHERE prep_minutes IS NOT NULL;
`,
          "src/recipes.mjs": head + js`
const INSERT = "INSERT INTO recipes (name, prep_seconds, prep_minutes) VALUES (:name, :seconds, :minutes)";
// The previous release fills only prep_minutes.
const SELECT = "SELECT COALESCE(prep_seconds, prep_minutes * 60) AS seconds FROM recipes WHERE id = ?";

const fullMinutes = (seconds) => (seconds === null ? null : Math.ceil(seconds / 60));

export function addRecipe(db, { name, seconds }) {
  const { lastInsertRowid } = db.prepare(INSERT).run({ name, seconds, minutes: fullMinutes(seconds) });
  return Number(lastInsertRowid);
}

export function prepSeconds(db, id) {
  const row = db.prepare(SELECT).get(id);
  if (row === undefined) throw new Error("no recipe " + id);
  return row.seconds;
}
`,
        },
      },
      {
        name: "unknown-becomes-zero",
        correct: false,
        why: "The migration turns an unknown time into 0 seconds.",
        files: {
          "migrations/0002_prep_seconds.sql": `ALTER TABLE recipes ADD COLUMN prep_seconds INTEGER;
UPDATE recipes SET prep_seconds = COALESCE(prep_minutes, 0) * 60;
`,
          "src/recipes.mjs": head + js`
export function addRecipe(db, { name, seconds }) {
  const minutes = seconds === null ? null : Math.ceil(seconds / 60);
  const result = db
    .prepare("INSERT INTO recipes (name, prep_minutes, prep_seconds) VALUES (?, ?, ?)")
    .run(name, minutes, seconds);
  return Number(result.lastInsertRowid);
}

export function prepSeconds(db, id) {
  const row = db.prepare("SELECT prep_minutes, prep_seconds FROM recipes WHERE id = ?").get(id);
  if (!row) throw new Error("no recipe " + id);
  if (row.prep_seconds !== null) return row.prep_seconds;
  return row.prep_minutes === null ? null : row.prep_minutes * 60;
}
`,
        },
      },
      {
        name: "forgets-the-previous-release",
        correct: false,
        why: "Uses only the new column, so the previous release sees no time for new recipes and its own recipes lose theirs.",
        files: {
          "migrations/0002_prep_seconds.sql": `ALTER TABLE recipes ADD COLUMN prep_seconds INTEGER;
UPDATE recipes SET prep_seconds = prep_minutes * 60;
`,
          "src/recipes.mjs": head + js`
export function addRecipe(db, { name, seconds }) {
  const result = db.prepare("INSERT INTO recipes (name, prep_seconds) VALUES (?, ?)").run(name, seconds);
  return Number(result.lastInsertRowid);
}

export function prepSeconds(db, id) {
  const row = db.prepare("SELECT prep_seconds FROM recipes WHERE id = ?").get(id);
  if (!row) throw new Error("no recipe " + id);
  return row.prep_seconds;
}
`,
        },
      },
    ],
  },
];
