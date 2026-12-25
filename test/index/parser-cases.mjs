// Synthetic sources with facts a person wrote down first. No parser produced any expectation here.
// `symbols` are module-level names and class members. `calls` are caller -> callee inside the module.
export const JS_CASES = [
  { name: "declarations", language: "javascript", text: `import def, { a as b, c } from "./dep.js";
import * as ns from "./ns.js";
import "./side.js";
export function run(x) { return b(x) + helper(x); }
const helper = (x) => ns.make(x);
export const [first, { second }] = pair();
function pair() { return [1, { second: 2 }]; }
export default class Engine { static of() { return new Engine(); } go() { return this.stop(); } stop() {} #hidden() {} }
export { helper as assist };
`, symbols: ["run", "helper", "first", "second", "pair", "Engine", "Engine.of", "Engine.go", "Engine.stop", "Engine.#hidden"], imports: ["./dep.js", "./ns.js", "./side.js"], exports: ["run", "first", "second", "default", "assist"],
    calls: ["run->b", "run->helper", "helper->ns.make", "first->pair", "Engine.of->Engine", "Engine.go->Engine.stop"] },
  { name: "text that looks like code", language: "javascript", text: `// import x from "./comment.js"; function ghost() {}
/* export const ghost2 = 1; */
const re = /import\\("\\.\\/regex\\.js"\\)[/]function/g;
const half = (n) => n / 2 / 1;
const text = "export function ghost3() {}";
const tpl = \`import("./tpl.js") \${half(\`\${half(1)}\`)} function ghost4() {}\`;
export const real = () => import("./real.js");
`, symbols: ["re", "half", "text", "tpl", "real"], imports: ["./real.js"], exports: ["real"], calls: ["tpl->half"] },
  { name: "shadowing and nesting", language: "javascript", text: `import { load } from "./load.js";
function outer(load) { return load(); }
function inner() { const outer = () => 1; return outer(); }
export const use = async () => { await load(); return inner(); };
`, symbols: ["outer", "inner", "use"], imports: ["./load.js"], exports: ["use"], calls: ["use->load", "use->inner"] },
  { name: "browser script", language: "javascript", text: `(function (root) {
  "use strict";
  function draw() { return size(); }
  function size() { return 1; }
  root.draw = draw;
})(this);
`, symbols: ["draw", "size"], imports: [], exports: [], calls: ["draw->size"] },
  { name: "CommonJS", language: "javascript", text: `const { join } = require("./path.cjs");
function build() { return join("a", "b"); }
module.exports = { build, version: "1" };
`, symbols: ["build"], imports: ["./path.cjs"], exports: ["default", "build", "version"], calls: ["build->join"] },
  { name: "re-exports", language: "javascript", text: `export * from "./all.js";
export * as group from "./group.js";
export { one, two as deux } from "./some.js";
`, symbols: [], imports: ["./all.js", "./group.js", "./some.js"], exports: ["*", "group", "one", "deux"], calls: [] },
  { name: "TypeScript", language: "typescript", text: `import type { Row } from "./types";
import { read } from "./read";
export interface Score { value: number; }
export type Id<T extends string = string> = \`score:\${T}\`;
export enum State { Ready = "ready" }
export abstract class Store<T> { private rows: T[] = []; get(id: Id): T | undefined { return this.find(id); } protected find(id: Id): T | undefined { return this.rows[0]; } abstract close(): void; }
export function parse(input: string): Row;
export function parse(input: unknown): Row { return read(<string>input) as Row; }
export const top = <T,>(rows: T[]): T => parse(String(rows[0])) satisfies Row as unknown as T;
`, symbols: ["Score", "Id", "State", "Store", "Store.get", "Store.find", "Store.close", "parse", "top"], imports: ["./types", "./read"], exports: ["Score", "Id", "State", "Store", "parse", "top"], calls: ["Store.get->Store.find", "parse->read", "top->parse"] },
  { name: "TSX", language: "tsx", text: `import { Panel } from "./panel";
const label = (s: string): string => s.trim();
export const View = ({ name }: { name: string }) => <Panel title={label(name)}>import("./text.js")</Panel>;
`, symbols: ["label", "View"], imports: ["./panel"], exports: ["View"], calls: ["View->label"] },
];

/** `facts` are operation:table in order. */
export const SQL_CASES = [
  { name: "create and index", text: "CREATE TABLE IF NOT EXISTS scores (id TEXT PRIMARY KEY, note TEXT DEFAULT 'a; DROP TABLE x');\nCREATE UNIQUE INDEX i ON scores(id);\n", facts: ["create:scores", "index:scores"] },
  { name: "comments and quoted names", text: "-- CREATE TABLE ghost (a);\n/* DROP TABLE ghost; */\nCREATE TABLE \"Order Lines\" (a);\nCREATE TABLE main.[second] (a);\n", facts: ["create:order lines", "create:second"] },
  { name: "trigger with a body", text: "CREATE TRIGGER t BEFORE INSERT ON guards WHEN NEW.ok IS NOT 1\nBEGIN SELECT CASE WHEN 1 THEN RAISE(ABORT, 'no') END; DELETE FROM guards; END;\nCREATE TABLE after_it (a);\n", facts: ["trigger:guards", "create:after_it"] },
  { name: "rebuild", text: "CREATE TABLE scores_new (id TEXT, v TEXT);\nINSERT INTO scores_new SELECT id, v FROM scores;\nDROP TABLE scores;\nALTER TABLE scores_new RENAME TO scores;\n", facts: ["create:scores_new", "write:scores_new", "read:scores", "drop:scores", "rename:scores_new"] },
  { name: "columns and data", text: "ALTER TABLE scores ADD COLUMN cohort TEXT NOT NULL DEFAULT 'x';\nUPDATE scores SET cohort = (SELECT name FROM cohorts LIMIT 1);\nDELETE FROM scores WHERE id IN (SELECT id FROM retired);\n", facts: ["alter:scores", "write:scores", "read:cohorts", "write:scores", "read:retired"] },
  { name: "CTE and join", text: "INSERT OR REPLACE INTO totals WITH recent AS (SELECT * FROM events) SELECT r.id FROM recent r JOIN names n ON n.id = r.id;\n", facts: ["write:totals", "read:events", "read:names"] },
  { name: "view", text: "CREATE VIEW live AS SELECT id FROM scores;\n", facts: ["create-view:live"] },
];
