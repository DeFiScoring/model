package operations_test

import (
	"context"
	"slices"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/operations/evaluation"
)

// Guards that had no test of their own: an independent review removed each one, and no test failed.

// a stop holds every transition except the one to a person
func TestStopHoldsTransitions(t *testing.T) {
	t.Parallel()
	k, l, e, v := ready(t, evaluation.Scenario{}, "commit_prepared")
	k.halt(l)
	_, err := l.Transition(t.Context(), k.wf, v.Lease.Fence, "start_tests", operations.Facts{Head: v.Head}, k.w.Clock.Now(), nil, operations.Said{})
	refused(t, err, "emergency_stop")
	equal(t, k.step(e).Status, "stopped")
	equal(t, k.view(l).State, "commit_prepared")
}

// a workflow cannot announce more operations than its limit
func TestOperationLimit(t *testing.T) {
	t.Parallel()
	k, l, _, v := ready(t, evaluation.Scenario{}, "branch_proposed")
	one := func(i int) error {
		_, err := l.Intend(t.Context(), k.wf, v.Lease.Fence, operations.Announcement{Key: "k" + string(rune('A'+i)), Kind: operations.CreateComment, Grant: "g"}, k.w.Clock.Now())
		return err
	}
	for i := len(v.Ops); i < operations.MaxOperations; i++ {
		must(t, one(i))
	}
	refused(t, one(100), "operation_budget_exhausted")
	equal(t, len(k.view(l).Ops), 60)
}

// a signature for one action does not carry another transition
func TestSignatureCarriesOneAction(t *testing.T) {
	t.Parallel()
	k, l, _, v := ready(t, evaluation.Scenario{}, "decision_pending")
	envelope := k.w.Approve("release", v.ReleaseDigest, "", evaluation.Statement{})
	for _, x := range [][2]string{{"complete", "resume"}, {"resume", "release"}, {"close", "release"}, {"accept_ci", "release"}} {
		_, err := l.Transition(t.Context(), k.wf, v.Lease.Fence, x[0], operations.Facts{}, k.w.Clock.Now(), &operations.Signed{Envelope: envelope, Action: x[1]}, operations.Said{})
		refused(t, err, "approval_for_something_else")
	}
}

// a restored copy that somebody changed is never adopted
func TestChangedCopyIsNotAdopted(t *testing.T) {
	t.Parallel()
	k, l, _, _ := ready(t, evaluation.Scenario{}, "branch_proposed")
	must(t, l.Close())
	restore := k.save()
	l = k.ledger()
	k.w.Clock.Advance(hour)
	k.until(k.engine(l), "tests_running")
	must(t, l.Close())
	restore()
	db := database(t, k.file())
	_, err := db.Exec("DROP TRIGGER events_no_update; UPDATE events SET at = at + 1 WHERE seq = 2")
	must(t, err)
	must(t, db.Close())
	l = k.ledger()
	if old, err := l.Restored(t.Context()); err != nil || !old {
		t.Fatal(old, err)
	}
	_, err = l.Adopt(t.Context(), k.w.Approve("task", k.adoptionSubject(l), "", whole(0)), k.w.Clock.Now())
	refused(t, err, "ledger_damaged")
}

// too many files and a file outside the scope stop before anything is pushed
func TestCandidateLimits(t *testing.T) {
	t.Parallel()
	for reason, paths := range map[string]func(*operations.View) []string{
		"candidate_too_large": func(v *operations.View) (out []string) {
			for i := range v.Task.Budget.MaxFiles + 1 {
				out = append(out, v.Task.Scope.Write[0]+"f"+string(rune('0'+i))+".mjs")
			}
			return out
		},
		"candidate_outside_scope": func(*operations.View) []string { return []string{"elsewhere/x.mjs"} },
	} {
		k := setup(t, evaluation.Scenario{})
		l := k.ledger()
		e := k.engine(l, func(o *operations.EngineOptions) {
			plain := o.Tools.Prepare
			o.Tools.Prepare = func(ctx context.Context, v *operations.View) ([]operations.FileChange, error) {
				files, err := plain(ctx, v)
				var out []operations.FileChange
				for _, p := range paths(v) {
					f := files[0]
					f.Path = p
					out = append(out, f)
				}
				return out, err
			}
		})
		k.start(e)
		v := k.until(e, "escalated")
		equal(t, v.Reason, reason)
		if ops(v, operations.PushCommit) != nil {
			t.Fatal("it was pushed")
		}
	}
}

// a base that moved during the last question stops the release
func TestBaseMovedDuringTheQuestion(t *testing.T) {
	t.Parallel()
	k, l, e, v := ready(t, evaluation.Scenario{}, "decision_pending")
	k.w.GitHub.Outside().Move(v.BaseBranch, long("e", 40))
	equal(t, k.decide(e, k.w.Approve("release", v.ReleaseDigest, "", evaluation.Statement{})).State, "escalated")
	equal(t, k.view(l).Reason, "base_moved")
}

// the step that stops a workflow returns the incident note
func TestStoppingStepReturnsTheIncident(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{})
	l := k.ledger()
	e := k.engine(l)
	k.start(e)
	k.w.GitHub.Outside().AddPull(operations.Pull{Number: 77, Title: "Other", Paths: []string{"src/app/main.mjs"}})
	r := k.step(e)
	for r.Status == "advanced" && r.State != "escalated" {
		r = k.step(e)
	}
	equal(t, r.State, "escalated")
	equal(t, r.Incident.Symptoms, []string{"Stopped: competing_pull_request"})
	equal(t, r.Incident.RootCause.Confidence, "unknown")
	again, err := e.Incident(t.Context(), k.wf)
	must(t, err)
	equal(t, r.Incident, again)
	equal(t, k.view(l).State, "escalated")
}

// a rival that opens after the start stops the work, also when it does not say what it changes
func TestLateRival(t *testing.T) {
	t.Parallel()
	for i, x := range []struct {
		state string
		rival operations.Pull
	}{
		{"ci_accepted", operations.Pull{Paths: []string{"src/app/main.mjs"}}}, {"decision_pending", operations.Pull{Issue: 7}}, {"decision_pending", operations.Pull{}}, {"decision_pending", operations.Pull{Paths: []string{""}}},
		{"ci_accepted", operations.Pull{Paths: []string{"src/app"}}}, {"ci_accepted", operations.Pull{Paths: []string{"src/"}}}, {"ci_accepted", operations.Pull{Paths: []string{"."}}},
	} {
		k, l, e, v := ready(t, evaluation.Scenario{}, x.state)
		x.rival.Number, x.rival.Title = 900, "Other"
		k.w.GitHub.Outside().AddPull(x.rival)
		k.step(e)
		now := k.view(l)
		equal(t, []string{now.State, now.Reason}, []string{"escalated", "competing_pull_request"}, i)
		if v.Pull == 900 {
			t.Fatal("the number is ours")
		}
	}
	k, _, e, _ := ready(t, evaluation.Scenario{}, "ci_accepted")
	k.w.GitHub.Outside().AddPull(operations.Pull{Number: 901, Title: "Unrelated", Paths: []string{"docs/other.md"}, Issue: 1})
	k.until(e, "decision_pending")
}

// one person in another spelling is still the author
func TestOnePersonInAnotherSpelling(t *testing.T) {
	t.Parallel()
	registry := []operations.Account{{ID: "r.1", Person: "Ada ", Role: codeR, Kind: "human", Expertise: []string{"src/"}}}
	choose := func(r []operations.Account) ([]operations.Reviewer, []string) {
		chosen, missing, err := operations.SelectReviewers(operations.Selection{Registry: r, AuthorID: "a", AuthorName: "ada", Paths: []string{"src/x"}})
		must(t, err)
		return chosen, missing
	}
	chosen, _ := choose(registry)
	equal(t, len(chosen), 0)
	pair := []operations.Account{{ID: "r.0", Person: "Eve", Role: codeR, Expertise: []string{"src/"}}, {ID: "r.1", Person: "e\u200bve", Role: secR, Expertise: []string{"src/"}}}
	_, missing := choose(pair)
	equal(t, len(missing), 1)
	both := &operations.Facts{Reviewers: []operations.Reviewer{{ID: "r.0", Person: "Eve", Role: codeR}, {ID: "r.1", Person: "e\u200bve", Role: secR}}}
	author := &operations.View{Proposal: operations.Proposal{Author: operations.Actor{ID: "a"}, AuthorPerson: "ada"}}
	if operations.Holds("reviewers_cover_roles", &operations.View{}, both) || operations.Holds("author_does_not_review", author, &operations.Facts{Reviewers: []operations.Reviewer{{ID: "r.1", Person: "Ada ", Role: codeR}}}) {
		t.Fatal("one person counts twice")
	}
	const second = "verifier.second.account"
	k := setup(t, evaluation.Scenario{})
	l := k.ledger()
	e := k.engine(l, verifies(k, func(r *operations.Receipt) { r.Verifier.ID = second }), func(o *operations.EngineOptions) {
		o.Registry = append(slices.Clone(o.Registry), operations.Account{ID: second, Person: " WES", Role: "independent-verifier", Kind: "human", Expertise: []string{}})
	})
	k.start(e)
	equal(t, k.until(e, "escalated").Reason, "verifier_is_the_author")
}

// a registry that cannot tell who is behind an account is refused, and a later change does not count
func TestRegistryMustNamePersons(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{})
	l := k.ledger()
	one := operations.Account{ID: "new.one", Person: "new", Role: "test-simulation-engineer", Kind: "tool", Expertise: []string{}}
	list := append(slices.Clone(k.w.Registry), one)
	last := len(list) - 1
	with := func(f func(*operations.Account)) []operations.Account {
		out := slices.Clone(list)
		f(&out[last])
		return out
	}
	make := func(r []operations.Account) error {
		_, err := operations.NewEngine(k.options(l, func(o *operations.EngineOptions) { o.Registry = r }))
		return err
	}
	for _, bad := range [][]operations.Account{
		nil, {{}}, with(func(a *operations.Account) { a.Person = "" }), with(func(a *operations.Account) { a.Person = " " }), with(func(a *operations.Account) { a.ID = "" }), with(func(a *operations.Account) { a.Role = "" }),
	} {
		refused(t, make(bad), "registry_not_valid")
	}
	refused(t, make(with(func(a *operations.Account) { a.ID, a.Person = "VERIFIER.VIC ", "wes" })), "registry_has_an_id_twice")
	e := k.engine(l, func(o *operations.EngineOptions) { o.Registry = list })
	list[last].ID = "changed.later"
	if r := e.Options().Registry; r[last].ID != "new.one" {
		t.Fatal(r[last])
	}
}
