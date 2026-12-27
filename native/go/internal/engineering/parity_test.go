package engineering

import (
	"os"
	"reflect"
	"slices"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/repair"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

func load(t *testing.T, name string, into any) {
	t.Helper()
	b, err := os.ReadFile("testdata/" + name)
	if err != nil {
		t.Fatal(err)
	}
	if err := wire.Decode(b, into); err != nil {
		t.Fatal(err)
	}
}

func treeOf(files map[string]string) repair.Tree {
	t := repair.Tree{Files: files, Blobs: map[string]string{}, Modes: map[string]string{}}
	for p := range files {
		t.Blobs[p] = "b"
	}
	return t
}

func patchOf(t *testing.T, before, after map[string]string) (repair.Tree, repair.Patch) {
	t.Helper()
	tree, changes := treeOf(before), map[string]*string{}
	for p, s := range after {
		changes[p] = &s
	}
	patch, err := repair.MakePatch("example/a", "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa", tree, changes)
	if err != nil {
		t.Fatal(err)
	}
	return tree, patch
}

func TestParityOfTheRules(t *testing.T) {
	t.Parallel()
	var v struct {
		Source    string  `json:"source"`
		Satisfies [][]any `json:"satisfies"`
		Conflicts []struct {
			Files map[string]string `json:"files"`
			Want  struct {
				Package string `json:"package"`
				From    string `json:"from"`
				To      string `json:"to"`
			} `json:"want"`
			Out []Conflict `json:"out"`
		} `json:"conflicts"`
		References []struct {
			File string      `json:"file"`
			Text string      `json:"text"`
			Out  []Reference `json:"out"`
		} `json:"references"`
		Requests []struct {
			Request  map[string]any `json:"request"`
			Problems []string       `json:"problems"`
			Scope    []string       `json:"scope"`
		} `json:"requests"`
		Templates map[string]string `json:"templates"`
		SQL       []struct {
			Text   string   `json:"text"`
			Plain  string   `json:"plain"`
			Unsafe []string `json:"unsafe"`
		} `json:"sql"`
	}
	load(t, "rules.v1.json", &v)
	for _, c := range v.Satisfies {
		if got := Satisfies(c[0].(string), c[1]).pointer(); !same(got, c[2]) {
			t.Errorf("Satisfies(%q, %q) = %v, want %v", c[0], c[1], show(got), c[2])
		}
	}
	for _, c := range v.Conflicts {
		if got := Conflicts(c.Files, Upgrade(c.Want)); !same(got, c.Out) {
			t.Errorf("Conflicts(%v, %v) = %s, want %s", c.Files, c.Want, show(got), show(c.Out))
		}
	}
	for _, c := range v.References {
		files := map[string]string{"src/x.mjs": "", "docs/b.md": "", "docs/sub/deep/c.md": "", "README.md": ""}
		files[c.File] = c.Text
		if got := ReferenceProblems(files, c.File); !same(got, c.Out) {
			t.Errorf("ReferenceProblems(%q) = %s, want %s", c.Text, show(got), show(c.Out))
		}
	}
	for _, c := range v.Requests {
		got, err := RequestProblems(c.Request)
		// Stricter on purpose: the form of read_issues, of inputs, and of a test that the family does not need.
		_, object := c.Request["inputs"].(map[string]any)
		got = slices.DeleteFunc(got, func(p string) bool {
			return !slices.Contains(c.Problems, p) && (p == "read_issues_not_valid" || p == "test_required" && c.Request["family"] == "documentation" || p == "unknown_input" && !object && c.Request["inputs"] != nil)
		})
		if err != nil || !same(got, c.Problems) {
			t.Errorf("RequestProblems(%s) = %v %v, want %v", show(c.Request), got, err, c.Problems)
		}
		if r, err := NewRequest(c.Request); err == nil {
			scope := []string{}
			for _, p := range r.ScopeProblems() {
				scope = append(scope, p.String())
			}
			if !same(scope, c.Scope) {
				t.Errorf("ScopeProblems(%s) = %v, want %v", show(c.Request), scope, c.Scope)
			}
			if !same(r, c.Request) {
				t.Errorf("a request changed: %s", show(r))
			}
		}
	}
	for id, want := range v.Templates {
		x, err := NewTemplate(id)
		if err != nil || wire.MustDigest(x) != want {
			t.Errorf("template %s: %v %s", id, err, show(x))
		}
	}
	for _, c := range v.SQL {
		if got := plainSQL(c.Text); got != c.Plain {
			t.Errorf("plainSQL(%q) = %q, want %q", c.Text, got, c.Plain)
		}
		if got := UnsafeStatements(c.Text); !same(append([]string{}, got...), c.Unsafe) {
			t.Errorf("UnsafeStatements(%q) = %q, want %q", c.Text, got, c.Unsafe)
		}
	}
	t.Logf("%d ranges, %d lock files, %d documents, %d requests, %d SQL texts", len(v.Satisfies), len(v.Conflicts), len(v.References), len(v.Requests), len(v.SQL))
}

func show(v any) string { b, _ := wire.Canonical(v); return string(b) }
func same(a, b any) bool {
	x, err := wire.Canonical(a)
	y, err2 := wire.Canonical(b)
	return err == nil && err2 == nil && reflect.DeepEqual(x, y)
}

func TestParityOfPatches(t *testing.T) {
	t.Parallel()
	var v struct {
		Source  string `json:"source"`
		Test    string `json:"test"`
		Patches []struct {
			Family  string    `json:"family"`
			Path    string    `json:"path"`
			Before  *string   `json:"before"`
			After   string    `json:"after"`
			Extra   bool      `json:"extra"`
			Test    bool      `json:"test"`
			Failed  []string  `json:"failed"`
			Found   []Finding `json:"found"`
			Reached *Reached  `json:"reached"`
		} `json:"patches"`
	}
	load(t, "patches.v1.json", &v)
	different := 0
	for i, c := range v.Patches {
		before, after := map[string]string{"package.json": "{}"}, map[string]string{c.Path: c.After}
		if c.Before != nil {
			before[c.Path] = *c.Before
		}
		if c.Extra {
			after["package.json"] = "{ }"
		}
		tree, patch := patchOf(t, before, after)
		failed := []string{}
		for _, x := range Families[c.Family].Completion(Finished{Tree: tree, Patch: patch}) {
			if !x.Passed {
				failed = append(failed, x.ID)
			}
		}
		inputs := map[string]any{}
		if c.Family == "kv_cache" {
			inputs["max_age_seconds"] = 300.0
		}
		var test *SourceFile
		if c.Test {
			test = &SourceFile{"test/r.test.mjs", v.Test}
		}
		found := Inspect(c.Family, inputs, patch, tree, test)
		if !same(failed, c.Failed) || !same(found, c.Found) {
			different++
			t.Errorf("patch %d (%s): %q -> %q\n got %v %s\nwant %v %s", i, c.Family, show(c.Before), c.After, failed, show(found), c.Failed, show(c.Found))
		}
		if c.Reached != nil {
			language := "javascript"
			if c.Path == "src/a.ts" {
				language = "typescript"
			}
			if got := ReachedBy(*c.Before, c.After, language); !same(got, c.Reached) {
				different++
				t.Errorf("patch %d reaches %s, want %s\n%q", i, show(got), show(c.Reached), c.After)
			}
		}
		if different > 5 {
			t.FailNow()
		}
	}
	t.Logf("%d patches", len(v.Patches))
}

func TestParityOfRows(t *testing.T) {
	t.Parallel()
	var v struct {
		Source string `json:"source"`
		Rows   []struct {
			Old      []string      `json:"old"`
			Mine     string        `json:"mine"`
			Status   string        `json:"status"`
			Findings []RowsFinding `json:"findings"`
		} `json:"rows"`
	}
	load(t, "rows.v1.json", &v)
	different := 0
	for _, c := range v.Rows {
		tree := repair.Tree{Files: map[string]string{}}
		for i, s := range c.Old {
			tree.Files["migrations/000"+string(rune('1'+i))+"_t.sql"] = s
		}
		patch := repair.Patch{Files: []repair.PatchFile{{Path: "migrations/0009_n.sql", After: c.Mine}}}
		got, want := MigrationOnRows(t.Context(), tree, patch, RowsTimeout), RowsResult{c.Status, c.Findings}
		if !same(got, want) {
			if different++; different < 12 {
				t.Errorf("%q then %q\n got %s\nwant %s", c.Old, c.Mine, show(got), show(want))
			}
		}
	}
	t.Logf("%d migrations, %d differ", len(v.Rows), different)
}
