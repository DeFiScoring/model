package operations_test

import (
	"context"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/operations/evaluation"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// What the ledger must not believe: changed rows, claimed reviews, old answers and receipts of the author. Found by an independent review.

func (k *kit) judge(v *operations.View, envelopes []any, epoch int64, threads ...operations.Thread) operations.Verdict {
	k.t.Helper()
	out, err := operations.Judge(k.t.Context(), operations.Hearing{View: v, Envelopes: envelopes, Threads: threads, Authority: k.w.Authority, Actor: k.w.Engine.ID, Epoch: epoch, Now: k.w.Clock.Now()})
	must(k.t, err)
	return out
}

// verifies changes the receipts of the synthetic verifier.
func verifies(k *kit, f func(*operations.Receipt)) change {
	return func(o *operations.EngineOptions) {
		plain := o.Tools.Verify
		o.Tools.Verify = func(ctx context.Context, v *operations.View) (*operations.Receipt, error) {
			r, err := plain(ctx, v)
			if r != nil {
				f(r)
			}
			return r, err
		}
	}
}

// a changed row stops the work, wherever it is, in this process and in a new one
func TestChangedRowStopsTheWork(t *testing.T) {
	t.Parallel()
	for name, x := range map[string]struct {
		where string
		hide  bool
	}{
		"last": {"ORDER BY seq DESC LIMIT 1", false}, "first transition": {"WHERE type = 'transition' ORDER BY seq LIMIT 1", false}, "a failure called a pass": {"ORDER BY seq DESC LIMIT 1", true},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			k, l, _, _ := ready(t, evaluation.Scenario{Tests: []string{"failed", "failed", "failed", "failed"}}, "tests_failed")
			must(t, l.Close())
			db := database(t, k.file())
			_, err := db.Exec("DROP TRIGGER events_no_update")
			must(t, err)
			var seq int
			var body string
			must(t, db.QueryRow("SELECT seq, body FROM events "+x.where).Scan(&seq, &body))
			changed := strings.Replace(body, "{", `{"x":1,`, 1)
			if x.hide {
				changed = strings.Replace(strings.Replace(body, "fail_tests", "pass_tests", 1), `"to":"tests_failed"`, `"to":"tests_passed"`, 1)
			}
			if changed == body {
				t.Fatal("nothing changed")
			}
			_, err = db.Exec("UPDATE events SET body = ? WHERE seq = ?", changed, seq)
			must(t, err)
			must(t, db.Close())
			again := k.ledger()
			_, err = again.View(t.Context(), k.wf)
			refused(t, err, "ledger_damaged")
			equal(t, kindOf(err), wire.Drift)
			_, err = again.Acquire(t.Context(), k.wf, "w", 1000, k.w.Clock.Now()+9e6)
			refused(t, err, "ledger_damaged")
			_, err = k.engine(again).Step(t.Context(), k.wf)
			refused(t, err, "ledger_damaged")
		})
	}
}

// nobody can claim a review: the ledger judges the signed ones itself
func TestReviewCannotBeClaimed(t *testing.T) {
	t.Parallel()
	k, l, e, v := ready(t, evaluation.Scenario{}, "review_requested")
	now := k.w.Clock.Now()
	given := operations.Verdict{Status: "approved", Head: v.Head, PatchDigest: v.PatchDigest, Accepted: []operations.Accepted{}}
	accept := func(verdict operations.Verdict, said operations.Said, why string) {
		t.Helper()
		_, err := l.Transition(t.Context(), k.wf, v.Lease.Fence, "accept_review", operations.Facts{Verdict: &verdict}, now, nil, said)
		if err == nil || wire.CodeOf(err) != "review_claimed" {
			t.Fatal(why, err)
		}
	}
	accept(given, operations.Said{}, "nobody said anything")
	k.w.Review(v)
	envelopes, none := k.w.GitHub.Reviews(v.Pull), []operations.Thread{}
	equal(t, len(envelopes), 2)
	accept(given, operations.Said{Envelopes: envelopes, Threads: none}, "the verdict has to name them")
	accept(given, operations.Said{Envelopes: envelopes[1:], Threads: none}, "one is missing")
	good := given
	good.Accepted = k.judge(k.view(l), envelopes, 1).Accepted
	accept(good, operations.Said{Envelopes: envelopes}, "unknown threads")
	accept(good, operations.Said{Envelopes: envelopes, Threads: []operations.Thread{{ID: "t1"}}}, "an open thread")
	equal(t, k.step(e).State, "ci_pending")
}

// A receipt from the future, of another author or from before the candidate verifies nothing. The first implementation also refused an
// authority with its own methods. In Go the authority is an interface, and the one of a program is bridge.Remote.
func TestReceiptMustFitInTimeAndAuthor(t *testing.T) {
	t.Parallel()
	for name, f := range map[string]func(*operations.Receipt){
		"from the future": func(r *operations.Receipt) { r.FinishedAt = "2099-01-01T00:00:00.000Z" },
		"of another author": func(r *operations.Receipt) {
			r.Author = operations.Actor{ID: "somebody.else", Role: "test-simulation-engineer", Kind: "model"}
		},
		"from before the candidate": func(r *operations.Receipt) {
			r.StartedAt, r.FinishedAt = "2020-01-01T00:00:00.000Z", "2020-01-01T00:00:00.000Z"
		},
		"task":        func(r *operations.Receipt) { r.TaskID = "task.other" },
		"base":        func(r *operations.Receipt) { r.BaseSHA = long("f", 40) },
		"patch":       func(r *operations.Receipt) { r.Subject = operations.Subject{Kind: "patch", Digest: long("f", 64)} },
		"independent": func(r *operations.Receipt) { r.Independent = false },
	} {
		k := setup(t, evaluation.Scenario{})
		l := k.ledger()
		e := k.engine(l, verifies(k, f))
		k.start(e)
		if v := k.until(e, "escalated"); v.Reason != "verification_not_valid" {
			t.Error(name, v.Reason)
		}
	}
	if operations.Holds("receipt_passed", &operations.View{}, &operations.Facts{}) {
		t.Fatal("no receipt")
	}
}

// a yes from before a no does not answer the question that comes after it
func TestOldYesAnswersNoNewQuestion(t *testing.T) {
	t.Parallel()
	k, l, e, v := ready(t, evaluation.Scenario{}, "decision_pending")
	approve := func(outcome string) any {
		return k.w.Approve("release", v.ReleaseDigest, outcome, evaluation.Statement{})
	}
	early := approve("")
	k.w.Clock.Advance(minute)
	equal(t, k.decide(e, approve("deny")).State, "escalated")
	k.w.Clock.Advance(minute)
	k.resolve(e, "resume", k.w.Resolution(k.inspect(e), "resume"))
	back := k.until(e, "decision_pending")
	equal(t, back.ReleaseDigest, v.ReleaseDigest)
	_, err := e.Decide(t.Context(), k.wf, early)
	refused(t, err, "approval_before_the_question")
	k.w.Clock.Advance(minute)
	equal(t, k.decide(e, approve("")).State, "completed_simulation")
	equal(t, k.view(l).State, "completed_simulation")
}

// a name that every object has is no operation
func TestStrangeNamesAreNoOperations(t *testing.T) {
	t.Parallel()
	k, l, _, v := ready(t, evaluation.Scenario{}, "branch_proposed")
	for _, kind := range []operations.Kind{"constructor", "toString", "__proto__", ""} {
		_, err := l.Intend(t.Context(), k.wf, v.Lease.Fence, operations.Announcement{Key: "k", Kind: kind, Grant: "g"}, k.w.Clock.Now())
		refused(t, err, "operation_disabled")
	}
}

// a pull request from a fork on the same files stops the work, and a task for a fork never starts
func TestForks(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{})
	l := k.ledger()
	e := k.engine(l)
	k.start(e)
	k.w.GitHub.Outside().AddPull(operations.Pull{Number: 77, Title: "From a fork", Branch: "patch-1", Paths: []string{"src/app/main.mjs"}})
	equal(t, k.until(e, "escalated").Reason, "competing_pull_request")
	equal(t, k.w.GitHub.Pull(77).State, "open", "it belongs to somebody else")
	other := setup(t, evaluation.Scenario{})
	p := other.w.Proposal()
	p.Task.Target.Repo = "someone/fork"
	refused(t, other.engine(other.ledger()).Start(t.Context(), other.wf, p), "wrong_repository")
}
