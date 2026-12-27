package operations_test

import (
	"context"
	"go/ast"
	"go/parser"
	"go/token"
	"maps"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/githubsnapshot"
	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/operations/evaluation"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

type handover struct {
	Scenario     string   `json:"scenario"`
	WF           string   `json:"wf"`
	Schema       []string `json:"schema"`
	AnchorSchema []string `json:"anchor_schema"`
	Events       [][]any  `json:"events"`
	Taken        int      `json:"taken"`
	Floor        []any    `json:"floor"`
	FinalFloor   []any    `json:"final_floor"`
	Head         string   `json:"head"`
	State        string   `json:"state"`
}

// build makes both files from the dump of the rows that were there in the middle of the work.
func (x *handover) build(t *testing.T, ledger, anchor string) {
	t.Helper()
	write := func(file string, f func(run func(string, ...any))) {
		db := database(t, file)
		f(func(q string, a ...any) {
			a = slices.Clone(a)
			for i, v := range a {
				if n, ok := v.(float64); ok {
					a[i] = int64(n)
				}
			}
			_, err := db.Exec(q, a...)
			must(t, err)
		})
		must(t, db.Close())
	}
	write(ledger, func(run func(string, ...any)) {
		for _, q := range x.Schema {
			run(q)
		}
		for _, e := range x.Events[:x.Taken] {
			run("INSERT INTO events VALUES (?,?,?,?,?,?,?,?)", e...)
		}
	})
	write(anchor, func(run func(string, ...any)) {
		run(x.AnchorSchema[0])
		run("INSERT INTO floor VALUES (?,?,?,?,?)", x.Floor...)
	})
}

func rowsOf(t *testing.T, file, query string, columns int) (out []any) {
	t.Helper()
	rows, err := database(t, file).Query(query)
	must(t, err)
	defer func() { must(t, rows.Close()) }()
	for rows.Next() {
		got, to := make([]any, columns), make([]any, columns)
		for i := range got {
			to[i] = &got[i]
		}
		must(t, rows.Scan(to...))
		out = append(out, got)
	}
	must(t, rows.Err())
	return out
}

// A ledger that the first implementation wrote is read, verified and continued. In the middle of the work the files are replaced by those of
// the first implementation. The rows that Go adds after that are byte for byte those that the first implementation added.
func TestLedgerOfTheFirstImplementationGoesOn(t *testing.T) {
	t.Parallel()
	var x handover
	vectors(t, "ledger", &x)
	s := scenario(t, x.Scenario)
	s.ID = "handover"
	k := setup(t, evaluation.Scenario{})
	oldLedger, oldAnchor, root, swapped := filepath.Join(k.root, "old"), filepath.Join(k.root, "old-anchor"), "", false
	x.build(t, oldLedger, oldAnchor)
	files := func() (string, string) {
		return filepath.Join(root, "ledger", "operations.sqlite"), filepath.Join(root, "anchor", "operations-anchor.sqlite")
	}
	before := s.At["ci_pending"]
	s.At = maps.Clone(s.At)
	if s.At == nil {
		s.At = map[string]func(*evaluation.World, *operations.View){}
	}
	s.At["ci_pending"] = func(w *evaluation.World, v *operations.View) {
		if before != nil {
			before(w, v)
		}
		ledger, anchor := files()
		equal(t, schemaOf(t, database(t, ledger)), x.Schema)
		equal(t, schemaOf(t, database(t, anchor)), x.AnchorSchema)
		k.copyFile(oldLedger, ledger)
		k.copyFile(oldAnchor, anchor)
		swapped = true
	}
	r, err := evaluation.RunScenario(t.Context(), s, 0, evaluation.Options{
		Attach: func(_ context.Context, a evaluation.Attachment) (*evaluation.Attached, error) {
			root = a.Root
			return nil, nil
		},
		Keep: func(_ context.Context, kept evaluation.Kept) error {
			ledger, anchor := files()
			got := rowsOf(t, ledger, "SELECT * FROM events ORDER BY seq", 8)
			equal(t, len(got), len(x.Events))
			for i := range got {
				equal(t, text(t, got[i]), text(t, x.Events[i]))
			}
			equal(t, text(t, rowsOf(t, anchor, "SELECT * FROM floor", 5)[0]), text(t, x.FinalFloor))
			return nil
		},
	})
	must(t, err)
	equal(t, []any{swapped, r.State, r.Head, r.Right}, []any{true, x.State, x.Head, true})
}

// Another process can take over such a ledger as well. It gets a new fence, so its rows are its own.
func TestNewProcessTakesOverAnOldLedger(t *testing.T) {
	t.Parallel()
	var x handover
	vectors(t, "ledger", &x)
	s := scenario(t, x.Scenario)
	s.ID = "handover"
	// The world, which is not part of the ledger, gets to the same point with a ledger of its own.
	k, l, _, _ := ready(t, s, "ci_pending")
	must(t, l.Close())
	anchor := filepath.Join(k.anchor, "operations-anchor.sqlite")
	must(t, os.Remove(k.file()))
	must(t, os.Remove(anchor))
	x.build(t, k.file(), anchor)
	l = k.ledger()
	h, err := l.Verify(t.Context())
	must(t, err)
	equal(t, []any{h.OK, h.Events}, []any{true, int64(x.Taken)})
	k.w.Clock.Advance(31 * minute)
	e := k.engine(l, holder("worker.go"))
	v := k.until(e, "decision_pending")
	equal(t, k.decide(e, k.w.Approve("release", v.ReleaseDigest, "", evaluation.Statement{})).State, x.State)
	k.clean(l)
}

func list(t *testing.T, args ...string) []string {
	t.Helper()
	c := exec.CommandContext(t.Context(), "go", append([]string{"list"}, args...)...)
	c.Dir = filepath.Join("..", "..")
	var errs strings.Builder
	c.Stderr = &errs
	out, err := c.Output()
	if err != nil {
		t.Fatal(err, errs.String())
	}
	return strings.Split(strings.TrimSpace(string(out)), "\n")
}

const module = "github.com/DeFiScoring/model/native/go/"

// Neither the lifecycle nor its exercises can reach a network: no HTTP client is linked.
func TestNoHTTPClient(t *testing.T) {
	t.Parallel()
	for _, p := range []string{"operations", "operations/authoritytest", "operations/evaluation"} {
		for _, dep := range list(t, "-deps", "./internal/"+p) {
			if dep == "net" && p == "operations" || dep == "net/http" || strings.HasPrefix(dep, "net/http/") || strings.Contains(dep, "githubsnapshot") {
				t.Errorf("%s needs %s", p, dep)
			}
		}
	}
}

// No source file of the lifecycle or its exercises can start a process, open a connection or read the environment.
func TestNoFileReachesOut(t *testing.T) {
	t.Parallel()
	n := 0
	for _, dir := range []string{".", "authoritytest", "evaluation"} {
		files, err := filepath.Glob(filepath.Join(dir, "*.go"))
		must(t, err)
		for _, file := range files {
			if strings.HasSuffix(file, "_test.go") {
				continue
			}
			n++
			f, err := parser.ParseFile(token.NewFileSet(), file, nil, 0)
			must(t, err)
			for _, i := range f.Imports {
				p, err := strconv.Unquote(i.Path.Value)
				must(t, err)
				if slices.Contains([]string{"net", "os/exec", "syscall", "unsafe", "plugin", "C"}, p) || strings.HasPrefix(p, "net/") && p != "net/url" {
					t.Errorf("%s imports %s", file, p)
				}
			}
			ast.Inspect(f, func(x ast.Node) bool {
				if s, ok := x.(*ast.SelectorExpr); ok {
					if p, ok := s.X.(*ast.Ident); ok && p.Name == "os" && slices.Contains([]string{"Getenv", "LookupEnv", "Environ", "Setenv", "ExpandEnv", "StartProcess"}, s.Sel.Name) {
						t.Errorf("%s uses os.%s", file, s.Sel.Name)
					}
				}
				return true
			})
		}
	}
	if n < 15 {
		t.Fatal("too few files", n)
	}
}

// The authority with throwaway keys is for exercises. Outside of tests, only packages named evaluation import it.
func TestOnlyExercisesUseTheMockAuthority(t *testing.T) {
	t.Parallel()
	mock, found := module+"internal/operations/authoritytest", false
	for _, l := range list(t, "-e", "-f", `{{.ImportPath}} {{join .Imports " "}}`, "./...") {
		f := strings.Fields(l)
		if slices.Contains(f[1:], mock) {
			found = true
			if !strings.HasSuffix(f[0], "/evaluation") {
				t.Error(f[0])
			}
		}
	}
	if !found {
		t.Fatal("the search finds nothing")
	}
	if slices.Contains(list(t, "-deps", "./internal/operations"), mock) {
		t.Fatal("the lifecycle needs the mock")
	}
}

// The gate accepts exactly those results that the reader of real GitHub data calls passed.
func TestGateAgreesWithTheSnapshotVerdict(t *testing.T) {
	t.Parallel()
	n := 0
	pick := func(xs ...string) string {
		n++
		h := wire.SHA256Hex([]byte("interop " + string(rune('0'+n%10)) + strings.Repeat("x", n%97) + text(t, n)))
		v := 0
		for _, c := range h[:7] {
			v = v*16 + strings.IndexRune("0123456789abcdef", c)
		}
		return xs[v%len(xs)]
	}
	head, other := long("a", 40), long("b", 40)
	names := []string{"Check", "Isolation"}
	required, theirs := make([]operations.Required, 2), make([]githubsnapshot.Required, 2)
	for i, name := range names {
		required[i], theirs[i] = operations.Required{Name: name, Workflow: ciFile}, githubsnapshot.Required{Name: name, Workflow: ciFile}
	}
	accepted := 0
	for i := range 4000 {
		var runs []githubsnapshot.RunJobs
		for id := range int64(len(pick("1", "1", "1", "11"))) {
			id++
			attempts, at := int64(len(pick("1", "1", "11"))), pick(head, head, head, head, head, head, other)
			r := githubsnapshot.RunJobs{Run: githubsnapshot.Run{ID: id, Number: id, Attempt: attempts, HeadSHA: at, Path: ciFile, Event: pick("pull_request", "pull_request", "pull_request", "pull_request", "push"), Status: "completed", Conclusion: ptr(pick("success", "failure", "cancelled"))}, Complete: pick("y", "y", "y", "y", "y", "y", "y", "n") == "y"}
			for a := range attempts {
				for _, name := range names {
					if pick("y", "y", "y", "y", "y", "n") == "y" {
						r.Jobs = append(r.Jobs, githubsnapshot.Job{RunID: id, HeadSHA: at, Name: name, Attempt: a + 1, Status: pick("completed", "completed", "completed", "completed", "completed", "completed", "in_progress"), Conclusion: ptr(pick("success", "success", "success", "success", "success", "success", "success", "failure", "cancelled", "skipped", "timed_out", "neutral", "stale", "new_word"))})
					}
				}
			}
			runs = append(runs, r)
		}
		v := githubsnapshot.Verdict(githubsnapshot.VerdictInput{SHA: head, Event: "pull_request", Required: theirs, Runs: runs, Complete: true})
		c := &operations.CIResult{SHA: v.SHA, Event: v.Event, Checks: []operations.CheckRun{}, MixedOutcomes: v.MixedOutcomes, Gaps: v.Gaps}
		for _, x := range v.Checks {
			c.Checks = append(c.Checks, operations.CheckRun{Name: x.Name, Workflow: x.Workflow, State: x.State, Attempt: x.Attempt, RunID: x.RunID})
		}
		g := operations.CheckGate(c, head, required)
		if g.Accepted != (v.Result == "passed") {
			t.Fatal(i, text(t, v), g)
		}
		if g.Accepted {
			accepted++
		}
	}
	if accepted < 100 || accepted > 3900 {
		t.Fatal("the runs prove nothing", accepted)
	}
}
