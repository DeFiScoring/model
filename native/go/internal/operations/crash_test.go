package operations_test

import (
	"errors"
	"fmt"
	"slices"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/operations/evaluation"
)

var errDied = errors.New("the process died")

// The process dies once at each point of each operation, a new one opens the same files, and every effect still happens once. Only between
// the announcement and the answer of an operation that adds something each time can nobody know what happened, so there a person looks and
// takes everything back.
func TestCrashAtEveryPointOfEveryOperation(t *testing.T) {
	t.Parallel()
	seen := 0
	for _, kind := range operations.Kinds() {
		for _, point := range []string{"before_intent", "after_intent", "after_effect", "after_outcome"} {
			seen++
			t.Run(fmt.Sprint(kind, " ", point), func(t *testing.T) {
				t.Parallel()
				crashAt(t, kind, point)
			})
		}
	}
	equal(t, seen, 40)
}

func crashAt(t *testing.T, kind operations.Kind, point string) {
	undoes := slices.Contains([]operations.Kind{operations.ClosePull, operations.DeleteBranch}, kind)
	// The first review asks for changes and the first CI run loses its network, so comments and reruns happen as well.
	k := setup(t, evaluation.Scenario{Reviews: []plan{{secR: "changes"}}, CI: [][]map[string]string{{}, {{"Check": "network"}}}})
	died, workers := 0, 0
	var l *operations.Ledger
	var e *operations.Engine
	open := func() {
		workers++
		l = k.ledger()
		e = k.engine(l, holder(fmt.Sprint("worker.", workers)), hook(func(p, x string) error {
			if died == 0 && p == point && x == string(kind) {
				died++
				return errDied
			}
			return nil
		}))
	}
	alive := func(f func() (operations.StepResult, error)) operations.StepResult {
		t.Helper()
		for {
			r, err := f()
			if errors.Is(err, errDied) {
				must(t, l.Close())
				k.w.Clock.Advance(31 * minute)
				open()
				continue
			}
			must(t, err)
			return r
		}
	}
	rollBack := func() {
		alive(func() (operations.StepResult, error) {
			v, err := e.Inspect(t.Context(), k.wf)
			if err != nil {
				return operations.StepResult{}, err
			}
			return e.Resolve(t.Context(), k.wf, "rollback", k.w.Resolution(v, "rollback"))
		})
	}
	open()
	k.start(e)
	replaced := false
	end := ""
	for range 120 {
		v := k.view(l)
		if operations.ModeOf(v.State) == operations.Terminal {
			end = v.State
			break
		}
		switch v.State {
		case "review_requested":
			k.w.Review(v)
		case "ci_pending":
			k.w.CI(v)
		case "escalated":
			if !undoes && v.Reason != "operation_outcome_unknown" {
				t.Fatal(v.Reason)
			}
			rollBack()
			continue
		case "decision_pending":
			if undoes {
				alive(func() (operations.StepResult, error) {
					return e.Decide(t.Context(), k.wf, k.w.Approve("release", v.ReleaseDigest, "deny", evaluation.Statement{}))
				})
				continue
			}
			if kind != operations.DeleteDraftRelease || replaced {
				alive(func() (operations.StepResult, error) {
					return e.Decide(t.Context(), k.wf, k.w.Approve("release", v.ReleaseDigest, "", evaluation.Statement{}))
				})
				continue
			}
			// A reviewer who loses the right to review makes a new candidate necessary, and that one removes the old draft.
			replaced = true
			k.w.Revoke("reviewer.cyn")
		}
		alive(func() (operations.StepResult, error) { return e.Step(t.Context(), k.wf) })
	}
	equal(t, died, 1, "the operation was not reached")
	want := "completed_simulation"
	if spec, _ := operations.SpecOf(kind); undoes || point == "after_intent" && spec.Repeat == operations.RepeatAdds {
		want = "rolled_back"
	}
	equal(t, end, want)
	k.clean(l)
	// Nothing happened twice, whatever the ledger says.
	times := map[string]int{}
	for _, x := range k.w.GitHub.Effects() {
		if times[x.Key]++; times[x.Key] > 1 {
			t.Error("twice", x.Kind)
		}
	}
}
