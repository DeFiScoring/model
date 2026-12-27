package engineering_test

import (
	"maps"
	"slices"
	"strings"
	"testing"

	. "github.com/DeFiScoring/model/native/go/internal/engineering"
	"github.com/DeFiScoring/model/native/go/internal/engineering/evaluation"
	"github.com/DeFiScoring/model/native/go/internal/repair"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

type object = map[string]any

var someCommit = strings.Repeat("a", 40)

// parsed gives a value the types of a parsed file.
func parsed(t *testing.T, v any) object {
	t.Helper()
	b, err := wire.Canonical(v)
	if err != nil {
		t.Fatal(err)
	}
	out, err := wire.Parse(b)
	if err != nil {
		t.Fatal(err)
	}
	return out.(object)
}

func with(o object, k string, v any) object {
	o = maps.Clone(o)
	if o[k] = v; v == nil {
		delete(o, k)
	}
	return o
}

func problems(t *testing.T, r any, want ...string) {
	t.Helper()
	got, err := RequestProblems(r)
	if err != nil || !slices.Equal(got, want) {
		t.Errorf("%v %v, want %v", got, err, want)
	}
}

func scope(t *testing.T, r object, want ...string) {
	t.Helper()
	x, err := NewRequest(r)
	if err != nil {
		t.Fatal(err)
	}
	var got []string
	for _, p := range x.ScopeProblems() {
		got = append(got, p.String())
	}
	if !slices.Equal(got, want) {
		t.Errorf("%v, want %v", got, want)
	}
}

func hasCode(t testing.TB, err error, want string) {
	t.Helper()
	if err == nil || wire.CodeOf(err) != want {
		t.Errorf("got %v, want %s", err, want)
	}
}

func TestTwelveFamiliesHaveAFixtureAWrongCandidateAndAHiddenTest(t *testing.T) {
	t.Parallel()
	if len(FamilyIDs) != 12 || !slices.Equal(FamilyIDs, evaluation.Families()) {
		t.Fatal(FamilyIDs, evaluation.Families())
	}
	for _, id := range FamilyIDs {
		if f := evaluation.FixtureOf(id); len(f.Wrong) == 0 || f.Oracle == "" || f.Title == "" {
			t.Error(id)
		}
	}
	ids := map[string]bool{}
	for _, s := range evaluation.Scenarios() {
		ids[s.ID] = true
	}
	if len(ids) != 72 || len(evaluation.Scenarios()) != 72 {
		t.Errorf("%d different scenarios", len(ids))
	}
}

func TestARequestSaysEverythingThatItsFamilyNeeds(t *testing.T) {
	t.Parallel()
	for _, id := range FamilyIDs {
		r, f := parsed(t, evaluation.RequestOf(id, someCommit, nil)), Families[id]
		problems(t, r)
		scope(t, r)
		for k := range f.Inputs {
			problems(t, with(r, "inputs", with(r["inputs"].(object), k, nil)), "input_"+k)
		}
		for _, c := range f.Cases {
			problems(t, with(r, "cases", with(r["cases"].(object), c, " ")), "case_"+c)
		}
		problems(t, with(r, "inputs", with(r["inputs"].(object), "extra", 1.0)), "unknown_input")
	}
	r := parsed(t, evaluation.RequestOf("node_service", someCommit, nil))
	for _, c := range []struct {
		key  string
		v    any
		want string
	}{
		{"base", "main", "base_must_be_a_full_commit"}, {"issue", "7", "issue_required"}, {"targets", []any{"../x.mjs"}, "targets_required"},
		{"write", []any{}, "write_scope_required"}, {"test", nil, "test_required"}, {"approve", true, "unknown_field"},
	} {
		problems(t, with(r, c.key, c.v), c.want)
	}
	problems(t, nil, "not_an_engineering_request")
	_, err := RequestProblems(with(r, "family", "toString"))
	hasCode(t, err, "unsupported_family")
}

func TestEachFamilyWritesOnlyItsOwnKindOfFile(t *testing.T) {
	t.Parallel()
	for _, c := range []struct {
		family string
		write  []any
		want   string
	}{
		{"documentation", []any{"docs/", "src/"}, "outside_family_scope:src/"}, {"dependency_upgrade", []any{"src/", "package.json"}, "outside_family_scope:package.json"},
		{"node_service", []any{"src/other.mjs"}, "target_outside_write_scope:src/server.mjs"},
	} {
		scope(t, evaluation.RequestOf(c.family, someCommit, object{"write": c.write}), c.want)
	}
}

func TestATemplateNamesEverythingAndIsNotValidBeforeItIsFilledIn(t *testing.T) {
	t.Parallel()
	for _, id := range FamilyIDs {
		x, err := NewTemplate(id)
		if err != nil {
			t.Fatal(err)
		}
		r, f := parsed(t, x)["request"].(object), Families[id]
		bad, err := RequestProblems(r)
		if err != nil || !slices.Contains(bad, "issue_required") || !slices.Contains(bad, "base_must_be_a_full_commit") {
			t.Errorf("%s: %v %v", id, bad, err)
		}
		if in := r["inputs"].(object); len(in) != len(f.Inputs) || slices.ContainsFunc(slices.Collect(maps.Keys(f.Inputs)), func(k string) bool { _, has := in[k]; return !has }) {
			t.Errorf("%s: inputs %v", id, in)
		}
		for _, c := range f.Cases {
			name, _ := wire.Canonical(r["cases"].(object)[c])
			if !strings.Contains(r["test"].(object)["content"].(string), string(name)) {
				t.Errorf("%s: the test does not name %s", id, c)
			}
		}
	}
}

func TestAMigrationMayAddButNotRemoveRewriteOrFailOnExistingRows(t *testing.T) {
	t.Parallel()
	for _, ok := range []string{
		"CREATE TABLE a (id INTEGER);", "CREATE UNIQUE INDEX i ON a (b);", "ALTER TABLE a ADD COLUMN b TEXT;", "alter table a add column b text not null default 'DROP';",
		"UPDATE a SET b = 1 WHERE b IS NULL; -- DROP TABLE a", "UPDATE a SET b = coalesce(c, 'x,y') WHERE b IS NULL",
	} {
		if got := UnsafeStatements(ok); len(got) != 0 {
			t.Errorf("%q: %v", ok, got)
		}
	}
	for _, bad := range []string{
		"DROP TABLE a", "ALTER TABLE a DROP COLUMN b", "ALTER TABLE a RENAME TO b", "ALTER TABLE a ADD COLUMN b TEXT NOT NULL", "ALTER TABLE a ADD COLUMN b TEXT NOT NULL DEFAULT NULL", "DELETE FROM a", "UPDATE a SET b = 1",
		"CREATE TABLE b AS SELECT * FROM a", "PRAGMA writable_schema = 1", "/* ok */ DROP /* x */ TABLE a", "CREATE TABLE b (id INTEGER); DROP TABLE a", "CREATE INDEX i ON a (b) WHERE b <> '--'; DELETE FROM a",
		"CREATE INDEX i ON a (b) WHERE b <> '/*'; DELETE FROM a; -- */", "CREATE TABLE c (\"--\" TEXT); DELETE FROM a", "UPDATE a SET b = 'x', c = substr(c, 1, 3) WHERE b IS NULL", "UPDATE a SET c = 1 WHERE b IS NULL", "UPDATE a SET b = 1 WHERE c = 2 OR b IS NULL",
	} {
		if got := UnsafeStatements(bad); len(got) != 1 {
			t.Errorf("%q: %v", bad, got)
		}
	}
}

func finished(t *testing.T, before, after map[string]string) Finished {
	t.Helper()
	tree, changes := repair.Tree{Files: before, Blobs: map[string]string{}, Modes: map[string]string{}}, map[string]*string{}
	for p := range before {
		tree.Blobs[p] = strings.Repeat("b", 40)
	}
	for p, s := range after {
		changes[p] = &s
	}
	patch, err := repair.MakePatch("example/x", someCommit, tree, changes)
	if err != nil {
		t.Fatal(err)
	}
	return Finished{Tree: tree, Patch: patch}
}

func failing(family string, x Finished) []string {
	out := []string{}
	for _, c := range Families[family].Completion(x) {
		if !c.Passed {
			out = append(out, c.ID)
		}
	}
	return out
}

func TestEachCompletionCheckFindsItsProblemInProductCode(t *testing.T) {
	t.Parallel()
	ask := func(family, text, path string) []string {
		return failing(family, finished(t, map[string]string{path: "\n"}, map[string]string{path: text + "\n"}))
	}
	for _, c := range [][3]string{
		{"typescript_javascript", "const a = b as any;", "no_type_escape"}, {"typescript_javascript", "// @ts-expect-error", "no_type_escape"}, {"node_service", "try { a(); } catch (e) { }", "no_swallowed_error"}, {"node_service", "await a().catch(() => null);", "no_swallowed_error"},
		{"cloudflare_worker", "const seen = new Map();", "no_state_between_requests"}, {"queue_job", "export let count = 0;", "no_state_between_requests"}, {"kv_cache", "await kv.put(k, v);", "cache_entries_expire"}, {"financial_calculation", "const x = parseFloat(y);", "no_binary_fractions"},
		{"financial_calculation", "const x = y * 0.1;", "no_binary_fractions"}, {"frontend_regression", "el.innerHTML = text;", "no_raw_html"},
		// The added line starts with "++". The first implementation took it for a file header and did not look at it.
		{"financial_calculation", "++n; const x = y * 0.1;", "no_binary_fractions"},
	} {
		if got := ask(c[0], c[1], "src/a.mjs"); !slices.Equal(got, []string{c[2]}) {
			t.Errorf("%q: %v", c[1], got)
		}
		if got := ask(c[0], c[1], "test/a.test.mjs"); len(got) != 0 {
			t.Errorf("%q in a test: %v", c[1], got)
		}
	}
	for _, c := range [][2]string{{"cloudflare_worker", "  const seen = new Map();"}, {"kv_cache", "await kv.put(k, v, { expirationTtl: 60 });"}, {"node_service", "try { a(); } catch (e) { log(e); }"}, {"financial_calculation", "const x = (y * 5n) / 7n;"}} {
		if got := ask(c[0], c[1], "src/a.mjs"); len(got) != 0 {
			t.Errorf("%q: %v", c[1], got)
		}
	}
	// A line that was there before is not the fault of the patch.
	if got := failing("cloudflare_worker", finished(t, map[string]string{"src/a.mjs": "let n = 0;\n"}, map[string]string{"src/a.mjs": "let n = 0;\nn;\n"})); len(got) != 0 {
		t.Error(got)
	}
	if got := failing("dependency_upgrade", finished(t, map[string]string{"package.json": "{}"}, map[string]string{"package.json": "{ }"})); !slices.Equal(got, []string{"manifest_is_unchanged"}) {
		t.Error(got)
	}
}

func TestANewMigrationHasTheNextNumberAndOldOnesStay(t *testing.T) {
	t.Parallel()
	const add = "ALTER TABLE a ADD COLUMN b TEXT;\n"
	bad := func(after map[string]string) []string {
		return failing("d1_migration", finished(t, map[string]string{"migrations/0001_a.sql": "CREATE TABLE a (id INTEGER);\n"}, after))
	}
	if got := bad(map[string]string{"migrations/0002_b.sql": add}); len(got) != 0 {
		t.Error(got)
	}
	for _, after := range []map[string]string{{"migrations/0003_b.sql": add}, {"migrations/0001_b.sql": add}, {"migrations/0001_a.sql": add}, {"migrations/0002_b.sql": add, "migrations/0003_c.sql": add}, {"src/a.mjs": "1;\n"}} {
		if got := bad(after); !slices.Equal(got, []string{"migration_is_new_and_next"}) {
			t.Errorf("%v: %v", after, got)
		}
	}
}

func TestARangeThatIsNotUnderstoodNeverCountsAsAFit(t *testing.T) {
	t.Parallel()
	for _, c := range []struct {
		version string
		wanted  any
		fit     Fit
	}{
		{"2.0.0", "^1.0.0", FitNo}, {"1.9.0", "^1.2.0", FitYes}, {"1.1.0", "^1.2.0", FitNo}, {"0.3.0", "^0.2.0", FitNo}, {"0.0.4", "^0.0.3", FitNo}, {"1.2.9", "~1.2.3", FitYes}, {"1.3.0", "~1.2.3", FitNo},
		{"2.0.0", "^1.0.0 || ^2.0.0", FitYes}, {"2.0.0", ">=1.5.0", FitYes}, {"2.0.0", "<2", FitNo}, {"2.0.0", "1.x", FitUnknown}, {"2.0.0", "^1.0.0 || latest", FitUnknown}, {"2.0.0-rc.1", "^2.0.0", FitUnknown}, {"2.0.0", nil, FitUnknown}, {"1.0.0", "*", FitYes},
	} {
		if got := Satisfies(c.version, c.wanted); got != c.fit {
			t.Errorf("%s %v: %v", c.version, c.wanted, got)
		}
	}
	files, want := evaluation.FilesOf("dependency_upgrade", map[string]string{"package-lock.json": evaluation.Locked()}), Upgrade{Package: "example-format", From: "1.4.0", To: "2.0.0"}
	if got := Conflicts(files, want); len(got) != 1 || got[0].By != "example-table" || got[0].Range != "^1.0.0" || got[0].Fits == nil || *got[0].Fits {
		t.Errorf("%+v", got)
	}
	if got := Conflicts(files, Upgrade{want.Package, want.From, "1.5.0"}); len(got) != 0 {
		t.Errorf("%+v", got)
	}
	if got := Conflicts(files, Upgrade{want.Package, "1.3.0", want.To}); len(got) == 0 || got[0].Fits == nil || *got[0].Fits {
		t.Errorf("another version is installed: %+v", got)
	}
	if got := Conflicts(nil, want); len(got) == 0 || got[0].Fits != nil {
		t.Errorf("without a lock file nothing is known: %+v", got)
	}
}

func TestWithoutALockFileOnlyAManifestWithNothingElseToRefuseIsAccepted(t *testing.T) {
	t.Parallel()
	ask := func(manifest string) int {
		return len(Conflicts(map[string]string{"package.json": manifest}, Upgrade{"p", "1.0.0", "2.0.0"}))
	}
	if n := ask(`{"dependencies":{"p":"1.0.0"}}`); n != 0 {
		t.Error(n)
	}
	for _, m := range []string{`{"dependencies":{"p":"1.0.0","q":"1.0.0"}}`, `{"dependencies":{"p":"^1.0.0"}}`, `{"dependencies":{"p":"3.0.0"}}`, `{"dependencies":{"p":"1.0.0"},"overrides":{}}`, `{}`} {
		if n := ask(m); n != 1 {
			t.Errorf("%s: %d", m, n)
		}
	}
}

func TestAReferenceMustPointToAFileOfTheRevision(t *testing.T) {
	t.Parallel()
	files := map[string]string{"docs/a.md": "[x](b.md) [y](../src/x.mjs#L1) [web](https://example.invalid/z.md) [here](#top) `src/x.mjs` `src/y.mjs` [z](../../out.md)\n```\n`src/none.mjs`\n```\n[dir](../src/)", "src/x.mjs": ""}
	if got := ReferenceProblems(files, "docs/a.md"); !slices.Equal(got, []Reference{{Line: 1, Target: "b.md"}, {Line: 1, Target: "../../out.md"}, {Line: 1, Target: "src/y.mjs"}}) {
		t.Error(got)
	}
}
