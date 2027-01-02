package index

import (
	"bytes"
	json "encoding/json/v2"
	"errors"
	"fmt"
	"maps"
	"os"
	"path/filepath"
	"reflect"
	"slices"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/evalpath"
	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

const name = "example/app"

var base = tree{
	"package.json":               `{"scripts":{"test":"node test/run.mjs"}}`,
	"migrations/0001_scores.sql": "CREATE TABLE scores (id TEXT, value TEXT);\nCREATE TABLE old_scores (id TEXT);\n",
	"src/store.js":               "export async function latest(db, id) {\n  return db.prepare(\"SELECT value FROM scores WHERE id = ?\").bind(id).first();\n}\nexport const legacy = (db) => db.prepare(\"SELECT id FROM old_scores\").all();\n",
	"src/handler.js":             "import { latest } from \"./store.js\";\n// Größe 😀 before the symbol shifts byte offsets\nexport async function handleScore(request, env) {\n  return Response.json(await latest(env.DB, \"a\"));\n}\n",
	"src/router.js":              "import { handleScore } from \"./handler.js\";\nexport const ROUTES = [{ method: \"GET\", path: \"/api/v1/scores/{id}\", handler: \"handleScore\" }];\nexport const go = (r, e) => handleScore(r, e);\n",
	"src/lazy.js":                "export async function load(name) {\n  const m = await import(\"./plugin.js\");\n  return m.run(await import(`./plugins/${name}.js`));\n}\n",
	"src/plugin.js":              "export const run = (x) => x;\n",
	"assets/client.js":           "fetch(\"/api/v1/scores/\" + encodeURIComponent(id));\n",
	"test/run.mjs":               "import \"./score.mjs\";\n",
	"test/score.mjs":             "import { handleScore } from \"../src/handler.js\";\ntest(\"reads the score\", () => handleScore());\n",
	"docs/adr/0001-scores.md":    "# Scores\n\nSee `src/store.js` and `migrations/0001_scores.sql`.\n",
}

func with(t tree, more tree) tree {
	out := maps.Clone(t)
	maps.Copy(out, more)
	return out
}

func baseText(path string) string { return base[path].(string) }

// node patterns: PATH, PATH#SYMBOL, "table NAME", "route PATH" and "*".
func matches(n Node, want string) bool {
	if want == "*" {
		return true
	}
	if table, ok := strings.CutPrefix(want, "table "); ok {
		return n.Path == "" && n.Table == table
	}
	if route, ok := strings.CutPrefix(want, "route "); ok {
		return n.Route != nil && n.Route.Path == route
	}
	path, symbol, hasSymbol := strings.Cut(want, "#")
	return n.Path == path && (!hasSymbol || Text(n.Symbol) == symbol)
}

func has(x *Index, kind, from, to string) bool {
	return slices.ContainsFunc(x.Edges, func(e Edge) bool { return e.Type == kind && matches(e.From, from) && matches(e.To, to) })
}

func wantEdge(t *testing.T, x *Index, kind, from, to string) {
	t.Helper()
	if !has(x, kind, from, to) {
		t.Errorf("no edge %s: %s -> %s", kind, from, to)
	}
}

func noEdge(t *testing.T, x *Index, kind, from, to string) {
	t.Helper()
	if has(x, kind, from, to) {
		t.Errorf("edge %s: %s -> %s", kind, from, to)
	}
}

func gaps(x *Index, reason string) []Gap {
	out := []Gap{}
	for _, g := range x.Unresolved {
		if g.Reason == reason {
			out = append(out, g)
		}
	}
	return out
}

func gapIn(x *Index, reason, path string) bool {
	return slices.ContainsFunc(gaps(x, reason), func(g Gap) bool { return g.From.Path == path })
}

func (r *testRepo) build(rev string) *Built {
	r.t.Helper()
	b, err := Build(r.t.Context(), r.repo, Options{Name: name, Rev: rev})
	if err != nil {
		r.t.Fatal(err)
	}
	return b
}

func (r *testRepo) update(b *Built, rev string) *Built {
	r.t.Helper()
	next, err := Update(r.t.Context(), b, r.repo, Options{Rev: rev})
	if err != nil {
		r.t.Fatal(err)
	}
	return next
}

func indexOf(t *testing.T, files tree) *Index {
	t.Helper()
	r := newRepo(t)
	return r.build(r.commit(files)).Index
}

func impactOf(t *testing.T, x *Index, o ImpactOptions, starts ...string) *ImpactReport {
	t.Helper()
	r, err := Impact(x, starts, o)
	if err != nil {
		t.Fatal(err)
	}
	return r
}

func pathsOf(list []Affected) []string {
	out := []string{}
	for _, a := range list {
		out = append(out, a.Path)
	}
	slices.Sort(out)
	return out
}

func testsOf(t *testing.T, x *Index, start string) []string {
	t.Helper()
	return pathsOf(impactOf(t, x, DefaultImpact, start).Tests)
}

func same2(t *testing.T, what string, got, want any) {
	t.Helper()
	if !reflect.DeepEqual(got, want) {
		t.Errorf("%s: got %v, want %v", what, got, want)
	}
}

func refused(t *testing.T, err error, code string) {
	t.Helper()
	if err == nil || wire.CodeOf(err) != code {
		t.Errorf("got %v, want %s", err, code)
	}
}

func copyOf(t *testing.T, b *Built) *Built {
	t.Helper()
	out := &Built{Digest: b.Digest, FactsDigest: b.FactsDigest, Index: &Index{}}
	for _, p := range [][2]any{{b.Index, out.Index}, {b.Facts, &out.Facts}} {
		data, err := json.Marshal(p[0])
		if err == nil {
			err = json.Unmarshal(data, p[1])
		}
		if err != nil {
			t.Fatal(err)
		}
	}
	return out
}

func TestClientCallToRouteHandlerTableMigrationAndTests(t *testing.T) {
	t.Parallel()
	x := indexOf(t, base)
	const route = "route /api/v1/scores/{}"
	wantEdge(t, x, "references-route", "assets/client.js", route)
	wantEdge(t, x, "implements-route", "src/handler.js#handleScore", route)
	wantEdge(t, x, "calls", "src/handler.js#handleScore", "src/store.js#latest")
	wantEdge(t, x, "reads-table", "src/store.js#latest", "table scores")
	wantEdge(t, x, "migrates", "migrations/0001_scores.sql", "table scores")
	wantEdge(t, x, "tested-by", "src/handler.js#handleScore", "test/score.mjs")
	wantEdge(t, x, "cites", "docs/adr/0001-scores.md", "src/store.js")
	i := impactOf(t, x, DefaultImpact, "src/store.js#latest")
	// The runner imports the test, so it is affected too.
	same2(t, "tests", pathsOf(i.Tests), []string{"test/run.mjs", "test/score.mjs"})
	if !slices.ContainsFunc(i.Routes, func(r AffectedRoute) bool { return r.Path == "/api/v1/scores/{}" }) {
		t.Error("route is not affected")
	}
	if !slices.Contains(pathsOf(i.Sources), "assets/client.js") {
		t.Error("client is not affected")
	}
	same2(t, "tests of the plugin", testsOf(t, x, "src/plugin.js"), []string{})
}

func TestDynamicImportIsResolvedOrNamed(t *testing.T) {
	t.Parallel()
	x := indexOf(t, base)
	wantEdge(t, x, "imports", "src/lazy.js", "src/plugin.js")
	g := gaps(x, "computed-specifier")
	if len(g) != 1 || g[0].From.Path != "src/lazy.js" {
		t.Error(g)
	}
}

func TestDuplicateSymbolIsNeverChosen(t *testing.T) {
	t.Parallel()
	x := indexOf(t, tree{
		"a.js": "export const pick = 1;\n", "b.js": "export const pick = 2;\n",
		"all.js": "export * from \"./a.js\";\nexport * from \"./b.js\";\n", "use.js": "import { pick } from \"./all.js\";\npick();\n",
	})
	if len(FindSymbols(x, "pick")) != 2 || len(gaps(x, "ambiguous-export")) == 0 {
		t.Error("the duplicate is not reported")
	}
	noEdge(t, x, "calls", "use.js", "*")
}

func TestLinksUnsafeFilesAndHoldoutsAreExcluded(t *testing.T) {
	t.Parallel()
	r := newRepo(t)
	b := r.build(r.commit(with(base, tree{
		"src/evil.js": map[string]any{"link": "/etc/passwd"}, "src/up.js": map[string]any{"link": "../../outside.js"},
		"src/uses.js": "import { x } from \"./evil.js\";\nx();\n", "eval/heldout/answers.js": "export const secretAnswer = 1;\n",
		"evaluation/tasks.js": "export const secretTask = 1;\n", "test/evaluation/tasks.test.js": "export const secretCase = 1;\n",
		"src/evaluation/keep.js": "export const keep = 1;\n", ".env": "TOKEN=synthetic\n", "src/bin.js": "\x00\x01\x02",
	})))
	x, got := b.Index, map[string]string{}
	for _, e := range x.Excluded {
		got[e.Path] = e.Reason
	}
	same2(t, "excluded", got, map[string]string{
		"src/evil.js": "symlink", "src/up.js": "symlink", "eval/heldout/answers.js": "restricted-heldout", "evaluation/tasks.js": "restricted-heldout",
		"test/evaluation/tasks.test.js": "restricted-heldout", "src/evaluation/keep.js": "restricted-heldout", ".env": "secret-file", "src/bin.js": "binary",
	})
	// The stored form holds the index and the facts.
	file, err := Save(t.TempDir(), b)
	if err != nil {
		t.Fatal(err)
	}
	data, err := os.ReadFile(file)
	if err != nil {
		t.Fatal(err)
	}
	for _, secret := range []string{"secretAnswer", "secretTask", "secretCase", "synthetic", "keep = 1"} {
		if bytes.Contains(data, []byte(secret)) {
			t.Error("the content of an excluded file is stored:", secret)
		}
	}
	if !gapIn(x, "excluded-symlink", "src/uses.js") {
		t.Error("an import of a link is no gap")
	}
	_, err = Cite(t.Context(), r.repo, x, "src/evil.js", 0, 1)
	refused(t, err, "path_not_indexed")
}

var renamedRoute = strings.Replace(baseText("src/router.js"), "/scores/", "/ratings/", 1)
var movedTest = tree{"test/score.mjs": nil, "test/api/score.mjs": strings.Replace(baseText("test/score.mjs"), "../src", "../../src", 1)}

var steps = []struct {
	name  string
	files tree
}{
	{"API rename", tree{"src/router.js": renamedRoute}},
	{"symbol rename", tree{"src/store.js": strings.Replace(baseText("src/store.js"), "latest", "newest", 1)}},
	{"moved test", movedTest},
	{"dropped table", tree{"migrations/0002_drop.sql": "DROP TABLE old_scores;\n"}},
	{"deleted migration", tree{"migrations/0001_scores.sql": nil}},
	{"file replaced by a symlink", tree{"src/plugin.js": nil}},
	{"symlink appears", tree{"src/plugin.js": map[string]any{"link": "store.js"}}},
	{"restored", tree{"src/plugin.js": nil, "src/store.js": baseText("src/store.js"), "migrations/0001_scores.sql": baseText("migrations/0001_scores.sql")}},
}

func TestIncrementalEqualsFull(t *testing.T) {
	t.Parallel()
	r := newRepo(t)
	first := r.commit(base)
	cur := r.build(first)
	for _, s := range steps {
		rev := r.commit(s.files)
		cur = r.update(cur, rev)
		full := r.build(rev)
		if cur.Digest != full.Digest || cur.FactsDigest != full.FactsDigest {
			t.Error(s.name, "differs from a full build")
		}
		if !reflect.DeepEqual(cur.Facts, full.Facts) {
			t.Error(s.name, "has other facts")
		}
		if cur.Stats.Reused == 0 || cur.Stats.Parsed > len(s.files) {
			t.Error(s.name, cur.Stats)
		}
	}
	if r.update(cur, first).Digest != r.build(first).Digest {
		t.Error("a jump back differs from a full build")
	}
}

func TestRouteRenameLeavesAGap(t *testing.T) {
	t.Parallel()
	r := newRepo(t)
	b := r.update(r.build(r.commit(base)), r.commit(tree{"src/router.js": renamedRoute}))
	if !gapIn(b.Index, "no-such-route", "assets/client.js") {
		t.Error("the old reference is no gap")
	}
	noEdge(t, b.Index, "references-route", "assets/client.js", "*")
	same2(t, "changed", b.Delta.Changed, []string{"src/router.js"})
	if !slices.Contains(b.Delta.Invalidated, "assets/client.js") || slices.Contains(b.Delta.Invalidated, "src/plugin.js") {
		t.Error(b.Delta.Invalidated)
	}
}

func TestNothingStaleStays(t *testing.T) {
	t.Parallel()
	r := newRepo(t)
	a := r.build(r.commit(base))
	moved := r.update(a, r.commit(movedTest))
	for _, e := range moved.Index.Edges {
		if e.From.Path == "test/score.mjs" || e.To.Path == "test/score.mjs" || e.Source == "test/score.mjs" {
			t.Error("stale edge", e)
		}
	}
	same2(t, "tests", testsOf(t, moved.Index, "src/handler.js"), []string{"test/api/score.mjs"})
	same2(t, "removed", moved.Delta.Removed, []string{"test/score.mjs"})
	gone := r.update(a, r.commit(tree{"migrations/0001_scores.sql": nil}))
	if !slices.ContainsFunc(gaps(gone.Index, "table-undefined"), func(g Gap) bool { return g.From.Path == "src/store.js" && Text(g.Target) == "scores" }) {
		t.Error("the lost table is no gap")
	}
	if !slices.Contains(gone.Delta.Invalidated, "src/store.js") {
		t.Error(gone.Delta.Invalidated)
	}
	dropped := r.build(r.commit(tree{"migrations/0001_scores.sql": baseText("migrations/0001_scores.sql"), "migrations/0002_drop.sql": "DROP TABLE old_scores;\n"}))
	if !slices.ContainsFunc(gaps(dropped.Index, "table-dropped"), func(g Gap) bool { return Text(g.Target) == "old_scores" }) {
		t.Error("the dropped table is no gap")
	}
}

func TestEverySpanRoundTrips(t *testing.T) {
	t.Parallel()
	r := newRepo(t)
	x := r.build(r.commit(base)).Index
	type place struct {
		path string
		span Span
	}
	all := map[place]bool{}
	for _, s := range x.Symbols {
		all[place{s.Path, s.Span}] = true
	}
	for _, e := range x.Edges {
		all[place{e.Source, e.Span}] = true
	}
	for _, g := range x.Unresolved {
		all[place{g.From.Path, g.Span}] = true
	}
	if len(all) < 20 || len(x.Symbols)+len(x.Edges)+len(x.Unresolved) <= 30 {
		t.Fatal("too few spans", len(all))
	}
	for p := range all {
		c, err := Cite(t.Context(), r.repo, x, p.path, p.span.Start, p.span.End)
		if err != nil {
			t.Fatal(err, p)
		}
		if c.StartLine != p.span.Line || c.EndLine != p.span.EndLine {
			t.Error("lines differ", p, c)
		}
		back, err := ResolveCitation(t.Context(), r.repo, name, c)
		if err != nil || !back.OK || back.Text != baseText(p.path)[p.span.Start:p.span.End] {
			t.Error(p, back, err)
		}
	}
	s := FindSymbols(x, "handleScore")[0]
	c, err := Cite(t.Context(), r.repo, x, s.Path, s.Span.Start, s.Span.End)
	if err != nil {
		t.Fatal(err)
	}
	check := func(name string, change func(*Citation), want string) {
		t.Helper()
		v := *c
		change(&v)
		got, err := ResolveCitation(t.Context(), r.repo, name, &v)
		if err != nil || got.Reason != want || got.OK != (want == "") {
			t.Error(want, got, err)
		}
		if want == "" && !strings.HasPrefix(got.Text, "export async function handleScore") {
			t.Error(got.Text)
		}
	}
	check(name, func(*Citation) {}, "")
	check(name, func(c *Citation) { c.SpanSHA256 = strings.Repeat("0", 64) }, "span_mismatch")
	check(name, func(c *Citation) { c.StartLine++ }, "line_mismatch")
	check("example/other", func(*Citation) {}, "other_repository")
	check(name, func(c *Citation) { c.Path = "src/store.js" }, "blob_mismatch")
	_, err = ResolveCitation(t.Context(), r.repo, name, map[string]any{"schema": "dsi.citation.v1", "kind": "git"})
	refused(t, err, "invalid_citation")
}

func TestStaleDamagedAndForeignIndexesAreRefused(t *testing.T) {
	t.Parallel()
	r := newRepo(t)
	a := r.build(r.commit(base))
	next := r.commit(tree{"src/plugin.js": "export const run = 1;\n"})
	refused(t, RequireRevision(a.Index, next), "index_revision_mismatch")
	if err := RequireRevision(a.Index, a.Index.Commit); err != nil {
		t.Error(err)
	}
	update := func(b *Built, o Options) error {
		o.Rev = next
		_, err := Update(t.Context(), b, r.repo, o)
		return err
	}
	bad := copyOf(t, a)
	if err := update(bad, Options{}); err != nil {
		t.Fatal("a true copy is refused:", err)
	}
	bad.Digest = strings.Repeat("0", 64)
	refused(t, update(bad, Options{}), "index_corrupt")
	bad = copyOf(t, a)
	bad.Facts["src/handler.js"].Calls = nil
	refused(t, update(bad, Options{}), "index_corrupt")
	other := copyOf(t, a)
	other.Index.Extractor.Digest = strings.Repeat("0", 64)
	refused(t, update(other, Options{}), "index_not_reusable")
	small := DefaultPolicy()
	small.MaxBytes = 5
	refused(t, update(a, Options{Policy: small}), "index_not_reusable")

	dir, commit := t.TempDir(), a.Index.Commit
	load := func(repo, commit string) error { _, err := Load(dir, repo, commit); return err }
	if _, err := Save(dir, other); err != nil {
		t.Fatal(err)
	}
	refused(t, load(name, commit), "index_not_reusable")
	file, err := Save(dir, a)
	if err != nil {
		t.Fatal(err)
	}
	loaded, err := Load(dir, name, commit)
	if err != nil {
		t.Fatal(err)
	}
	if index, facts, err := loaded.digests(); err != nil || index != a.Digest || facts != a.FactsDigest || loaded.Digest != a.Digest || loaded.FactsDigest != a.FactsDigest {
		t.Error("a loaded index differs", err)
	}
	if list, err := os.ReadDir(filepath.Dir(file)); err != nil || len(list) != 1 || list[0].Name() != filepath.Base(file) {
		t.Error("other files stay beside the index", list, err)
	}
	if info, err := os.Stat(file); err != nil || info.Mode().Perm() != 0o600 {
		t.Error("other users can read the index", err)
	}
	good, err := os.ReadFile(file)
	if err != nil {
		t.Fatal(err)
	}
	for what, data := range map[string][]byte{"longer": append(slices.Clone(good), ' '), "cut": good[:len(good)/2], "empty": {}, "no first line": good[:30], "changed": bytes.Replace(good, []byte("handleScore"), []byte("handleOther"), 1)} {
		if err := os.WriteFile(file, data, 0o600); err != nil {
			t.Fatal(err)
		}
		if err := load(name, commit); wire.CodeOf(err) != "index_corrupt" {
			t.Error(what, err)
		}
	}
	refused(t, load(name, next), "index_missing")
	for _, key := range []string{"../..", "a/..", "a", "a/b/c", "./x"} {
		refused(t, load(key, next), "bad_index_key")
	}
	refused(t, load(name, "abc"), "bad_index_key")
	// An index under the name of another commit is refused, although its digest is right.
	if err := os.WriteFile(strings.Replace(file, commit, next, 1), good, 0o600); err != nil {
		t.Fatal(err)
	}
	refused(t, load(name, next), "index_corrupt")
}

func TestNothingInTheRevisionRuns(t *testing.T) {
	t.Parallel()
	r := newRepo(t)
	mark := filepath.Join(t.TempDir(), "ran")
	evil := fmt.Sprintf("require(\"fs\").writeFileSync(%q, \"\");", mark)
	rev := r.commit(with(base, tree{"package.json": fmt.Sprintf(`{"scripts":{"preinstall":"touch %s"}}`, mark), "eslint.config.cjs": evil, "src/evil.cjs": evil, ".gitattributes": "*.js filter=evil\n"}))
	r.git("config", "filter.evil.smudge", "touch "+mark)
	r.git("config", "filter.evil.clean", "touch "+mark)
	r.build(rev)
	if _, err := os.Stat(mark); !errors.Is(err, os.ErrNotExist) {
		t.Error("code of the revision ran")
	}
}

func TestUsesReachTestsAndShadowedNamesDoNot(t *testing.T) {
	t.Parallel()
	x := indexOf(t, tree{
		"src/a.js":       "const RATE = 2, OTHER = 3;\nconst conv = (x) => x * RATE;\nconst UNUSED = 1;\nexport function price(list) {\n  const OTHER = 1;\n  return list.map(conv).concat({ OTHER });\n}\nexport { UNUSED as spare };\n",
		"src/t.ts":       "interface Row { id: string }\nexport function first(rows: Row[]): string { return rows[0].id; }\n",
		"test/a.test.js": "import { price } from \"../src/a.js\";\nimport { first } from \"../src/t.ts\";\ntest(\"a\", () => { price([1]); first([]); });\n",
	})
	for _, s := range []string{"src/a.js#RATE", "src/a.js#conv", "src/t.ts#Row"} {
		same2(t, s, testsOf(t, x, s), []string{"test/a.test.js"})
	}
	for _, s := range []string{"src/a.js#OTHER", "src/a.js#UNUSED"} {
		same2(t, s, testsOf(t, x, s), []string{})
	}
	wantEdge(t, x, "uses", "src/a.js#price", "src/a.js#conv")
}

func TestImpactFollowsALongChain(t *testing.T) {
	t.Parallel()
	files := tree{"src/m0.js": "export const v = 1;\n", "test/end.test.js": "import \"../src/m9.js\";\n"}
	for i := 1; i < 10; i++ {
		files[fmt.Sprintf("src/m%d.js", i)] = fmt.Sprintf("import \"./m%d.js\";\n", i-1)
	}
	x := indexOf(t, files)
	all := impactOf(t, x, DefaultImpact, "src/m0.js")
	same2(t, "tests", pathsOf(all.Tests), []string{"test/end.test.js"})
	short := impactOf(t, x, ImpactOptions{0.3, 3}, "src/m0.js")
	same2(t, "cut", []int{all.Cut, len(short.Tests), len(short.Sources), short.Cut}, []int{0, 0, 3, 1})
}

func TestMissingFilesInCommandsAndDecisionsAreGaps(t *testing.T) {
	t.Parallel()
	x := indexOf(t, tree{
		"package.json": `{"scripts":{"test":"node test/gone.mjs","ok":"node scripts/here.mjs"}}`, "scripts/here.mjs": "",
		".github/workflows/ci.yml": "jobs:\n  a:\n    steps:\n      - run: node scripts/absent.mjs\n      - run: npm run test\n",
		"docs/adr/0002-x.md":       "Uses `migrations/0009_gone.sql`.\n", "docs/guide.md": "For example `src/imagined.js`.\n",
	})
	got := []string{}
	for _, g := range gaps(x, "no-such-file") {
		got = append(got, strings.Join([]string{g.From.Path, g.Type, Text(g.Target)}, " "))
	}
	slices.Sort(got)
	same2(t, "gaps", got, []string{
		".github/workflows/ci.yml runs scripts/absent.mjs", ".github/workflows/ci.yml runs test/gone.mjs",
		"docs/adr/0002-x.md cites migrations/0009_gone.sql", "package.json runs test/gone.mjs",
	})
}

func TestUpdateNamesFilesThatNobodyEdited(t *testing.T) {
	t.Parallel()
	client := tree{
		"assets/c.js": "fetch(\"/api/x/z\");\n", ".github/workflows/ci.yml": "jobs:\n  a:\n    steps:\n      - run: npm run go\n", "src/imp.js": "import \"./later.js\";\n",
		"src/still.js": "export const s = 1;\n", "package.json": `{"scripts":{"go":"node src/still.js"}}`, "src/r.js": "export const z = 1;\n",
	}
	for _, c := range []struct {
		name   string
		change tree
		file   string
	}{
		{"script removed", tree{"package.json": `{"scripts":{}}`}, ".github/workflows/ci.yml"},
		{"script retargeted", tree{"package.json": `{"scripts":{"go":"node src/r.js"}}`}, ".github/workflows/ci.yml"},
		{"first route", tree{"src/r.js": "export const z = [{ method: \"GET\", path: \"/api/y\", handler: \"h\" }];\n"}, "assets/c.js"},
		{"target becomes a link", tree{"src/later.js": map[string]any{"link": "still.js"}}, "src/imp.js"},
	} {
		r := newRepo(t)
		b := r.update(r.build(r.commit(client)), r.commit(c.change))
		if !slices.Contains(b.Delta.Invalidated, c.file) {
			t.Error(c.name, b.Delta.Invalidated)
		}
		if slices.Contains(b.Delta.Invalidated, "package.json") && !strings.HasPrefix(c.name, "script") {
			t.Error(c.name, "names too much")
		}
	}
}

func TestRequestObjectIsNoRoute(t *testing.T) {
	t.Parallel()
	x := indexOf(t, tree{"src/c.js": "export const go = (f) => f({ method: \"POST\", path: \"/api/orders\" });\nexport const lazy = () => import(\"./d.js\");\n", "src/d.js": "export const d = 1;\n"})
	if len(x.Routes) != 0 || len(x.Edges) != 1 || x.Edges[0].Type != "imports" {
		t.Error(x.Routes, x.Edges)
	}
	if !slices.ContainsFunc(gaps(x, "no-routes-indexed"), func(g Gap) bool { return Text(g.Target) == "/api/orders" }) {
		t.Error("the reference is no gap")
	}
}

func TestSubmodulesLargeFilesAndOddNames(t *testing.T) {
	t.Parallel()
	r := newRepo(t)
	r.commit(tree{
		"src/a.js":   "import \"../../outside.js\";\nimport \"../lib/sub/x.js\";\nconst twice = 1;\nfunction twice() {}\ntwice();\nexport const n = () => twice;\n",
		"src/big.js": "// " + strings.Repeat("x", 1_048_576) + "\n", "__proto__": "x", "test/r.test.js": "const routes = [{ method: \"GET\", path: \"/api/fake\", handler: \"h\" }];\n",
	})
	r.git("update-index", "--add", "--cacheinfo", "160000,"+strings.Repeat("1", 40)+",lib/sub")
	r.git("commit", "-q", "-m", "submodule")
	x := r.build("HEAD").Index
	got := map[string]string{}
	for _, e := range x.Excluded {
		got[e.Path] = e.Reason
	}
	same2(t, "excluded", got, map[string]string{"lib/sub": "submodule", "src/big.js": "oversize", "__proto__": "unsafe-path"})
	if len(gaps(x, "outside-repository")) != 1 {
		t.Error("the import outside is no gap")
	}
	twice := []string{}
	for _, g := range gaps(x, "duplicate-symbol") {
		twice = append(twice, g.Type)
	}
	slices.Sort(twice)
	same2(t, "duplicates", twice, []string{"calls", "uses"})
	if len(x.Routes) != 0 {
		t.Error("a table in a test defines a route")
	}
	for _, odd := range []string{"constructor", "__proto__", "toString"} {
		_, err := Impact(x, []string{odd}, DefaultImpact)
		refused(t, err, "path_not_indexed")
		_, err = Cite(t.Context(), r.repo, x, odd, 0, 1)
		refused(t, err, "path_not_indexed")
	}
	_, err := Impact(x, []string{"src/a.js#nothing"}, DefaultImpact)
	refused(t, err, "symbol_not_indexed")
}

func TestValuesAndCommentsAreNotStored(t *testing.T) {
	t.Parallel()
	const marker = "SYNTHETIC-SECRET-MARKER"
	r := newRepo(t)
	b := r.build(r.commit(tree{
		"src/a.js":  "// " + marker + "\nexport const key = \"" + marker + "\";\nconst o = { password: \"" + marker + "\" };\nkey.includes(\"" + marker + "\");\n",
		"docs/a.md": "text " + marker + "\n", "package.json": `{"scripts":{"x":"echo ` + marker + `"}}`,
	}))
	file, err := Save(t.TempDir(), b)
	if err != nil {
		t.Fatal(err)
	}
	if data, err := os.ReadFile(file); err != nil || bytes.Contains(data, []byte(marker)) {
		t.Error("a value is stored", err)
	}
}

func TestMeasure(t *testing.T) {
	t.Parallel()
	x := indexOf(t, base)
	s := &Slices{Schema: "dsi.index-slices.v1", Repo: name, Commit: x.Commit, Slices: []Slice{{Name: "s", Groups: []SliceGroup{{
		Name: "g", Type: "imports", Grain: "file", Select: SliceScope{To: []string{"src/handler.js"}},
		Expected: [][2]string{{"src/router.js", "src/handler.js"}, {"src/absent.js", "src/handler.js"}},
	}}}}}
	m, err := Measure(x, s)
	if err != nil {
		t.Fatal(err)
	}
	if m.Total.Matched != 1 || m.Total.Extra != 1 || m.Total.Missed != 1 || *m.Total.Precision != 0.5 || *m.Total.Recall != 0.5 {
		t.Error(m.Total)
	}
	same2(t, "missed", m.Slices[0].Groups[0].MissedEdges, []string{"src/absent.js -> src/handler.js"})
	other := *s
	other.Commit = strings.Repeat("0", 40)
	_, err = Measure(x, &other)
	refused(t, err, "index_revision_mismatch")
	other = *s
	other.Repo = "example/other"
	_, err = Measure(x, &other)
	refused(t, err, "index_repository_mismatch")
	other.Schema = "x"
	_, err = Measure(x, &other)
	refused(t, err, "bad_slices")
}

func TestCommand(t *testing.T) {
	t.Parallel()
	r := newRepo(t)
	a, b := r.commit(base), r.commit(tree{"src/router.js": renamedRoute})
	home := t.TempDir()
	run := func(rev, action string, rest ...string) (int, map[string]any) {
		t.Helper()
		var out bytes.Buffer
		io := wire.IO{Out: &out, Env: func(k string) string { return map[string]string{"DSI_HOME": home}[k] }}
		code, err := Command.Run(t.Context(), append([]string{action, "--repo", r.repo.Dir, "--name=" + name, "--rev", rev}, rest...), io)
		if err != nil {
			return wire.ExitCode(err), map[string]any{"error": wire.CodeOf(err)}
		}
		v, err := wire.Parse(out.Bytes())
		if err != nil {
			t.Fatal(err)
		}
		if list, ok := v.([]any); ok {
			v = list[0]
		}
		return code, v.(map[string]any)
	}
	expect := func(code, want int, v map[string]any) {
		t.Helper()
		if code != want {
			t.Error(code, v)
		}
	}
	code, v := run(a, "impact", "src/store.js")
	expect(code, 6, v)
	code, v = run(a, "build")
	expect(code, 0, v)
	code, v = run(b, "update", "--from", a)
	expect(code, 0, v)
	if v["parsed"] != 1.0 || v["digest"] != r.build(b).Digest || v["delta"] == nil {
		t.Error(v)
	}
	code, v = run(b, "find", "handleScore")
	expect(code, 0, v)
	if hit := v["symbols"].([]any)[0].(map[string]any); hit["citation"].(map[string]any)["commit"] != b || hit["name"] != "handleScore" {
		t.Error(hit)
	}
	code, v = run(b, "find", "nothingHere")
	expect(code, 5, v)
	code, v = run(b, "impact", "src/store.js", "--confidence", "0.3")
	expect(code, 0, v)
	got := []string{}
	for _, x := range v["tests"].([]any) {
		got = append(got, x.(map[string]any)["path"].(string))
	}
	slices.Sort(got)
	same2(t, "tests", got, []string{"test/run.mjs", "test/score.mjs"})
	code, v = run(b, "impact", "src/store.js", "--impact-depth", "1")
	expect(code, 0, v)
	for _, node := range v["reached"].([]any) {
		same2(t, "bounded depth", node.(map[string]any)["depth"], any(1.0))
	}
	if v["cut"] == 0.0 {
		t.Error("bounded impact omitted its depth cut", v)
	}
	code, v = run(b, "report", "src/store.js", "--depth", "1", "--impact-depth", "1")
	expect(code, 0, v)
	if v["grouped_by"] != "directory:1" || v["facts"].(map[string]any)["cut"] == 0.0 {
		t.Error("report did not apply both depth options", v)
	}
	code, v = run(b, "cite", "src/plugin.js:0-6")
	expect(code, 0, v)
	if v["start_line"] != 1.0 {
		t.Error(v)
	}
	slicesFile := filepath.Join(t.TempDir(), "slices.json")
	if err := os.WriteFile(slicesFile, []byte(`{"schema":"dsi.index-slices.v1","repo":"`+name+`","commit":"`+b+`","slices":[]}`), 0o600); err != nil {
		t.Fatal(err)
	}
	code, v = run(b, "measure", slicesFile)
	expect(code, 0, v)
	for _, c := range []struct {
		want string
		args []string
	}{
		{"path_not_indexed", []string{"impact", "absent.js"}}, {"unknown_action", []string{"nope"}}, {"from_required", []string{"update"}}, {"target_required", []string{"find"}},
		{"bad_confidence", []string{"impact", "src/store.js", "--confidence", "2"}}, {"bad_confidence", []string{"impact", "src/store.js", "--confidence", "NaN"}},
		{"bad_impact_depth", []string{"impact", "src/store.js", "--impact-depth", "0"}},
		{"bad_arguments", []string{"find", "handleScore", "--impact-depth", "1"}},
		{"bad_target", []string{"cite", "src/plugin.js"}}, {"bad_range", []string{"cite", "src/plugin.js:0-9999"}}, {"slices_file_required", []string{"measure"}},
		{"slices_file_unreadable", []string{"measure", slicesFile + "x"}}, {"bad_arguments", []string{"find", "--unknown", "x"}}, {"bad_arguments", []string{"find", "x", "--from"}},
	} {
		code, v := run(b, c.args[0], c.args[1:]...)
		if v["error"] != c.want || code != 2 {
			t.Error(c, code, v)
		}
	}
	if _, err := Command.Run(t.Context(), []string{"build", "--repo", "x"}, wire.IO{}); wire.CodeOf(err) != "name_required" {
		t.Error(err)
	}
}

// The first implementation froze a loaded index and then trusted it. This one checks both digests at every update, so
// a changed index is refused wherever it came from.
func TestChangedLoadedIndexIsRefused(t *testing.T) {
	t.Parallel()
	r, dir := newRepo(t), t.TempDir()
	one := r.build(r.commit(tree{"src/a.js": "export const a = 1;\n"}))
	if _, err := Save(dir, one); err != nil {
		t.Fatal(err)
	}
	r.commit(tree{"src/a.js": "export const a = 2;\n"})
	load := func() *Built {
		b, err := Load(dir, name, one.Index.Commit)
		if err != nil {
			t.Fatal(err)
		}
		return b
	}
	if r.update(load(), "HEAD").Digest != r.build("HEAD").Digest {
		t.Error("an update of a loaded index differs from a full build")
	}
	for what, change := range map[string]func(*Built){
		"blob": func(b *Built) { f := b.Index.Files["src/a.js"]; f.Blob = "x"; b.Index.Files["src/a.js"] = f }, "file": func(b *Built) { b.Facts["src/b.js"] = &Facts{} },
		"digest": func(b *Built) { b.Digest = "x" }, "symbols": func(b *Built) { b.Facts["src/a.js"].Symbols = nil },
	} {
		b := load()
		change(b)
		if _, err := Update(t.Context(), b, r.repo, Options{Rev: "HEAD"}); wire.CodeOf(err) != "index_corrupt" {
			t.Error(what, err)
		}
	}
}

func reasonFor(t *testing.T, path string) string {
	t.Helper()
	p, err := DefaultPolicy().Compile()
	if err != nil {
		t.Fatal(err)
	}
	return p.Excluded(gitread.Entry{ValidPath: true, Mode: "100644", Type: "blob", Path: path, Bytes: 1})
}

func TestOtherSpellingsOfHoldouts(t *testing.T) {
	t.Parallel()
	for _, p := range []string{"holdouts/a.mjs", "pkg/held_out/a.mjs", "HeldOut/a.mjs", "test/holdout/a.mjs", "docs/answer_key.md"} {
		same2(t, p, reasonFor(t, p), "restricted-heldout")
	}
	for _, p := range []string{"src/holdouts.mjs", "src/withheld/output.mjs"} {
		same2(t, p, reasonFor(t, p), "")
	}
}

func TestFilesNamedLikeBuiltInProperties(t *testing.T) {
	t.Parallel()
	r := newRepo(t)
	names, add, remove := []string{"constructor", "hasOwnProperty", "toString", "valueOf"}, tree{}, tree{}
	for _, n := range names {
		add[n], remove[n] = "plain\n", nil
	}
	one := r.build(r.commit(tree{"src/a.js": "export const a = 1;\n"}))
	second := r.commit(add)
	two := r.update(one, second)
	three := r.update(two, r.commit(remove))
	same2(t, "digest", two.Digest, r.build(second).Digest)
	same2(t, "changed", two.Delta.Changed, names)
	same2(t, "removed", three.Delta.Removed, names)
	for _, n := range names {
		if f := two.Index.Files[n]; f.Role != "" || f.Tests != 0 || f.Blob == "" {
			t.Error(n, f)
		}
	}
}

func TestImpactCountsWhatTheConfidenceLeftOut(t *testing.T) {
	t.Parallel()
	x := indexOf(t, tree{"src/a.js": "export function a() { return 1; }\n", "src/b.js": "import { a } from \"./a.js\";\nexport function b() { return a(); }\n"})
	all, strict := impactOf(t, x, ImpactOptions{}, "src/a.js"), impactOf(t, x, ImpactOptions{MinConfidence: 1}, "src/a.js")
	if all.CutConfidence != 0 || len(all.Reached) <= len(strict.Reached) || strict.CutConfidence == 0 || strict.Cut != 0 {
		t.Error(all.CutConfidence, len(all.Reached), len(strict.Reached), strict.CutConfidence, strict.Cut)
	}
}

// evaluationPaths is the list that the Python readers are tested with, too.
type evaluationPaths struct {
	Schema  string   `json:"schema"`
	Comment string   `json:"comment"`
	Held    []string `json:"held"`
	Open    []string `json:"open"`
	Wider   []string `json:"assistant"`
}

func TestTheSharedListOfEvaluationPaths(t *testing.T) {
	t.Parallel()
	own, err := os.ReadFile("testdata/evaluation-paths.v1.json")
	if err != nil {
		t.Fatal(err)
	}
	// The original belongs to #120. Until that is in this checkout there is nothing to compare.
	if theirs, err := os.ReadFile("../../../python/tests/fixtures/evaluation-paths.v1.json"); err == nil && string(theirs) != string(own) {
		t.Error("the Python tests have another list")
	}
	var v evaluationPaths
	if err := wire.Decode(own, &v); err != nil {
		t.Fatal(err)
	}
	if len(v.Held) < 94 || len(v.Open) < 28 || len(v.Wider) < 9 {
		t.Fatal("the list is too short")
	}
	for _, p := range v.Held {
		want := "restricted-heldout"
		if strings.Contains(p, `\`) {
			want = "unsafe-path" // left out before anybody asks what it is
		}
		same2(t, p, reasonFor(t, p), want)
		same2(t, p, evalpath.Held(p), true)
	}
	for _, p := range slices.Concat(v.Open, v.Wider) {
		same2(t, p, reasonFor(t, p), "")
	}
}

func TestPlacesOfEvaluationAnswers(t *testing.T) {
	t.Parallel()
	for _, p := range []string{"evals/a.js", "eval/a.js", "test/evals/a.js", "pkg/evaluation/a.js", "packages/core/evals/a.js", "src/answers/a.json", "x/answer_key/a.json", "x/answer_key.json", "x/answer-key-2.json", "x/answer-keys",
		"evaluation-set/a.md", "x/evaluation-data/a.md", "eval_sets/a.json", "evals-cases/a.md", "x/Evaluation_Tasks.jsonl", "eval-dataset.yml", "src/evaluation/keep.js", "src/answer-keyboard.js"} {
		same2(t, p, reasonFor(t, p), "restricted-heldout")
	}
	for _, p := range []string{"src/evaluator.js", "src/answers.js", "src/answer_keyboard.js", "src/eval.js", "src/eval-set.mjs", "src/evaluation_settings/a.mjs", "src/medieval-data.mjs"} {
		same2(t, p, reasonFor(t, p), "")
	}
}

func TestImportedNameWithTwoDefinitions(t *testing.T) {
	t.Parallel()
	x := indexOf(t, tree{"two.js": "function go() { return 1; }\nfunction go() { return 2; }\nexport { go };\n", "use.js": "import { go } from \"./two.js\";\ngo();\n"})
	if !gapIn(x, "duplicate-symbol", "use.js") {
		t.Error("no gap")
	}
	noEdge(t, x, "calls", "use.js", "*")
}

func TestExportCircleAndComputedTable(t *testing.T) {
	t.Parallel()
	x := indexOf(t, tree{
		"a.js": "export { go } from \"./b.js\";\n", "b.js": "export { go } from \"./a.js\";\n", "use.js": "import { go } from \"./a.js\";\ngo();\n",
		"src/any.js": "export const all = (db, name) => db.prepare(`SELECT id FROM ${name}`).all();\n",
	})
	if !gapIn(x, "export-cycle", "use.js") || !gapIn(x, "computed-table", "src/any.js") {
		t.Error(x.Unresolved)
	}
}

func TestPathsThatLeaveAndFixtures(t *testing.T) {
	t.Parallel()
	for _, p := range []string{"../a.js", "src/../a.js", "src/./a.js", "src/a\x00.js", "src\\a.js"} {
		same2(t, p, reasonFor(t, p), "unsafe-path")
	}
	same2(t, "dots in a name", reasonFor(t, "src/..a.js"), "")
	x := indexOf(t, tree{"test/fixtures/data.js": "export const data = () => 1;\n", "test/a.test.mjs": "import { data } from \"./fixtures/data.js\";\ndata();\n"})
	wantEdge(t, x, "calls", "test/a.test.mjs", "test/fixtures/data.js#data")
	noEdge(t, x, "tested-by", "*", "*")
}

func TestCitationKeepsToItsBytes(t *testing.T) {
	t.Parallel()
	r := newRepo(t)
	x, size := r.build(r.commit(base)).Index, len(baseText("src/plugin.js"))
	for _, at := range [][2]int{{-1, 3}, {0, size + 1}, {3, 3}} {
		_, err := Cite(t.Context(), r.repo, x, "src/plugin.js", at[0], at[1])
		refused(t, err, "bad_range")
	}
	c, err := Cite(t.Context(), r.repo, x, "src/plugin.js", 0, size)
	if err != nil {
		t.Fatal(err)
	}
	ok := func(c Citation) bool {
		got, err := ResolveCitation(t.Context(), r.repo, name, &c)
		if err != nil {
			t.Fatal(err)
		}
		return got.OK
	}
	other, long := *c, *c
	other.Blob, long.EndByte = x.Files["src/store.js"].Blob, size+5
	same2(t, "resolved", []bool{ok(*c), ok(other), ok(long)}, []bool{true, false, false})
	// The same citation as a plain JSON value.
	v, err := wire.Generic(c)
	if err != nil {
		t.Fatal(err)
	}
	if got, err := ResolveCitation(t.Context(), r.repo, name, v); err != nil || got.Text != baseText("src/plugin.js") {
		t.Error(got, err)
	}
}

func TestRemovedMigrationReachesTheReaders(t *testing.T) {
	t.Parallel()
	r := newRepo(t)
	const more = "migrations/0002_more.sql"
	a := r.build(r.commit(with(base, tree{more: "ALTER TABLE scores ADD COLUMN note TEXT;\n"})))
	b := r.update(a, r.commit(tree{more: nil}))
	same2(t, "changed", b.Delta.Changed, []string{more})
	if !slices.Contains(b.Delta.Invalidated, "src/store.js") {
		t.Error(b.Delta.Invalidated)
	}
}

// The evaluator moved to native/python/eval. The rules of the first implementation do not know that place.
func TestTheWholeEvaluatorIsExcluded(t *testing.T) {
	t.Parallel()
	for _, p := range []string{"native/python/eval/README.md", "native/python/eval/dsi_eval/finance/README.md", "native/python/eval/tests/test_finance.py", "native/python/eval/eval-answers/a.json"} {
		same2(t, p, reasonFor(t, p), "restricted-heldout")
	}
	for _, p := range []string{"native/python/evaluate.py", "native/python/dsi_intelligence/README.md"} {
		same2(t, p, reasonFor(t, p), "")
	}
}

// A renamed copy of an answer is the same answer. The index knows it by its bytes, in a full build and in an update.
func TestACopyOfEvaluationContentIsNotIndexed(t *testing.T) {
	t.Parallel()
	r := newRepo(t)
	const secret = "export const secretAnswer = 42;\n"
	start := r.build(r.commit(with(base, tree{"src/copy.js": secret, "src/uses.js": "import { secretAnswer } from \"./copy.js\";\nsecretAnswer();\n"})))
	if _, ok := start.Index.Files["src/copy.js"]; !ok {
		t.Fatal("an ordinary file is missing")
	}
	// The held file arrives later. The copy did not change, and still has to go.
	rev := r.commit(tree{"evaluation/answer.js": secret})
	next := r.update(start, rev)
	if full := r.build(rev); full.Digest != next.Digest || full.FactsDigest != next.FactsDigest {
		t.Error("an update differs from a full build")
	}
	if !slices.Contains(next.Index.Excluded, Excluded{"src/copy.js", "restricted-heldout"}) || next.Facts["src/copy.js"] != nil || len(FindSymbols(next.Index, "secretAnswer")) > 0 {
		t.Error("the copy is still in the index")
	}
	if !slices.Contains(next.Delta.Removed, "src/copy.js") || !slices.Contains(next.Delta.Invalidated, "src/uses.js") {
		t.Error("the delta does not say that the copy is gone", next.Delta)
	}
	_, err := Cite(t.Context(), r.repo, next.Index, "src/copy.js", 0, 1)
	refused(t, err, "path_not_indexed")
	h, err := ReadHistory(t.Context(), r.repo, next.Index, HistoryLimits{List: 10, Commits: 10})
	if err != nil {
		t.Fatal(err)
	}
	if !h.withheld("src/copy.js") {
		t.Error("the history tells about the copy")
	}
	// Without the held file nothing says any more what the copy was.
	back := r.update(next, r.commit(tree{"evaluation/answer.js": nil}))
	if _, ok := back.Index.Files["src/copy.js"]; !ok {
		t.Error("the file does not come back")
	}
}

// Nobody can leave the rules out with a policy of their own, and an index that was made under other rules is not used again.
func TestTheEvaluationRulesAreBoundToEveryIndex(t *testing.T) {
	t.Parallel()
	r := newRepo(t)
	rev := r.commit(with(base, tree{"evaluation/answer.js": "export const secretAnswer = 42;\n"}))
	own := DefaultPolicy()
	own.Exclude = own.Exclude[:1]
	b, err := Build(t.Context(), r.repo, Options{Name: name, Rev: rev, Policy: own})
	if err != nil {
		t.Fatal(err)
	}
	if _, ok := b.Index.Files["evaluation/answer.js"]; ok || b.Index.Extractor.Evaluation != evalpath.Digest() {
		t.Error("a policy opened evaluation content")
	}
	claimed := DefaultPolicy()
	claimed.Evaluation = strings.Repeat("0", 64)
	rules, err := claimed.Compile()
	if err != nil {
		t.Fatal(err)
	}
	plain, err := DefaultPolicy().Compile()
	if err != nil {
		t.Fatal(err)
	}
	same2(t, "a claimed digest", rules.Digest(), plain.Digest())
	if d, err := digestOf(DefaultPolicy()); err != nil || d == plain.Digest() {
		t.Error("the digest of the policy does not cover the evaluation rules")
	}
}

// A caller through a value has no edge. The answer has to say so, or "nothing is affected" is read as true.
func TestImpactCountsTheCallsThatMayLeadToAMethod(t *testing.T) {
	t.Parallel()
	calls := func(x *Index, starts ...string) string {
		return canonical(t, impactOf(t, x, DefaultImpact, starts...).PossibleCalls)
	}
	x := indexOf(t, tree{
		"m/__init__.py": "",
		"m/a.py":        "class M:\n    def lookup(self): ...\n    def other(self): ...\nclass N(M): ...\nstore = M()\ndef top():\n    M().lookup()\n",
		"m/b.py": "from m.a import store, N\nfrom m import a\ndef g(memory, lookup):\n    store.lookup()\n    memory.lookup()\n    a.store.lookup()\n" +
			"    memory.x.lookup()\n    N.lookup(store)\n    lookup()\n",
		"src/a.js":   "export class M { lookup() {} find() {} }\nexport const store = new M();\nexport function f() { store.lookup(); }\n",
		"src/b.ts":   "import { store } from './a.js';\nexport function g(m, Map) { store.lookup(); m?.lookup(); Map.lookup(); }\n",
		"Cargo.toml": "[package]\nname = \"x\"\n",
		"src/lib.rs": "pub trait T { fn lookup() {} fn run(&self) {} }\npub struct S;\nimpl T for S {}\n" +
			"pub fn f<U: T>(s: S) { S::lookup(); U::lookup(); <S as T>::lookup(); assert!(s.lookup()); assert!(<S>::lookup()); assert!(U::lookup()); s.other(); }\n",
	})
	same2(t, "python", calls(x, "m/a.py#M.lookup"), `[{"calls":6,"files":2,"name":"lookup"}]`)
	same2(t, "javascript", calls(x, "src/a.js#M.lookup"), `[{"calls":4,"files":2,"name":"lookup"}]`)
	same2(t, "rust", calls(x, "src/lib.rs#T.lookup"), `[{"calls":6,"files":1,"name":"lookup"}]`)
	same2(t, "a file", calls(x, "m/a.py"), `[{"calls":6,"files":2,"name":"lookup"}]`)
	for _, none := range []string{"m/a.py#M.other", "src/a.js#M.find", "src/lib.rs#T.run"} {
		same2(t, none, calls(x, none), "[]")
		if strings.Contains(canonical(t, impactOf(t, x, DefaultImpact, none)), "possible_calls") {
			t.Error("an answer without such a call differs from the one of the first implementation")
		}
	}
	// The count of a file has every such call, so the map does not call the area complete.
	same2(t, "counted", []int{x.Files["m/b.py"].UnresolvedMemberCalls, x.Files["src/b.ts"].UnresolvedMemberCalls}, []int{6, 3})
	same2(t, "names", x.Files["m/b.py"].MemberCalls, Counts{"lookup": 5}) // lookup() alone names no member
	r, err := Report(x, nil, []string{"m/a.py#M.lookup"}, DefaultImpact, MapOptions{Depth: 2})
	if err != nil || !slices.Contains(r.Gaps, "calls_on_values") || len(r.Facts.PossibleCalls) != 1 {
		t.Error("the report hides them", err)
	}
	// What is reached is asked for as well: a method can stand between the change and its callers.
	x = indexOf(t, tree{"src/a.js": "function low() {}\nexport class M { save() { low(); } }\n", "src/b.js": "export const go = (m) => m.save();\n"})
	// A call on an imported value is known as one only through the file that defines it.
	r2 := newRepo(t)
	old := r2.build(r2.commit(tree{"src/a.js": "export class M { save() {} }\nexport const store = new M();\n", "src/b.js": "import { store } from './a.js';\nstore.save();\nstore.save();\nstore.x.save();\n"}))
	same2(t, "before", calls(old.Index, "src/a.js#M.save"), `[{"calls":3,"files":1,"name":"save"}]`)
	same2(t, "reused facts", canonical(t, r2.update(old, r2.commit(tree{"src/c.js": "export const c = 1;\n"})).Index.Files["src/b.js"]), canonical(t, old.Index.Files["src/b.js"]))
	rev := r2.commit(tree{"src/a.js": "export class M { save() {} }\nexport class store { static save() {} }\n"})
	next := r2.update(old, rev)
	same2(t, "after", calls(next.Index, "src/a.js#M.save"), `[{"calls":1,"files":1,"name":"save"}]`)
	same2(t, "update", next.Digest, r2.build(rev).Digest)
	same2(t, "through a method", calls(x, "src/a.js#low"), `[{"calls":1,"files":1,"name":"save"}]`)
}
