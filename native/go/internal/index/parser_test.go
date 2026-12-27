package index

import (
	"slices"
	"testing"
)

// These are synthetic sources with facts that a person wrote down first. No parser produced any expectation here.
// symbols are module-level names and class members. calls are caller -> callee inside the module.
var jsCases = []struct {
	name, language, text             string
	symbols, imports, exports, calls []string
}{
	{"declarations", "javascript", `import def, { a as b, c } from "./dep.js";
import * as ns from "./ns.js";
import "./side.js";
export function run(x) { return b(x) + helper(x); }
const helper = (x) => ns.make(x);
export const [first, { second }] = pair();
function pair() { return [1, { second: 2 }]; }
export default class Engine { static of() { return new Engine(); } go() { return this.stop(); } stop() {} #hidden() {} }
export { helper as assist };
`, []string{"run", "helper", "first", "second", "pair", "Engine", "Engine.of", "Engine.go", "Engine.stop", "Engine.#hidden"}, []string{"./dep.js", "./ns.js", "./side.js"}, []string{"run", "first", "second", "default", "assist"},
		[]string{"run->b", "run->helper", "helper->ns.make", "first->pair", "Engine.of->Engine", "Engine.go->Engine.stop"}},
	{"text that looks like code", "javascript", "// import x from \"./comment.js\"; function ghost() {}\n/* export const ghost2 = 1; */\nconst re = /import\\(\"\\.\\/regex\\.js\"\\)[/]function/g;\nconst half = (n) => n / 2 / 1;\nconst text = \"export function ghost3() {}\";\nconst tpl = `import(\"./tpl.js\") ${half(`${half(1)}`)} function ghost4() {}`;\nexport const real = () => import(\"./real.js\");\n",
		[]string{"re", "half", "text", "tpl", "real"}, []string{"./real.js"}, []string{"real"}, []string{"tpl->half"}},
	{"shadowing and nesting", "javascript", `import { load } from "./load.js";
function outer(load) { return load(); }
function inner() { const outer = () => 1; return outer(); }
export const use = async () => { await load(); return inner(); };
`, []string{"outer", "inner", "use"}, []string{"./load.js"}, []string{"use"}, []string{"use->load", "use->inner"}},
	{"browser script", "javascript", `(function (root) {
  "use strict";
  function draw() { return size(); }
  function size() { return 1; }
  root.draw = draw;
})(this);
`, []string{"draw", "size"}, nil, nil, []string{"draw->size"}},
	{"CommonJS", "javascript", `const { join } = require("./path.cjs");
function build() { return join("a", "b"); }
module.exports = { build, version: "1" };
`, []string{"build"}, []string{"./path.cjs"}, []string{"default", "build", "version"}, []string{"build->join"}},
	{"re-exports", "javascript", `export * from "./all.js";
export * as group from "./group.js";
export { one, two as deux } from "./some.js";
`, nil, []string{"./all.js", "./group.js", "./some.js"}, []string{"*", "group", "one", "deux"}, nil},
	{"TypeScript", "typescript", "import type { Row } from \"./types\";\nimport { read } from \"./read\";\nexport interface Score { value: number; }\nexport type Id<T extends string = string> = `score:${T}`;\nexport enum State { Ready = \"ready\" }\n" +
		"export abstract class Store<T> { private rows: T[] = []; get(id: Id): T | undefined { return this.find(id); } protected find(id: Id): T | undefined { return this.rows[0]; } abstract close(): void; }\n" +
		"export function parse(input: string): Row;\nexport function parse(input: unknown): Row { return read(<string>input) as Row; }\nexport const top = <T,>(rows: T[]): T => parse(String(rows[0])) satisfies Row as unknown as T;\n",
		[]string{"Score", "Id", "State", "Store", "Store.get", "Store.find", "Store.close", "parse", "top"}, []string{"./types", "./read"}, []string{"Score", "Id", "State", "Store", "parse", "top"}, []string{"Store.get->Store.find", "parse->read", "top->parse"}},
	{"TSX", "tsx", `import { Panel } from "./panel";
const label = (s: string): string => s.trim();
export const View = ({ name }: { name: string }) => <Panel title={label(name)}>import("./text.js")</Panel>;
`, []string{"label", "View"}, []string{"./panel"}, []string{"View"}, []string{"View->label"}},
}

// facts are operation:table in order.
var sqlCases = []struct {
	name, text string
	facts      []string
}{
	{"create and index", "CREATE TABLE IF NOT EXISTS scores (id TEXT PRIMARY KEY, note TEXT DEFAULT 'a; DROP TABLE x');\nCREATE UNIQUE INDEX i ON scores(id);\n", []string{"create:scores", "index:scores"}},
	{"comments and quoted names", "-- CREATE TABLE ghost (a);\n/* DROP TABLE ghost; */\nCREATE TABLE \"Order Lines\" (a);\nCREATE TABLE main.[second] (a);\n", []string{"create:order lines", "create:second"}},
	{"trigger with a body", "CREATE TRIGGER t BEFORE INSERT ON guards WHEN NEW.ok IS NOT 1\nBEGIN SELECT CASE WHEN 1 THEN RAISE(ABORT, 'no') END; DELETE FROM guards; END;\nCREATE TABLE after_it (a);\n", []string{"trigger:guards", "create:after_it"}},
	{"rebuild", "CREATE TABLE scores_new (id TEXT, v TEXT);\nINSERT INTO scores_new SELECT id, v FROM scores;\nDROP TABLE scores;\nALTER TABLE scores_new RENAME TO scores;\n", []string{"create:scores_new", "write:scores_new", "read:scores", "drop:scores", "rename:scores_new"}},
	{"columns and data", "ALTER TABLE scores ADD COLUMN cohort TEXT NOT NULL DEFAULT 'x';\nUPDATE scores SET cohort = (SELECT name FROM cohorts LIMIT 1);\nDELETE FROM scores WHERE id IN (SELECT id FROM retired);\n", []string{"alter:scores", "write:scores", "read:cohorts", "write:scores", "read:retired"}},
	{"CTE and join", "INSERT OR REPLACE INTO totals WITH recent AS (SELECT * FROM events) SELECT r.id FROM recent r JOIN names n ON n.id = r.id;\n", []string{"write:totals", "read:events", "read:names"}},
	{"view", "CREATE VIEW live AS SELECT id FROM scores;\n", []string{"create-view:live"}},
}

func distinct(list []string) []string {
	out := append([]string{}, list...)
	slices.Sort(out)
	return slices.Compact(out)
}

func TestParserCases(t *testing.T) {
	t.Parallel()
	for _, c := range jsCases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			f := ExtractFacts("a."+map[string]string{"javascript": "js", "typescript": "ts", "tsx": "tsx"}[c.language], c.language, []byte(c.text))
			var symbols, imports, exports, calls []string
			for _, s := range f.Symbols {
				symbols = append(symbols, s.Name)
			}
			for _, i := range f.Imports {
				imports = append(imports, Text(i.Specifier))
			}
			for _, x := range f.Exports {
				exports = append(exports, x.Name)
			}
			for _, x := range f.Calls {
				if x.Status == "known" {
					to := x.Callee[0]
					if len(x.Callee) > 1 {
						to += "." + x.Callee[1]
					}
					calls = append(calls, Text(x.From)+"->"+to)
				}
			}
			if len(f.Errors) != 0 {
				t.Error(f.Errors)
			}
			same2(t, "symbols", distinct(symbols), distinct(c.symbols))
			same2(t, "imports", distinct(imports), distinct(c.imports))
			same2(t, "exports", distinct(exports), distinct(c.exports))
			same2(t, "calls", distinct(calls), distinct(c.calls))
		})
	}
}

func TestSQLCases(t *testing.T) {
	t.Parallel()
	for _, c := range sqlCases {
		t.Run(c.name, func(t *testing.T) {
			t.Parallel()
			got := []string{}
			for _, x := range ExtractFacts("migrations/0001.sql", "sql", []byte(c.text)).Schema {
				got = append(got, x.Op+":"+Text(x.Table))
			}
			same2(t, "facts", got, c.facts)
		})
	}
}

func TestDamagedSourceIsRecorded(t *testing.T) {
	t.Parallel()
	if len(ExtractFacts("a.js", "javascript", []byte("export function ok() {}\nfunction (((\n")).Errors) == 0 {
		t.Error("no error")
	}
	same2(t, "encoding", ExtractFacts("a.js", "javascript", []byte{0xff, 0xfe, 0x41}).Unreadable, "not-utf8")
	s := ExtractFacts("migrations/a.sql", "sql", []byte("CREATE TABLE")).Schema
	if len(s) != 1 || s[0].Op != "unreadable" || s[0].Table != nil {
		t.Error(s)
	}
}

func TestQueryTables(t *testing.T) {
	t.Parallel()
	for _, prose := range []string{"Select one of these from the list", "update your settings"} {
		if queryTables(prose) != nil {
			t.Error(prose)
		}
	}
	if q := queryTables("SELECT * FROM \uFFFC WHERE a = 1"); q == nil || len(q.Tables) != 0 || !q.ComputedTable {
		t.Error(q)
	}
	same2(t, "engine tables", queryTables("SELECT name FROM sqlite_master, json_each(?)").Tables, []TableUse{})
	same2(t, "row values", queryTables("UPDATE a SET x = 1 WHERE EXISTS (SELECT 1 FROM b, c AS d WHERE 1)").Tables, []TableUse{{"write", "a"}, {"read", "b"}, {"read", "c"}})
}
