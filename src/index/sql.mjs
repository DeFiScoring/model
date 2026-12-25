// Small SQL reader: what a migration does to tables, and which tables a query touches.
// It tokenizes, so a keyword inside a string or comment is never read as SQL. It does not execute SQL.

const HOLE = "\uFFFC";
const CLOSER = { "'": "'", '"': '"', "`": "`", "[": "]" };
const isWord = (c) => c !== undefined && /[\p{L}\p{N}_$]/u.test(c);

/** Index just after a quoted run that opens at `i`. A doubled closing quote stays inside, except in brackets. */
function closeQuote(sql, i) {
  const q = CLOSER[sql[i]];
  for (let k = i + 1; k < sql.length; k++) {
    if (sql[k] !== q) continue;
    if (q === "]" || sql[k + 1] !== q) return k + 1;
    k++;
  }
  return sql.length;
}

/** Tokens with UTF-16 offsets: word, name (quoted), str, num, hole (a template substitution) or punct. */
export function tokenize(sql) {
  const out = [];
  let i = 0;
  const take = (t, end, v) => { out.push({ t, v, s: i, e: end }); i = end; };
  while (i < sql.length) {
    const c = sql[i];
    const pair = c + (sql[i + 1] ?? "");
    if (c.trim() === "") i++;
    else if (pair === "--") { const nl = sql.indexOf("\n", i); i = nl < 0 ? sql.length : nl; }
    else if (pair === "/*") { const end = sql.indexOf("*/", i + 2); i = end < 0 ? sql.length : end + 2; }
    else if (c === HOLE) take("hole", i + 1, null);
    else if (Object.hasOwn(CLOSER, c)) {
      const end = closeQuote(sql, i);
      const body = sql.slice(i + 1, sql[end - 1] === CLOSER[c] && end > i + 1 ? end - 1 : end);
      if (c === "'") take("str", end, body);
      else if (body.includes(HOLE)) take("hole", end, null);
      else take("name", end, body);
    } else if (isWord(c)) {
      let end = i + 1;
      while (isWord(sql[end])) end++;
      take(/\d/.test(c) ? "num" : "word", end, sql.slice(i, end));
    } else take("punct", i + 1, c);
  }
  return out;
}

const upper = (t) => (t?.t === "word" ? t.v.toUpperCase() : t?.t === "punct" ? t.v : null);

/** Splits at semicolons. The body of a trigger has its own, so a trigger ends at the END that closes no CASE. */
function* statements(tokens) {
  let from = 0;
  let body = null; // open CASE count inside a trigger body
  for (let i = 0; i < tokens.length; i++) {
    const u = upper(tokens[i]);
    if (body !== null) {
      if (u === "CASE") body++;
      else if (u === "END") body = body ? body - 1 : null;
    } else if (u === "BEGIN" && i > from && upper(tokens[from]) === "CREATE" && ["TRIGGER", "TEMP", "TEMPORARY"].includes(upper(tokens[from + 1]))) body = 0;
    else if (u === ";") { if (i > from) yield tokens.slice(from, i); from = i + 1; }
  }
  if (from < tokens.length) yield tokens.slice(from);
}

/** Reads [schema.]name at i. Returns { name, i } with i after the name, or null for a hole or a non-name. */
function nameAt(st, i) {
  if (upper(st[i + 1]) === ".") i += 2;
  const t = st[i];
  return t && (t.t === "word" || t.t === "name") ? { name: t.v.toLowerCase(), i: i + 1 } : null;
}
const past = (st, i, ...words) => (words.every((w, k) => upper(st[i + k]) === w) ? i + words.length : i);

/** Schema changes in order: [{ op, table, to?, s, e }]. Offsets cover the statement. */
export function migrationFacts(sql) {
  const facts = [];
  for (const st of statements(tokenize(sql))) {
    const span = { s: st[0].s, e: st.at(-1).e };
    const [a, b] = [upper(st[0]), upper(st[1])];
    const add = (op, at, extra = {}) => { const n = nameAt(st, at); facts.push({ op: n ? op : "unreadable", table: n?.name ?? null, ...extra, ...span }); };
    if (a === "CREATE") {
      let i = 1;
      if (["TEMP", "TEMPORARY", "UNIQUE", "VIRTUAL"].includes(upper(st[i]))) i++;
      const what = upper(st[i]);
      i = past(st, i + 1, "IF", "NOT", "EXISTS");
      if (what === "TABLE") add("create", i);
      else if (what === "VIEW") add("create-view", i);
      else if (what === "INDEX" || what === "TRIGGER") add(what === "INDEX" ? "index" : "trigger", st.findIndex((t, k) => k > i && upper(t) === "ON") + 1 || st.length);
    } else if (a === "DROP" && (b === "TABLE" || b === "VIEW")) add("drop", past(st, 2, "IF", "EXISTS"));
    else if (a === "ALTER" && b === "TABLE") {
      const n = nameAt(st, 2);
      if (n && upper(st[n.i]) === "RENAME" && upper(st[n.i + 1]) === "TO") add("rename", 2, { to: nameAt(st, n.i + 2)?.name ?? null });
      else add("alter", 2);
    } else for (const q of queryStatement(st)) facts.push({ op: q.mode === "write" ? "write" : "read", table: q.table, ...span });
  }
  return facts;
}

const NOT_TABLES = new Set(["select", "values", "unnest", "json_each", "json_tree", "pragma_table_info", "generate_series"]);
/** Tables the engine or the migration tool provides. No migration defines them. */
const SYSTEM = /^(?:sqlite_\w+|dbstat|d1_migrations|_cf_\w+)$/;

function queryStatement(st) {
  const found = new Map();
  const ctes = new Set();
  for (let i = 0; i < st.length; i++) if (upper(st[i + 1]) === "AS" && upper(st[i + 2]) === "(" && ["WITH", ",", "RECURSIVE"].includes(upper(st[i - 1])) && nameAt(st, i)) ctes.add(st[i].v.toLowerCase());
  const add = (i, mode) => {
    const n = nameAt(st, i);
    if (!n || ctes.has(n.name) || NOT_TABLES.has(n.name) || SYSTEM.test(n.name) || (upper(st[n.i]) === "(" && mode === "read")) return n?.i ?? i + 1;
    found.set(`${mode}:${n.name}`, { mode, table: n.name });
    return n.i;
  };
  for (let i = 0; i < st.length; i++) {
    const u = upper(st[i]);
    if (u === "FROM" && !(upper(st[i - 2]) === "EXTRACT")) {
      const mode = upper(st[i - 1]) === "DELETE" ? "write" : "read";
      let k = add(i + 1, mode);
      // FROM a, b AS c, d
      for (; mode === "read" && k < st.length;) {
        if (upper(st[k]) === "AS") k++;
        if (st[k]?.t === "word" && !/^(?:WHERE|JOIN|LEFT|RIGHT|INNER|CROSS|FULL|NATURAL|ON|USING|GROUP|ORDER|LIMIT|HAVING|UNION|EXCEPT|INTERSECT|WINDOW|INDEXED|NOT)$/i.test(st[k].v)) k++;
        if (upper(st[k]) !== ",") break;
        k = add(k + 1, mode);
      }
    } else if (u === "JOIN") add(i + 1, "read");
    else if (u === "INTO") add(i + 1, "write");
    else if (u === "UPDATE" && upper(st[i - 1]) !== "DO" && upper(st[i + 1]) !== "SET") add(past(st, i + 1, "OR", upper(st[i + 2])), "write");
  }
  return [...found.values()];
}

const STARTS = /^\s*(?:--[^\n]*\n\s*)*(?:SELECT|INSERT|UPDATE|DELETE|WITH|REPLACE)\b/i;
const SHAPE = /\bSELECT\b[\s\S]*\bFROM\b|\b(?:INSERT|REPLACE)\b[\s\S]*\bINTO\b|\bUPDATE\b[\s\S]*\bSET\b|\bDELETE\s+FROM\b/i;

/** Tables used by a query string. Template substitutions arrive as U+FFFC. Returns null when the text is not SQL. */
export function queryTables(text) {
  // SQL is written SELECT or select. "Select one from the list" is prose.
  if (!STARTS.test(text) || !SHAPE.test(text) || /^\s*[A-Z][a-z]/.test(text)) return null;
  const tables = new Map();
  let holes = false;
  for (const st of statements(tokenize(text))) {
    for (const q of queryStatement(st)) tables.set(`${q.mode}:${q.table}`, q);
    st.forEach((t, i) => { if (t.t === "hole" && ["FROM", "JOIN", "INTO", "UPDATE"].includes(upper(st[i - 1]))) holes = true; });
  }
  return { tables: [...tables.values()], computed_table: holes };
}
