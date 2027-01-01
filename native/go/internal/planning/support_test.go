package planning

import (
	"fmt"
	"maps"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/index"
	"github.com/DeFiScoring/model/native/go/internal/planning/synthetic"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Synthetic input for planning tests.

const (
	testRepo = "example/ledger"
	testAt   = "2026-06-01T00:00:00.000Z"
	testDay  = "2026-05-30T00:00:00.000Z"
	addedAt  = 1769904000000 // 1 February 2026
)

type obj = map[string]any

func with(o obj, more ...obj) obj {
	o = maps.Clone(o)
	for _, m := range more {
		maps.Copy(o, m)
	}
	return o
}

func issueBody(n int) string {
	return fmt.Sprintf("## Problem\n\nText %d.\n\nDepends on none.\nOwned paths · `src/area%d/`\n\n## Acceptance criteria\n\n- [ ] Result %d is tested.", n, n, n)
}

func doneBody(n int) string { return strings.Replace(issueBody(n), "- [ ]", "- [x]", 1) }

func anIssue(n int, more ...obj) obj {
	return with(obj{"number": n, "title": fmt.Sprintf("Issue %d", n), "body": issueBody(n), "state": "open", "state_reason": nil, "assignees": []any{}, "labels": []any{}, "milestone": nil, "created_at": testDay, "updated_at": testDay, "closed_at": nil}, more...)
}

func withBody(n int, body string, more ...obj) obj {
	return with(anIssue(n, obj{"body": body}), more...)
}

func aPull(n int, more ...obj) obj {
	return with(obj{
		"number": n, "title": fmt.Sprintf("Change %d", n), "body": "", "state": "open", "draft": false, "merged_at": nil, "merge_commit_sha": nil, "created_at": testDay, "updated_at": testDay, "closed_at": nil,
		"head": obj{"ref": fmt.Sprintf("topic/%d", n), "sha": strings.Repeat("a", 40), "repo": obj{"full_name": testRepo}}, "base": obj{"ref": "main", "sha": strings.Repeat("b", 40)},
		"files": pageOfItems(),
	}, more...)
}

func pageOfItems(items ...any) obj { return obj{"items": append([]any{}, items...), "complete": true} }

func inputOf(issues, pulls []obj, more ...obj) obj {
	list := func(l []obj) obj {
		out := []any{}
		for _, x := range l {
			out = append(out, x)
		}
		return pageOfItems(out...)
	}
	return with(obj{"repo": testRepo, "observed_at": testAt, "issues": list(issues), "pulls": list(pulls)}, more...)
}

// normalized goes through the bytes of a file, as every real input does.
func normalized(v any) (*Snapshot, error) {
	b, err := wire.Canonical(v)
	if err != nil {
		return nil, err
	}
	in, err := ReadInput(b)
	if err != nil {
		return nil, err
	}
	return Normalize(in)
}

func backlog(t testing.TB, issues, pulls []obj, more ...obj) *Snapshot {
	t.Helper()
	s, err := normalized(inputOf(issues, pulls, more...))
	if err != nil {
		t.Fatal(err)
	}
	return s
}

func issues(l ...obj) []obj { return l }

func kinds(r *Report, kind string) []Finding {
	return filter(r.Findings, func(f Finding) bool { return f.Kind == kind })
}

func texts(l []Finding, f func(Finding) string) []string {
	out := []string{}
	for _, x := range l {
		out = append(out, f(x))
	}
	slices.Sort(out)
	return out
}

func statusAndReason(f Finding) string { return f.Status + ":" + f.Reason }

// same compares two values by their canonical JSON.
func same(t testing.TB, what string, got, want any) {
	t.Helper()
	g, err := wire.Canonical(got)
	if err != nil {
		t.Fatal(err)
	}
	if w, err := wire.Canonical(want); err != nil || string(g) != string(w) {
		t.Errorf("%s:\n got %s\nwant %s", what, g, w)
	}
}

func isKind(t testing.TB, what string, err error, kind wire.Kind, code string) {
	t.Helper()
	if e, ok := err.(*wire.Error); !ok || e.Kind != kind || code != "" && e.Code != code {
		t.Errorf("%s: got %v, want %s %s", what, err, kind, code)
	}
}

// testRepository is a bare repository in a temporary directory.
type testRepository struct {
	dir, head string
	shas      map[int]string
}

func repository(t testing.TB, files map[string]string, commits ...synthetic.Commit) *testRepository {
	t.Helper()
	dir := t.TempDir()
	b, err := (&synthetic.Backlog{Files: files, Commits: commits}).BuildRepository(t.Context(), dir)
	if err != nil {
		t.Fatal(err)
	}
	return &testRepository{dir, b.Head, b.SHAs}
}

// commit adds one commit from fast-import commands such as "R old new" or "D path".
func (r *testRepository) commit(t testing.TB, message string, lines ...string) string {
	t.Helper()
	parent := runGit(t, r.dir, "", "rev-parse", "refs/heads/main")
	runGit(t, r.dir, fmt.Sprintf("commit refs/heads/main\ncommitter S <s@example.invalid> 1770000000 +0000\ndata %d\n%s\nfrom %s\n%s\n", len(message), message, parent, strings.Join(lines, "\n")), "fast-import", "--quiet")
	return runGit(t, r.dir, "", "rev-parse", "refs/heads/main")
}

func put(path, text string) string {
	return fmt.Sprintf("M 100644 inline %s\ndata %d\n%s", path, len(text), text)
}

func (r *testRepository) tryRead(t testing.TB, rev string, o ReadOptions) (*Facts, error) {
	o.Clone, o.Repo, o.Rev = r.dir, testRepo, rev
	return ReadRepository(t.Context(), o)
}

func (r *testRepository) read(t testing.TB, rev string, index *Index) *Facts {
	t.Helper()
	f, err := r.tryRead(t, rev, ReadOptions{Index: index})
	if err != nil {
		t.Fatal(err)
	}
	return f
}

// indexFor is a small code index with the published shape of dsi.code-index.v1.
func indexFor(t testing.TB, f *Facts, symbols, edges []obj) *Index {
	t.Helper()
	files, list := obj{}, []any{}
	for p, x := range f.Data.Files {
		files[p] = x
	}
	for _, e := range edges {
		list = append(list, with(obj{"confidence": 1, "basis": "import", "span": obj{"start": 0, "end": 1}, "source": e["from"].(obj)["path"]}, e))
	}
	if symbols == nil {
		symbols = []obj{}
	}
	b, err := wire.Canonical(obj{"index": obj{"schema": "dsi.code-index.v1", "repo": f.Data.Repo, "commit": f.Data.Commit, "extractor": index.Extractor,
		"files": files, "symbols": symbols, "edges": list, "unresolved": []any{}}})
	if err != nil {
		t.Fatal(err)
	}
	file := filepath.Join(t.TempDir(), "index")
	if err := os.WriteFile(file, []byte(wire.SHA256Hex(b)+"\n"+string(b)), 0o600); err != nil {
		t.Fatal(err)
	}
	x, err := ReadIndex(file)
	if err != nil {
		t.Fatal(err)
	}
	return x
}

func edge(kind, from, to string) obj {
	return obj{"type": kind, "from": obj{"path": from}, "to": obj{"path": to}}
}

func reconciled(t testing.TB, s *Snapshot, f *Facts, o ...ReconcileOptions) *Reconciled {
	t.Helper()
	r, err := Reconcile(t.Context(), s, f, append(o, ReconcileOptions{})[0])
	if err != nil {
		t.Fatal(err)
	}
	return r
}

func proposed(t testing.TB, s *Snapshot, r *Reconciled) *Changes {
	t.Helper()
	p, err := ProposeChanges(s, &r.Report)
	if err != nil {
		t.Fatal(err)
	}
	return &p.Changes
}

func scheduled(t testing.TB, items []WorkItem, o ...ScheduleOptions) *Planned {
	t.Helper()
	p, err := Schedule(items, append(o, ScheduleOptions{})[0])
	if err != nil {
		t.Fatal(err)
	}
	return p
}

func itemsOf(s *Snapshot) []WorkItem { l, _ := BacklogItems(s); return l }

func readiness(p *Planned) []string {
	out := []string{}
	for _, x := range p.Plan.Items {
		out = append(out, x.ID+" "+x.Readiness)
	}
	return out
}

func groups(p *Planned) [][]string {
	out := [][]string{}
	for _, g := range p.Plan.Groups {
		out = append(out, g.Items)
	}
	return out
}

func job(id string, deps []string, write Scopes, hours ...float64) WorkItem {
	x := WorkItem{ID: id, Title: id, Deps: deps, Write: write, Hours: &Hours{1, 2, 4}, Risk: "low"}
	if hours != nil {
		x.Hours = (*Hours)(hours)
	}
	return x
}

func request(title, kind string, targets ...string) Request {
	r := Request{Targets: targets}
	if title != "" {
		r.Title = &title
	}
	if kind != "" {
		r.Kind = &kind
	}
	return r
}

func forIssue(n int, kind string, targets ...string) Request {
	r := request("", kind, targets...)
	r.Issue = &n
	return r
}

func specOf(t testing.TB, q Request, c SpecContext) *BuiltSpec {
	t.Helper()
	b, err := BuildSpec(t.Context(), q, c)
	if err != nil {
		t.Fatal(err)
	}
	return b
}

func problems(t testing.TB, spec *Spec, s *Snapshot, f *Facts) []string {
	t.Helper()
	p, err := SpecProblems(t.Context(), spec, s, f, nil)
	if err != nil {
		t.Fatal(err)
	}
	return p
}
