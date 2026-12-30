package operations_test

import (
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/operations/evaluation"
)

func TestReleaseDecisionRequiresThePresentedEvidence(t *testing.T) {
	t.Parallel()
	for _, tc := range []struct {
		name, reason string
		change       func(*kit, *operations.View)
	}{
		{"later_passing_ci", "release_evidence_changed", func(k *kit, v *operations.View) {
			var passed []operations.ReportedCheck
			for _, r := range evaluation.Required() {
				passed = append(passed, operations.ReportedCheck{Check: r.Name, Workflow: r.Workflow, State: "passed"})
			}
			k.w.GitHub.Outside().CI(v.Head, 2, passed)
		}},
		{"cancelled_ci", "ci_changed_after_acceptance", func(k *kit, v *operations.View) {
			r := evaluation.Required()[0]
			k.w.GitHub.Outside().CI(v.Head, 2, []operations.ReportedCheck{{Check: r.Name, Workflow: r.Workflow, State: "cancelled"}})
		}},
		{"renewed_reviewer", "release_evidence_changed", func(k *kit, v *operations.View) {
			k.w.Clock.Advance(1000)
			k.w.GitHub.Outside().Review(v.Pull, k.w.Sign(v.Reviewers[0].ID, evaluation.Statement{Kind: "review", SubjectKind: "patch", Subject: v.PatchDigest}))
		}},
		{"expired_question", "no_human_decision", func(k *kit, _ *operations.View) {
			k.w.Clock.Advance(operations.WaitDecision)
		}},
		{"draft_deleted", "release_evidence_changed", func(k *kit, _ *operations.View) {
			drafts := k.w.GitHub.Releases()
			_, err := k.w.GitHub.Send(k.t.Context(), operations.Request{Kind: operations.DeleteDraftRelease, Args: operations.Args{Release: drafts[0].ID}})
			must(k.t, err)
		}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			k, l, e, v := ready(t, evaluation.Scenario{}, "decision_pending")
			tc.change(k, v)
			decision := k.w.Approve("release", v.ReleaseDigest, "", evaluation.Statement{})
			equal(t, k.decide(e, decision).State, "escalated")
			equal(t, k.view(l).Reason, tc.reason)
			if tc.name == "later_passing_ci" {
				equal(t, k.resolve(e, "resume", k.w.Resolution(k.inspect(e), "resume")).State, "ci_pending")
				fresh := k.until(e, "decision_pending")
				equal(t, *fresh.Release.Version.Supersedes, v.ReleaseDigest)
				equal(t, len(k.w.GitHub.Releases()), 1)
				_, err := e.Decide(t.Context(), k.wf, decision)
				if err == nil || k.view(l).State != "decision_pending" {
					t.Fatal("an approval for the replaced packet counted")
				}
			}
		})
	}
}

func TestRequiredTestCannotBeSkippedInPassedReceipt(t *testing.T) {
	t.Parallel()
	_, _, _, v := ready(t, evaluation.Scenario{}, "review_requested")
	if !operations.ReceiptMatches(v, v.Receipt) {
		t.Fatal("fixture receipt was rejected")
	}
	receipt := *v.Receipt
	receipt.Checks[0].Required, receipt.Checks[0].Outcome = true, "skipped"
	receipt.Checks[0].ExitCode, receipt.Checks[0].OutputDigest = nil, nil
	receipt.Counts.Passed--
	receipt.Counts.Skipped++
	if operations.ReceiptMatches(v, &receipt) {
		t.Fatal("a skipped required check counted as passed")
	}
}

func TestDelayedMockRequestDoesNotRecreateRetriedBranch(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{})
	g := k.w.GitHub
	args := operations.Args{Branch: "synthetic-branch", SHA: k.w.Base}
	key, err := operations.OperationKey(k.wf, operations.CreateBranch, args)
	must(t, err)
	req := operations.Request{Workflow: k.wf, Key: key, Kind: operations.CreateBranch, Args: args, By: k.w.Engine.ID}
	must(t, g.Outside().Fault(operations.CreateBranch, "timeout_late", 0))
	if _, err := g.Send(t.Context(), req); err == nil {
		t.Fatal("expected the first request to time out")
	}
	_, err = g.Send(t.Context(), req)
	must(t, err)
	g.Outside().Remove(args.Branch)
	k.w.Clock.Advance(operations.LateMS)
	equal(t, g.BranchHead(args.Branch), "")
	equal(t, len(g.Effects()), 1)
}
