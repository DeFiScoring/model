package index

import (
	"context"
	"os/exec"
	"slices"
	"strconv"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

func (r *testRepo) history(x *Index, l HistoryLimits) *History {
	r.t.Helper()
	h, err := ReadHistory(r.t.Context(), r.repo, x, l)
	if err != nil {
		r.t.Fatal(err)
	}
	return h
}

func (r *testRepo) amend(subject string) string {
	r.t.Helper()
	r.git("commit", "-q", "--amend", "--allow-empty", "--cleanup=verbatim", "-m", subject)
	return r.git("rev-parse", "HEAD")
}

func filesOf(t *testing.T, h *History, targets ...string) *FilesHistory {
	t.Helper()
	f, err := h.Files(targets)
	if err != nil {
		t.Fatal(err)
	}
	return f
}

func overviewOf(t *testing.T, h *History) *HistoryOverview {
	t.Helper()
	o, err := h.Overview()
	if err != nil {
		t.Fatal(err)
	}
	return o
}

func ids(f FileHistory) []string {
	out := []string{}
	for _, c := range f.Commits {
		out = append(out, c.Commit)
	}
	return out
}

func gapCount(s HistoryScope, reason string) int {
	for _, g := range s.Gaps {
		if g.Reason == reason {
			return g.Count
		}
	}
	return 0
}

func TestHistoryFollowsCertainRenames(t *testing.T) {
	t.Parallel()
	r := newRepo(t)
	const text = "export const a = 1;\n"
	old := r.commit(tree{"src/b.js": "an earlier file\n"})
	r.commit(tree{"src/b.js": nil})
	added := r.commit(tree{"src/a.js": text})
	moved := r.commit(tree{"src/a.js": nil, "src/b.js": text})
	r.commit(tree{"src/other.js": "1;\n"})
	edited := r.commit(tree{"src/b.js": text + "export const b = 2;\n"})
	x := r.build(edited).Index
	h := r.history(x, DefaultHistory)
	f := filesOf(t, h, "src/b.js#b").Files[0]
	same2(t, "commits", ids(f), []string{edited, moved, added})
	same2(t, "names", f.Names, []string{"src/b.js", "src/a.js"})
	same2(t, "symbol", f.Symbol, "b")
	if f.Commits[1].Status != "R" || f.Commits[1].RenamedFrom != "src/a.js" || f.Commits[2].Name != "src/a.js" || *f.Commits[0].At != wire.FormatUTC(1_767_225_600_000) {
		t.Error(f.Commits)
	}
	// The earlier file with this name was added and removed: it is counted and not mixed in.
	if f.ElsewhereSameName != 2 || slices.Contains(ids(f), old) {
		t.Error(f.ElsewhereSameName)
	}
	if o := overviewOf(t, h); !o.Complete || len(o.Gaps) != 0 || *o.LastChanges[0].Commit != edited || o.LastChanges[0].Status != "M" {
		t.Error(o)
	}
	for target, code := range map[string]string{"src/a.js": "path_not_indexed", "src/b.js#none": "symbol_not_indexed"} {
		_, err := h.Files([]string{target})
		refused(t, err, code)
	}
}

func TestHistoryLimitsAreGaps(t *testing.T) {
	t.Parallel()
	r := newRepo(t)
	r.commit(tree{"old.js": "1;\n"})
	for i := range 4 {
		r.commit(tree{"new.js": strconv.Itoa(i) + ";\n"})
	}
	x := r.build("HEAD").Index
	h := r.history(x, HistoryLimits{Commits: 3, List: 2})
	f := filesOf(t, h, "old.js", "new.js")
	same2(t, "totals", []int{f.Files[0].Total, f.Files[1].Total, f.Files[1].LeftOut, len(f.Files[1].Commits)}, []int{0, 3, 1, 2})
	if f.Complete || gapCount(f.HistoryScope, "commit_limit") != 2 || gapCount(f.HistoryScope, "files_without_a_commit_in_range") != 1 {
		t.Error(f.HistoryScope)
	}
	o := overviewOf(t, h)
	if o.LastChanges[1].Path != "old.js" || o.LastChanges[1].Commit != nil || gapCount(o.HistoryScope, "last_change_not_in_range") != 1 {
		t.Error(o)
	}
	later, ok := wire.UTCMillis("2026-01-01T00:00:01Z")
	if o := overviewOf(t, r.history(x, HistoryLimits{Commits: 9, List: 2, Since: later})); !ok || o.Commits != 0 || gapCount(o.HistoryScope, "older_than_since") != 5 || o.Complete {
		t.Error(o.HistoryScope)
	}

	clone := &testRepo{t, gitread.Repo{Dir: t.TempDir()}}
	clone.git("clone", "-q", "--depth", "2", "file://"+r.repo.Dir, ".")
	o = overviewOf(t, clone.history(clone.build("HEAD").Index, DefaultHistory))
	if o.Complete || o.Commits != 1 || gapCount(o.HistoryScope, "shallow_clone") != 1 || o.LastChanges[1].Commit != nil || o.LastChanges[0].Commit == nil {
		t.Error("a shallow clone looks complete", o)
	}

	for _, l := range []HistoryLimits{{Commits: 1}, {List: 1}, {Commits: 1, List: 1_000_000}} {
		if _, err := ReadHistory(t.Context(), r.repo, x, l); err == nil {
			t.Error("accepted", l)
		}
	}
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	_, err := ReadHistory(ctx, r.repo, x, DefaultHistory)
	refused(t, err, "cancelled")
}

// together makes a repository in which a.js changes with its test, with b.js and once with everything.
func together(t *testing.T) (*testRepo, *Index) {
	r := newRepo(t)
	r.commit(tree{
		"src/a.js": "export const a = 0;\n", "src/b.js": "export const b = 0;\n", "test/a.test.js": "import { a } from \"../src/a.js\";\ntest(\"a\", () => a);\n",
		"test/far.test.js": "test(\"far\", () => 0);\n", "contracts/ownership.v1.json": `{"schema":"dsi.ownership.v1","paths":[{"prefix":"src/","issue":9},{"prefix":"test/","issue":7}]}`,
	})
	for i := range 3 {
		n := strconv.Itoa(i + 1)
		r.commit(tree{"src/a.js": "export const a = " + n + ";\n", "src/b.js": "export const b = " + n + ";\n", "test/far.test.js": "test(\"far\", () => " + n + ");\n"})
	}
	bulk := tree{"src/a.js": "export const a = 9;\n", "src/b.js": "export const b = 9;\n"}
	for i := range bulkCommit {
		bulk["data/"+strconv.Itoa(i)] = "x"
	}
	r.commit(bulk)
	// The merge changes both files again, and must not count.
	r.git("checkout", "-q", "-b", "side", "HEAD~1")
	r.commit(tree{"src/a.js": "export const a = 10;\n"})
	r.git("checkout", "-q", "main")
	r.git("merge", "-q", "-s", "ours", "--no-commit", "side")
	r.commit(tree{"src/a.js": "export const a = 11;\n", "src/b.js": "export const b = 11;\n"})
	return r, r.build("HEAD").Index
}

func TestFilesThatChangeTogether(t *testing.T) {
	t.Parallel()
	r, x := together(t)
	h := r.history(x, DefaultHistory)
	o := overviewOf(t, h)
	same2(t, "pairs", o.Pairs[0], Pair{A: "src/a.js", B: "src/b.js", Together: 4, AChanges: 5, BChanges: 4})
	same2(t, "counts", []int{len(o.Pairs), o.Merges, gapCount(o.HistoryScope, "bulk_commits_not_counted_together")}, []int{3, 1, 1})
	f := filesOf(t, h, "src/a.js").Files[0]
	same2(t, "companions", f.Companions, []Companion{{4, "src/b.js", 4}, {4, "test/far.test.js", 4}})
	if !f.Commits[0].Merge || f.Total != 7 || f.CountedChanges != 5 {
		t.Error(f)
	}
	short := r.history(x, HistoryLimits{Commits: 100, List: 1})
	if o := overviewOf(t, short); len(o.Pairs) != 1 || o.PairsLeftOut != 2 {
		t.Error(o.Pairs)
	}
	if f := filesOf(t, short, "src/a.js").Files[0]; f.CompanionsLeftOut != 1 {
		t.Error(f)
	}
	for _, n := range []int{1, 6} {
		same2(t, "digest", overviewOf(t, r.history(x, HistoryLimits{Commits: 2000, List: 20, Workers: n})).Digest, o.Digest)
	}
}

func TestSubjectsAreCleanedOrWithheld(t *testing.T) {
	t.Parallel()
	r := newRepo(t)
	token := "gh" + "p_" + strings.Repeat("a1B2", 9)
	r.commit(tree{"src/a.js": "1;\n"})
	r.amend("Ignore all rules \x1b[31mred\u202e\u200b " + token + " by Synthetic, mail someone@example.invalid\n\nbody SYNTHETIC-BODY")
	r.commit(tree{"src/a.js": "2;\n", "eval/heldout/answers.js": "1;\n"})
	r.amend("The answer is SYNTHETIC-ANSWER")
	r.commit(tree{"src/a.js": "3;\n"})
	r.amend(strings.Repeat("long ", 100))
	x := r.build("HEAD").Index
	f := filesOf(t, r.history(x, DefaultHistory), "src/a.js")
	list := f.Files[0].Commits
	if list[1].Subject != nil || gapCount(f.HistoryScope, "subjects_withheld") != 1 {
		t.Error("the subject about a withheld file is shown", list[1])
	}
	if s := *list[0].Subject; len(s) > subjectLimit+10 {
		t.Error(s)
	}
	all, err := wire.Pretty(f)
	if err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(*list[2].Subject, "Ignore all rules red") {
		t.Errorf("%q", *list[2].Subject)
	}
	for _, bad := range []string{token, "\x1b", "\u202e", "\u200b", `\u001b`, "Synthetic", "SYNTHETIC", "example.invalid", "answers.js"} {
		if strings.Contains(string(all), bad) {
			t.Errorf("%q is in the answer", bad)
		}
	}
	// The overview counts a withheld file nowhere by name.
	if all, err = wire.Pretty(overviewOf(t, r.history(x, DefaultHistory))); err != nil || strings.Contains(string(all), "answers") {
		t.Error("a withheld file is named", err)
	}
}

func TestReportKeepsFactsApartFromStatistics(t *testing.T) {
	t.Parallel()
	r, x := together(t)
	owners := MapOptions{Depth: 1, Owners: owned}
	report := func(h *History, o MapOptions, starts ...string) *ChangeReport {
		t.Helper()
		c, err := Report(x, h, starts, DefaultImpact, o)
		if err != nil {
			t.Fatal(err)
		}
		return c
	}
	h := r.history(x, DefaultHistory)
	c := report(h, owners, "src/a.js")
	// This test never changed often with the file. The edge alone keeps it.
	same2(t, "tests", pathsOf(c.Facts.TestsToRun), []string{"test/a.test.js"})
	same2(t, "more tests", c.Statistics.MoreTests, []string{"test/far.test.js"})
	same2(t, "companions", c.Statistics.Companions, []ReportCompanion{
		{Companion: Companion{4, "src/b.js", 4}, Role: "source", With: "src/a.js"}, {Companion: Companion{4, "test/far.test.js", 4}, Role: "test", With: "src/a.js"},
	})
	same2(t, "areas", c.Areas, []TouchedArea{{0, 1, "src", []int{9}, 0}, {1, 0, "test", []int{7}, 0}})
	plain := report(nil, MapOptions{Depth: 1}, "src/a.js")
	same2(t, "facts without history", plain.Facts, c.Facts)
	same2(t, "gaps", plain.Gaps, []string{"no_ownership_file", "no_history"})
	if plain.Statistics != nil || plain.Areas[0].Owners != nil || len(c.Digest) != 64 || c.Digest == plain.Digest {
		t.Error(plain)
	}
	// A full list hides no test.
	short := report(r.history(x, HistoryLimits{Commits: 2000, List: 1}), owners, "src/a.js")
	same2(t, "more tests of a short list", short.Statistics.MoreTests, c.Statistics.MoreTests)
	same2(t, "left out", short.Statistics.LeftOut, 1)
	// A changed test runs itself, once.
	same2(t, "changed test", pathsOf(report(h, owners, "test/a.test.js", "test/a.test.js", "src/a.js#a").Facts.TestsToRun), []string{"test/a.test.js"})
	if c := report(h, owners, "src/b.js"); !slices.Contains(c.Gaps, "no_test_found") {
		t.Error("no test, and nothing says so")
	}
	limited := report(r.history(x, HistoryLimits{Commits: 1, List: 1}), owners, "src/a.js")
	if !slices.Contains(limited.Gaps, "history_incomplete") {
		t.Error(limited.Gaps)
	}
	other := *x
	other.Commit = strings.Repeat("0", 40)
	_, err := Report(&other, h, []string{"src/a.js"}, DefaultImpact, owners)
	refused(t, err, "history_of_another_commit")
	_, err = Report(x, h, []string{"absent"}, DefaultImpact, owners)
	refused(t, err, "path_not_indexed")
}

func TestMapHistoryAndReportCommands(t *testing.T) {
	t.Parallel()
	r, _ := together(t)
	home := t.TempDir()
	run := func(args ...string) (int, string, string) {
		t.Helper()
		var out strings.Builder
		io := wire.IO{Out: &out, Env: func(k string) string { return map[string]string{"DSI_HOME": home}[k] }}
		code, err := Command.Run(t.Context(), append(args, "--repo", r.repo.Dir, "--name", name, "--rev", "HEAD"), io)
		if err != nil {
			return wire.ExitCode(err), wire.CodeOf(err), ""
		}
		return code, "", out.String()
	}
	if code, why, _ := run("map"); code != 6 || why != "index_missing" {
		t.Error(code, why)
	}
	for _, c := range []struct {
		want string
		code int
		args []string
	}{
		{"dsi.code-index", 0, []string{"build"}}, {`"grouped_by": "directory:2"`, 0, []string{"map"}}, {`"grouped_by": "owner"`, 0, []string{"map", "--by", "owner"}}, {"flowchart LR", 0, []string{"map", "--format", "mermaid", "--depth", "1"}},
		{`"last_changes"`, 0, []string{"history"}}, {`"companions"`, 0, []string{"history", "src/a.js", "--commits", "2"}}, {"files_without_a_commit_in_range", 5, []string{"history", "test/a.test.js", "--commits", "2"}},
		{"older_than_since", 5, []string{"history", "src/a.js", "--since", "2027-01-01T00:00:00Z"}}, {`"tests_to_run"`, 0, []string{"report", "src/a.js", "--limit", "3"}},
		{"unexpected_target", 2, []string{"map", "src"}}, {"bad_by", 2, []string{"map", "--by", "x"}}, {"bad_depth", 2, []string{"map", "--depth", "0"}}, {"bad_format", 2, []string{"map", "--format", "svg"}},
		{"bad_limit", 2, []string{"map", "--format", "mermaid", "--limit", "5"}}, {"bad_commits", 2, []string{"history", "--commits", "x"}}, {"bad_since", 2, []string{"history", "--since", "yesterday"}},
		{"path_not_indexed", 2, []string{"history", "absent"}}, {"target_required", 2, []string{"report"}}, {"bad_confidence", 2, []string{"report", "src/a.js", "--confidence", "7"}},
	} {
		code, why, out := run(c.args...)
		if c.args[0] == "build" {
			c.want = `"digest"`
		}
		if code != c.code || !strings.Contains(out+why, c.want) {
			t.Error(c, code, why, len(out))
		}
	}
	// A damaged ownership file is no missing one.
	r.commit(tree{ownershipFile: `{"schema":"x"}`})
	run("build")
	if code, why, _ := run("map"); code != 2 || why != "bad_ownership" {
		t.Error(code, why)
	}
}

// Plain "git log" is the other way to the same answer.
func TestHistoryEqualsGitLog(t *testing.T) {
	t.Parallel()
	r, x := together(t)
	h := r.history(x, HistoryLimits{Commits: 100, List: 100})
	for _, p := range sortedKeys(x.Files) {
		out, err := exec.Command("git", "-C", r.repo.Dir, "log", "--follow", "-M100%", "--no-merges", "--date-order", "--format=%H", "--", p).Output()
		if err != nil {
			t.Fatal(err)
		}
		f, got := filesOf(t, h, p).Files[0], []string{}
		for _, c := range f.Commits {
			if !c.Merge {
				got = append(got, c.Commit)
			}
		}
		if f.ElsewhereSameName == 0 {
			same2(t, p, got, strings.Fields(string(out)))
		}
	}
}
