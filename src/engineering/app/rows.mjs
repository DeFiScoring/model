// Applies a new migration to tables with rows. migrationOnRows() in probes.mjs runs this file as a process of its own, because
// SQLite cannot be stopped in the middle of a statement.
import { DatabaseSync } from "node:sqlite";
import { compare } from "../../lib/canonical.mjs";
import { plain, unsafeStatements } from "./families.mjs";

const q = (s) => `"${s.replaceAll('"', '""')}"`, UNSAFE = /\b(?:ATTACH|DETACH|PRAGMA|VACUUM|LOAD_EXTENSION|RECURSIVE|RANDOMBLOB|ZEROBLOB)\b/i;
// Numbers with gaps, so that a copy with new row numbers is noticed.
const value = (type, i) => (/INT/i.test(type) ? (i + 1) * 7 : /REAL|FLOA|DOUB|NUM|DEC/i.test(type) ? i + 1.5 : /BLOB/i.test(type) ? Buffer.from([i]) : `Text ${i}`);
/**
 * Applies the new migration to tables with rows, in memory. This is also the only way for a migration that is not purely additive
 * to pass: every table with rows must keep its rows, its old values, its links and its rules. Then `checked` is true.
 * @returns { status: "passed" | "failed" | "not_run", findings: [{ level, text }] }
 */
export function checkOnRows({ tree, patch }) {
  const isSql = (p) => /^migrations\/\d{4}_[a-z0-9_]+\.sql$/.test(p), old = [...tree.files].filter(([p]) => isSql(p)).sort((a, b) => compare(a[0], b[0])).map((e) => e[1]), mine = patch.files.filter((f) => isSql(f.path)).map((f) => f.after);
  const not = (text) => ({ status: "not_run", findings: [{ level: "question", text }] }), bad = (text) => ({ status: "failed", findings: [{ level: "refuse", text }] });
  if (!mine.length) return { status: "passed", findings: [] };
  const risky = mine.some((s) => unsafeStatements(s).length);
  if ([...old, ...mine].some((s) => UNSAFE.test(s))) return not("A migration has a statement that this check does not run.");
  const text = mine.flatMap((s) => plain(s).split(";").map((x) => x.trim()).filter(Boolean));
  if (text.some((s) => /^(?:WITH\b.*\b)?DELETE\b/.test(s))) return bad("The migration deletes rows.");
  const db = new DatabaseSync(":memory:"), findings = [];
  // The made-up rows cannot show what a condition does to real ones, so the statement goes to a person.
  for (const s of text) if (unsafeStatements(s).length) {
    if (/^CREATE (?:TEMP(?:ORARY)? )?TRIGGER\b/.test(s)) findings.push({ level: "question", text: "The migration adds a trigger, which changes rows later. What does it change?" });
    else if (/^(?:INSERT|REPLACE|UPDATE|CREATE TABLE|WITH)\b/.test(s) && /\b(?:WHERE|LIMIT|OFFSET|DISTINCT|GROUP|HAVING|JOIN|UNION|EXCEPT|INTERSECT|OR (?:IGNORE|REPLACE))\b|^REPLACE/.test(s)) findings.push({ level: "question", text: `This statement does not treat all rows alike: ${s.slice(0, 200)}. Are rows or values lost on real data?` });
    else if (/\bSELECT\b[^;]*\b\w+\s*\(|\bSELECT\b[^;]*(?:\|\||[-+/%])/.test(s.replace(/\bVALUES\s*\(/g, "VALUES "))) findings.push({ level: "question", text: `This statement copies calculated values: ${s.slice(0, 200)}. Does each old value survive?` });
  }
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
    // The rules that the schema itself states. A row can satisfy a rule that is gone.
    const rules = (name) => [
      ...db.prepare(`PRAGMA table_info(${q(name)})`).all().flatMap((c) => [...(c.notnull ? [`NOT NULL of ${c.name}`] : []), ...(c.dflt_value !== null ? [`the default ${c.dflt_value} of ${c.name}`] : []), ...(c.pk ? [`the primary key ${c.name}`] : [])]),
      ...db.prepare(`PRAGMA foreign_key_list(${q(name)})`).all().map((f) => `the link from ${f.from} to ${f.table} (on delete ${f.on_delete.toLowerCase()})`),
      ...db.prepare(`PRAGMA index_list(${q(name)})`).all().map((x) => `${x.unique ? "the unique rule" : "the index"} on ${db.prepare(`PRAGMA index_info(${q(x.name)})`).all().map((c) => c.name ?? "an expression").join(", ")}`),
    ];
    const ruled = new Map(tables.map((t) => [t.name, rules(t.name)]));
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
      const has = rules(t.name), lost = ruled.get(t.name).filter((x) => !has.includes(x));
      if (lost.length) findings.push({ level: "question", text: `\`${t.name}\` loses ${lost.slice(0, 5).join(", ")}. Is that meant?` });
      const unique = has.filter((x) => x.startsWith("the unique rule on ") && !ruled.get(t.name).includes(x) && x.slice(19).split(", ").every((c) => t.columns.some((o) => o.name === c)));
      if (unique.length) findings.push({ level: "question", text: `${unique[0][0].toUpperCase()}${unique[0].slice(1)} is new for \`${t.name}\`. Two old rows with equal values would stop the migration. Has that been checked on real data?` });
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

if (process.argv[2] === "--stdin") {
  let input = ""; for await (const part of process.stdin) input += part;
  const { old, mine } = JSON.parse(input);
  process.stdout.write(JSON.stringify(checkOnRows({ tree: { files: new Map(old) }, patch: { files: mine } })));
}
