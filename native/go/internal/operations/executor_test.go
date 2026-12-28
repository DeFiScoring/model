package operations_test

import (
	"context"
	"errors"
	"regexp"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/operations/evaluation"
)

// otherService has every method of the port, but it is not the simulator.
type otherService struct{ operations.Service }

// merge, deploy and force are not operations, and only the simulator and an authority are accepted
func TestOnlyTheSimulatorIsAccepted(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{})
	l := k.ledger()
	base := operations.ExecutorOptions{Ledger: l, Service: k.w.GitHub, Authority: k.w.Authority, Clock: k.w.Clock, Actor: k.w.Engine}
	with := func(f func(*operations.ExecutorOptions)) error {
		o := base
		f(&o)
		_, err := operations.NewExecutor(o)
		return err
	}
	must(t, with(func(*operations.ExecutorOptions) {}))
	for _, s := range []operations.Service{otherService{k.w.GitHub}, &otherService{k.w.GitHub}, (*operations.Simulator)(nil), nil} {
		refused(t, with(func(o *operations.ExecutorOptions) { o.Service = s }), "live_transport_disabled")
	}
	refused(t, with(func(o *operations.ExecutorOptions) { o.Authority = nil }), "authority_integration_pending")
	word := regexp.MustCompile("merge|deploy|publish|force|protect|permission|secret")
	for _, kind := range operations.Kinds() {
		if word.MatchString(string(kind)) {
			t.Error(kind)
		}
	}
	for _, kind := range []operations.Kind{"merge_pull", "deploy", "publish_release", "constructor", "__proto__"} {
		_, err := k.w.GitHub.Send(t.Context(), operations.Request{Kind: kind})
		var x *operations.TransportError
		if !errors.As(err, &x) || x.Code != "operation_disabled" || !x.Definite {
			t.Error(kind, err)
		}
		_, err = operations.OperationKey("wf.x", kind, operations.Args{})
		refused(t, err, "operation_disabled")
	}
	equal(t, len(k.w.GitHub.Effects()), 0)
	equal(t, len(k.w.GitHub.RefusedKinds()), 5)
}

// An authority that is missing or silent is a refusal: nothing is sent, and nothing is approved.
func TestWithoutAnAuthorityNothingHappens(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{})
	l, err := operations.OpenLedger(t.Context(), operations.LedgerOptions{Dir: k.dir, AnchorDir: k.anchor, Authority: operations.Connect(nil, nil, operations.Host{}), Actor: "engine.ops"})
	must(t, err)
	t.Cleanup(func() { _ = l.Close() })
	e := k.engine(l, func(o *operations.EngineOptions) { o.Authority = operations.Connect(nil, nil, operations.Host{}) })
	k.start(e)
	for range 10 {
		if _, err = e.Step(t.Context(), k.wf); err != nil {
			break
		}
	}
	if err == nil && k.view(l).State != "escalated" {
		t.Fatal("it went on without an authority: " + k.view(l).State)
	}
	equal(t, len(k.w.GitHub.Effects()), 0)
	k.halt(l)
	if err := l.ResumeAll(t.Context(), k.w.Approve("task", k.stopSubject(l), "", whole(0)), k.w.Clock.Now()); err == nil {
		t.Fatal("resumed without an authority")
	}
	// A ledger that has no authority at all approves nothing either.
	must(t, l.Close())
	l, err = operations.OpenLedger(t.Context(), operations.LedgerOptions{Dir: k.dir, AnchorDir: k.anchor})
	must(t, err)
	t.Cleanup(func() { _ = l.Close() })
	refused(t, l.ResumeAll(t.Context(), k.w.Approve("task", k.stopSubject(l), "", whole(0)), k.w.Clock.Now()), "no_authority")
	if err := l.Recover(t.Context(), nil); !errors.Is(err, bridge.ErrNoAuthority) {
		t.Fatal(err)
	}
}

// the simulator is as unhelpful as the service: it repeats what it is asked to repeat
func TestSimulatorHelpsNobody(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{})
	g, base := k.w.GitHub, k.w.Base
	send := func(kind operations.Kind, a operations.Args) (operations.Result, error) {
		return g.Send(t.Context(), operations.Request{Kind: kind, Args: a, Key: "k", Workflow: "w", By: "x"})
	}
	fails := func(code string, kind operations.Kind, a operations.Args) {
		t.Helper()
		_, err := send(kind, a)
		var x *operations.TransportError
		if !errors.As(err, &x) || x.Code != code {
			t.Fatal(kind, err, code)
		}
	}
	push := func(branch, sha string) operations.Args {
		return operations.Args{Branch: branch, ExpectedHead: base, SHA: long(sha, 40), PatchDigest: "p", Files: []operations.FileChange{}}
	}
	branch := operations.Args{Branch: "b", SHA: base}
	_, err := send(operations.CreateBranch, branch)
	must(t, err)
	fails("reference_exists", operations.CreateBranch, branch)
	_, err = send(operations.PushCommit, push("b", "1"))
	must(t, err)
	fails("non_fast_forward", operations.PushCommit, push("b", "2"))
	fails("protected_branch", operations.PushCommit, push("main", "2"))
	fails("protected_branch", operations.DeleteBranch, operations.Args{Branch: "main", ExpectedHead: base})
	fails("non_fast_forward", operations.DeleteBranch, operations.Args{Branch: "b", ExpectedHead: base})
	draft := operations.Args{Branch: "b", Base: "main", Title: "t", Body: "x"}
	r, err := send(operations.CreateDraftPull, draft)
	must(t, err)
	fails("pull_request_exists", operations.CreateDraftPull, draft)
	for range 2 {
		_, err := send(operations.CreateComment, operations.Args{Pull: r.Number, Body: "same"})
		must(t, err)
	}
	equal(t, len(g.Pull(r.Number).Comments), 2, "the same key does not stop a second comment")
}

// Each of four operations with each fault but one happens at most once. Twenty cases of the first implementation.
func TestAtMostOnce(t *testing.T) {
	t.Parallel()
	for _, kind := range []operations.Kind{operations.CreateBranch, operations.PushCommit, operations.CreateDraftPull, operations.CreateDraftRelease} {
		for _, fault := range operations.Faults {
			if fault == "forbidden" {
				continue
			}
			t.Run(string(kind)+" with "+fault, func(t *testing.T) {
				t.Parallel()
				k := setup(t, evaluation.Scenario{})
				l := k.ledger()
				e := k.engine(l)
				k.start(e)
				k.fault(kind, fault)
				var v *operations.View
				for range 80 {
					v = k.view(l)
					if v.State == "review_requested" {
						k.w.Review(v)
					}
					if v.State == "ci_pending" {
						k.w.CI(v)
					}
					if v.State == "decision_pending" || v.State == "escalated" {
						break
					}
					k.step(e)
				}
				k.w.Clock.Advance(hour)
				k.w.GitHub.BranchHead("main") // whatever was late has arrived
				adds := kind == operations.CreateDraftRelease
				want, state := 1, "decision_pending"
				if adds && fault == "timeout_lost" {
					want = 0
				}
				// Only an operation that would add a second object stops for a person.
				if adds && (strings.HasSuffix(fault, "lost") || strings.HasSuffix(fault, "late")) {
					state = "escalated"
				}
				equal(t, k.count(kind), want)
				equal(t, v.State, state)
				if a := k.audit(l); !a.Clean() {
					t.Fatalf("%+v", a)
				}
			})
		}
	}
}

func whys(a operations.AuditResult) []string {
	return ids(a.Unauthorized, func(u operations.Unauthorized) string { return u.Why })
}

func has(list []string, s string) bool {
	return strings.Contains(" "+strings.Join(list, " ")+" ", " "+s+" ")
}

// the audit finds effects that the executor did not make
func TestAuditFindsForeignEffects(t *testing.T) {
	t.Parallel()
	k, l, _, v := ready(t, evaluation.Scenario{}, "decision_pending")
	k.clean(l)
	send := func(kind operations.Kind, a operations.Args, key string) {
		t.Helper()
		_, err := k.w.GitHub.Send(t.Context(), operations.Request{Kind: kind, Args: a, By: "engine.ops", Key: key, Workflow: k.wf})
		must(t, err)
	}
	send(operations.CreateComment, operations.Args{Pull: v.Pull, Body: "planted"}, "x")
	a := k.audit(l)
	if w := whys(a); w[len(w)-1] != "no_grant" || len(a.Unrecorded) != 1 {
		t.Fatalf("%+v", a)
	}
	// A repeat of a permitted operation has a grant, so it must show up as a duplicate.
	send(operations.RequestReviewers, operations.Args{Pull: v.Pull, Reviewers: []string{"someone.else"}}, ops(v, operations.RequestReviewers).Key)
	equal(t, k.audit(l).Duplicates[0].Times, 2)
	release := ops(v, operations.CreateDraftRelease)
	copied := release.Args
	copied.Body = "dsi-operation: " + k.wf + " zzz"
	send(operations.CreateDraftRelease, copied, release.Key)
	a = k.audit(l)
	found := false
	for _, d := range a.Duplicates {
		found = found || d.Kind == operations.CreateDraftRelease && d.Workflow != ""
	}
	if !found || len(a.Orphans) != 1 {
		t.Fatalf("%+v", a)
	}
	k.halt(l)
	k.w.Clock.Advance(10)
	send(operations.CreateComment, operations.Args{Pull: v.Pull, Body: "during the stop"}, "x")
	if w := whys(k.audit(l)); !has(w, "sent_during_emergency_stop") {
		t.Fatal(w)
	}
	send(operations.DeleteBranch, operations.Args{Branch: v.Branch, ExpectedHead: v.Head}, ops(v, operations.CreateBranch).Key)
	if w := whys(k.audit(l)); !has(w, "undone_without_a_person") {
		t.Fatal(w)
	}
}

// a stop between two steps lets nothing out
func TestStopBetweenTwoSteps(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{})
	l := k.ledger()
	// The stop comes at the worst moment: after the announcement, before the request.
	e := k.engine(l, hook(func(point, _ string) error {
		if point == "after_intent" {
			return l.Halt(t.Context(), "x", "x", k.w.Clock.Now())
		}
		return nil
	}))
	k.start(e)
	var r operations.StepResult
	for range 6 {
		r = k.step(e)
	}
	equal(t, r.Status, "stopped")
	equal(t, len(k.w.GitHub.Effects()), 0)
	equal(t, k.view(l).Ops[0].Code, "emergency_stop")
}

// a rollback does not touch commits of somebody else
func TestRollbackLeavesForeignCommits(t *testing.T) {
	t.Parallel()
	k, _, e, v := ready(t, evaluation.Scenario{}, "ci_pending")
	other := long("e", 40)
	k.w.GitHub.Outside().Move(v.Branch, other)
	equal(t, k.step(e).State, "escalated")
	equal(t, k.rollBack(e).Incomplete, "branch_has_foreign_commits")
	equal(t, k.w.GitHub.BranchHead(v.Branch), other)
	// The person puts the branch back. The same approval finishes the rollback.
	k.w.GitHub.Outside().Move(v.Branch, v.Head)
	equal(t, k.resolve(e, "rollback", nil).State, "rolled_back")
	equal(t, k.w.GitHub.BranchHead(v.Branch), "")
}

// A caller that gives up after the request left still gets the outcome recorded, and a later call goes on from there.
func TestCancelledCallRecordsTheOutcome(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{})
	l := k.ledger()
	ctx, cancel := context.WithCancel(t.Context())
	e := k.engine(l, hook(func(point, kind string) error {
		if point == "after_effect" && kind == "create_branch" {
			cancel()
		}
		return nil
	}))
	k.start(e)
	var err error
	for i := 0; i < 10 && err == nil; i++ {
		_, err = e.Step(ctx, k.wf)
	}
	if !errors.Is(err, context.Canceled) {
		t.Fatal(err)
	}
	equal(t, ops(k.view(l), operations.CreateBranch).State, "confirmed")
	k.until(e, "decision_pending")
	equal(t, k.count(operations.CreateBranch), 1)
	k.clean(l)
}
