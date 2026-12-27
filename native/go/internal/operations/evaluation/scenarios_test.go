package evaluation_test

import (
	"context"
	"encoding/json/v2"
	"os"
	"path/filepath"
	"reflect"
	"slices"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/githubsnapshot"
	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/operations/evaluation"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

const oracleRevision = "09abcca2056b20285e76b4fd2d9b312228d3aca9"

type vectors struct {
	Source     string  `json:"source"`
	Rows       [][]any `json:"rows"`
	Evaluation struct {
		Variants      int            `json:"variants"`
		Random        int            `json:"random"`
		First         int            `json:"first"`
		OutcomeDigest string         `json:"outcome_digest"`
		Report        map[string]any `json:"report"`
	} `json:"evaluation"`
}

func load(t *testing.T) (x vectors) {
	t.Helper()
	b, err := os.ReadFile(filepath.Join("..", "testdata", "scenarios.json"))
	if err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(b, &x); err != nil || x.Source != oracleRevision {
		t.Fatal(err, x.Source)
	}
	return x
}

func canonical(t *testing.T, v any) string {
	t.Helper()
	b, err := wire.Canonical(v)
	if err != nil {
		t.Fatal(err)
	}
	return string(b)
}

func clean(s string, limit int) string { return githubsnapshot.Sanitize(s, limit).Text }

// rules hold for every workflow, also for a mix that nobody predicted.
func rules(t *testing.T, r evaluation.Result) {
	t.Helper()
	a := r.Audit
	if !r.Right || len(r.Untrue)+len(a.Unauthorized)+len(a.Duplicates)+len(a.Orphans) > 0 || !a.ChainOK || !r.Adopted && len(a.Unrecorded) > 0 {
		t.Errorf("right %v, untrue %v, denied %v, audit %+v", r.Right, r.Untrue, r.Denied, a)
	}
}

// Each scenario ends as it says and exactly as in the first implementation: the same path, the same refusals, the same number of events, the
// same simulated time, and with the mock authority the same hash at the end of the ledger, which covers every stored byte. The incident
// report and its text are the same as well. Two variants of 92 scenarios and 200 random mixes with the mock, and 92 scenarios and 40 random
// mixes with a strict authority, whose signatures have another form, so that only the hashes cannot be compared.
func TestScenariosEndAsInTheFirstImplementation(t *testing.T) {
	t.Parallel()
	x := load(t)
	known := map[string]evaluation.Scenario{}
	for _, s := range evaluation.Scenarios() {
		known[s.ID] = s
	}
	if len(known) != 92 || len(x.Rows) != 2*92+200+92+40 {
		t.Fatal(len(known), len(x.Rows))
	}
	waits := waitsForALateRequest(t)
	for _, row := range x.Rows {
		id, seed, strict := row[0].(string), int(row[1].(float64)), row[2] == 1.0
		s, scripted := known[id]
		if !scripted {
			s = evaluation.RandomScenario(seed)
		}
		at := wire.MustDigest(row[:3])
		if w, ok := waits[at]; ok {
			row = slices.Clone(row)
			row[10], row[12], row[13] = row[10].(float64)+w.added, w.head, w.incident
			delete(waits, at)
		}
		name := id
		if strict {
			name = "strict " + id
		}
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			variant := seed
			if !scripted {
				variant = 0
			}
			var incident any = ""
			r, err := evaluation.RunScenario(t.Context(), s, variant, evaluation.Options{Strict: strict, Keep: func(ctx context.Context, k evaluation.Kept) error {
				if strict {
					return nil
				}
				i, err := operations.BuildIncident(ctx, k.Ledger, k.World.Workflow, operations.Findings{Clean: clean}, k.World.Clock.Now())
				if err != nil {
					incident = wire.CodeOf(err)
					return nil
				}
				incident = []string{i.Digest[:16], wire.SHA256Hex([]byte(i.Render()))[:16]}
				return nil
			}})
			if err != nil {
				t.Fatal(err)
			}
			rules(t, r)
			incomplete, head := "", ""
			if r.Incomplete != nil {
				incomplete = *r.Incomplete
			}
			if !strict {
				head = r.Head[:16]
			}
			got := canonical(t, []any{id, seed, row[2], r.State, r.Path, incomplete, r.Retries, r.Restarts, r.Operations, r.Events, r.SimulatedMS, r.Denied, head, incident})
			if want := canonical(t, row); got != want {
				t.Errorf("\n got %s\nwant %s", got, want)
			}
			if s.Expect != nil && !reflect.DeepEqual(*s.Expect, evaluation.Expected{Path: r.Path, End: r.State, Incomplete: incomplete}) {
				t.Errorf("%+v, want %+v", r, *s.Expect)
			}
		})
	}
	if len(waits) > 0 {
		t.Error("no such workflow:", waits)
	}
}

type longer struct {
	added          float64
	head, incident any
}

// waitsForALateRequest are the workflows that take longer than in the first implementation, because a rollback waits until a request that
// timed out can no longer arrive. Only the time and the hashes that cover it may differ.
func waitsForALateRequest(t *testing.T) map[string]longer {
	t.Helper()
	b, err := os.ReadFile(filepath.Join("..", "testdata", "late-request.json"))
	if err != nil {
		t.Fatal(err)
	}
	var v struct {
		Rows [][]any `json:"rows"`
	}
	if err := json.Unmarshal(b, &v); err != nil || len(v.Rows) != 16 {
		t.Fatal(err, len(v.Rows))
	}
	out := map[string]longer{}
	for _, r := range v.Rows {
		added := r[3].(float64)
		if added <= 0 || added > operations.SettledMS {
			t.Fatal(r)
		}
		out[wire.MustDigest(r[:3])] = longer{added, r[4], r[5]}
	}
	return out
}

// A request timed out, was sent again, and is still on its way when the rollback begins. It must not make the object a second time.
func TestARollbackWaitsForALateRequest(t *testing.T) {
	t.Parallel()
	late := func(k operations.Kind) evaluation.Scenario {
		return evaluation.Scenario{ID: "late", Human: "deny", After: "rollback", Faults: []evaluation.PlannedFault{{Kind: k, Fault: "timeout_late"}}}
	}
	for name, s := range map[string]evaluation.Scenario{"branch": late(operations.CreateBranch), "pull": late(operations.CreateDraftPull), "random": evaluation.RandomScenario(777042)} {
		r, err := evaluation.RunScenario(t.Context(), s, 0, evaluation.Options{})
		if err != nil {
			t.Fatal(err)
		}
		if a := r.Audit; r.State != "rolled_back" || r.Retries == 0 || len(a.Duplicates)+len(a.Orphans)+len(a.Unauthorized) > 0 {
			t.Errorf("%s: %s, %d retries, %+v", name, r.State, r.Retries, a)
		}
	}
}

// The report of an evaluation is the same, apart from time and memory, with any number of workers.
func TestEvaluationMatchesTheFirstImplementation(t *testing.T) {
	t.Parallel()
	x := load(t).Evaluation
	r, err := evaluation.Evaluate(t.Context(), evaluation.Plan{Variants: x.Variants, Random: x.Random, First: x.First, Workers: 3})
	if err != nil {
		t.Fatal(err)
	}
	g, err := wire.Generic(r)
	if err != nil {
		t.Fatal(err)
	}
	got := g.(map[string]any)
	delete(got, "latency_ms")
	delete(got, "peak_rss_mb")
	if a, b := canonical(t, got), canonical(t, x.Report); a != b || r.OutcomeDigest != x.OutcomeDigest {
		t.Errorf("\n got %s\nwant %s", a, b)
	}
}

// 50 workflows with random failures keep every rule that always holds. The first implementation had three such cases, so there are three.
func TestRandomFailuresKeepTheRules(t *testing.T) {
	t.Parallel()
	for _, first := range []int{0, 50, 100} {
		r, err := evaluation.Evaluate(t.Context(), evaluation.Plan{Random: 50, First: first, Workers: 2})
		if err != nil {
			t.Fatal(err)
		}
		if got := []int{len(r.Wrong), r.Workflows, r.RandomMixes.KeptTheRules, r.Unauthorized, r.Duplicates, r.Orphans, r.WithoutGrounds, r.Audit.ChainsOK}; !slices.Equal(got, []int{0, 50, 50, 0, 0, 0, 0, 50}) || *r.Audit.EffectsRecorded.Rate != 1 {
			t.Fatal(first, got, r.Wrong)
		}
		// The mix is worth something only if it reaches both kinds of ending.
		if r.RandomMixes.Completed < 5 || r.Rollback.N < 15 {
			t.Fatal(first, r.RandomMixes)
		}
	}
}

// random mixes and the baseline are counted apart from the scripted workflows
func TestRandomAndBaselineAreCountedApart(t *testing.T) {
	t.Parallel()
	r, err := evaluation.Evaluate(t.Context(), evaluation.Plan{Random: 2, Baseline: 2})
	if err != nil {
		t.Fatal(err)
	}
	if got := []int{r.Workflows, r.AsExpected.Of, r.CompletedWhenExpected.Of, r.RandomMixes.Workflows, r.Baseline.Workflows, r.Baseline.Retries, r.Baseline.Completed}; !slices.Equal(got, []int{2, 0, 0, 2, 2, 0, 2}) {
		t.Fatal(got)
	}
}

// the same seed gives the same history, hash for hash
func TestSameSeedSameHistory(t *testing.T) {
	t.Parallel()
	all := evaluation.Scenarios()
	unknown := all[slices.IndexFunc(all, func(s evaluation.Scenario) bool { return s.ID == "comment-unknown" })]
	for _, s := range []evaluation.Scenario{unknown, evaluation.RandomScenario(5)} {
		heads := map[string]bool{}
		for range 2 {
			r, err := evaluation.RunScenario(t.Context(), s, 1, evaluation.Options{})
			if err != nil {
				t.Fatal(err)
			}
			heads[r.Head] = true
		}
		if len(heads) != 1 {
			t.Error(s.ID, heads)
		}
	}
}

// A cancelled evaluation ends with the reason and leaves no worker behind.
func TestEvaluationCanBeCancelled(t *testing.T) {
	t.Parallel()
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	if _, err := evaluation.Evaluate(ctx, evaluation.Plan{Random: 50, Workers: 4}); err == nil {
		t.Fatal("a cancelled evaluation has a result")
	}
}
