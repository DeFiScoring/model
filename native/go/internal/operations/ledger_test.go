package operations_test

import (
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/operations/evaluation"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

var branchArgs = operations.Args{Branch: "dsi/kit-0/work", SHA: commit}

func branchIntent(t testing.TB, wf string) operations.Announcement {
	t.Helper()
	key, err := operations.OperationKey(wf, operations.CreateBranch, branchArgs)
	must(t, err)
	return operations.Announcement{Key: key, Kind: operations.CreateBranch, Args: branchArgs, Grant: "g"}
}

// started is a workflow that nobody has touched, with a lease.
func started(t *testing.T, ttl int64) (*kit, *operations.Ledger, int64) {
	t.Helper()
	k := setup(t, evaluation.Scenario{})
	l := k.ledger()
	k.start(k.engine(l))
	fence, err := l.Acquire(t.Context(), k.wf, "w", ttl, k.w.Clock.Now())
	must(t, err)
	return k, l, fence
}

func confirmed(target string) operations.Settlement {
	return operations.Settlement{State: "confirmed", Result: &operations.Result{Target: target}, Via: "reply"}
}

// the ledger is append-only and shows any change made behind its back
func TestLedgerIsAppendOnly(t *testing.T) {
	t.Parallel()
	k, l, _ := started(t, 1000)
	if h, err := l.Verify(t.Context()); err != nil || !h.OK {
		t.Fatal(h, err)
	}
	must(t, l.Close())
	db := database(t, k.file())
	for _, q := range []string{"UPDATE events SET at = 0", "DELETE FROM events"} {
		if _, err := db.Exec(q); err == nil || !strings.Contains(err.Error(), "append_only") {
			t.Fatal(q, err)
		}
	}
	// An attacker with the file can drop the trigger. The chain still shows it.
	_, err := db.Exec("DROP TRIGGER events_no_update; UPDATE events SET body = replace(body, 'synthetic', 'Synthetic') WHERE seq = 1")
	must(t, err)
	must(t, db.Close())
	h, err := k.ledger().Verify(t.Context())
	must(t, err)
	if h.OK || h.BrokenAt == nil || *h.BrokenAt != 1 {
		t.Fatalf("%+v", h)
	}
}

// a restored copy refuses every change until a person adopts it
func TestRestoredCopyNeedsAdoption(t *testing.T) {
	t.Parallel()
	k, l, _, _ := ready(t, evaluation.Scenario{}, "branch_proposed")
	ctx := t.Context()
	must(t, l.Close())
	restore := k.save()
	l = k.ledger()
	k.w.Clock.Advance(hour)
	k.until(k.engine(l), "review_requested")
	must(t, l.Close())
	restore()
	l = k.ledger()
	now, w := k.w.Clock.Now(), k.w
	if old, err := l.Restored(ctx); err != nil || !old {
		t.Fatal(old, err)
	}
	_, err := l.Acquire(ctx, k.wf, "w", 1000, now)
	refused(t, err, "history_was_restored")
	equal(t, kindOf(err), wire.Drift)
	good := w.Approve("task", k.adoptionSubject(l), "", whole(0))
	_, err = l.Adopt(ctx, w.Approve("task", long("0", 64), "", whole(0)), now)
	refused(t, err, "approval_for_something_else")
	_, err = l.Adopt(ctx, w.Sign("reviewer.ada", evaluation.Statement{Kind: "review", SubjectKind: "task", Subject: k.adoptionSubject(l)}), now)
	refused(t, err, "approval_wrong_kind")
	refused(t, l.ResumeAll(ctx, good, now), "history_was_restored")
	open, err := l.Adopt(ctx, good, now)
	must(t, err)
	equal(t, open, []string{k.wf})
	s, err := l.Status(ctx)
	must(t, err)
	equal(t, s, operations.Status{Halted: true, Generation: 2})
	equal(t, k.view(l).State, "escalated")
	_, err = l.Adopt(ctx, good, now)
	refused(t, err, "history_is_current")
	// Approvals from before the restore are void.
	refused(t, l.ResumeAll(ctx, w.Approve("task", k.stopSubject(l), "", whole(1)), now), "approval_from_an_earlier_epoch")
	w.Generation = 2
	k.resumeAll(l, 0)
	if s, err = l.Status(ctx); err != nil || s.Halted {
		t.Fatal(s, err)
	}
	// The commit and the draft were lost from the history. The rollback finds them by looking.
	e := k.engine(l, holder("worker.2"))
	equal(t, k.rollBack(e).State, "rolled_back")
	equal(t, w.GitHub.Traces(k.wf, "dsi/kit-0/", "engine.ops"), operations.Traces{})
}

// a missing anchor or ledger is not a fresh start
func TestMissingFileIsNoFreshStart(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{})
	must(t, k.ledger().Close())
	must(t, os.Remove(filepath.Join(k.anchor, "operations-anchor.sqlite")))
	_, err := k.open()
	refused(t, err, "anchor_missing")
	j := setup(t, evaluation.Scenario{})
	must(t, j.ledger().Close())
	must(t, os.Remove(j.file()))
	_, err = j.open()
	refused(t, err, "ledger_missing")
	equal(t, kindOf(err), wire.Drift)
	_, err = operations.OpenLedger(t.Context(), operations.LedgerOptions{Dir: j.root, AnchorDir: j.root})
	refused(t, err, "anchor_not_separate")
}

// one worker at a time, and a replaced worker can write nothing more
func TestOneWorkerAtATime(t *testing.T) {
	t.Parallel()
	k, l, one := started(t, 1000)
	ctx, now, intent := t.Context(), k.w.Clock.Now(), branchIntent(t, k.wf)
	_, err := l.Acquire(ctx, k.wf, "w2", 1000, now+999)
	refused(t, err, "workflow_is_leased")
	two, err := l.Acquire(ctx, k.wf, "w2", 1000, now+1000)
	must(t, err)
	if two <= one {
		t.Fatal(one, two)
	}
	_, err = l.Intend(ctx, k.wf, one, intent, now+1001)
	refused(t, err, "lease_lost")
	_, err = l.Transition(ctx, k.wf, one, "abort", operations.Facts{Reason: "x"}, now+1001, nil, operations.Said{})
	refused(t, err, "lease_lost")
	_, err = l.Intend(ctx, k.wf, two, intent, now+2000)
	refused(t, err, "lease_expired")
	n, err := l.Intend(ctx, k.wf, two, intent, now+1500)
	must(t, err)
	equal(t, n, 1)
}

// an effect is announced once, and its outcome is final
func TestOutcomeIsFinal(t *testing.T) {
	t.Parallel()
	k, l, f := started(t, 1e6)
	ctx, now, intent := t.Context(), k.w.Clock.Now(), branchIntent(t, k.wf)
	intend := func(a operations.Announcement) error { _, err := l.Intend(ctx, k.wf, f, a, now); return err }
	must(t, intend(intent))
	refused(t, intend(intent), "operation_pending")
	refused(t, l.Settle(ctx, k.wf, "nothing", confirmed("x"), now), "outcome_without_intent")
	refused(t, l.Settle(ctx, k.wf, intent.Key, operations.Settlement{State: "confirmed"}, now), "invalid_outcome")
	refused(t, l.Settle(ctx, k.wf, intent.Key, operations.Settlement{State: "done"}, now), "invalid_outcome")
	must(t, l.Settle(ctx, k.wf, intent.Key, confirmed("branch:x"), now))
	before := k.view(l).Seq
	must(t, l.Settle(ctx, k.wf, intent.Key, confirmed("branch:x"), now))
	equal(t, k.view(l).Seq, before, "a repeat records nothing")
	refused(t, l.Settle(ctx, k.wf, intent.Key, operations.Settlement{State: "rejected", Via: "reply"}, now), "outcome_already_recorded")
	refused(t, intend(intent), "operation_confirmed")
	refused(t, intend(operations.Announcement{Key: "z", Kind: "merge_pull", Args: branchArgs, Grant: "g"}), "operation_disabled")
}

// an emergency stop blocks every new effect, records outcomes and ends only with a signature
func TestEmergencyStop(t *testing.T) {
	t.Parallel()
	k, l, f := started(t, 1e6)
	ctx, now, intent, w := t.Context(), k.w.Clock.Now(), branchIntent(t, k.wf), k.w
	_, err := l.Intend(ctx, k.wf, f, intent, now)
	must(t, err)
	k.halt(l)
	h, err := l.Verify(ctx)
	must(t, err)
	k.halt(l)
	again, err := l.Verify(ctx)
	must(t, err)
	equal(t, again, h, "a second stop records nothing")
	_, err = l.Intend(ctx, k.wf, f, operations.Announcement{Key: "k2", Kind: operations.CreateBranch, Args: branchArgs, Grant: "g"}, now)
	refused(t, err, "emergency_stop")
	refused(t, l.Create(ctx, "wf.new", w.Proposal(), now), "emergency_stop")
	// Hiding what already happened would be worse than recording it.
	must(t, l.Settle(ctx, k.wf, intent.Key, confirmed("branch:x"), now))
	refused(t, l.ResumeAll(ctx, w.Approve("task", k.stopSubject(l), "deny", whole(0)), now), "person_allowed_it")
	good := w.Approve("task", k.stopSubject(l), "", whole(0))
	must(t, l.ResumeAll(ctx, good, now))
	refused(t, l.ResumeAll(ctx, good, now), "not_stopped")
	k.halt(l)
	refused(t, l.ResumeAll(ctx, good, now), "approval_for_something_else")
}

// a caller cannot claim an approval, choose its subject or use it twice
func TestApprovalCannotBeClaimed(t *testing.T) {
	t.Parallel()
	k, l, _, v := ready(t, evaluation.Scenario{Human: "silent"}, "decision_pending")
	ctx, w, now := t.Context(), k.w, k.w.Clock.Now()
	fence, err := l.Acquire(ctx, k.wf, "worker.1", 1e6, now)
	must(t, err)
	required := evaluation.Required()
	ci := operations.CheckGate(w.GitHub.Checks(v.Head, required), v.Head, required)
	facts := operations.Facts{Verdict: v.Verdict, CI: &ci, ReleaseDigest: v.ReleaseDigest}
	complete := func(f operations.Facts, s *operations.Signed) error {
		_, err := l.Transition(ctx, k.wf, fence, "complete", f, now, s, operations.Said{Envelopes: w.GitHub.Reviews(v.Pull), Threads: []operations.Thread{}})
		return err
	}
	claimed := facts
	claimed.Approval = allowedBy()
	refused(t, complete(claimed, nil), "approval_claimed")
	refused(t, complete(facts, nil), "evidence_missing_approval")
	release := func(s evaluation.Statement) any { return w.Approve("release", v.ReleaseDigest, "", s) }
	for _, x := range []struct {
		code     string
		envelope any
	}{
		{"approval_bad_signature", release(evaluation.Statement{Key: "stranger.sam"})}, {"approval_from_an_earlier_epoch", release(evaluation.Statement{Epoch: 9})}, {"approval_expired", release(evaluation.Statement{Back: 2 * hour, Life: ptr(hour)})},
		{"approval_not_yet_valid", release(evaluation.Statement{Back: -minute})}, {"approval_bad_lifetime", release(evaluation.Statement{Life: ptr(48 * hour)})}, {"approval_for_something_else", w.Approve("release", long("0", 64), "", evaluation.Statement{})},
		{"approval_for_something_else", w.Approve("task", v.ReleaseDigest, "", evaluation.Statement{})},
		{"approval_not_registered", w.Sign("stranger.sam", evaluation.Statement{Kind: "human-approval", SubjectKind: "release", Subject: v.ReleaseDigest})},
		{"approval_malformed", nil}, {"approval_malformed", map[string]any{"schema": "dsi.signed-decision.v1"}},
	} {
		refused(t, complete(facts, &operations.Signed{Envelope: x.envelope, Action: "release"}), x.code)
	}
	good := release(evaluation.Statement{})
	refused(t, complete(facts, &operations.Signed{Envelope: good, Action: "resume"}), "approval_for_something_else")
	unbound := facts
	unbound.CI = &operations.Gate{Accepted: true, SHA: v.Head}
	refused(t, complete(unbound, &operations.Signed{Envelope: release(evaluation.Statement{}), Action: "release"}), "release_evidence_changed")
	must(t, complete(facts, &operations.Signed{Envelope: good, Action: "release"}))
	equal(t, k.view(l).State, "completed_simulation")
	refused(t, complete(facts, &operations.Signed{Envelope: good, Action: "release"}), "workflow_is_finished")
}

// one approval cannot serve two transitions
func TestOneApprovalServesOnce(t *testing.T) {
	t.Parallel()
	k, _, e, v := ready(t, evaluation.Scenario{Reviews: []plan{{secR: "reject"}}}, "escalated")
	one := k.w.Resolution(v, "resume")
	if operations.ResolutionSubject(v, "resume") == operations.ResolutionSubject(v, "rollback") {
		t.Fatal("two actions have one subject")
	}
	equal(t, k.resolve(e, "resume", one).State, "review_requested")
	equal(t, k.step(e).State, "escalated")
	_, err := e.Resolve(t.Context(), k.wf, "resume", one)
	refused(t, err, "approval_for_something_else")
}

// a delivery is recorded once, and its id cannot be reused for other content
func TestDeliveryIsRecordedOnce(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{})
	l := k.ledger()
	e := k.engine(l)
	k.start(e)
	deliver := func(conclusion string) (bool, error) {
		return e.Deliver(t.Context(), k.wf, "d1", "workflow_run", map[string]any{"conclusion": conclusion})
	}
	for _, want := range []bool{true, false} {
		if fresh, err := deliver("success"); err != nil || fresh != want {
			t.Fatal(fresh, err)
		}
	}
	_, err := deliver("failure")
	refused(t, err, "delivery_id_reused")
	equal(t, k.view(l).State, "task_proposed", "an event alone changes nothing")
}
