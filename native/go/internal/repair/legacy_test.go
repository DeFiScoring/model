package repair

import (
	"os"
	"path/filepath"
	"reflect"
	"regexp"
	"slices"
	"strings"
	"testing"

	json "encoding/json/v2"

	"github.com/DeFiScoring/model/native/go/internal/orchestration"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// The files in testdata hold inputs with the answers of the first implementation at the revision in "source".

func load(t *testing.T, name string, into any) {
	t.Helper()
	b, err := os.ReadFile(filepath.Join("testdata", name+".json"))
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(b, into, json.MatchCaseInsensitiveNames(true)); err != nil {
		t.Fatal(name, err)
	}
}

// many stops a test that would compare nothing.
func many(t *testing.T, counts ...int) {
	t.Helper()
	for i, n := range counts {
		if n < 20 {
			t.Fatalf("list %d has only %d inputs", i, n)
		}
	}
}

func same(t *testing.T, what string, got, want any) {
	t.Helper()
	if !reflect.DeepEqual(got, want) {
		t.Errorf("%s:\n got %#v\nwant %#v", what, got, want)
	}
}

func TestPatchesEqualTheOldOnes(t *testing.T) {
	t.Parallel()
	var v struct {
		Diffs []struct {
			N           int
			Digest      string
			Count       int
			A, B        string
			Hunks       []Hunk
			Lines       int
			Diff, Fresh string
		}
		Paths   [][3]any
		Tree    struct{ Files, Blobs, Modes map[string]string }
		Patches []struct {
			Changes map[string]*string
			Task    struct {
				Target orchestration.Target
				Scope  orchestration.Scope
				Budget orchestration.Budget
			}
			Code     *string
			Spoil    []string
			Digest   string
			Problems []string
		}
		Whole []struct {
			Files []string
			Edges [][2]string
			Text  string
		}
	}
	load(t, "patch", &v)
	many(t, len(v.Diffs), len(v.Paths), len(v.Patches), len(v.Whole))
	for _, d := range v.Diffs {
		if d.N > 0 { // the table of the comparison is just small enough, and just too large
			h := Hunks("s\n"+numbered(d.N, 7)+"e\n", "s\n"+numbered(2001, 5)+"e\n")
			same(t, "large", []any{len(h), wire.MustDigest(h)}, []any{d.Count, d.Digest})
			continue
		}
		h := Hunks(d.A, d.B)
		same(t, "hunks", h, d.Hunks)
		back, err := ApplyHunks(d.A, h)
		same(t, "apply", []any{back, err}, []any{d.B, nil})
		same(t, "lines", ChangedLines(d.A, d.B), d.Lines)
		same(t, "diff", Unified("src/a b.mjs", &d.A, d.B), d.Diff)
		same(t, "new file", Unified("src/n.mjs", nil, d.B), d.Fresh)
	}
	// The old rules knew evaluation folders in a few places only. Everything they held back is still held back.
	below, more := regexp.MustCompile(`(?i)/(evals?|evaluations?)/`), 0
	for _, p := range v.Paths {
		path := p[0].(string)
		was, is := p[2] == 1.0, Restricted(path)
		if is && !was && below.MatchString(path) {
			more++
			was = true
		}
		same(t, path, []any{IsVerifier(path), is}, []any{p[1] == 1.0, was})
	}
	same(t, "newly held back", more, 15)
	tree := Tree{strings.Repeat("a", 40), v.Tree.Files, v.Tree.Blobs, v.Tree.Modes}
	for _, p := range v.Patches {
		made, err := MakePatch("example/a", tree.Commit, tree, p.Changes)
		if p.Code != nil || err != nil {
			same(t, "refusal", []any{p.Code != nil, wire.CodeOf(err)}, []any{true, deref(p.Code)})
			continue
		}
		if len(p.Spoil) > 0 {
			i := slices.IndexFunc(made.Files, func(f PatchFile) bool { return f.Path == p.Spoil[0] })
			switch f := &made.Files[i]; p.Spoil[1] {
			case "diff":
				f.Diff += "x"
			case "after":
				f.After += "x"
			case "mode":
				f.Mode = "100600"
			case "before_blob":
				if f.BeforeBlob != nil {
					f.BeforeBlob = nil
				} else {
					f.BeforeBlob = new(strings.Repeat("f", 40))
				}
			}
		}
		digest, err := made.Digest()
		same(t, "digest", []any{digest, err}, []any{p.Digest, nil})
		same(t, "problems", PatchProblems(made, Limits{"", p.Task.Target.Repo, p.Task.Target.BaseSHA, p.Task.Scope, p.Task.Budget}, tree), append([]string(nil), p.Problems...))
	}
	for _, w := range v.Whole {
		var files []PatchFile
		for _, p := range w.Files {
			files = append(files, PatchFile{Path: p})
		}
		var uses []Use
		for _, e := range w.Edges {
			uses = append(uses, Use{e[0], e[1]})
		}
		same(t, "question", WholeChange(files, uses), w.Text)
	}
}

func numbered(n, mod int) string {
	var b strings.Builder
	for i := range n {
		b.WriteString(string(rune('0'+i%mod)) + "\n")
	}
	return b.String()
}

func TestFailuresEqualTheOldOnes(t *testing.T) {
	t.Parallel()
	var v struct {
		Texts   [][2]string
		Frames  []struct{ Stack string }
		Classes []struct {
			Runs         []Run
			Order        []int
			CI           *CI
			Kind, Reason string
			Signatures   []string
			Evidence     string
			All          string
		}
		CI []struct {
			CI      CI
			Problem *string
		}
		Signatures []struct {
			T Test
			S Signature
		}
	}
	var raw struct{ Frames []any }
	load(t, "failure", &raw)
	b, _ := os.ReadFile("testdata/failure.json")
	if err := json.Unmarshal(b, &v, json.MatchCaseInsensitiveNames(true), json.WithUnmarshalers(json.UnmarshalFunc(func(b []byte, s *struct{ Stack string }) error { return nil }))); err != nil {
		t.Fatal(err)
	}
	many(t, len(v.Texts), len(raw.Frames), len(v.Classes), len(v.CI), len(v.Signatures))
	for _, x := range v.Texts {
		same(t, "normalize", Normalize(x[0]), x[1])
	}
	for _, x := range raw.Frames {
		row := x.([]any)
		got := []any{}
		for _, f := range Frames(row[0].(string)) {
			got = append(got, []any{f.Path, float64(f.Line), f.Name})
		}
		same(t, "frames "+row[0].(string), any(got), row[1])
	}
	for _, x := range v.Signatures {
		same(t, "signature", SignatureOf("test/a.test.mjs", x.T), x.S)
	}
	for _, x := range v.CI {
		same(t, "ci", CIProblem(&x.CI, "b"), deref(x.Problem))
	}
	for i, x := range v.Classes {
		var runs []Run
		for _, n := range x.Order {
			runs = append(runs, x.Runs[n])
		}
		c := Classify(runs, x.CI)
		digests, all := []string{}, ""
		for _, s := range c.Signatures {
			digests = append(digests, s.Digest)
		}
		for _, s := range FailuresOf(runs...) {
			all += s.Digest
		}
		same(t, "class", []any{i, c.Kind, c.Reason, digests, wire.MustDigest(c.Evidence), all[:min(400, len(all))]}, []any{i, x.Kind, x.Reason, x.Signatures, x.Evidence, x.All})
	}
	var p struct {
		Pairs []struct {
			A, B          Run
			Worse, Better []string
		}
	}
	load(t, "runs", &p)
	many(t, len(p.Pairs))
	for _, x := range p.Pairs {
		worse, better := CompareRuns(x.A, x.B)
		same(t, "compare", [][]string{append([]string{}, worse...), append([]string{}, better...)}, [][]string{x.Worse, x.Better})
	}
}

func TestHistoryEqualsTheOldOne(t *testing.T) {
	t.Parallel()
	var v struct {
		JSONL   string `json:"jsonl"`
		Records []struct {
			Record
			Digest string
		}
		Asks []struct {
			S       Signature
			Damaged int
			Hits    [][]any
		}
	}
	load(t, "history", &v)
	many(t, len(v.Records), len(v.Asks))
	dir := t.TempDir()
	for _, r := range v.Records {
		d, err := Remember(dir, r.Record)
		same(t, "digest", []any{d, err}, []any{r.Digest, nil})
	}
	// The file has the same bytes, so both programs can use it.
	b, err := os.ReadFile(historyFile(dir))
	if err != nil || !strings.HasPrefix(v.JSONL, string(b)) || len(b) < 1000 {
		t.Fatal("the stored lines differ", err)
	}
	if err := os.WriteFile(historyFile(dir), []byte(v.JSONL), 0o600); err != nil {
		t.Fatal(err)
	}
	for _, a := range v.Asks {
		hits, damaged, err := Similar(dir, a.S)
		if err != nil {
			t.Fatal(err)
		}
		got := [][]any{}
		for _, h := range hits {
			got = append(got, []any{h.Similarity, h.Exact, wire.MustDigest(h.Record)})
		}
		same(t, "similar", []any{damaged, got}, []any{a.Damaged, a.Hits})
	}
}

func TestEditsAndSearchEqualTheOldOnes(t *testing.T) {
	t.Parallel()
	var v struct {
		Edits [][]any
		Mins  []struct {
			N     int
			Need  []int
			Odd   bool
			Least []int
			Asked int
		}
	}
	load(t, "generate", &v)
	many(t, len(v.Edits), len(v.Mins))
	for _, x := range v.Edits {
		got := []any{}
		for _, e := range LineEdits(x[0].(string)) {
			got = append(got, []any{map[string]float64{"operator": 0, "property_name": 1}[e.Rule], e.Text})
		}
		same(t, "edits", any(got), x[1])
	}
	for _, x := range v.Mins {
		all := make([]int, x.N)
		for i := range all {
			all[i] = i
		}
		asked := 0
		least := Minimize(all, func(lists [][]int) int {
			return slices.IndexFunc(lists, func(l []int) bool {
				asked++
				return !slices.ContainsFunc(x.Need, func(n int) bool { return !slices.Contains(l, n) }) && (!x.Odd || len(l)%2 == 0 || len(l) <= len(x.Need))
			})
		})
		same(t, "minimize", []any{least, asked}, []any{x.Least, x.Asked})
	}
}
