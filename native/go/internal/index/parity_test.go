package index

import (
	"context"
	json "encoding/json/v2"
	"maps"
	"math/rand/v2"
	"os"
	"regexp"
	"slices"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/evalpath"
	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/jsre"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

func readVectors(t *testing.T, file string, into any) {
	t.Helper()
	b, err := os.ReadFile("testdata/" + file)
	if err == nil {
		err = json.Unmarshal(b, into, json.RejectUnknownMembers(true))
	}
	if err != nil {
		t.Fatal(err)
	}
}

func canonical(t *testing.T, v any) string {
	t.Helper()
	b, err := wire.Canonical(v)
	if err != nil {
		t.Fatal(err)
	}
	return string(b)
}

// asFirst takes out what the first implementation did not have: the names of the calls on values, and in the count of a file
// the calls that only the other files show to be on a value.
func asFirst(b *Built) {
	for p, f := range b.Index.Files {
		f.MemberCalls = nil
		if facts := b.Facts[p]; facts != nil {
			f.UnresolvedMemberCalls = facts.UnresolvedMemberCalls
		}
		b.Index.Files[p] = f
	}
}

func firstFacts(f *Facts) *Facts {
	c := *f
	c.MemberCalls = nil
	return &c
}

// Each input has the answer of the first implementation. About a third of them is damaged source.
func TestFactsEqualTheFirstImplementation(t *testing.T) {
	t.Parallel()
	var v struct {
		Source string `json:"source"`
		Cases  []struct {
			Path     string `json:"path"`
			Language string `json:"language"`
			Text     string `json:"text"`
			Answer   any    `json:"answer"`
		} `json:"cases"`
	}
	readVectors(t, "facts.v1.json", &v)
	if len(v.Cases) < 500 {
		t.Fatal("too few cases", len(v.Cases))
	}
	for i, c := range v.Cases {
		got, want := canonical(t, firstFacts(ExtractFacts(c.Path, c.Language, []byte(c.Text)))), canonical(t, c.Answer)
		if got != want {
			t.Errorf("case %d %s\n%s\nwant %s\ngot  %s", i, c.Language, c.Text, want, got)
		}
	}
}

// firstHeldout are the rules of the first implementation for evaluation content.
var firstHeldout = []string{
	"^(?:test/)?(?:evaluation|evals?)/", "^(?:apps|libs|packages|pkg)/(?:[^/]+/)?(?:evaluation|evals?)/",
	"(?:^|/)(?:held[-_]?out|holdouts?|answers|answer[_-]keys?|eval[_-]answers|blind)/", "^tools/intel/bench/", "^tools/intel/replay/data/",
	"(?:^|/)answer[_-]keys?(?:[^/a-z][^/]*)?$",
}

// firstPolicy is the digest of the policy with the rules of the first implementation.
func firstPolicy(t *testing.T) string {
	t.Helper()
	p := DefaultPolicy()
	// Its policy file had these rules in it. Here they are in evalpath, and no policy file can leave them out.
	if slices.ContainsFunc(p.Exclude, func(r Rule) bool { return r.Reason == "restricted-heldout" }) {
		t.Fatal("the rules for evaluation content are in two places")
	}
	p.Exclude = slices.Insert(p.Exclude, 0, Rule{firstHeldout, "restricted-heldout"})
	// It read neither Python nor Rust. Nothing else in the policy is new.
	p.Languages = slices.DeleteFunc(p.Languages, func(l LanguageRule) bool {
		return slices.Contains([]string{"python", "rust", "cargo", "go", "go-mod"}, l.Name)
	})
	added := []string{`(?:^|/)(?:site-packages|\.venv)/`, `(?:^|/)__pycache__/`, `_pb2(?:_grpc)?\.py$`, `(?:^|/)target/(?:debug|release|doc)/`}
	for i := range p.Exclude {
		p.Exclude[i].Patterns = slices.DeleteFunc(slices.Clone(p.Exclude[i].Patterns), func(x string) bool { return slices.Contains(added, x) })
	}
	return wire.MustDigest(p)
}

// Whole repositories over three revisions: the index without the extractor, the facts, the delta and impact answers.
func TestIndexesEqualTheFirstImplementation(t *testing.T) {
	t.Parallel()
	var v struct {
		Source       string `json:"source"`
		Repositories [][]struct {
			Files  tree   `json:"files"`
			Commit string `json:"commit"`
			Index  string `json:"index"`
			Facts  string `json:"facts"`
			Edges  int    `json:"edges"`
			Delta  any    `json:"delta"`
			Asks   []struct {
				Start  []string `json:"start"`
				Min    float64  `json:"min"`
				Depth  int      `json:"depth"`
				Answer string   `json:"answer"`
			} `json:"asks"`
		} `json:"repositories"`
	}
	readVectors(t, "repositories.v1.json", &v)
	first, copies := firstPolicy(t), 0
	for i, revisions := range v.Repositories {
		r := newRepo(t)
		var cur *Built
		for k, s := range revisions {
			if got := r.commit(s.Files); got != s.Commit {
				t.Fatal("another commit", i, k, got)
			}
			if k == 0 {
				cur = r.build(s.Commit)
			} else {
				cur = r.update(cur, s.Commit)
			}
			// By chance one of these repositories has the text of evals/secret.js in src/lib/index.js as well. The first implementation showed it.
			if i == 3 && k > 0 {
				copies++
				if _, shown := cur.Index.Files["src/lib/index.js"]; shown || !slices.Contains(cur.Index.Excluded, Excluded{"src/lib/index.js", "restricted-heldout"}) {
					t.Error("a copy of evaluation content is in the index")
				}
				continue
			}
			if k > 0 {
				same2(t, "delta", canonical(t, cur.Delta), canonical(t, s.Delta))
			}
			facts := FactsByPath{}
			for p, f := range cur.Facts {
				facts[p] = firstFacts(f)
			}
			old := *cur.Index
			old.Files = maps.Clone(old.Files)
			asFirst(&Built{Index: &old, Facts: cur.Facts})
			plain, err := wire.Generic(&old)
			if err != nil {
				t.Fatal(err)
			}
			delete(plain.(map[string]any), "extractor")
			bound := DefaultPolicy()
			bound.Evaluation = evalpath.Digest()
			same2(t, "policy", cur.Index.PolicyDigest, wire.MustDigest(bound))
			plain.(map[string]any)["policy_digest"] = first
			if wire.MustDigest(plain) != s.Index || wire.MustDigest(facts) != s.Facts || len(cur.Index.Edges) != s.Edges {
				t.Errorf("repository %d revision %d has another index, %d of %d edges", i, k, len(cur.Index.Edges), s.Edges)
			}
			for _, a := range s.Asks {
				answer, err := wire.Generic(impactOf(t, cur.Index, ImpactOptions{a.Min, a.Depth}, a.Start...))
				if err != nil {
					t.Fatal(err)
				}
				delete(answer.(map[string]any), "possible_calls")
				same2(t, "impact", wire.MustDigest(answer), a.Answer)
			}
		}
	}
	if copies != 2 {
		t.Error("the recorded answers changed", copies)
	}
}

func TestOwnJSONIsCanonical(t *testing.T) {
	t.Parallel()
	r := newRepo(t)
	b := r.build(r.commit(with(base, tree{
		"src/\uffee.js": "export const a = \"/api/v1/<x>&\";\n", "src/😀.js": "import \"./\\u0001\\b\u2028\u007f.js\";\nmodule.exports = 1;\n",
		"migrations/2.sql": "ALTER TABLE scores RENAME TO 1;\nALTER TABLE scores RENAME TO b;\nCREATE TABLE\n",
	})))
	if want := wire.MustDigest(b.Index); b.Digest != want {
		t.Error("index", b.Digest, want)
	}
	if want := wire.MustDigest(b.Facts); b.FactsDigest != want {
		t.Error("facts", b.FactsDigest, want)
	}
	p := DefaultPolicy()
	if d, err := digestOf(p); err != nil || d != wire.MustDigest(p) {
		t.Error("policy", err)
	}
	// The first implementation gave this digest for the same policy file without the rule for native/python/eval.
	same2(t, "policy", firstPolicy(t), "c8b193586539ec4ea05840a04a6e0634db4b74ff2056bd2b9c927a0c7723a51d")
}

// randomText joins pieces that the rule under test cares about.
func randomText(r *rand.Rand, pieces []string) string {
	var b strings.Builder
	for range 1 + r.IntN(14) {
		b.WriteString(pieces[r.IntN(len(pieces))])
	}
	return b.String()
}

func TestFastRulesFindWhatTheExpressionsFind(t *testing.T) {
	t.Parallel()
	r := rand.New(rand.NewPCG(1, 2))
	path := jsre.Compile(`(?<![\w@/.-])(?:\.{1,2}\/)*[\w.-]+(?:\/[\w.[\]-]+)+\.[A-Za-z]\w{0,9}(?![\w/])`, "")
	starts := jsre.Compile(`^\s*(?:--[^\n]*\n\s*)*(?:SELECT|INSERT|UPDATE|DELETE|WITH|REPLACE)\b`, "i")
	shape := jsre.Compile(`\bSELECT\b[\s\S]*\bFROM\b|\b(?:INSERT|REPLACE)\b[\s\S]*\bINTO\b|\bUPDATE\b[\s\S]*\bSET\b|\bDELETE\s+FROM\b`, "i")
	prose := jsre.Compile(`^\s*[A-Z][a-z]`, "")
	fence := jsre.Compile("^ {0,3}(`{3,}|~{3,})", "")
	found, queries := 0, 0
	for range 12_000 {
		text := randomText(r, []string{"a", "b9", "_", "/", "/", ".", ".", "..", "./", "../", ".js", ".j", "-", "[", "]", "@", " ", "é", "\n", ".abcdefghij", ".abcdefghijk", "x/y.ts"})
		var want []foundAt
		for _, m := range path.FindAll(text) {
			want = append(want, foundAt{m.Text, m.Start})
		}
		var got []foundAt
		for _, m := range mentions(text) {
			got = append(got, foundAt(m))
		}
		if !slices.Equal(got, want) {
			t.Fatalf("%q: got %v, want %v", text, got, want)
		}
		found += len(got)

		text = randomText(r, []string{"SELECT", "select", "Select", "FROM", "from", " ", " ", "\n", "\u00a0", "--", "INSERT", "INTO", "UPDATE", "SET", "set", "DELETE", "Delete", "WITH", "REPLACE", "x", "_", "1", ",", "é"})
		if r.IntN(2) == 0 {
			text = "select" + text + " from"
		}
		is := starts.Test(text) && shape.Test(text) && !prose.Test(text)
		if looksLikeSQL(text) != is {
			t.Fatalf("%q: SQL is %v", text, is)
		}
		if is {
			queries++
		}

		text = randomText(r, []string{" ", "`", "``", "~", "~~", "x"})
		run := ""
		if m := fence.Find(text); m != nil {
			run = m.Groups[1].Text
		}
		if fenceOf(text) != run {
			t.Fatalf("%q: fence %q, want %q", text, fenceOf(text), run)
		}
	}
	if found < 1000 || queries < 1000 {
		t.Error("the texts are too poor", found, queries)
	}
}

type foundAt struct {
	value string
	at    int
}

// The rules are regular expressions. Here the part about folders is said in plain code.
func TestEvaluationFoldersInPlainWords(t *testing.T) {
	t.Parallel()
	first := []*jsre.RE{}
	for _, p := range firstHeldout {
		first = append(first, jsre.Compile(p, "i"))
	}
	rules, err := DefaultPolicy().Compile()
	if err != nil {
		t.Fatal(err)
	}
	r := rand.New(rand.NewPCG(5, 6))
	names := []string{"src", "SRC", "s", "sr", "sx", "srx", "srcs", "docs", "Docs", "d", "do", "doc", "dx", "dox", "docx", "docs2", "x", "test", "pkg", "apps", "evaluation", "evaluation", "Evaluation", "evals", "eval", "evaluations", "evaluator"}
	seen := map[bool]int{}
	for range 20_000 {
		parts := []string{}
		for range 1 + r.IntN(4) {
			parts = append(parts, names[r.IntN(len(names))])
		}
		path, want := strings.Join(parts, "/")+[]string{"/a.js", "/a.md"}[r.IntN(2)], false
		for i, s := range parts {
			switch strings.ToLower(s) {
			case "eval", "evals", "evaluations", "evaluation":
				method := i == 1 && parts[0] == "docs" && s == "evaluation" && strings.HasSuffix(path, ".md")
				want = want || !method
			}
		}
		old := slices.ContainsFunc(first, func(p *jsre.RE) bool { return p.Test(path) })
		got := rules.Excluded(gitread.Entry{ValidPath: true, Mode: "100644", Type: "blob", Path: path, Bytes: 1}) == "restricted-heldout"
		if got != (want || old) {
			t.Fatal(path, got)
		}
		seen[want]++
	}
	if seen[true] < 1000 || seen[false] < 1000 {
		t.Error("the paths are too poor", seen)
	}
}

func TestBothPatternEnginesAgree(t *testing.T) {
	t.Parallel()
	r := rand.New(rand.NewPCG(3, 4))
	rules, err := DefaultPolicy().Compile()
	if err != nil {
		t.Fatal(err)
	}
	pieces := []string{"/", "/", "eval", "evals", "Evaluation", "test", "packages", "pkg", "held", "out", "-", "_", "holdout", "s", "answers", "answer", "key", "blind", ".env", ".", "npmrc", "id_rsa", ".pem", "node_modules", "vendor", "dist", ".min.js", ".map", "package-lock.json", "tools/intel/bench/", ".js", ".TS", ".md", "package.json", ".github/workflows/", "x.yml", "a"}
	hits := 0
	for range 4_000 {
		path := randomText(r, pieces)
		for _, list := range [][]compiledRule{rules.exclude, rules.languages} {
			for _, rule := range list {
				for _, p := range rule.patterns {
					if p.fast == nil {
						t.Fatal("no fast pattern in", rule.name)
					}
					a, b := p.match(path, true), p.match(path, false)
					if a != b {
						t.Fatalf("%q %s: %v and %v", path, rule.name, a, b)
					}
					if a {
						hits++
					}
				}
			}
		}
	}
	if hits < 1000 {
		t.Error("the paths are too poor", hits)
	}
}

func TestNumberOfWorkersChangesNothing(t *testing.T) {
	t.Parallel()
	r := newRepo(t)
	files := tree{}
	for i := range 60 {
		files["src/"+strings.Repeat("m", i+1)+".js"] = "import { a } from \"./" + strings.Repeat("m", (i*7)%60+1) + ".js\";\nexport const a = () => a2();\nfunction a2() { return `SELECT x FROM t" + strings.Repeat("x", i) + "`; }\n"
	}
	rev := r.commit(files)
	want := r.build(rev)
	for _, n := range []int{1, 2, 7, 100} {
		b, err := Build(t.Context(), r.repo, Options{Name: name, Rev: rev, Workers: n})
		if err != nil || b.Digest != want.Digest || b.FactsDigest != want.FactsDigest {
			t.Error(n, "workers give another index", err)
		}
	}
}

func TestCancelledAndBrokenBuilds(t *testing.T) {
	t.Parallel()
	r := newRepo(t)
	rev := r.commit(base)
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	_, err := Build(ctx, r.repo, Options{Name: name, Rev: rev})
	refused(t, err, "cancelled")
	_, err = parseAll(ctx, r.repo, []parseJob{{path: "a.js", language: "javascript", blob: strings.Repeat("1", 40)}}, 2)
	refused(t, err, "cancelled")
	_, err = parseAll(t.Context(), r.repo, []parseJob{{path: "a.js", language: "javascript", blob: strings.Repeat("1", 40)}}, 2)
	refused(t, err, "object_missing")
	_, err = Build(t.Context(), gitread.Repo{Dir: t.TempDir()}, Options{Name: name, Rev: "HEAD"})
	refused(t, err, "unknown_revision")
	_, err = Build(t.Context(), r.repo, Options{Name: name, Rev: rev, Policy: &Policy{}})
	refused(t, err, "bad_index_policy")
	bad := DefaultPolicy()
	bad.Exclude[0].Patterns[0] = "("
	_, err = Build(t.Context(), r.repo, Options{Name: name, Rev: rev, Policy: bad})
	refused(t, err, "bad_index_policy")
}

// Another grammar can give other facts, so the extractor names the versions, and this test keeps the names true.
func TestParserVersionNamesTheGrammars(t *testing.T) {
	t.Parallel()
	mod, err := os.ReadFile("../../go.mod")
	if err != nil {
		t.Fatal(err)
	}
	version := func(module string) string {
		m := regexp.MustCompile(`tree-sitter/` + module + ` v(\S+)`).FindSubmatch(mod)
		if m == nil {
			t.Fatal("no", module)
		}
		return string(m[1])
	}
	same2(t, "versions", ParserVersion, "2+core-"+version("go-tree-sitter")+"+javascript-"+version("tree-sitter-javascript")+"+typescript-"+version("tree-sitter-typescript")+"+python-"+version("tree-sitter-python")+"+rust-"+version("tree-sitter-rust"))
	if len(Extractor.Digest) != 64 {
		t.Error("no digest")
	}
}

func TestSyntax(t *testing.T) {
	t.Parallel()
	const text = "// é\nexport function go(a) {\n  if (a) throw new Error(\"😀\");\n}\n"
	s, ok := Parse(text, "javascript")
	if !ok || s.Root().Kind() != "program" || s.Root().HasError() || s.Root().Parent().OK() {
		t.Fatal("no tree")
	}
	var throw Syn
	kinds := []string{}
	for n := range s.Root().All() {
		if n.Kind() == "throw_statement" {
			throw = n
		}
		if n.Named() {
			kinds = append(kinds, n.Kind())
		}
	}
	if throw.Text() != "throw new Error(\"😀\");" || throw.StartRow() != 2 || throw.EndRow() != 2 || throw.Parent().Kind() != "if_statement" {
		t.Error(throw.Text(), throw.StartRow(), throw.Parent().Kind())
	}
	if kinds[0] != "program" || kinds[1] != "comment" || len(kinds) < 12 {
		t.Error(kinds)
	}
	for n := range throw.All() {
		if n.Start() < throw.Start() || n.End() > throw.End() {
			t.Error("a node outside", n.Kind())
		}
	}
	condition := throw.Parent().Field("condition")
	if condition.Text() != "(a)" || throw.Parent().Field("consequence") != throw || condition.Field("nothing").OK() || throw.Field("condition").OK() {
		t.Error("fields")
	}
	// "No node" is safe everywhere.
	var none Syn
	for range none.All() {
		t.Error("a node in nothing")
	}
	if none.Kind() != "" || none.Text() != "" || none.Parent().OK() || none.Field("x").OK() || none.Is("") || none.EndRow() != 0 {
		t.Error("no node")
	}
	if _, ok := Parse("x", "cobol"); ok {
		t.Error("another language")
	}
	if s, _ := Parse("é = (;\n", "javascript"); !s.Root().HasError() {
		t.Error("damaged source has no error")
	}
}

func TestThePythonAndRustGrammarsFitTheParser(t *testing.T) {
	t.Parallel()
	for language, c := range map[string]struct{ text, damaged, kind, name string }{
		"python": {"# é\nasync def größe(x):\n    return x\n", "def (:\n", "function_definition", "größe"},
		"rust":   {"// 😀\npub async fn total(x: u8) -> u8 { x }\n", "fn (;", "function_item", "total"},
	} {
		s, ok := Parse(c.text, language)
		if !ok || s.Root().HasError() {
			t.Fatal(language, "is not read")
		}
		var name Syn
		for n := range s.Root().All() {
			if n.Is(c.kind) {
				name = n.Field("name")
			}
		}
		if name.Text() != c.name || c.text[name.Start():name.End()] != c.name {
			t.Error(language, name.Text())
		}
		if s, ok := Parse(c.damaged, language); !ok || !s.Root().HasError() {
			t.Error(language, "damaged source has no error")
		}
	}
}

func TestDecode(t *testing.T) {
	t.Parallel()
	for in, want := range map[string]string{
		`a\n\t\r\\\'\q`: "a\n\t\r\\'q", `\x41\u0042\u{43}`: "ABC", `\ud83d\ude00`: "😀", `\u{1F600}`: "😀", `\u{110000}`: `\u{110000}`, `\xzz`: `\xzz`,
		"a\\\nb": "ab", `\u{}`: "u{}", `\`: "", `\x`: "x", "\\é😀": "é😀",
	} {
		if got := decode(in); got != want {
			t.Errorf("%q: got %q, want %q", in, got, want)
		}
	}
}

func FuzzExtractFacts(f *testing.F) {
	for _, c := range jsCases {
		f.Add(c.language, c.text)
	}
	for _, c := range sqlCases {
		f.Add("sql", c.text)
	}
	f.Add("markdown", "# a\n```\n# b\n")
	f.Add("workflow", "run: npm run x # y\n")
	f.Add("manifest", `{"scripts":{"a":"b/c.js"}}`)
	f.Fuzz(func(t *testing.T, language, text string) {
		x := ExtractFacts("src/a.js", language, []byte(text))
		if x.Unreadable != "" {
			return
		}
		if _, err := digestOf(x); err != nil {
			t.Error("not canonical", err)
		}
		for _, s := range x.Symbols {
			if s.Span.Start < 0 || s.Span.End > len(text) || s.Span.Start > s.Span.End || s.Span.Line < 1 || s.Span.EndLine < s.Span.Line {
				t.Error("span", s)
			}
		}
	})
}

// Other programs accept an index by the name and version of its extractor. So other vectors need another version: raise it, and enter it here
// with the new digest. Never change the digest of a version that has been published.
func TestOtherVectorsNeedAnotherVersion(t *testing.T) {
	t.Parallel()
	published := map[string]string{
		"2": "51c0da80e8cb2bdfcfb26687398bb9ed8892ac32117a8d4ccb7523f111f17ff2",
		"3": "51c0da80e8cb2bdfcfb26687398bb9ed8892ac32117a8d4ccb7523f111f17ff2", // the same answers, but fewer files: the rules of evalpath
		"4": "fe394ef19a7efa3c0e5688450b9d4f1347346053a6ac91e0f314b42902174a8a", // the same answers for the languages of the first implementation, and Python and Rust
		"5": "949ca923ab0e284220c9e5cc6b4bc73cef12d568f82dca2db18184008b3e80b7", // Go symbols and the cross-language v5 fixture
	}
	parts := []any{ParserVersion}
	vectors := []string{"facts.v1.json", "repositories.v1.json", "slices.v1.json"}
	if Extractor.Version == "5" {
		vectors = append(vectors, "interop.v5.json")
	}
	for _, file := range vectors {
		b, err := os.ReadFile("testdata/" + file)
		if err != nil {
			t.Fatal(err)
		}
		parts = append(parts, file, wire.SHA256Hex(b))
	}
	same2(t, "vectors of version "+Extractor.Version, wire.MustDigest(parts), published[Extractor.Version])
}
