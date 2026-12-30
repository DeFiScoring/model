package planning

import (
	"bytes"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/gitread"
	codeindex "github.com/DeFiScoring/model/native/go/internal/index"
	"github.com/DeFiScoring/model/native/go/internal/planning/synthetic"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

type syntheticCase struct {
	Seed         int               `json:"seed"`
	Issues       int               `json:"issues"`
	Pulls        int               `json:"pulls"`
	Split        string            `json:"split"`
	HistoryLimit int               `json:"history_limit"`
	Expect       map[string]answer `json:"expect"`
}

// TestSyntheticBacklogsMatchTheFirstImplementation compares generated backlogs, their repositories, the similarity scores and
// the evaluation. The evaluation holds precision and recall, so those are exactly the old ones.
func TestSyntheticBacklogsMatchTheFirstImplementation(t *testing.T) {
	everyCase(t, "synthetic", func(t *testing.T, c syntheticCase) {
		ctx := t.Context()
		g := must[*synthetic.Backlog](t)(synthetic.Generate(synthetic.Options{Seed: c.Seed, Issues: c.Issues, Pulls: c.Pulls, Split: c.Split}))
		dir := t.TempDir()
		b := must[synthetic.Built](t)(g.BuildRepository(ctx, dir))
		raw := must[[]byte](t)(g.Input(b.SHAs))
		c.Expect["input"].check(t, "input", must[any](t)(wire.Parse(raw)))
		c.Expect["truth"].check(t, "truth", g.Truth)
		c.Expect["head"].check(t, "head", b.Head)
		facts := must[*Facts](t)(ReadRepository(ctx, ReadOptions{Clone: dir, Repo: synthetic.Repo, Rev: b.Head, HistoryLimit: c.HistoryLimit}))
		c.Expect["facts"].check(t, "facts", facts.Digest)
		in := must[Input](t)(ReadInput(raw))
		s := must[*Snapshot](t)(Normalize(in))
		pairs := map[string][]similarPair{}
		for _, how := range []method{exactText, lexical, structural} {
			for _, least := range []float64{0, 0.3, 0.48, 0.6} {
				pairs[fmt.Sprintf("%s %v", how, least)] = similarPairs(issuePointers(s.Issues), how, least)
			}
		}
		c.Expect["pairs"].check(t, "pairs", pairs)
		c.Expect["report"].check(t, "report", must[*Reconciled](t)(Reconcile(ctx, s, nil, ReconcileOptions{})))
		items, external := BacklogItems(s)
		c.Expect["plan"].check(t, "plan", must[*Planned](t)(Schedule(items, ScheduleOptions{External: external})).Digest)
		c.Expect["evaluation"].check(t, "evaluation", must[*Evaluation](t)(Evaluate(ctx, &g.Truth, in, facts)))
		c.Expect["limits"].check(t, "limits", must[LimitScore](t)(chooseLimit(c.Seed, 60, structural)))
	})
}

type commandCase struct {
	Stream string            `json:"stream"`
	Files  map[string]string `json:"files"`
	Runs   []struct {
		Args   []string `json:"args"`
		Expect answer   `json:"expect"`
	} `json:"runs"`
	IndexedRuns []struct {
		Name   string   `json:"name"`
		Args   []string `json:"args"`
		Stale  answer   `json:"stale"`
		Expect answer   `json:"expect"`
	} `json:"indexed_runs"`
}

func commandArgs(args []string, dir, repo, index string) []string {
	place := strings.NewReplacer("{dir}", dir, "{repo}", repo, "{index}", index)
	out := make([]string, len(args))
	for i, arg := range args {
		out[i] = place.Replace(arg)
	}
	return out
}

func runCommand(t *testing.T, args ...string) any {
	t.Helper()
	var out bytes.Buffer
	code, err := Command.Run(t.Context(), args, wire.IO{Out: &out, Err: io.Discard, In: strings.NewReader("")})
	if err != nil {
		if out.Len() > 0 {
			t.Errorf("a refused command printed %q", out.String())
		}
		return refusal(err)
	}
	return obj{"code": code, "text": out.String()}
}

// TestTheCommandMatchesTheFirstImplementation compares the printed bytes and the refusals of every action,
// including current-index answers derived using an independently specified index and the legacy planner.
// Two answers are new on purpose: --at with something that is no time, and an ownership file that names issue 0, are refused. The
// first implementation accepted both and then compared with nothing.
func TestTheCommandMatchesTheFirstImplementation(t *testing.T) {
	everyCase(t, "command", func(t *testing.T, c commandCase) {
		repo, _ := importStream(t, c.Stream)
		dir := t.TempDir()
		for name, text := range c.Files {
			if err := os.WriteFile(filepath.Join(dir, name), []byte(text), 0o600); err != nil {
				t.Fatal(err)
			}
		}
		for _, r := range c.Runs {
			args := commandArgs(r.Args, dir, repo, "")
			r.Expect.check(t, strings.Join(r.Args, " "), runCommand(t, args...))
		}
		for _, r := range c.IndexedRuns {
			t.Run(r.Name, func(t *testing.T) {
				legacy := commandArgs(r.Args, dir, repo, filepath.Join(dir, "index"))
				t.Run("stale-index", func(t *testing.T) {
					r.Stale.check(t, "legacy index refusal", runCommand(t, legacy...))
				})
				t.Run("current-index", func(t *testing.T) {
					options := must[*arguments](t)(parseArgs(legacy))
					native := must[*codeindex.Built](t)(codeindex.Build(t.Context(), gitread.Repo{Dir: repo}, codeindex.Options{
						Name: options.v["name"], Rev: options.v["rev"],
					}))
					path := must[string](t)(codeindex.Save(t.TempDir(), native))
					args := commandArgs(r.Args, dir, repo, path)
					got := runCommand(t, args...)
					r.Expect.check(t, "independent command result", got)
					same(t, "second run", runCommand(t, args...), got)
				})
			})
		}
	})
}

func TestNativeIndexBindsThePlanToItsCallersTestsAndRevision(t *testing.T) {
	t.Parallel()
	const (
		path        = "ledger/total.go"
		caller      = "ledger/summary.go"
		test        = "ledger/total_test.go"
		packageLine = "package ledger\n\n"
		declaration = "func Total() int { return 2 }"
	)
	repo := repository(t, map[string]string{
		"go.mod": "module example/ledger\n", path: packageLine + declaration + "\n",
		caller: packageLine + "func Summary() int { return Total() }\n",
		test:   packageLine + "import \"testing\"\nfunc TestTotal(t *testing.T) { if Total() != 2 { t.Fatal(\"total\") } }\n",
	})
	built := must[*codeindex.Built](t)(codeindex.Build(t.Context(), gitread.Repo{Dir: repo.dir}, codeindex.Options{Name: testRepo, Rev: repo.head}))
	index := must[string](t)(codeindex.Save(t.TempDir(), built))
	revision := []string{"--repo", repo.dir, "--name", testRepo, "--rev", repo.head, "--index", index}
	impact := must[[]byte](t)(wire.Pretty(obj{"commit": repo.head, "impact": Impact{
		Sources: []Reached{{caller, 0.95}}, Tests: []Reached{{test, 0.95}}, Docs: []Reached{}, Other: []Reached{},
	}}))
	same(t, "exact impact", runCommand(t, append([]string{"impact", path}, revision...)...), obj{"code": 0, "text": string(impact)})

	issue := anIssue(1, obj{"state_reason": "reopened", "updated_at": testAt})
	merged := aPull(2, obj{"state": "closed", "merged_at": testDay, "merge_commit_sha": repo.head, "body": "Fixes #1."})
	backlog := filepath.Join(t.TempDir(), "backlog.json")
	if err := os.WriteFile(backlog, must[[]byte](t)(wire.Canonical(inputOf(issues(issue), issues(merged)))), 0o600); err != nil {
		t.Fatal(err)
	}
	args := append([]string{"spec", "--kind", "refactor", "--backlog", backlog, "--issue", "1", path + "#Total"}, revision...)
	result := runCommand(t, args...)
	response, _ := result.(obj)
	printed, ok := response["text"].(string)
	if !ok {
		t.Fatalf("expected a specification, got %v", result)
	}
	var output BuiltSpec
	if err := wire.Decode([]byte(printed), &output); err != nil {
		t.Fatal(err)
	}
	s := output.Spec
	same(t, "pinned revision", s.Repository, &Revision{testRepo, repo.head})
	same(t, "review standing and risk", []string{s.Status, s.Risk}, []string{"needs_review_first", "medium"})
	if !slices.ContainsFunc(s.Blockers, func(b Blocker) bool {
		return b.Kind == "reopened_regression" && b.Status == "verified" && b.Reason == "reopened_after_a_merged_fix"
	}) {
		t.Fatalf("reopened issue lost its verified blocker: %v", s.Blockers)
	}
	blob := runGit(t, repo.dir, "", "rev-parse", repo.head+":"+path)
	want := &Citation{
		Schema: "dsi.citation.v1", Kind: "git", Repo: testRepo, Commit: repo.head, Path: path, Blob: blob,
		StartLine: 3, EndLine: 3, StartByte: len(packageLine), EndByte: len(packageLine) + len(declaration),
		SpanSHA256: wire.SHA256Hex([]byte(declaration)),
	}
	if len(s.Sections["files_and_symbols"]) == 0 {
		t.Fatal("missing target evidence")
	}
	same(t, "exact declaration citation", s.Sections["files_and_symbols"][0].Sources, []Source{{Git: want}})
	steps := []string{"refactor.map", "refactor.pin-behavior", "refactor.move", "refactor.verify"}
	same(t, "implementation order", s.Plan.Order, steps)
	same(t, "critical path", s.Plan.CriticalPath, steps)
	items := map[string]obj{}
	for _, item := range s.Plan.Items {
		items[item.ID] = obj{"deps": item.Deps, "write": item.Write}
	}
	same(t, "dependencies and write scopes", items, map[string]obj{
		"refactor.map":          {"deps": []string{}, "write": []string{}},
		"refactor.pin-behavior": {"deps": []string{"refactor.map"}, "write": []string{test}},
		"refactor.move":         {"deps": []string{"refactor.pin-behavior"}, "write": []string{path}},
		"refactor.verify":       {"deps": []string{"refactor.move"}, "write": []string{}},
	})
	same(t, "second run", runCommand(t, args...), result)
}

func TestUnknownOptionsAreRefusedAndTheBenchReportsItsResults(t *testing.T) {
	t.Parallel()
	for _, args := range [][]string{{"report", "--publish"}, {"report", "--backlog"}, {"report", "--markdown=yes"}} {
		same(t, strings.Join(args, " "), runCommand(t, args...), obj{"refused": "usage:bad_arguments"})
	}
	got, ok := runCommand(t, "bench", "--records", "100", "--seed", "3").(obj)
	if !ok {
		t.Fatal("no result")
	}
	v, _ := must[any](t)(wire.Parse([]byte(got["text"].(string)))).(obj)
	same(t, "records", v["records"], obj{"issues": 61, "pulls": 39})
	same(t, "times", sortedKeys(v["milliseconds"].(obj)), []string{"normalize", "read_repository", "reconcile", "schedule"})
}
