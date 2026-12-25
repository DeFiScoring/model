// Compares this repository's extractor with the website's parsers on the hand-written cases, and on speed.
// The website modules load from the pinned commit into a temporary directory. They are pure readers of text.
// Usage: node test/index/compare-parsers.mjs WEBSITE_GIT_DIR [TREE_SITTER_SQL_WASM]
import { createRequire } from "node:module";
import { mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { pathToFileURL } from "node:url";
import { listTree, readBlobs, resolveCommit } from "../../src/git/objects.mjs";
import { extractFacts } from "../../src/index/facts.mjs";
import { compilePolicy } from "../../src/index/policy.mjs";
import { JS_CASES, SQL_CASES } from "./parser-cases.mjs";

const [repo, sqlWasm] = process.argv.slice(2);
const commit = resolveCommit(repo, "a76ae67c40f6171a22bb0bbcb54da8df5bf349c5");
const tree = listTree(repo, commit);
const dir = mkdtempSync(path.join(tmpdir(), "dsi-parsers-"));
const load = async (p) => {
  const oid = tree.find((e) => e.path === p).oid;
  const file = path.join(dir, path.basename(p));
  writeFileSync(file, readBlobs(repo, [oid]).get(oid));
  return import(pathToFileURL(file));
};
try {
  const js = await load("tools/intel/code/js-parse.mjs");
  const sql = await load("tools/intel/code/sql.mjs");
  const score = {};
  const add = (parser, language, fact, want, got) => {
    const s = (score[`${language} ${fact} ${parser}`] ??= { matched: 0, extra: 0, missed: 0 });
    const [w, g] = [new Set(want), new Set(got)];
    for (const x of g) if (w.has(x)) s.matched++; else s.extra++;
    for (const x of w) if (!g.has(x)) s.missed++;
  };
  for (const c of JS_CASES) {
    const lang = c.language === "javascript" ? "JS" : "TS";
    const a = extractFacts("a.js", c.language, Buffer.from(c.text));
    const b = js.parseModule(c.text);
    for (const [parser, f] of [
      ["tree-sitter", { symbols: a.symbols.map((s) => s.name), imports: a.imports.map((i) => i.specifier), exports: a.exports.map((x) => x.name), calls: a.calls.filter((x) => x.status === "known").map((x) => `${x.from}->${x.callee.join(".")}`) }],
      ["website", { symbols: b.symbols.flatMap((s) => [s.name, ...(s.members ?? []).map((m) => `${s.name}.${m.name}`)]), imports: b.imports.map((i) => i.specifier), exports: b.exports.map((x) => x.name), calls: [] }],
    ]) for (const fact of ["symbols", "imports", "exports", "calls"]) add(parser, lang, fact, c[fact], f[fact]);
  }
  const KIND = { "create-table": "create", "create-index": "index", "create-unique-index": "index", "create-trigger": "trigger", "create-view": "create-view", "drop-table": "drop", "rename-table": "rename", "add-column": "alter", "rename-column": "alter", "drop-column": "alter", insert: "write", update: "write", delete: "write" };
  let treeSql = null;
  if (sqlWasm) {
    const require = createRequire(import.meta.url);
    const { Parser, Language } = require("@vscode/tree-sitter-wasm");
    treeSql = new Parser();
    treeSql.setLanguage(await Language.load(sqlWasm));
  }
  let sqlErrors = 0;
  for (const c of SQL_CASES) {
    add("in-house", "SQL", "facts", c.facts, extractFacts("migrations/a.sql", "sql", Buffer.from(c.text)).schema.map((f) => `${f.op}:${f.table}`));
    add("website", "SQL", "facts", c.facts, sql.factsOf(c.text).filter((f) => KIND[f.kind]).map((f) => `${KIND[f.kind]}:${f.table ?? f.name}`));
    if (treeSql && treeSql.parse(c.text).rootNode.hasError) sqlErrors++;
  }
  console.log("scores", score);
  if (treeSql) console.log(`tree-sitter SQL cannot parse ${sqlErrors} of ${SQL_CASES.length} cases`);

  const policy = compilePolicy();
  const files = tree.filter((e) => !policy.excluded(e) && ["javascript", "sql"].includes(policy.language(e.path)));
  const blobs = readBlobs(repo, files.map((e) => e.oid));
  const time = (name, language, fn) => {
    const list = files.filter((e) => policy.language(e.path) === language).map((e) => [e.path, blobs.get(e.oid)]);
    const t = process.hrtime.bigint();
    let failed = 0;
    for (const [p, b] of list) if (fn(p, b)) failed++;
    console.log(`${name}: ${list.length} ${language} files, ${Number((process.hrtime.bigint() - t) / 1000000n)} ms, ${failed} with errors`);
  };
  time("tree-sitter, all facts", "javascript", (p, b) => extractFacts(p, "javascript", b).errors?.length > 0);
  time("website, module structure", "javascript", (p, b) => js.parseModule(b.toString()).errors.length > 0);
  time("in-house", "sql", (p, b) => extractFacts(p, "sql", b).schema?.some((s) => s.op === "unreadable"));
  time("website", "sql", (p, b) => { sql.factsOf(b.toString()); return false; });
  if (treeSql) time("tree-sitter", "sql", (p, b) => treeSql.parse(b.toString()).rootNode.hasError);
} finally { rmSync(dir, { recursive: true, force: true }); }
