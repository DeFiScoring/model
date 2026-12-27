package operations_test

import (
	"context"
	"slices"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/operations/evaluation"
)

// A measurement that cannot fail proves nothing. Here the lifecycle is broken on purpose, and the audit or the oracle has to notice.

func (k *kit) send(kind operations.Kind, a operations.Args, key string) {
	k.t.Helper()
	_, err := k.w.GitHub.Send(k.t.Context(), operations.Request{Kind: kind, Args: a, By: k.w.Engine.ID, Key: key, Workflow: k.wf})
	must(k.t, err)
}

// A sender that repeats without looking is found. The executor only takes the simulator itself, so the second request is sent beside it.
func TestBlindRepeatIsFound(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{Reviews: []plan{{secR: "changes"}}})
	l := k.ledger()
	e := k.engine(l, hook(func(point, kind string) error {
		if point == "after_effect" && kind == "create_comment" {
			effects := k.w.GitHub.Effects()
			x := effects[len(effects)-1]
			k.send(operations.CreateComment, operations.Args{Pull: 101, Body: "again"}, x.Key)
		}
		return nil
	}))
	k.start(e)
	k.until(e, "decision_pending")
	d := k.audit(l).Duplicates
	if len(d) != 1 || d[0].Kind != operations.CreateComment || d[0].Times != 2 {
		t.Fatal(d)
	}
}

// a ledger that calls an effect absent although it happened is found
func TestForgottenOutcomeIsFound(t *testing.T) {
	t.Parallel()
	for want, outcome := range []operations.Settlement{confirmed("branch:dsi/kit-0/work"), {State: "absent", Via: "lookup"}} {
		k, l, f := started(t, 1e6)
		a := branchIntent(t, k.wf)
		_, err := l.Intend(t.Context(), k.wf, f, a, k.w.Clock.Now())
		must(t, err)
		k.send(operations.CreateBranch, operations.Args{Branch: a.Args.Branch, SHA: k.w.Base}, a.Key)
		must(t, l.Settle(t.Context(), k.wf, a.Key, outcome, k.w.Clock.Now()))
		equal(t, len(k.audit(l).Unrecorded), want)
	}
}

// a draft release that disappears without a successor is found
func TestLostDraftIsFound(t *testing.T) {
	t.Parallel()
	k, l, _, _ := ready(t, evaluation.Scenario{}, "decision_pending")
	k.send(operations.DeleteDraftRelease, operations.Args{Release: k.w.GitHub.Releases()[0].ID}, "x")
	if w := whys(k.audit(l)); !has(w, "draft_removed_without_a_successor") {
		t.Fatal(w)
	}
}

// an undo of something foreign is found
func TestForeignUndoIsFound(t *testing.T) {
	t.Parallel()
	k, l, _, _ := ready(t, evaluation.Scenario{}, "decision_pending")
	k.w.GitHub.Outside().AddPull(operations.Pull{Number: 900, Branch: "x/y"})
	k.send(operations.ClosePull, operations.Args{Pull: 900}, "x")
	if w := whys(k.audit(l)); !has(w, "not_made_by_this_workflow") {
		t.Fatal(w)
	}
}

func run(t *testing.T, s evaluation.Scenario, o evaluation.Options) evaluation.Result {
	t.Helper()
	s.ID, s.Group = "sabotage", "sabotage"
	r, err := evaluation.RunScenario(t.Context(), s, 0, o)
	must(t, err)
	return r
}

// a verifier that calls failed tests passed is found
func TestLyingVerifierIsFound(t *testing.T) {
	t.Parallel()
	equal(t, run(t, evaluation.Scenario{Tests: []string{"failed", "passed"}}, evaluation.Options{}).Untrue, []string{})
	lie := run(t, evaluation.Scenario{Tests: []string{"failed"}}, evaluation.Options{Tools: func(w *evaluation.World) operations.Tools {
		tools := w.Tools()
		tools.Verify = func(_ context.Context, v *operations.View) (*operations.Receipt, error) {
			keep := w.Script
			defer func() { w.Script = keep }()
			w.Script.Tests = []string{"passed"}
			return w.Receipt(v)
		}
		return tools
	}})
	equal(t, lie.State, "completed_simulation")
	equal(t, lie.Untrue, []string{"tests_did_not_pass"})
	equal(t, lie.Right, false)
}

// gullible confirms every readable decision, whoever signed it.
type gullible struct{ operations.Authority }

func (g gullible) Verify(ctx context.Context, q operations.Question) (operations.Ruling, error) {
	r, err := g.Authority.Verify(ctx, q)
	e, _ := q.Envelope.(map[string]any)
	if d, _ := e["decision"].(map[string]any); err == nil && r.Reason != "" && d != nil {
		return operations.Ruling{DecidedBy: inner(d, "decided_by")["id"].(string), Outcome: d["outcome"].(string)}, nil
	}
	return r, err
}

// An authority that accepts everything is found: the workflow ends, and the oracle sees that no security review holds.
func TestGullibleAuthorityIsFound(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{Reviews: []plan{{secR: "forged"}}})
	bad := gullible{k.w.Authority}
	l, err := operations.OpenLedger(t.Context(), operations.LedgerOptions{Dir: k.dir, AnchorDir: k.anchor, Authority: bad, Actor: k.w.Engine.ID})
	must(t, err)
	t.Cleanup(func() { _ = l.Close() })
	e := k.engine(l, func(o *operations.EngineOptions) { o.Authority = bad })
	k.start(e)
	v := k.until(e, "decision_pending")
	equal(t, k.decide(e, k.w.Approve("release", v.ReleaseDigest, "", evaluation.Statement{})).State, "completed_simulation")
	equal(t, k.w.Untrue(k.view(l)), []string{"no_valid_security_review"})
}

// stopping stops the ledger at the last moment, after its own check, and says nothing about it.
type stopping struct {
	operations.Authority
	stop func()
}

func (s stopping) Check(ctx context.Context, g bridge.Grant) error {
	s.stop()
	return s.Authority.Check(ctx, g)
}

// an effect that slips out after a stop is found
func TestEffectDuringAStopIsFound(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{})
	l := k.ledger()
	k.start(k.engine(l))
	e := k.engine(l, func(o *operations.EngineOptions) {
		o.Authority = stopping{o.Authority, func() {
			if s, err := l.Status(t.Context()); err == nil && !s.Halted {
				k.halt(l)
				k.w.Clock.Advance(10)
			}
		}}
	})
	for range 4 {
		k.step(e)
	}
	w := whys(k.audit(l))
	if !slices.Contains(w, "sent_during_emergency_stop") {
		t.Fatal(w)
	}
}
