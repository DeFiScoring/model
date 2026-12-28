package index

import (
	"fmt"
	"maps"
	"regexp"
	"slices"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

var owned = &wire.Ownership{Schema: "dsi.ownership.v1"}

func init() {
	for prefix, issue := range map[string]int{"src/": 9, "src/store.js": 4, "test/": 7} {
		owned.Paths = append(owned.Paths, struct {
			Prefix string `json:"prefix"`
			Issue  int    `json:"issue"`
		}{prefix, issue})
	}
}

func mapOf(t *testing.T, x *Index, o MapOptions) *ArchitectureMap {
	t.Helper()
	m, err := Map(x, o)
	if err != nil {
		t.Fatal(err)
	}
	return m
}

func (m *ArchitectureMap) area(t *testing.T, name string) *Area {
	t.Helper()
	for i := range m.Areas {
		if m.Areas[i].Name == name {
			return &m.Areas[i]
		}
	}
	t.Fatal("no area", name)
	return nil
}

func (a *Area) on(name string) *Dependency {
	for i := range a.Dependencies {
		if a.Dependencies[i].Area == name {
			return &a.Dependencies[i]
		}
	}
	return nil
}

func TestMapOfAreas(t *testing.T) {
	t.Parallel()
	x := indexOf(t, with(base, tree{
		".github/workflows/ci.yml": "jobs:\n  a:\n    steps:\n      - run: node src/lazy.js\n",
		"src/deep/er/x.js":         "import { run } from \"../../plugin.js\";\nrun(1);\n", "lonely/a.js": "export const a = 1;\n", "lonely/.env": "X=synthetic\n",
	}))
	m := mapOf(t, x, MapOptions{Depth: 2, Examples: 2, Owners: owned})
	names := []string{}
	for _, a := range m.Areas {
		names = append(names, a.Name)
	}
	same2(t, "areas", names, []string{".", ".github/workflows", "assets", "docs/adr", "lonely", "migrations", "src", "src/deep", "test"})
	src := m.area(t, "src")
	same2(t, "files", []int{src.Files, src.Roles["source"], src.TestedFiles, src.Unowned}, []int{5, 5, 1, 0})
	same2(t, "owners", src.Owners, []int{4, 9})
	same2(t, "reads", src.Reads, []TableName{{"migrations", "scores"}, {"migrations", "old_scores"}})
	same2(t, "defines", len(m.area(t, "migrations").Defines), 2)
	for _, want := range []EntryPoint{{"route", "GET /api/v1/scores/{}", "src/handler.js", "handleScore"}, {"job", ".github/workflows/ci.yml", "src/lazy.js", ""}} {
		if !slices.Contains(src.EntryPoints, want) {
			t.Error("no entry point", want, src.EntryPoints)
		}
	}
	if !slices.Contains(m.area(t, "test").EntryPoints, EntryPoint{"command", "package.json", "test/run.mjs", ""}) {
		t.Error(m.area(t, "test").EntryPoints)
	}
	d := m.area(t, "src/deep").on("src")
	if d == nil || !d.Code || d.Edges != d.Types["imports"]+d.Types["calls"] || d.Types["calls"] != 1 || d.MinConfidence != 0.95 || len(d.Examples) != 2 || d.Examples[0].Confidence != 1 {
		t.Error(d)
	}
	// The browser reaches the handler through the route, with the confidence of the weaker end.
	d = m.area(t, "assets").on("src")
	if d == nil || d.Code || d.Types["references-route"] == 0 || d.MinConfidence != 0.9 {
		t.Error(d)
	}
	if src.on("test") != nil {
		t.Error("a test turns the dependency around")
	}
	if src.DependenciesComplete || src.Gaps.Unresolved["imports:computed-specifier"] != 1 {
		t.Error("a gap is not stated", src.Gaps)
	}
	lonely := m.area(t, "lonely")
	if len(lonely.Dependencies) != 0 || lonely.DependenciesComplete || lonely.Gaps.Excluded["secret-file"] != 1 {
		t.Error("no dependency although a file is excluded", lonely)
	}
	if a := m.area(t, "migrations"); !a.DependenciesComplete {
		t.Error("a gap that is none", a.Gaps)
	}
	if !slices.Contains(m.WithoutTests, "lonely") || slices.Contains(m.WithoutTests, "src") || slices.Contains(m.WithoutTests, "docs/adr") {
		t.Error(m.WithoutTests)
	}
	same2(t, "gaps", m.Gaps, []string{"files_without_owner", "unresolved_references", "excluded_files"})
	same2(t, "commit", m.Commit, x.Commit)

	m = mapOf(t, x, MapOptions{ByOwner: true, Owners: owned})
	same2(t, "store", m.area(t, "#4").Files, 1)
	if m.area(t, "#9").on("#4") == nil || m.area(t, "unowned").Files == 0 {
		t.Error("areas of owners")
	}
	for code, o := range map[string]MapOptions{"ownership_missing": {ByOwner: true}, "bad_depth": {}, "bad_limit": {Depth: 1, Examples: -1}} {
		_, err := Map(x, o)
		refused(t, err, code)
	}
}

func TestMapFindsCycles(t *testing.T) {
	t.Parallel()
	x := indexOf(t, tree{
		"a/1.js": "import \"../b/1.js\";\n", "b/1.js": "import \"../c/1.js\";\nimport \"./2.js\";\n", "b/2.js": "import \"../a/1.js\";\n", "c/1.js": "import \"../b/2.js\";\n",
		// The areas d and e form a circle, but no files do.
		"d/1.js": "import \"../e/1.js\";\n", "e/1.js": "export const e = 1;\n", "e/2.js": "import \"../d/2.js\";\n", "d/2.js": "import \"../a/1.js\";\n",
		// A document names code and code names the document. This is no circle of code.
		"f/1.js": "import \"../e/1.js\";\n", "f/README.md": "See `d/1.js`.\n",
	})
	m := mapOf(t, x, DefaultMap)
	same2(t, "areas", m.AreaCycles, []Cycle{{Members: []string{"a", "b", "c"}, Example: []string{"a", "b", "a"}}, {Members: []string{"d", "e"}, Example: []string{"d", "e", "d"}}})
	same2(t, "files", m.FileCycles, []Cycle{{Members: []string{"a/1.js", "b/1.js", "b/2.js", "c/1.js"}, Example: []string{"a/1.js", "b/1.js", "b/2.js", "a/1.js"}}})
}

func TestMapIsDeterministicAndBound(t *testing.T) {
	t.Parallel()
	r := newRepo(t)
	rev := r.commit(base)
	x := r.build(rev).Index
	want := mapOf(t, x, DefaultMap)
	for _, workers := range []int{1, 5} {
		b, err := Build(t.Context(), r.repo, Options{Name: name, Rev: rev, Workers: workers})
		if err != nil {
			t.Fatal(err)
		}
		same2(t, "digest", mapOf(t, b.Index, DefaultMap).Digest, want.Digest)
	}
	if len(want.Digest) != 64 || mapOf(t, r.build(r.commit(tree{"src/new.js": "1;\n"})).Index, DefaultMap).Digest == want.Digest {
		t.Error("the digest does not name the content")
	}
	plain := *want
	plain.Digest = ""
	same2(t, "digest of the rest", wire.MustDigest(&plain), want.Digest)
	empty := mapOf(t, &Index{}, DefaultMap)
	if len(empty.Areas) != 0 || !slices.Contains(empty.Gaps, "no_files") {
		t.Error(empty)
	}
}

func TestMermaid(t *testing.T) {
	t.Parallel()
	files := tree{}
	for i := range 60 {
		files[fmt.Sprintf("area%d/a.js", i)] = fmt.Sprintf("import \"../area%d/a.js\";\nimport \"../area%d/a.js\";\n", (i+1)%60, (i*7+3)%60)
	}
	m := mapOf(t, indexOf(t, files), DefaultMap)
	full, err := m.Mermaid(DefaultMermaid)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(full, "Left out: 0 of 60 areas, 0 of ") || !strings.Contains(full, m.Commit) || !strings.Contains(full, "flowchart LR\n") {
		t.Error(full)
	}
	for _, limit := range []int{1000, 2000, 4000} {
		small, err := m.Mermaid(limit)
		if err != nil || len(small) > limit {
			t.Fatal(limit, len(small), err)
		}
		areas, edges := strings.Count(small, " files, "), strings.Count(small, "->|")
		if !strings.Contains(small, fmt.Sprintf("Left out: %d of 60 areas, ", 60-areas)) || areas == 60 || edges == 0 {
			t.Error(limit, small)
		}
	}
	_, err = m.Mermaid(10)
	refused(t, err, "bad_limit")
}

func TestHostilePathsStayText(t *testing.T) {
	t.Parallel()
	token := "gh" + "p_" + strings.Repeat("a1B2", 9)
	x := indexOf(t, tree{
		"x\"] --> evil[\"/a.js": "import \"../y/a.js\";\n", "y/a.js": "", "<script>alert(1)</script>/a.js": "", "end\nclick a0 call()/a.js": "", token + "/a.js": "", "\u202eabc/a.js": "", "abc/a.js": "",
	})
	m := mapOf(t, x, DefaultMap)
	text, err := m.Mermaid(DefaultMermaid)
	if err != nil {
		t.Fatal(err)
	}
	line := regexp.MustCompile(`^(?:%% dsi\.architecture-map\.v1 [0-9a-f]{40}|flowchart LR|  a\d+ (?:-->|-\.->)\|\d+\| a\d+|  (?:a\d+|note)\["(?:[\w ./,()#;:-]|<br/>)*"\]|)$`)
	for l := range strings.SplitSeq(text, "\n") {
		if !line.MatchString(l) {
			t.Errorf("%q", l)
		}
	}
	names := map[string]bool{}
	for _, a := range m.Areas {
		if strings.Contains(a.Name, token) || strings.ContainsAny(a.Name, "\n\u202e") || names[a.Name] {
			t.Errorf("%q", a.Name)
		}
		names[a.Name] = true
	}
	if m.AlteredPaths == 0 || !slices.Contains(m.Gaps, "altered_paths") {
		t.Error("altered paths are not stated", slices.Collect(maps.Keys(names)))
	}
}
