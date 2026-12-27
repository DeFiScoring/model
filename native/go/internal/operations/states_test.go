package operations_test

import (
	"bytes"
	"encoding/json/v2"
	"maps"
	"slices"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/operations/evaluation"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

var (
	commit = long("a", 40)
	patch  = long("b", 64)
)

func stateView(state string, changes ...func(*operations.View)) *operations.View {
	v := &operations.View{State: state, Head: commit, PatchDigest: patch, ReleaseDigest: "r", EscalatedFrom: "ci_pending", Proposal: operations.Proposal{BaseSHA: commit, Author: operations.Actor{ID: "a"}}}
	for _, f := range changes {
		f(v)
	}
	return v
}

func allowedBy() *operations.Approval {
	return &operations.Approval{Verified: true, ByKind: "human", Outcome: "allow"}
}

func denied(t *testing.T, v *operations.View, event string, f operations.Facts, want string) {
	t.Helper()
	if to, why := operations.Check(v, event, &f); to != "" || why != want {
		t.Errorf("%s %s: %q %q, want %s", v.State, event, to, why, want)
	}
}

func goes(t *testing.T, v *operations.View, event string, f operations.Facts, want string) {
	t.Helper()
	if to, why := operations.Check(v, event, &f); to != want || why != "" {
		t.Errorf("%s %s: %q %q, want %s", v.State, event, to, why, want)
	}
}

// every requested state exists, and only listed pairs of state and event are allowed
func TestOnlyListedPairsAreAllowed(t *testing.T) {
	t.Parallel()
	equal(t, len(operations.StateNames()), 22)
	for _, p := range operations.Matrix() {
		to, why := operations.Check(stateView(p.State), p.Event, nil)
		// Nothing is allowed without evidence.
		if ok := strings.HasPrefix(why, "evidence_missing_"); to != "" || p.Allowed != ok || !ok && why != "transition_not_allowed" && why != "workflow_is_finished" {
			t.Errorf("%s %s: %q %q", p.State, p.Event, to, why)
		}
	}
	for _, e := range []string{"merge", "deploy"} {
		denied(t, stateView("ci_accepted"), e, operations.Facts{}, "unknown_event")
	}
}

// a finished workflow never moves again
func TestFinishedWorkflowNeverMoves(t *testing.T) {
	t.Parallel()
	n := 0
	for _, s := range operations.StateNames() {
		if operations.ModeOf(s) == operations.Terminal {
			for _, x := range operations.Transitions() {
				denied(t, stateView(s), x.Event, operations.Facts{Reason: "x"}, "workflow_is_finished")
				n++
			}
		}
	}
	equal(t, n, 3*26)
}

// no route reaches completion without tests, review, CI, a release and a person
func TestNoRouteAroundAGate(t *testing.T) {
	t.Parallel()
	const back = "@escalated_from"
	reaches := func(without string) bool {
		seen := map[string]bool{"task_proposed": true}
		for grew := true; grew; {
			grew = false
			for _, x := range operations.Transitions() {
				if x.Event != without && x.To != back && !seen[x.To] && slices.ContainsFunc(x.From, func(s string) bool { return seen[s] }) {
					seen[x.To], grew = true, true
				}
			}
		}
		return seen["completed_simulation"]
	}
	if !reaches("") {
		t.Fatal("completion cannot be reached at all")
	}
	for _, gate := range []string{"verify_scope", "verify_ownership", "ready_dependencies", "propose_branch", "start_tests", "pass_tests", "open_draft", "request_review", "accept_review", "accept_ci", "prepare_release", "await_decision", "complete"} {
		if reaches(gate) {
			t.Error(gate)
		}
	}
	// Resuming returns to the state that was left, so it cannot skip a gate either.
	for _, x := range operations.Transitions() {
		if (x.To == back) != (x.Event == "resume") {
			t.Error(x.Event)
		}
	}
}

func completing() operations.Facts {
	return operations.Facts{
		Approval: allowedBy(), Verdict: &operations.Verdict{Status: "approved", Head: commit, PatchDigest: patch},
		CI: &operations.Gate{Accepted: true, SHA: commit}, ReleaseDigest: "r",
	}
}

// completion needs all of its gates at that moment
func TestCompletionNeedsAllGates(t *testing.T) {
	t.Parallel()
	goes(t, stateView("decision_pending"), "complete", completing(), "completed_simulation")
	for _, x := range []struct {
		reason string
		change func(*operations.Facts)
	}{
		{"person_allowed_it", func(f *operations.Facts) { f.Approval.ByKind = "model" }},
		{"person_allowed_it", func(f *operations.Facts) { f.Approval.Verified = false }},
		{"person_allowed_it", func(f *operations.Facts) { f.Approval.Outcome = "deny" }},
		{"person_allowed_it", func(f *operations.Facts) { f.Approval = &operations.Approval{} }},
		{"release_is_current", func(f *operations.Facts) { f.ReleaseDigest = "other" }},
		{"review_approved", func(f *operations.Facts) { f.Verdict.Status = "pending" }},
		{"review_approved", func(f *operations.Facts) { f.Verdict.PatchDigest = "x" }},
		{"review_approved", func(f *operations.Facts) { f.Verdict.Head = "x" }},
		{"ci_passed_on_head", func(f *operations.Facts) { f.CI.SHA = "x" }},
		{"ci_passed_on_head", func(f *operations.Facts) { f.CI.Accepted = false }},
	} {
		f := completing()
		x.change(&f)
		denied(t, stateView("decision_pending"), "complete", f, x.reason)
	}
	denied(t, stateView("decision_pending", func(v *operations.View) { v.Ops = operations.Operations{{Key: "k", State: "unknown"}} }), "complete", completing(), "no_unknown_operation")
}

// effects must be gone before a workflow is rolled back or aborted
func TestEffectsMustBeGone(t *testing.T) {
	t.Parallel()
	live := func(v *operations.View) {
		v.Live = []operations.Effect{{Kind: operations.CreateBranch, Target: "branch:x"}}
	}
	facts := func(left int) operations.Facts {
		return operations.Facts{Approval: allowedBy(), Reason: "x", RemoteLeft: &left, Residue: []string{}}
	}
	denied(t, stateView("escalated", live), "close", facts(0), "no_effect_left")
	denied(t, stateView("escalated"), "close", facts(1), "no_effect_left")
	goes(t, stateView("escalated"), "close", facts(0), "aborted")
	denied(t, stateView("escalated"), "abort", facts(0), "transition_not_allowed")
	goes(t, stateView("task_proposed"), "abort", facts(0), "aborted")
	late := func(v *operations.View) {
		v.Ops = operations.Operations{{Key: "k", State: "absent", Ambiguous: true}}
	}
	for _, x := range [][2]string{{"task_proposed", "abort"}, {"escalated", "close"}, {"escalated", "roll_back"}} {
		denied(t, stateView(x[0], late), x[1], facts(0), "outcomes_are_certain")
	}
	goes(t, stateView("escalated"), "roll_back", facts(0), "rolled_back")
	denied(t, stateView("escalated"), "roll_back", facts(1), "no_effect_left")
	denied(t, stateView("escalated", live), "roll_back", facts(0), "no_effect_left")
	// Once a rollback has started, the workflow cannot go back to work or end as if nothing had happened.
	started := func(v *operations.View) { v.RollingBack = &operations.Rollback{Approval: *allowedBy()} }
	for _, e := range []string{"resume", "close"} {
		denied(t, stateView("escalated", started), e, facts(0), "rollback_in_progress")
	}
}

// limits on rounds, reruns and renewed reviews hold
func TestLimits(t *testing.T) {
	t.Parallel()
	f := operations.Facts{Operation: "o", Head: commit, PatchDigest: long("c", 64), Files: []operations.FileChange{{Path: "src/a"}}, Answers: []string{}}
	denied(t, stateView("tests_failed", func(v *operations.View) { v.Round = 3 }), "revise", f, "rounds_left")
	denied(t, stateView("ci_failed", func(v *operations.View) { v.Reruns, v.Failure = 1, "flaky" }), "rerun_ci", f, "reruns_left")
	denied(t, stateView("ci_failed", func(v *operations.View) { v.Failure = "unit_test" }), "rerun_ci", f, "failure_can_be_rerun")
	denied(t, stateView("ci_accepted", func(v *operations.View) { v.Reopened = 3 }), "reopen_review", operations.Facts{Verdict: &operations.Verdict{Status: "pending", Head: commit}}, "reopenings_left")
}

// Facts that hold nothing useful satisfy no precondition and never throw. In Go a fact has the right type or does not exist, so the junk
// here is empty and senseless values of that type.
func TestSenselessFactsSatisfyNothing(t *testing.T) {
	t.Parallel()
	worst := func(state string) *operations.View {
		return stateView(state, func(v *operations.View) {
			v.Live, v.Round, v.Reruns, v.Reopened = []operations.Effect{{}}, 9, 9, 9
			v.Ops, v.Dependencies, v.Task.Scope.Write = operations.Operations{{Key: "a", State: "pending", Ambiguous: true}}, []int64{1}, []string{"src/"}
		})
	}
	empty := func() operations.Facts {
		return operations.Facts{
			Task: &operations.Task{}, BaseHead: "7", SnapshotDigest: "7", Owners: []operations.Owner{{}}, Competing: []int64{0}, OwnershipDigest: "7", Dependencies: []operations.Dependency{{}}, Operation: "__proto__", Branch: "7", Head: "7", PatchDigest: "7",
			Files: []operations.FileChange{{}}, Answers: []string{""}, Receipt: &operations.Receipt{}, Pull: 7, Reviewers: []operations.Reviewer{{}}, Verdict: &operations.Verdict{}, CI: &operations.Gate{}, Analysis: &operations.Analysis{}, Release: &operations.Release{},
			ReleaseDigest: "7", Reason: "7", Approval: &operations.Approval{}, RemoteLeft: ptr(7), Residue: []string{""},
		}
	}
	names := operations.Preconditions()
	equal(t, len(names), 34)
	for _, name := range names {
		for i, f := range []operations.Facts{{}, empty()} {
			if operations.Holds(name, worst("ci_pending"), &f) {
				t.Errorf("%s holds for junk %d", name, i)
			}
		}
	}
	for _, x := range operations.Transitions() {
		if len(x.Preconditions) > 0 {
			f := empty()
			if to, why := operations.Check(worst(x.From[0]), x.Event, &f); to != "" || why == "" {
				t.Error(x.Event, to)
			}
		}
	}
}

// tableView is a view in the form of the vectors.
type tableView struct {
	operations.Proposal
	ID            string                 `json:"id"`
	Head          string                 `json:"head"`
	PatchDigest   string                 `json:"patch_digest"`
	CandidateAt   int64                  `json:"candidate_at"`
	Candidates    []string               `json:"candidates"`
	Round         int                    `json:"round"`
	Reruns        int                    `json:"reruns"`
	Reopened      int                    `json:"reopened"`
	Failure       string                 `json:"failure"`
	Pull          int64                  `json:"pull"`
	ReleaseDigest string                 `json:"release_digest"`
	EscalatedFrom string                 `json:"escalated_from"`
	RollingBack   *operations.Rollback   `json:"rolling_back"`
	Live          []operations.Effect    `json:"live"`
	Ops           []operations.Operation `json:"ops"`
}

func (x tableView) view(state string, more []operations.Operation) *operations.View {
	v := &operations.View{
		Proposal: x.Proposal, ID: x.ID, State: state, Head: x.Head, PatchDigest: x.PatchDigest, CandidateAt: x.CandidateAt, Candidates: x.Candidates, Round: x.Round, Reruns: x.Reruns, Reopened: x.Reopened,
		Failure: x.Failure, Pull: x.Pull, ReleaseDigest: x.ReleaseDigest, EscalatedFrom: x.EscalatedFrom, RollingBack: x.RollingBack, Live: x.Live,
	}
	for _, o := range append(slices.Clone(x.Ops), more...) {
		v.Ops = append(v.Ops, &o)
	}
	return v
}

// Every pair of a state and an event, for seven views, without facts and with facts that open every gate, and with each fact left out or
// replaced: the first implementation gave the same answers. Its command line printed the same table.
func TestStateTableMatchesTheFirstImplementation(t *testing.T) {
	t.Parallel()
	var x struct {
		CLI   any                       `json:"cli"`
		View  map[string]any            `json:"view"`
		Views [][]any                   `json:"views"`
		Good  map[string]map[string]any `json:"good"`
		Wrong map[string]any            `json:"wrong"`
		Words []string                  `json:"words"`
		Table []int                     `json:"table"`
		Cases [][]any                   `json:"cases"`
	}
	vectors(t, "states", &x)
	var out bytes.Buffer
	if code, err := evaluation.Command.Run(t.Context(), []string{"states"}, wire.IO{Out: &out}); err != nil || code != 0 {
		t.Fatal(code, err)
	}
	mine, err := wire.Parse(out.Bytes())
	must(t, err)
	equal(t, text(t, mine), text(t, x.CLI))

	into := func(from any, to any) {
		b, err := json.Marshal(from)
		must(t, err)
		must(t, json.Unmarshal(b, to))
	}
	view := func(state string, i int) *operations.View {
		var v tableView
		into(x.View, &v)
		change := x.Views[i][1].(map[string]any)
		more := change["ops"]
		change = maps.Clone(change)
		delete(change, "ops")
		var added []operations.Operation
		if more != nil {
			into(more, &added)
		}
		into(change, &v)
		return v.view(state, added)
	}
	events := make([]string, len(operations.Transitions()))
	for i, e := range operations.Transitions() {
		events[i] = e.Event
	}
	answer := func(v *operations.View, event string, facts map[string]any) string {
		var f operations.Facts
		into(facts, &f)
		to, why := operations.Check(v, event, &f)
		if why != "" {
			return "!" + why
		}
		return to
	}
	n, m := 0, 0
	for _, p := range operations.Matrix() {
		for i := range x.Views {
			v := view(p.State, i)
			for _, facts := range []map[string]any{{}, x.Good[p.Event]} {
				if got, want := answer(v, p.Event, facts), x.Words[x.Table[n]]; got != want {
					t.Errorf("%s %s %v: %s, want %s", p.State, p.Event, x.Views[i][0], got, want)
				}
				n++
			}
		}
		if !p.Allowed {
			continue
		}
		for ; m < len(x.Cases) && events[int(x.Cases[m][0].(float64))] == p.Event; m++ {
			tag := x.Cases[m][1].(string)
			facts := maps.Clone(x.Good[p.Event])
			if tag[0] == '-' {
				delete(facts, tag[1:])
			} else {
				facts[tag[1:]] = x.Wrong[tag[1:]]
			}
			if got, want := answer(view(p.State, 0), p.Event, facts), x.Words[int(x.Cases[m][2].(float64))]; got != want {
				t.Errorf("%s %s %s: %s, want %s", p.State, p.Event, tag, got, want)
			}
		}
	}
	if n != 22*26*7*2 || n != len(x.Table) || m != len(x.Cases) {
		t.Fatal(n, len(x.Table), m, len(x.Cases))
	}
	t.Logf("%d answers compared", n+m)
}
