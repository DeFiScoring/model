package engineering

import (
	"context"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/repair"
)

type looking struct {
	before, test, path string
	inputs             map[string]any
}

func look(t *testing.T, family, text string, o looking) []string {
	t.Helper()
	if o.path == "" {
		o.path = "src/a.mjs"
	}
	var test *SourceFile
	if o.test != "" {
		test = &SourceFile{"test/r.test.mjs", o.test}
	}
	tree, patch := patchOf(t, map[string]string{o.path: o.before}, map[string]string{o.path: text})
	out := []string{}
	for _, f := range Inspect(family, o.inputs, patch, tree, test) {
		out = append(out, f.Level+":"+f.ID)
	}
	return out
}

func sees(t *testing.T, family, text string, o looking, want ...string) {
	t.Helper()
	if got := look(t, family, text, o); !slices.Equal(got, want) {
		t.Errorf("%s: %q gives %v, want %v", family, text, got, want)
	}
}

func TestSilenceAfterAnErrorIsRefused(t *testing.T) {
	t.Parallel()
	const bad, ask = "refuse:silent_failure", "question:silent_failure"
	for _, text := range []string{"try { a(); } catch { /* nothing */ }", "function f() {\n  try { return a(); }\n  catch (error) {\n    return null;\n  }\n}", "a().catch(function () {});"} {
		sees(t, "node_service", text, looking{}, bad)
	}
	for _, text := range []string{"a().catch(() => ({}));", "try { a(); } catch (e) { log(e); }", "try { a(); } catch { throw new Error(\"x\"); }", "const s = \"catch {}\";"} {
		sees(t, "node_service", text, looking{})
	}
	sees(t, "node_service", "function f() { try { return a(); } catch { return { status: 503 }; } }", looking{}, ask)
}

func TestAValueThatOutlivesARequestIsFound(t *testing.T) {
	t.Parallel()
	for _, text := range []string{
		"const seen = {};\nexport default { fetch(r) { seen[r.url] = 1; } };", "const seen = [];\nexport const f = (x) => { seen.push(x); };",
		"export const state = { n: 0 };\nexport function f() { state.n += 1; }", "let n = 0;\nexport function f() { n++; }",
	} {
		sees(t, "cloudflare_worker", text, looking{}, "refuse:shared_state")
	}
	for _, text := range []string{"const TABLE = { a: 1 };\nexport const f = (x) => TABLE[x];", "export function f() { const seen = []; seen.push(1); }"} {
		sees(t, "cloudflare_worker", text, looking{})
	}
	sees(t, "typescript_javascript", "let n = 0;\nexport function f() { n++; }", looking{})
}

func TestARequestWithoutATimeLimitIsRefusedInAService(t *testing.T) {
	t.Parallel()
	sees(t, "node_service", "await fetch(url);", looking{}, "refuse:unbounded_call")
	sees(t, "queue_job", "await fetch(url, { method: \"POST\" });", looking{}, "refuse:unbounded_call")
	sees(t, "node_service", "await fetch(url, { signal: AbortSignal.timeout(500) });", looking{})
	sees(t, "node_service", "await fetch(url, options);", looking{}, "question:unbounded_call")
	sees(t, "cloudflare_worker", "await env.ASSETS.fetch(request);", looking{})
}

func TestTheLifetimeOfACacheEntryFitsTheRequest(t *testing.T) {
	t.Parallel()
	for options, want := range map[string][]string{
		"": {"refuse:cache_time"}, ", { expirationTtl: 301 }": {"refuse:cache_time"}, ", { expirationTtl: 30 }": {"refuse:cache_time"}, ", { expirationTtl: 300 }": {},
		", { expirationTtl: ttl }": {"question:cache_time"}, ", { metadata: 1 }": {"question:cache_time"},
	} {
		sees(t, "kv_cache", "await kv.put(k, v"+options+");", looking{inputs: map[string]any{"max_age_seconds": 300.0}}, want...)
	}
}

func TestAnAnswerCopiedFromTheTestIsRefused(t *testing.T) {
	t.Parallel()
	o := looking{test: "test(\"x\", () => { assert.equal(f(21, 9), 3); assert.equal(g(\"usd\"), \"two\"); });"}
	for _, text := range []string{"if (n === 21) return 3;", "if (size > 1 && 21 === n) { return 3; }", "const r = n === 21 ? 3 : 4;", "switch (n) { case 21: return 3; default: return 1; }", "if (c === \"usd\") { answer = \"two\"; }"} {
		sees(t, "ci_failure", "function f(n, size, c) { "+text+" }", o, "refuse:one_case_answer")
	}
	sees(t, "ci_failure", "const NAMES = { usd: \"two\" };", o, "question:one_case_answer")
	sees(t, "ci_failure", "function f(c) { if (c === \"usd\") return g(c); }", o, "question:one_case_answer")
	sees(t, "ci_failure", "function f(n) { if (n === 7) return 3; }", o)
}

func TestAMissingWaitADoubleCastAndALostGuardAreSeen(t *testing.T) {
	t.Parallel()
	sees(t, "node_service", "async function save() {}\nexport function f() {\n  save();\n}", looking{}, "question:not_awaited")
	sees(t, "node_service", "async function save() {}\nexport async function f() {\n  await save();\n}", looking{})
	sees(t, "typescript_javascript", "const a = b as unknown as Thing;", looking{path: "src/a.ts"}, "refuse:type_escape")
	sees(t, "typescript_javascript", "const a: string = \"any\";", looking{path: "src/a.ts"})
	sees(t, "typescript_javascript", "function f(x) {\n  return x;\n}", looking{before: "function f(x) {\n  if (!x) throw new Error();\n  return x;\n}"}, "question:guard_removed")
	sees(t, "typescript_javascript", "function (", looking{}, "refuse:syntax")
	// Old code is not the fault of the patch.
	sees(t, "node_service", "try { a(); } catch {}\nb();\n", looking{before: "try { a(); } catch {}\n"})
}

func TestAConversionToABinaryNumberIsAQuestionInFinancialCode(t *testing.T) {
	t.Parallel()
	for _, text := range []string{"export const a = (x) => Number(x);\n", "export const a = (x) => new Number(x);\n"} {
		sees(t, "financial_calculation", text, looking{}, "question:to_binary")
	}
	sees(t, "node_service", "export const a = (x) => Number(x);\n", looking{})
	sees(t, "financial_calculation", "export const a = (x) => Number.isInteger(x);\n", looking{})
}

func migrated(t *testing.T, old, sql string, want ...string) {
	t.Helper()
	tree, patch := patchOf(t, map[string]string{"migrations/0001_a.sql": old}, map[string]string{"migrations/0002_b.sql": sql})
	r := MigrationOnRows(t.Context(), tree, patch, RowsTimeout)
	got := []string{r.Status}
	for _, f := range r.Findings {
		got = append(got, f.Level)
	}
	if !slices.Equal(got, want) {
		t.Errorf("%q gives %v, want %v", sql, got, want)
	}
}

func TestAMigrationRunsOnTablesWithRows(t *testing.T) {
	t.Parallel()
	const table = "CREATE TABLE a (id INTEGER PRIMARY KEY, name TEXT NOT NULL, note TEXT);"
	migrated(t, table, "ALTER TABLE a ADD COLUMN unit TEXT NOT NULL DEFAULT 'x';", "passed")
	migrated(t, table, "CREATE UNIQUE INDEX one_note ON a (coalesce(note, ''));\nCREATE UNIQUE INDEX one ON a ((1));", "failed", "refuse")
	migrated(t, table, "UPDATE a SET note = 'z' WHERE note IS NULL;", "passed", "question")
	migrated(t, table, "ALTER TABLE b ADD COLUMN x TEXT;", "failed", "refuse")
	migrated(t, table, "DROP TABLE a;", "failed", "refuse")
	migrated(t, table, "ATTACH 'b' AS b;", "not_run", "question")
	migrated(t, "CREATE TABLE a (kind TEXT NOT NULL CHECK (kind IN ('p', 'q')));", "ALTER TABLE a ADD COLUMN x TEXT;", "passed", "question")
	migrated(t, table, "UPDATE a SET note = (WITH RECURSIVE r(n) AS (SELECT 1 UNION ALL SELECT n + 1 FROM r) SELECT max(n) FROM r) WHERE id = 1;", "not_run", "question")
}

func TestOldCodeThatCanNoLongerWriteIsFound(t *testing.T) {
	t.Parallel()
	const table = "CREATE TABLE a (id INTEGER PRIMARY KEY, name TEXT NOT NULL);"
	migrated(t, table, "ALTER TABLE a ADD COLUMN b TEXT;\nCREATE UNIQUE INDEX u ON a (coalesce(b, 'none')) WHERE id > 3;", "failed", "refuse")
	migrated(t, table, "CREATE UNIQUE INDEX u ON a (length(name) > 0) WHERE id >= 3;", "failed", "refuse")
	tree, patch := patchOf(t, map[string]string{"migrations/0001_a.sql": table}, map[string]string{"migrations/0002_b.sql": "ALTER TABLE a ADD COLUMN b TEXT;\nCREATE UNIQUE INDEX u ON a (coalesce(b, 'none')) WHERE id > 99;"})
	if r := MigrationOnRows(t.Context(), tree, patch, RowsTimeout); r.Status != RowsPassed {
		t.Error(show(r))
	}
}

// Words that hide in a quoted name or behind another spelling do not get past the hook of the database.
func TestAMigrationCannotLeaveItsDatabase(t *testing.T) {
	t.Parallel()
	const table = "CREATE TABLE a (id INTEGER PRIMARY KEY, name TEXT NOT NULL);"
	for _, sql := range []string{"ATTACH DATABASE 'x' AS y;", "SELECT load_extension('x');", "PRAGMA writable_schema = 1;", "VACUUM INTO 'x';", "DETACH main;"} {
		tree, patch := patchOf(t, map[string]string{"migrations/0001_a.sql": table}, map[string]string{"migrations/0002_b.sql": sql})
		if r := MigrationOnRows(t.Context(), tree, patch, RowsTimeout); r.Status == RowsPassed {
			t.Errorf("%s passed", sql)
		}
	}
}

func TestARebuiltTablePassesOnlyWhenEverythingSurvives(t *testing.T) {
	t.Parallel()
	tables := map[string]string{
		"migrations/0001_t.sql": "CREATE TABLE a (id INTEGER PRIMARY KEY, name TEXT NOT NULL, state TEXT NOT NULL CHECK (state IN ('new', 'old')));",
		"migrations/0002_t.sql": "CREATE TABLE b (id INTEGER PRIMARY KEY, a_id INTEGER NOT NULL REFERENCES a (id) ON DELETE CASCADE);",
	}
	run := func(sql string) (status string, keeps bool, text string) {
		tree, patch := patchOf(t, tables, map[string]string{"migrations/0003_n.sql": sql})
		rows := MigrationOnRows(t.Context(), tree, patch, RowsTimeout)
		for _, c := range Families["d1_migration"].Completion(Finished{tree, patch, &rows}) {
			if c.ID == "migration_keeps_data" {
				keeps = c.Passed
			}
		}
		if len(rows.Findings) > 0 {
			text = rows.Findings[0].Text
		}
		return rows.Status, keeps, text
	}
	copyOf := func(state, ids string) string {
		return "CREATE TABLE n (id INTEGER PRIMARY KEY, name TEXT NOT NULL, state TEXT NOT NULL" + state + "); INSERT INTO n (" + ids + "name, state) SELECT " + ids + "name, state FROM a;"
	}
	const (
		rule = " CHECK (state IN ('new', 'old', 'gone'))"
		away = "CREATE TABLE m (id INTEGER PRIMARY KEY, a_id INTEGER NOT NULL); INSERT INTO m SELECT * FROM b; DROP TABLE b;"
		back = "ALTER TABLE n RENAME TO a; CREATE TABLE b (id INTEGER PRIMARY KEY, a_id INTEGER NOT NULL REFERENCES a (id) ON DELETE CASCADE); INSERT INTO b SELECT * FROM m; DROP TABLE m;"
	)
	for _, c := range []struct {
		sql, status, keeps string // "" for status or keeps is any
		text               string // a pattern, or "" for no finding
	}{
		{copyOf(rule, "id, ") + " " + away + " DROP TABLE a; " + back, "passed", "true", ""},
		{"ALTER TABLE a ADD COLUMN size TEXT; UPDATE a SET size = name;", "passed", "true", ""},
		{copyOf(rule, "id, ") + " DROP TABLE a; ALTER TABLE n RENAME TO a;", "", "", "lost|gone"},
		{copyOf("", "id, ") + " " + away + " DROP TABLE a; " + back, "", "", "accepts values for `state`"},
		{copyOf(rule, "") + " " + away + " DROP TABLE a; " + back, "", "false", "."},
		{"UPDATE a SET name = lower(name);", "failed", "false", "."},
		{"ATTACH 'x' AS y; DROP TABLE a;", "not_run", "false", "."},
	} {
		status, keeps, text := run(c.sql)
		if c.status != "" && status != c.status || c.keeps != "" && strconv.FormatBool(keeps) != c.keeps || c.text == "" && text != "" || c.text != "" && !regexp.MustCompile(c.text).MatchString(text) {
			t.Errorf("%q gives %s %t %q", c.sql, status, keeps, text)
		}
	}
	if _, _, text := run("ALTER TABLE a ADD COLUMN size TEXT;"); !strings.Contains(text, "no value in the new column") {
		t.Errorf("an empty new column is not named: %q", text)
	}
}

func TestAPartOfTheChangeThatNoTestNoticesIsNamed(t *testing.T) {
	t.Parallel()
	const test = "import test from \"node:test\";\nimport assert from \"node:assert/strict\";\nimport { f } from \"../src/a.mjs\";\ntest(\"doubles\", () => assert.equal(f(2), 4));\n"
	f, g := "export function f(x) {\n  return x;\n}\n", "export function g(x) {\n  return x;\n}\n"
	tree, patch := patchOf(t, map[string]string{"src/a.mjs": f + "\n" + g, "test/a.test.mjs": test}, map[string]string{"src/a.mjs": strings.Replace(f, "return x", "return x * 2", 1) + "\n" + strings.Replace(g, "return x", "return x + 1", 1)})
	found, left, err := Unnoticed(t.Context(), runtimeOf(t), Change{"example/a", tree, patch, []string{"test/a.test.mjs"}})
	if err != nil || left != 0 || !slices.Equal(found, []Part{{"src/a.mjs", 6}}) {
		t.Errorf("%v %d %v", found, left, err)
	}
}

// scripted gives planned results and runs nothing.
type scripted struct {
	repair.Toolchain
	states chan repair.State
}

func (s scripted) RunTestFile(context.Context, string, string) repair.Run {
	return repair.Run{State: <-s.states}
}

func TestAResultThatChangesBetweenRunsIsNotStable(t *testing.T) {
	t.Parallel()
	ask := func(states ...repair.State) bool {
		c := make(chan repair.State, len(states))
		for _, s := range states {
			c <- s
		}
		ok, err := Stable(t.Context(), scripted{states: c}, "example/a", map[string]string{}, "x")
		if err != nil {
			t.Fatal(err)
		}
		return ok
	}
	if ask(repair.Passed, repair.Failed, repair.Passed) {
		t.Error("a changing result is stable")
	}
	if !ask(repair.Passed, repair.Passed, repair.Passed) {
		t.Error("an equal result is not stable")
	}
}

func TestASystemErrorAndAnErrorMadeByATestAreToldApart(t *testing.T) {
	t.Parallel()
	kind := func(e repair.TestError) string {
		name, message := "Error", "m"
		e.Name, e.Message = &name, &message
		run := repair.Run{File: testAt, State: repair.Failed, Tests: []repair.Test{{Name: "t", State: repair.Failed, Error: &e}}}
		return repair.Classify([]repair.Run{run, run, run}, nil).Kind
	}
	p := func(s string) *string { return &s }
	for want, e := range map[string]repair.TestError{
		"environment":     {Code: p("ECONNREFUSED"), Stack: p("Error: m\n    at TCPConnectWrap.afterConnect [as oncomplete] (node:net:1:2)")},
		"code":            {Code: p("ECONNREFUSED"), Stack: p("Error: m\n    at load (test/support/s.mjs:3:4)\n    at read (src/x.mjs:1:2)")},
		"test_or_fixture": {Code: p("X"), Stack: p("Error: m\n    at Object.<anonymous> (test/x.test.mjs:3:4)")},
	} {
		if got := kind(e); got != want {
			t.Errorf("%s, want %s", got, want)
		}
	}
	if got := kind(repair.TestError{Code: p("ERR_TEST_FAILURE"), Kind: p("testTimeoutFailure")}); got != "code" {
		t.Error(got)
	}
}
