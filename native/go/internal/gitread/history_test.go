package gitread

import (
	"context"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"reflect"
	"slices"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// past is a repository with a clock that moves one minute with each commit.
type past struct {
	t      *testing.T
	dir    string
	minute int
	author string
}

func newPast(t *testing.T) *past {
	p := &past{t: t, dir: t.TempDir(), author: "Jane Synthetic <jane.s@example.invalid>"}
	p.git("init", "-q", "-b", "main")
	return p
}

func (p *past) git(args ...string) string {
	p.t.Helper()
	who, mail, _ := strings.Cut(p.author, " <")
	at := fmt.Sprintf("2026-01-01T00:%02d:00Z", p.minute)
	cmd := exec.Command("git", append([]string{"-C", p.dir}, args...)...)
	cmd.Env = []string{"PATH=" + os.Getenv("PATH"), "HOME=/nonexistent", "GIT_CONFIG_NOSYSTEM=1", "GIT_CONFIG_GLOBAL=/dev/null", "GIT_AUTHOR_DATE=" + at, "GIT_COMMITTER_DATE=" + at,
		"GIT_AUTHOR_NAME=" + who, "GIT_AUTHOR_EMAIL=" + strings.TrimSuffix(mail, ">"), "GIT_COMMITTER_NAME=GitHub", "GIT_COMMITTER_EMAIL=noreply@example.invalid"}
	out, err := cmd.CombinedOutput()
	if err != nil {
		p.t.Fatalf("git %v: %v\n%s", args, err, out)
	}
	return strings.TrimSpace(string(out))
}

func (p *past) write(name, text string) {
	p.t.Helper()
	f := filepath.Join(p.dir, name)
	if err := os.MkdirAll(filepath.Dir(f), 0o755); err != nil {
		p.t.Fatal(err)
	}
	if err := os.WriteFile(f, []byte(text), 0o644); err != nil {
		p.t.Fatal(err)
	}
}

func (p *past) commit(subject string) string {
	p.t.Helper()
	p.minute++
	p.git("add", "-A")
	p.git("commit", "-q", "--allow-empty", "--cleanup=verbatim", "-m", subject)
	return p.git("rev-parse", "HEAD")
}

func (p *past) history(rev string, o HistoryOptions) []Commit {
	p.t.Helper()
	if o.MaxCommits == 0 {
		o.MaxCommits = 1000
	}
	all, err := Repo{p.dir}.History(p.t.Context(), rev, o)
	if err != nil {
		p.t.Fatal(err)
	}
	return all
}

func states(all []Commit) string {
	out := []string{}
	for _, c := range all {
		out = append(out, string(c.State))
	}
	return strings.Join(out, " ")
}

func TestHistoryOfRenamesAndMerges(t *testing.T) {
	t.Parallel()
	p := newPast(t)
	p.write("a.js", "one\n")
	p.write("same1", "twin\n")
	p.write("same2", "twin\n")
	p.write("empty", "")
	p.write("edited", strings.Repeat("line\n", 50))
	first := p.commit("first")
	for from, to := range map[string]string{"a.js": "dir/b.js", "same1": "other1", "same2": "other2", "empty": "void", "edited": "edited2"} {
		if to == "dir/b.js" {
			p.write("dir/x", "x\n")
		}
		p.git("mv", from, to)
	}
	p.write("edited2", strings.Repeat("line\n", 50)+"more\n")
	second := p.commit("rename")
	p.git("checkout", "-q", "-b", "side")
	p.write("dir/b.js", "side\n")
	p.write("only", "side\n")
	side := p.commit("side")
	p.git("checkout", "-q", "main")
	p.write("dir/b.js", "main\n")
	main := p.commit("main")
	p.minute++
	cmd := exec.Command("git", "-C", p.dir, "-c", "user.name=x", "-c", "user.email=x@example.invalid", "merge", "-q", "side")
	if cmd.Run() == nil {
		t.Fatal("no conflict")
	}
	p.write("dir/b.js", "both\n")
	merge := p.commit("merge")

	all := p.history(merge, HistoryOptions{})
	want := map[string][]Touch{
		// Only the resolved conflict belongs to the merge itself.
		merge: {{"M", "dir/b.js", ""}}, main: {{"M", "dir/b.js", ""}}, side: {{"M", "dir/b.js", ""}, {"A", "only", ""}},
		// Equal files, empty files and edited files are no certain renames.
		second: {
			{"R", "dir/b.js", "a.js"}, {"A", "dir/x", ""}, {"D", "edited", ""}, {"A", "edited2", ""}, {"D", "empty", ""}, {"A", "other1", ""}, {"A", "other2", ""},
			{"D", "same1", ""}, {"D", "same2", ""}, {"A", "void", ""},
		},
		first: {{"A", "a.js", ""}, {"A", "edited", ""}, {"A", "empty", ""}, {"A", "same1", ""}, {"A", "same2", ""}},
	}
	if len(all) != len(want) || all[0].ID != merge || len(all[0].Parents) != 2 || all[4].ID != first || all[4].Subject != "first" {
		t.Fatal(all)
	}
	for _, c := range all {
		if !reflect.DeepEqual(c.Touched, want[c.ID]) {
			t.Errorf("%s: got %v, want %v", c.Subject, c.Touched, want[c.ID])
		}
	}
}

func TestHistoryLimits(t *testing.T) {
	t.Parallel()
	p := newPast(t)
	for i := range 5 {
		p.write("a", strings.Repeat("x", i+1))
		p.commit("change")
	}
	all := p.history(p.git("rev-parse", "HEAD"), HistoryOptions{MaxCommits: 2})
	if states(all) != "read read over_limit over_limit over_limit" || all[2].Touched != nil || all[2].Subject != "" {
		t.Error(states(all))
	}
	all = p.history(all[0].ID, HistoryOptions{Since: all[2].Time})
	if states(all) != "read read read too_old too_old" {
		t.Error(states(all))
	}
	r := Repo{p.dir}
	for _, o := range []HistoryOptions{{}, {MaxCommits: -1}, {MaxCommits: MaxHistory + 1}, {MaxCommits: 1, Since: -1}} {
		if _, err := r.History(t.Context(), all[0].ID, o); wire.CodeOf(err) != "bad_history_limit" {
			t.Error(o, err)
		}
	}
	if _, err := r.History(t.Context(), "HEAD", HistoryOptions{MaxCommits: 1}); wire.CodeOf(err) != "bad_object_id" {
		t.Error(err)
	}
	if _, err := r.History(t.Context(), strings.Repeat("1", 40), HistoryOptions{MaxCommits: 1}); wire.CodeOf(err) != "git_failed" {
		t.Error(err)
	}
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	if _, err := r.History(ctx, all[0].ID, HistoryOptions{MaxCommits: 1}); wire.CodeOf(err) != "cancelled" {
		t.Error(err)
	}
}

func TestShallowCloneHasABoundary(t *testing.T) {
	t.Parallel()
	p := newPast(t)
	for i := range 4 {
		p.write("a", strings.Repeat("x", i+1))
		p.write("old", "same\n")
		p.commit("change")
	}
	clone := &past{t: t, dir: t.TempDir(), author: p.author}
	clone.git("clone", "-q", "--depth", "2", "file://"+p.dir, ".")
	all := clone.history(clone.git("rev-parse", "HEAD"), HistoryOptions{})
	// Git itself would say that the last commit added both files.
	if states(all) != "read boundary" || all[1].Touched != nil || len(all[0].Touched) != 1 {
		t.Error(all)
	}
}

func TestSubjectsHoldNoPeople(t *testing.T) {
	t.Parallel()
	p := newPast(t)
	other := "Zoe Q. Maker <4711+zoemaker@users.example.invalid>"
	cases := [][3]string{
		{p.author, "Fix by jane synthetic, thanks", "Fix by [name], thanks"},
		{p.author, "Ask jane.s or write to someone@example.invalid", "Ask [name] or write to [name]"},
		{p.author, "Thanks Zoe Q. Maker", "Thanks [name]"},
		{other, "Merge pull request #12 from zoemaker/fix-it", "Merge pull request #12 from [name]/fix-it"},
		{p.author, "Merge pull request #13 from a-stranger/x", "Merge pull request #13 from [name]/x"},
		{p.author, "Merge branch 'main' of https://git.example.invalid/zoe/app into x", "Merge branch 'main' of [name] into x"},
		{other, "zoemaker: ping @someone-else, not zoemakers", "[name]: ping [name], not zoemakers"},
		{"Al <al@example.invalid>", "Also al alone", "Also [name] alone"},
		{p.author, "First line\nstill the subject\n\nBody of Bob", "First line still the subject"},
		{p.author, "Bump actions/checkout@v4 on GitHub", "Bump actions/checkout@v4 on GitHub"},
	}
	for _, c := range cases {
		p.author = c[0]
		p.commit(c[1])
	}
	all := p.history(p.git("rev-parse", "HEAD"), HistoryOptions{})
	slices.Reverse(all)
	for i, c := range cases {
		if all[i].Subject != c[2] {
			t.Errorf("got %q, want %q", all[i].Subject, c[2])
		}
	}
}

func TestHistoryIsTheSameWithOtherWorkers(t *testing.T) {
	t.Parallel()
	p := newPast(t)
	// Many commits in one process: more than two batches.
	var in strings.Builder
	for i := range 2*historyBatch + 50 {
		fmt.Fprintf(&in, "commit refs/heads/main\ncommitter S <s@example.invalid> %d +0000\ndata 1\nx\nM 100644 inline f%d\ndata 3\n%03d\n", 1_700_000_000+i, i%7, i)
	}
	cmd := exec.Command("git", "-C", p.dir, "fast-import", "--quiet")
	cmd.Stdin = strings.NewReader(in.String())
	if out, err := cmd.CombinedOutput(); err != nil {
		t.Fatalf("%v %s", err, out)
	}
	rev := p.git("rev-parse", "main")
	want := p.history(rev, HistoryOptions{Workers: 1})
	if len(want) != 2*historyBatch+50 || len(want[449].Touched) != 1 {
		t.Fatal(len(want))
	}
	for _, n := range []int{0, 2, 9} {
		if !reflect.DeepEqual(p.history(rev, HistoryOptions{Workers: n}), want) {
			t.Error(n, "workers give another history")
		}
	}
}

func TestDamagedAnswersAreRefused(t *testing.T) {
	t.Parallel()
	id := strings.Repeat("a", 40)
	raw := ":100644 100644 " + id + " " + id + " M"
	for _, f := range [][]string{{"x"}, {raw, "a", ""}, {id, raw}, {id, ":100644 M", "a", ""}, {id, strings.TrimSuffix(raw, "M") + "R100", "a"}, {id, raw, "a", "stray", ""}} {
		if err := readTouched(make([]Commit, 1), map[string]int{id: 0}, f); wire.CodeOf(err) != "git_answer_malformed" {
			t.Error(f, err)
		}
	}
	if err := readTouched(make([]Commit, 1), map[string]int{id: 0}, []string{id, raw, "a", ""}); err != nil {
		t.Error(err)
	}
}
