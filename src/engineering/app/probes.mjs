// Runs the finished patch in ways that its author did not choose. Code runs in a replica, without network and without writes.
// SQL runs in memory in this process, so only statements of a known kind are accepted.
import { DatabaseSync } from "node:sqlite";
import { compare } from "../../lib/canonical.mjs";
import { applyHunks, hunks, isVerifier } from "../patch.mjs";
import { runTestFile, withReplica } from "../replica.mjs";
import { unsafeStatements } from "./families.mjs";

export const REPEATS = 3, MAX_HUNKS = 12;
const stateOf = (r) => JSON.stringify([r.state, r.tests.map((t) => [t.name, t.state])]);

/** The regression test again, several times. A result that changes is no evidence. */
export const stable = ({ name, files, testFile, run = runTestFile }) => new Set(Array.from({ length: REPEATS }, () => withReplica(name, files, (dir) => stateOf(run(dir, testFile))))).size === 1;

/** Parts of the change that can be taken out without any test noticing. They are untested or not needed. */
export function unnoticed({ name, tree, patch, tests, run = runTestFile }) {
  const after = new Map(tree.files); for (const f of patch.files) after.set(f.path, f.after);
  const parts = patch.files.filter((f) => !isVerifier(f.path) && /\.[cm]?[jt]sx?$/.test(f.path)).flatMap((f) => { const before = tree.files.get(f.path) ?? "", list = hunks(before, f.after); return list.map((h, i) => ({ path: f.path, line: h.from + 1, text: applyHunks(before, list.filter((_, k) => k !== i)) })); });
  const results = (files) => withReplica(name, files, (dir) => tests.map((t) => stateOf(run(dir, t))).join());
  const full = parts.length ? results(after) : null;
  return { found: parts.slice(0, MAX_HUNKS).filter((p) => results(new Map([...after, [p.path, p.text]])) === full).map(({ path, line }) => ({ path, line })), not_checked: Math.max(0, parts.length - MAX_HUNKS) };
}

const q = (s) => `"${s.replaceAll('"', '""')}"`, UNSAFE = /\b(?:ATTACH|DETACH|PRAGMA|VACUUM|LOAD_EXTENSION|RECURSIVE|RANDOMBLOB|ZEROBLOB)\b/i;
// Numbers with gaps, so that a copy with new row numbers is noticed.
const value = (type, i) => (/INT/i.test(type) ? (i + 1) * 7 : /REAL|FLOA|DOUB|NUM|DEC/i.test(type) ? i + 1.5 : /BLOB/i.test(type) ? Buffer.from([i]) : `Text ${i}`);
/**
 * Applies the new migration to tables with rows, in memory. This is also the only way for a migration that is not purely additive
 * to pass: every table with rows must keep its rows, its old values, its links and its rules. Then `checked` is true.
 * @returns { status: "passed" | "failed" | "not_run", findings: [{ level, text }] }
 */
export function migrationOnRows({ tree, patch }) {
  const isSql = (p) => /^migrations\/\d{4}_[a-z0-9_]+\.sql$/.test(p), old = [...tree.files].filter(([p]) => isSql(p)).sort((a, b) => compare(a[0], b[0])).map((e) => e[1]), mine = patch.files.filter((f) => isSql(f.path)).map((f) => f.after);
  const not = (text) => ({ status: "not_run", findings: [{ level: "question", text }] }), bad = (text) => ({ status: "failed", findings: [{ level: "refuse", text }] });
  if (!mine.length) return { status: "passed", findings: [] };
  const risky = mine.some((s) => unsafeStatements(s).length);
  if ([...old, ...mine].some((s) => UNSAFE.test(s))) return not("A migration has a statement that this check does not run.");
  const db = new DatabaseSync(":memory:"), findings = [];
  try {
    try { for (const s of old) db.exec(s); } catch { return not("The earlier migrations do not run in SQLite alone."); }
    const objects = () => db.prepare("SELECT type, name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY type, name").all().map((r) => `${r.type} ${r.name}`);
    const sqlOf = (name) => db.prepare("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = ?").get(name)?.sql ?? "", before = objects(), tables = []; db.exec("PRAGMA foreign_keys = OFF; PRAGMA ignore_check_constraints = OFF;");
    for (const name of before.filter((x) => x.startsWith("table ")).map((x) => x.slice(6))) {
      const columns = db.prepare(`PRAGMA table_info(${q(name)})`).all().map((c) => ({ ...c })), sql = sqlOf(name);
      // A rule such as status IN ('open', 'done') says which values fit.
      const listed = (c) => [...(new RegExp(`\\b${c.name.replace(/\W/g, "\\$&")}"?\\s+IN\\s*\\(([^)]*)\\)`, "i").exec(sql)?.[1] ?? "").matchAll(/'((?:[^']|'')*)'|(-?\d+(?:\.\d+)?)/g)].map((m) => (m[2] === undefined ? m[1].replaceAll("''", "'") : Number(m[2])));
      const fit = (c, i) => { const l = listed(c); return l.length ? l[i % l.length] : value(c.type, i); };
      const links = new Set(db.prepare(`PRAGMA foreign_key_list(${q(name)})`).all().map((r) => r.from)), row = (c, i) => fit(c, links.has(c.name) ? 0 : i);
      const insert = (i, over = {}) => db.prepare(`INSERT INTO ${q(name)} (${columns.map((c) => q(c.name)).join(", ")}) VALUES (${columns.map(() => "?").join(", ")})`).run(...columns.map((c) => (c.name in over ? over[c.name] : i > 1 ? row(c, i) : fit(c, i))));
      // A column with a rule refuses an odd value. The same value must still be refused afterwards.
      const refused = () => columns.filter((c) => !/INT/i.test(c.type) || !c.pk).flatMap((c) => ["\u0001 odd", -999_999_937].map((v) => [c.name, v])).filter(([c, v]) => { db.exec("SAVEPOINT odd"); try { insert(9, { [c]: v }); return false; } catch { return true; } finally { db.exec("ROLLBACK TO odd; RELEASE odd"); } }).map(([c, v]) => `${c} ${v}`);
      // One row with every value, and one with nothing that may be empty.
      const least = columns.filter((c) => c.notnull && c.dflt_value === null && !(c.pk && /INT/i.test(c.type))), small = (i) => (least.length ? db.prepare(`INSERT INTO ${q(name)} (${least.map((c) => q(c.name)).join(", ")}) VALUES (${least.map(() => "?").join(", ")})`).run(...least.map((c) => row(c, i))) : db.exec(`INSERT INTO ${q(name)} DEFAULT VALUES`));
      try { insert(0); insert(1); small(2); } catch { if (risky) return not(`The migration is not additive, and made-up values do not fit the rules of \`${name}\`, so it was not checked on rows.`); findings.push({ level: "question", text: `The table \`${name}\` was checked without rows, because made-up values do not fit its rules.` }); db.exec(`DELETE FROM ${q(name)}`); tables.push({ name, columns, small: null, refused: () => [] }); continue; }
      tables.push({ name, columns, small, refused });
    }
    const read = (t) => JSON.stringify(db.prepare(`SELECT ${t.columns.map((c) => q(c.name)).join(", ")} FROM ${q(t.name)} ORDER BY rowid`).all().map((r) => t.columns.map((c) => (r[c.name] instanceof Uint8Array ? [...r[c.name]] : r[c.name])))), count = (t) => db.prepare(`SELECT count(*) AS n FROM ${q(t.name)}`).get().n;
    let had; try { had = tables.map((t) => [count(t), read(t), t.refused()]); } catch { return not("A table without a row number was not checked."); }
    // D1 enforces foreign keys, so dropping a table also deletes the rows that hang on it.
    const broken = () => db.prepare("PRAGMA foreign_key_check").all().length, loose = broken(); db.exec("PRAGMA foreign_keys = ON");
    try { for (const s of mine) db.exec(s); } catch { return bad("The migration fails on a database that has rows."); }
    if (broken() > loose) return bad("Rows point to rows that are gone.");
    db.exec("PRAGMA foreign_keys = OFF");
    const gone = before.filter((x) => !objects().includes(x)); if (gone.length) return bad(`The migration removes ${gone.join(", ")}.`);
    for (const [i, t] of tables.entries()) {
      let now; try { now = [count(t), read(t)]; } catch { return bad(`A column of \`${t.name}\` is gone.`); }
      if (now[0] !== had[i][0]) return bad(`Rows of \`${t.name}\` are lost or repeated.`);
      if (now[1] !== had[i][1] && risky) return bad(`The migration changes values in old columns of \`${t.name}\`.`);
      const open = had[i][2].find((x) => !t.refused().includes(x)); if (open) return bad(`\`${t.name}\` now accepts values for \`${open.split(" ")[0]}\` that it refused before.`);
      if (now[1] !== had[i][1]) findings.push({ level: "question", text: `The migration changes values in old columns of \`${t.name}\`. Is that meant?` });
      // Old code still runs while the migration is applied, and again after a rollback.
      if (t.small) try { t.small(3); } catch { return bad(`Code that does not know the new schema cannot write to \`${t.name}\` any more.`); }
    }
    for (const t of tables.filter((x) => x.small)) {
      const fresh = db.prepare(`PRAGMA table_info(${q(t.name)})`).all().filter((c) => !t.columns.some((x) => x.name === c.name)), empty = fresh.filter((c) => db.prepare(`SELECT count(*) AS n FROM ${q(t.name)} WHERE ${q(c.name)} IS NULL`).get().n >= 3);
      for (const c of empty) findings.push({ level: "question", text: `Rows that already exist in \`${t.name}\` have no value in the new column \`${c.name}\`. Is that meant?` });
    }
    return { status: "passed", findings };
  } finally { db.close(); }
}
