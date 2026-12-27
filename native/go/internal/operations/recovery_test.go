package operations_test

import (
	"context"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/operations/evaluation"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Each of these was a defect that an independent review found.

// a stop does not turn a restored copy into the current history
func TestStopDoesNotAdoptACopy(t *testing.T) {
	t.Parallel()
	k, l, _, _ := ready(t, evaluation.Scenario{}, "branch_proposed")
	must(t, l.Close())
	restore := k.save()
	l = k.ledger()
	k.w.Clock.Advance(31 * minute)
	k.until(k.engine(l), "tests_running")
	must(t, l.Close())
	restore()
	l = k.ledger()
	k.halt(l)
	h, err := l.Verify(t.Context())
	must(t, err)
	s, err := l.Status(t.Context())
	must(t, err)
	equal(t, []bool{h.Restored, h.OK, s.Halted}, []bool{true, false, true})
	refused(t, l.ResumeAll(t.Context(), k.w.Approve("task", k.stopSubject(l), "", whole(0)), k.w.Clock.Now()), "history_was_restored")
	equal(t, k.adopt(l, 0), []string{k.wf})
}

// the same copy restored twice revives no approval and no fence
func TestCopyRestoredTwice(t *testing.T) {
	t.Parallel()
	k, l, _, _ := ready(t, evaluation.Scenario{}, "branch_proposed")
	ctx, clock := t.Context(), k.w.Clock
	must(t, l.Close())
	restore := k.save()
	l = k.ledger()
	clock.Advance(31 * minute)
	var last int64
	for range 5 {
		var err error
		last, err = l.Acquire(ctx, k.wf, "w", minute, clock.Now())
		must(t, err)
		clock.Advance(2 * minute)
	}
	must(t, l.Close())
	var fences, generations []int64
	var used []any
	for i := range int64(2) {
		restore()
		l = k.ledger()
		k.adopt(l, i+1)
		s, err := l.Status(ctx)
		must(t, err)
		generations = append(generations, s.Generation)
		for _, old := range used {
			if err := l.ResumeAll(ctx, old, clock.Now()); err == nil || !strings.HasPrefix(wire.CodeOf(err), "approval_") {
				t.Fatal(err)
			}
		}
		good := k.w.Approve("task", k.stopSubject(l), "", whole(i+2))
		must(t, l.ResumeAll(ctx, good, clock.Now()))
		used = append(used, good)
		f, err := l.Acquire(ctx, k.wf, "w"+string(rune('0'+i)), minute, clock.Now())
		must(t, err)
		fences = append(fences, f)
		clock.Advance(2 * minute)
		must(t, l.Close())
	}
	equal(t, generations, []int64{2, 3})
	if last >= fences[0] || fences[0] >= fences[1] {
		t.Fatal("a fence from before a restore is given out again", last, fences)
	}
}

// a rollback that was approved before a restore needs a new approval
func TestRollbackApprovalEndsWithARestore(t *testing.T) {
	t.Parallel()
	k, l, _, v := ready(t, evaluation.Scenario{Reviews: []plan{{secR: "reject"}}}, "escalated")
	must(t, l.StartRollback(t.Context(), k.wf, v.Lease.Fence, k.w.Resolution(v, "rollback"), k.w.Clock.Now()))
	must(t, l.Close())
	restore := k.save()
	l = k.ledger()
	k.halt(l)
	must(t, l.Close())
	restore()
	l = k.ledger()
	k.adopt(l, 0)
	k.w.Generation = 2
	k.resumeAll(l, 0)
	next := k.engine(l, holder("next"))
	_, err := next.Resolve(t.Context(), k.wf, "rollback", nil)
	refused(t, err, "approval_malformed")
	equal(t, k.rollBack(next).State, "rolled_back")
	k.clean(l)
}

// a handle that was open during a restore does not answer from memory
func TestOpenHandleSeesARestore(t *testing.T) {
	t.Parallel()
	k, l, e, _ := ready(t, evaluation.Scenario{}, "branch_proposed")
	restore := k.save()
	k.until(e, "decision_pending")
	restore()
	if old, err := l.Restored(t.Context()); err != nil || !old {
		t.Fatal(old, err)
	}
	equal(t, k.adopt(l, 0), []string{k.wf})
	equal(t, k.view(l).State, "escalated")
	equal(t, k.view(l), k.view(k.ledger()))
}

// resuming a restored ledger leaves one draft release
func TestRestoredLedgerLeavesOneDraft(t *testing.T) {
	t.Parallel()
	k, l, _, _ := ready(t, evaluation.Scenario{Again: true}, "ci_accepted")
	must(t, l.Close())
	restore := k.save()
	l = k.ledger()
	k.w.Clock.Advance(31 * minute)
	k.until(k.engine(l), "decision_pending")
	must(t, l.Close())
	equal(t, len(k.w.GitHub.Releases()), 1)
	restore()
	l = k.ledger()
	k.adopt(l, 0)
	k.w.Generation = 2
	k.resumeAll(l, 0)
	e := k.engine(l, holder("w2"))
	k.resolve(e, "resume", k.w.Resolution(k.inspect(e), "resume"))
	v := k.until(e, "decision_pending")
	left := k.w.GitHub.Releases()
	equal(t, len(left), 1)
	var known []string
	for _, x := range v.Live {
		if x.Kind == operations.CreateDraftRelease {
			known = append(known, x.Target)
		}
	}
	equal(t, known, []string{"release:" + string(rune('0'+left[0].ID))})
}

// A worker that slept between the announcement and the last question sends nothing. Two kinds of effect and three things that happened
// meanwhile, six cases of the first implementation.
func TestSleepingWorkerSendsNothing(t *testing.T) {
	t.Parallel()
	type meanwhile = func(k *kit, b *operations.Ledger, o *operations.Operation)
	take := func(k *kit, b *operations.Ledger) int64 {
		f, err := b.Acquire(k.t.Context(), k.wf, "fresh", 60*minute, k.w.Clock.Now())
		must(k.t, err)
		return f
	}
	for _, kind := range []operations.Kind{operations.CreateBranch, operations.CreateComment} {
		for how, f := range map[string]meanwhile{
			"its lease ran out":            func(*kit, *operations.Ledger, *operations.Operation) {},
			"another worker has the lease": func(k *kit, b *operations.Ledger, _ *operations.Operation) { take(k, b) },
			"another worker replaced the try": func(k *kit, b *operations.Ledger, o *operations.Operation) {
				fence, now := take(k, b), k.w.Clock.Now()
				must(k.t, b.Settle(k.t.Context(), k.wf, o.Key, operations.Settlement{State: "absent", Via: "lookup", Ambiguous: true}, now))
				_, err := b.Intend(k.t.Context(), k.wf, fence, operations.Announcement{Key: o.Key, Kind: o.Kind, Args: o.Args, Grant: o.Grant}, now)
				must(k.t, err)
			},
		} {
			t.Run(string(kind)+": "+how, func(t *testing.T) {
				t.Parallel()
				k := setup(t, evaluation.Scenario{Reviews: []plan{{secR: "changes"}}})
				a, b, slept := k.ledger(), k.ledger(), false
				slow := k.engine(a, holder("slow"), hook(func(point, x string) error {
					if point == "after_intent" && x == string(kind) && !slept {
						slept = true
						k.w.Clock.Advance(31 * minute)
						f(k, b, ops(k.view(a), kind))
					}
					return nil
				}))
				k.start(slow)
				var err error
				for i := 0; i < 60 && err == nil; i++ {
					if v := k.view(a); v.State == "review_requested" {
						k.w.Review(v)
					}
					_, err = slow.Step(t.Context(), k.wf)
				}
				refused(t, err, "lease_lost")
				equal(t, []any{slept, k.count(kind)}, []any{true, 0})
				// The next worker finishes the job, once.
				k.w.Clock.Advance(61 * minute)
				next := k.engine(b, holder("next"))
				for range 60 {
					v := k.view(b)
					if v.State == "decision_pending" {
						break
					}
					switch v.State {
					case "escalated":
						k.resolve(next, "resume", k.w.Resolution(k.inspect(next), "resume"))
						continue
					case "review_requested":
						k.w.Review(v)
					case "ci_pending":
						k.w.CI(v)
					}
					k.step(next)
				}
				equal(t, k.view(b).State, "decision_pending")
				equal(t, k.count(kind), 1)
				k.clean(b)
			})
		}
	}
}

// slowClock lets something happen after the first wait.
type slowClock struct {
	*evaluation.Clock
	once func()
}

func (c *slowClock) Sleep(ctx context.Context, ms int64) error {
	err := c.Clock.Sleep(ctx, ms)
	if f := c.once; f != nil {
		c.once = nil
		f()
	}
	return err
}

// a worker that lost its lease while it looked says nothing about the operation
func TestLeaseLostWhileLooking(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{})
	a, b := k.ledger(), k.ledger()
	clock := &slowClock{Clock: k.w.Clock}
	slow := k.engine(a, holder("slow"), func(o *operations.EngineOptions) { o.Clock = clock })
	k.start(slow)
	k.until(slow, "dependency_ready")
	k.fault(operations.CreateBranch, "timeout_lost")
	clock.once = func() {
		k.w.Clock.Advance(31 * minute)
		_, err := b.Acquire(t.Context(), k.wf, "fresh", 60*minute, k.w.Clock.Now())
		must(t, err)
	}
	_, err := slow.Step(t.Context(), k.wf)
	refused(t, err, "lease_lost")
	equal(t, k.view(b).Ops[0].State, "pending")
}

// an old worker's late reply corrects a record, but cannot close a newer attempt
func TestLateReply(t *testing.T) {
	t.Parallel()
	k, l, f := started(t, 1e9)
	now := k.w.Clock.Now()
	intend := func() {
		t.Helper()
		_, err := l.Intend(t.Context(), k.wf, f, operations.Announcement{Key: "k", Kind: operations.CreateBranch, Grant: "g"}, now)
		must(t, err)
	}
	settle := func(s operations.Settlement) { t.Helper(); must(t, l.Settle(t.Context(), k.wf, "k", s, now)) }
	intend()
	settle(operations.Settlement{State: "absent", Via: "lookup", Ambiguous: true})
	intend()
	settle(operations.Settlement{State: "rejected", Via: "reply", Attempt: 1})
	equal(t, k.view(l).Ops.Get("k").State, "pending")
	settle(operations.Settlement{State: "absent", Via: "lookup", Ambiguous: true, Attempt: 2})
	late := confirmed("branch:x")
	late.Attempt = 1
	settle(late)
	equal(t, len(k.view(l).Live), 1, "what did happen is recorded, however late")
}

// a workflow is closed only by a person and only when nothing can arrive any more
func TestClosing(t *testing.T) {
	t.Parallel()
	ctx := t.Context()
	resolve := func(k *kit, e *operations.Engine, v *operations.View, action, code string) {
		t.Helper()
		_, err := e.Resolve(ctx, k.wf, action, k.w.Resolution(v, action))
		refused(t, err, code)
	}
	k := setup(t, evaluation.Scenario{})
	l := k.ledger()
	e := k.engine(l)
	k.start(e)
	k.fault(operations.CreateBranch, "timeout_late", "server_error", "server_error")
	v := k.until(e, "escalated")
	equal(t, v.Reason, "attempts_exhausted")
	_, err := l.Transition(ctx, k.wf, v.Lease.Fence, "abort", operations.Facts{Reason: "x", RemoteLeft: ptr(0)}, k.w.Clock.Now(), nil, operations.Said{})
	refused(t, err, "transition_not_allowed")
	_, err = e.Resolve(ctx, k.wf, "close", nil)
	refused(t, err, "approval_malformed")
	resolve(k, e, v, "close", "outcomes_are_certain")
	v = k.inspect(e)
	equal(t, len(v.Live), 1, "the late branch was found")
	resolve(k, e, v, "close", "no_effect_left")
	equal(t, k.resolve(e, "rollback", k.w.Resolution(v, "rollback")).State, "rolled_back")
	k.clean(l)

	// The branch is not there yet when somebody wants to close, and it comes afterwards.
	h := setupAs(t, evaluation.Scenario{}, 2, false)
	c := h.engine(h.ledger())
	h.start(c)
	h.fault(operations.CreateBranch, "timeout_late", "forbidden")
	x := h.until(c, "escalated")
	equal(t, h.w.GitHub.BranchHead("dsi/kit-2/work"), "")
	resolve(h, c, x, "close", "outcomes_are_certain")
	h.w.Clock.Advance(5 * minute)
	if h.w.GitHub.BranchHead("dsi/kit-2/work") == "" {
		t.Fatal("the late branch did not come")
	}

	// Without any effect it can be closed, but not before the time for a late request is over.
	j := setupAs(t, evaluation.Scenario{}, 1, false)
	m := j.ledger()
	g := j.engine(m)
	j.start(g)
	j.fault(operations.CreateBranch, "timeout_lost", "forbidden")
	j.until(g, "escalated")
	refused(t, m.Looked(ctx, j.wf, j.w.Clock.Now()), "outcome_not_settled")
	equal(t, j.resolve(g, "close", j.w.Resolution(j.inspect(g), "close")).State, "aborted")
}

// after a decision that came too late, the wait starts again
func TestLateDecisionStartsTheWaitAgain(t *testing.T) {
	t.Parallel()
	k, l, e, _ := ready(t, evaluation.Scenario{}, "decision_pending")
	k.w.Clock.Advance(49 * hour)
	v := k.until(e, "escalated")
	k.resolve(e, "resume", k.w.Resolution(v, "resume"))
	if v.Reason == "no_human_decision" {
		equal(t, *k.view(l).AskedAt, k.w.Clock.Now())
	}
	if r := k.step(e); r.State == "escalated" {
		t.Fatal(r)
	}
}

// a copied marker does not make a stranger's work ours
func TestCopiedMarker(t *testing.T) {
	t.Parallel()
	k, l, e, v := ready(t, evaluation.Scenario{}, "decision_pending")
	g := k.w.GitHub
	g.Outside().AddPull(operations.Pull{Number: 900, Branch: "someone/copy", Body: g.Pull(v.Pull).Body})
	g.Outside().Release(operations.DraftRelease{Tag: "x", Body: g.Releases()[0].Body})
	k.decide(e, k.w.Approve("release", v.ReleaseDigest, "deny", evaluation.Statement{}))
	equal(t, k.rollBack(e).State, "rolled_back")
	equal(t, []any{g.Pull(900).State, len(g.Releases())}, []any{"open", 1})
	k.clean(l)
}

const kitBranch = "dsi/kit-0/work"

// a branch that was already there is not adopted and not deleted
func TestForeignBranchIsNotAdopted(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{})
	e := k.engine(k.ledger())
	k.start(e)
	k.w.GitHub.Outside().Move(kitBranch, k.w.Base)
	equal(t, k.until(e, "escalated").Reason, "create_branch_conflict")
	equal(t, k.rollBack(e).State, "rolled_back")
	equal(t, k.w.GitHub.BranchHead(kitBranch), k.w.Base)
}

// a branch that somebody makes at the same moment is not ours
func TestBranchMadeAtTheSameMoment(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{})
	e := k.engine(k.ledger(), hook(func(point, kind string) error {
		if point == "after_intent" && kind == "create_branch" {
			k.w.GitHub.Outside().Move(kitBranch, k.w.Base)
		}
		return nil
	}))
	k.start(e)
	equal(t, k.until(e, "escalated").Reason, "create_branch_reference_exists")
	equal(t, k.rollBack(e).State, "rolled_back")
	equal(t, k.w.GitHub.BranchHead(kitBranch), k.w.Base)
}

// an adoption does not make later workflows trust a branch they did not make
func TestAdoptionTrustsNoForeignBranch(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{})
	l := k.ledger()
	k.halt(l)
	k.resumeAll(l, 0)
	must(t, l.Close())
	restore := k.save()
	l = k.ledger()
	k.halt(l)
	must(t, l.Close())
	restore()
	l = k.ledger()
	k.adopt(l, 0)
	k.w.Generation = 2
	k.resumeAll(l, 0)
	e := k.engine(l)
	k.start(e)
	k.w.GitHub.Outside().Move(kitBranch, k.w.Base)
	equal(t, k.until(e, "escalated").Reason, "create_branch_conflict")
	k.rollBack(e)
	equal(t, k.w.GitHub.BranchHead(kitBranch), k.w.Base)
}

// a decision looks at the ground once more and leaves the approval unused
func TestDecisionLooksAtTheGround(t *testing.T) {
	t.Parallel()
	for reason, f := range map[string]func(operations.Outside, *operations.View){
		"issue_not_open": func(o operations.Outside, _ *operations.View) {
			o.SetIssue(operations.Issue{Number: 7, State: "closed"})
		},
		"dependency_disappeared": func(o operations.Outside, _ *operations.View) { o.SetDependency(3, "open") },
		"base_moved":             func(o operations.Outside, _ *operations.View) { o.Move("main", long("f", 40)) },
		"branch_head_moved":      func(o operations.Outside, v *operations.View) { o.Move(v.Branch, long("e", 40)) },
	} {
		k, l, e, v := ready(t, evaluation.Scenario{}, "decision_pending")
		f(k.w.GitHub.Outside(), v)
		equal(t, k.decide(e, k.w.Approve("release", v.ReleaseDigest, "", evaluation.Statement{})).State, "escalated")
		equal(t, k.view(l).Reason, reason)
		if used, err := l.Recorded(t.Context(), "approval:decision.kit-0.3"); err != nil || used {
			t.Fatal("the approval was used", err)
		}
	}
}

// the author's own person cannot approve the release
func TestAuthorCannotApprove(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{})
	e := k.engine(k.ledger())
	p := k.w.Proposal()
	p.Dependencies, p.AuthorPerson = nil, "ola"
	must(t, e.Start(t.Context(), k.wf, p))
	v := k.until(e, "decision_pending")
	_, err := e.Decide(t.Context(), k.wf, k.w.Approve("release", v.ReleaseDigest, "", evaluation.Statement{}))
	refused(t, err, "approval_not_independent")
}

// evidence must fit the facts, and notes cannot remove a limitation
func TestNotesRemoveNothing(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{})
	e := k.engine(k.ledger(), func(o *operations.EngineOptions) {
		o.Notes.Limitations, o.Notes.Rollback = []string{"One more."}, []string{}
	})
	k.start(e)
	push := ops(k.until(e, "commit_prepared"), operations.PushCommit)
	v := k.until(e, "draft_pr_prepared")
	v.State = "tests_failed"
	_, why := operations.Check(v, "revise", &operations.Facts{Operation: push.Key, Head: long("9", 40), PatchDigest: long("8", 64), Files: push.Args.Files, Answers: []string{}})
	equal(t, why, "commit_confirmed", "the push of an earlier candidate proves nothing for this one")
	v = k.until(e, "decision_pending")
	r := v.Release
	if !slices.ContainsFunc(r.Limitations, func(s string) bool { return strings.Contains(s, "#47") }) || !slices.Contains(r.Limitations, "One more.") || len(r.Rollback) < 4 {
		t.Fatal(r.Limitations, r.Rollback)
	}
	equal(t, r.Version, operations.ReleaseVersion{Candidate: 1})
	edited := *r
	edited.Limitations = []string{}
	v.State = "ci_accepted"
	_, why = operations.Check(v, "prepare_release", &operations.Facts{Operation: ops(v, operations.CreateDraftRelease).Key, Release: &edited, Verdict: v.Verdict, CI: &operations.Gate{Accepted: true, SHA: v.Head}})
	equal(t, why, "release_ready")
}

// a crash during the very first start can be repaired by starting again
func TestCrashDuringTheFirstStart(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{})
	must(t, k.ledger().Close())
	anchor := filepath.Join(k.anchor, "operations-anchor.sqlite")
	fresh := func() {
		t.Helper()
		l, err := k.open()
		must(t, err)
		h, err := l.Verify(t.Context())
		must(t, err)
		equal(t, h.Events, int64(0))
		must(t, l.Close())
	}
	must(t, os.WriteFile(k.file(), nil, 0o600))
	must(t, os.Remove(anchor))
	fresh()
	must(t, os.WriteFile(k.file(), nil, 0o600))
	must(t, os.WriteFile(anchor, nil, 0o600))
	fresh()
}

// the writer cannot verify its own work under another spelling or a second account
func TestWriterCannotVerify(t *testing.T) {
	t.Parallel()
	for _, x := range [][2]string{{"WRITER.WES", "verification_not_valid"}, {"account.two", "verifier_is_the_author"}, {"somebody.new", "verifier_not_registered"}} {
		k := setup(t, evaluation.Scenario{})
		l := k.ledger()
		e := k.engine(l, verifies(k, func(r *operations.Receipt) { r.Verifier.ID = x[0] }), func(o *operations.EngineOptions) {
			o.Registry = append(slices.Clone(o.Registry), operations.Account{ID: "Account.Two", Person: "wes", Role: codeR})
		})
		k.start(e)
		equal(t, k.until(e, "escalated").Reason, x[1], x[0])
	}
}

// the person who ran the tests does not review as well
func TestVerifierDoesNotReview(t *testing.T) {
	t.Parallel()
	// The verifier has a second account that would be the best reviewer.
	_, _, _, v := ready(t, evaluation.Scenario{}, "review_requested", func(o *operations.EngineOptions) {
		o.Registry = append(slices.Clone(o.Registry), operations.Account{ID: "reviewer.vic2", Person: "Vic", Role: codeR, Kind: "model", Expertise: []string{"src/", "test/"}, Load: -99})
	})
	if len(v.Reviewers) != 2 || slices.ContainsFunc(v.Reviewers, func(r operations.Reviewer) bool { return r.ID == "reviewer.vic2" }) {
		t.Fatal(v.Reviewers)
	}
}
