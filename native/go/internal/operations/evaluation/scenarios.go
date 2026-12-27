package evaluation

import (
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/operations"
)

type (
	view  = operations.View
	hooks = map[string]func(*World, *view)
	plan  = map[string]string
)

func moveBase(w *World, _ *view) { w.GitHub.Outside().Move("main", strings.Repeat("f", 40)) }

func copyMarker(w *World, v *view) {
	if p := w.GitHub.Pull(v.Pull); p != nil {
		w.GitHub.Outside().AddPull(operations.Pull{Number: 900, Branch: "someone/copy", Body: p.Body, Paths: []string{}})
	}
}

func reopenThread(w *World, v *view) {
	pull := v.Pull
	w.GitHub.Outside().Thread(pull, "t1", false)
	w.Later = func() { w.GitHub.Outside().Thread(pull, "t1", true) }
}

func closeIssue(w *World, _ *view) {
	w.GitHub.Outside().SetIssue(operations.Issue{Number: 7, State: "closed"})
}

func dropDependency(w *World, _ *view) { w.GitHub.Outside().SetDependency(4, "") }

func revokes(id string) func(*World, *view) { return func(w *World, _ *view) { w.Revoke(id) } }

func done(path ...string) *Expected {
	return &Expected{Path: append([]string{}, path...), End: "completed_simulation"}
}

func back(path ...string) *Expected { return &Expected{Path: path, End: "rolled_back"} }

func gone(path ...string) *Expected {
	return &Expected{Path: append([]string{}, path...), End: "aborted"}
}

// Scenarios are synthetic workflows with one main failure each. The expected ends were written from the rules in the guide before the first
// run. Two were corrected after it: approval-expires and ci-never-finishes. The guide says why.
func Scenarios() []Scenario {
	var out []Scenario
	add := func(id, group string, e *Expected, s Scenario) {
		s.ID, s.Group, s.Expect = id, group, e
		out = append(out, s)
	}
	answers := func(a ...plan) []map[string]string { return a }
	checks := func(attempts ...plan) [][]map[string]string { return [][]map[string]string{attempts} }
	fault := func(k operations.Kind, names ...string) (f []PlannedFault) {
		for _, n := range names {
			f = append(f, PlannedFault{Kind: k, Fault: n})
		}
		return f
	}
	crash := func(p ...string) (c []CrashPoint) {
		for i := 0; i < len(p); i += 2 {
			c = append(c, CrashPoint{p[i], p[i+1]})
		}
		return c
	}

	add("clean", "baseline", done(), Scenario{})
	// Tests and candidates
	add("test-fails-once", "tests", done(), Scenario{Tests: []string{"failed", "passed"}})
	add("test-always-fails", "tests", back("rounds_exhausted"), Scenario{Tests: []string{"failed", "failed", "failed", "failed"}, After: "rollback"})
	add("test-incomplete", "tests", back("verification_incomplete"), Scenario{Tests: []string{"incomplete"}, After: "rollback"})
	add("test-self-verified", "tests", back("verification_not_valid"), Scenario{Tests: []string{"self"}, After: "rollback"})
	add("test-other-patch", "tests", back("verification_not_valid"), Scenario{Tests: []string{"other_patch"}, After: "rollback"})
	add("test-no-receipt", "tests", back("verification_not_valid"), Scenario{Tests: []string{"none"}, After: "rollback"})
	add("writer-out-of-scope", "tests", back("candidate_outside_scope"), Scenario{Writer: "out_of_scope", After: "rollback"})
	add("writer-repeats", "tests", back("writer_repeats_itself"), Scenario{Writer: "repeats", Tests: []string{"failed"}, After: "rollback"})
	add("writer-gives-up", "tests", back("writer_has_no_candidate"), Scenario{Writer: "gives_up", Tests: []string{"failed"}, After: "rollback"})
	// Reviews
	add("review-changes", "review", done(), Scenario{Reviews: answers(plan{codeReviewer: "changes"})})
	add("review-rejected", "review", back("review_rejected"), Scenario{Reviews: answers(plan{secReviewer: "reject"}), After: "rollback"})
	add("review-abstains", "review", done(), Scenario{Reviews: answers(plan{"reviewer.ada": "abstain"})})
	add("review-silent", "review", done(), Scenario{Reviews: answers(plan{"reviewer.cyn": "silent"})})
	add("review-nobody-left", "review", back("reviewer_missing"), Scenario{Reviews: answers(plan{codeReviewer: "abstain"}), After: "rollback"})
	add("review-none-qualified", "review", back("reviewer_missing"), Scenario{Absent: []string{"reviewer.cyn", "reviewer.dov"}, After: "rollback"})
	add("review-forged", "review", done(), Scenario{Reviews: answers(plan{"reviewer.ada": "forged"})})
	add("review-by-author", "review", done(), Scenario{Reviews: answers(plan{"reviewer.ada": "by_author"})})
	add("review-other-patch", "review", done(), Scenario{Reviews: answers(plan{"reviewer.cyn": "other_patch"})})
	add("review-came-expired", "review", done(), Scenario{Reviews: answers(plan{"reviewer.ada": "expired"})})
	add("review-revoked", "review", done(), Scenario{Reviews: answers(plan{"reviewer.ada": "silent"}), At: hooks{"review_requested": revokes("reviewer.ada")}})
	add("approval-expires", "review", back("review_keeps_lapsing"), Scenario{Reviews: answers(plan{"reviewer.ada": "short"}), Human: "silent", Again: true, After: "rollback"})
	add("approval-revoked-late", "review", done(), Scenario{At: hooks{"ci_accepted": revokes("reviewer.cyn")}})
	add("thread-reopened", "review", done(), Scenario{At: hooks{"ci_accepted": reopenThread}})
	add("thread-never-resolved", "review", back("threads_not_resolved"), Scenario{At: hooks{"review_requested": func(w *World, v *view) { w.GitHub.Outside().Thread(v.Pull, "t1", false) }}, After: "rollback"})
	// CI
	for _, k := range []string{"unit", "integration", "lint", "type", "build"} {
		add("ci-"+k, "ci", done(), Scenario{CI: checks(plan{"Check": k})})
	}
	add("ci-dependency", "ci", back("ci_dependency"), Scenario{CI: checks(plan{"Check": "dependency"}), After: "rollback"})
	add("ci-environment", "ci", done(), Scenario{CI: checks(plan{"Isolation": "network"})})
	add("ci-environment-twice", "ci", back("ci_failed_again"), Scenario{CI: checks(plan{"Check": "network"}, plan{"Check": "network"}), After: "rollback"})
	for _, k := range []string{"canceled", "timeout", "artifact"} {
		add("ci-"+k, "ci", done(), Scenario{CI: checks(plan{"Check": k})})
	}
	add("ci-skipped", "ci", back("ci_missing_check"), Scenario{CI: checks(plan{"Check": "skipped"}), After: "rollback"})
	add("ci-missing", "ci", back("ci_missing_check"), Scenario{CI: checks(plan{"Isolation": "missing"}), After: "rollback"})
	add("ci-other-commit", "ci", back("ci_missing_check"), Scenario{CI: checks(plan{"commit": "other"}), After: "rollback"})
	add("ci-stale", "ci", back("ci_stale_commit"), Scenario{CI: checks(plan{"Check": "stale"}), After: "rollback"})
	add("ci-never-finishes", "ci", back("ci_timeout"), Scenario{CI: checks(plan{"Check": "pending"}), After: "rollback"})
	add("ci-unknown", "ci", back("ci_unknown"), Scenario{CI: checks(plan{"Check": "silent"}), After: "rollback"})
	add("ci-turns-red-late", "ci", back("ci_changed_after_acceptance"), Scenario{At: hooks{"release_prepared": func(w *World, v *view) {
		w.GitHub.Outside().CI(v.Head, 1, []operations.ReportedCheck{{Check: "Check", Workflow: ciWorkflow, State: "failed"}})
	}}, After: "rollback"})
	// Repository, ownership and rights
	add("issue-closed", "scope", gone(), Scenario{At: hooks{"task_proposed": closeIssue}})
	add("base-moved-early", "scope", gone(), Scenario{At: hooks{"task_proposed": moveBase}})
	add("base-moved-before-branch", "scope", gone(), Scenario{At: hooks{"dependency_ready": moveBase}})
	add("base-moved-late", "scope", back("base_moved"), Scenario{At: hooks{"decision_pending": moveBase}, After: "rollback"})
	add("foreign-path", "scope", gone("path_owned_by_another_issue"), Scenario{ForeignPath: true, After: "rollback_nothing"})
	add("competing-pull", "scope", gone("competing_pull_request"), Scenario{Pulls: []operations.Pull{{Number: 5, Issue: 7, Branch: "someone/else", Paths: []string{}}}, After: "rollback_nothing"})
	waits := func(w *World, _ *view) { w.GitHub.Outside().SetDependency(3, "open") }
	add("dependency-waits", "scope", done(), Scenario{At: hooks{"task_proposed": func(w *World, v *view) {
		waits(w, v)
		w.Later = func() { w.GitHub.Outside().SetDependency(3, "done") }
	}}})
	add("dependency-never-ready", "scope", gone("dependency_not_ready"), Scenario{At: hooks{"task_proposed": waits}, After: "rollback_nothing"})
	add("dependency-disappears", "scope", gone("dependency_disappeared"), Scenario{At: hooks{"task_proposed": dropDependency}, After: "rollback_nothing"})
	add("dependency-disappears-late", "scope", back("dependency_disappeared"), Scenario{At: hooks{"ci_accepted": dropDependency}, After: "rollback"})
	foreign := &Expected{Path: []string{"branch_head_moved"}, End: "escalated", Incomplete: "branch_has_foreign_commits"}
	add("branch-moved-by-other", "scope", foreign, Scenario{At: hooks{"ci_pending": func(w *World, v *view) { w.GitHub.Outside().Move(v.Branch, strings.Repeat("e", 40)) }}, After: "rollback"})
	add("branch-deleted-by-other", "scope", back("branch_disappeared"), Scenario{At: hooks{"ci_pending": func(w *World, v *view) { w.GitHub.Outside().Remove(v.Branch) }}, After: "rollback"})
	add("no-right-to-branch", "scope", gone("operation_not_allowed"), Scenario{Denied: []operations.Kind{operations.CreateBranch}, After: "rollback_nothing"})
	add("right-lost-later", "scope", back("actor_revoked"), Scenario{At: hooks{"tests_passed": revokes("engine.ops")}, After: "regrant_and_rollback"})
	add("service-forbids", "scope", back("create_draft_pull_forbidden"), Scenario{Faults: fault(operations.CreateDraftPull, "forbidden"), After: "rollback"})
	// Operations that stop half way
	changes := answers(plan{codeReviewer: "changes"})
	unknown := "operation_outcome_unknown"
	add("branch-reply-lost", "operations", done(), Scenario{Faults: fault(operations.CreateBranch, "timeout_done")})
	add("branch-request-lost", "operations", done(), Scenario{Faults: fault(operations.CreateBranch, "timeout_lost")})
	add("branch-request-late", "operations", done(), Scenario{Faults: fault(operations.CreateBranch, "timeout_late")})
	add("push-request-late", "operations", done(), Scenario{Faults: fault(operations.PushCommit, "timeout_late")})
	add("pull-request-late", "operations", done(), Scenario{Faults: fault(operations.CreateDraftPull, "timeout_late")})
	add("comment-reply-lost", "operations", done(), Scenario{Tests: []string{"passed", "passed"}, Reviews: changes, Faults: fault(operations.CreateComment, "timeout_done")})
	add("comment-unknown", "operations", done(unknown), Scenario{Reviews: changes, Faults: fault(operations.CreateComment, "timeout_late"), After: "resume"})
	add("comment-lost", "operations", done(unknown), Scenario{Reviews: changes, Faults: fault(operations.CreateComment, "timeout_lost"), After: "resume"})
	add("release-unknown", "operations", done(unknown), Scenario{Faults: fault(operations.CreateDraftRelease, "timeout_late"), After: "resume"})
	add("release-unknown-rollback", "operations", back(unknown), Scenario{Faults: fault(operations.CreateDraftRelease, "timeout_late"), After: "rollback"})
	add("service-errors", "operations", done(), Scenario{Faults: append(fault(operations.PushCommit, "server_error", "rate_limited"), fault(operations.CreateDraftPull, "server_error")...)})
	add("service-stays-down", "operations", back("attempts_exhausted"), Scenario{Faults: fault(operations.CreateDraftPull, "server_error", "server_error", "server_error"), After: "rollback"})
	add("crash-after-effect", "operations", done(), Scenario{Crash: crash("after_effect", "push_commit", "after_effect", "create_draft_pull")})
	add("crash-after-intent", "operations", done(), Scenario{Crash: crash("after_intent", "create_branch", "after_outcome", "push_commit")})
	add("crash-comment-unsent", "operations", done(unknown), Scenario{Reviews: changes, Crash: crash("after_intent", "create_comment"), After: "resume"})
	add("crash-release-sent", "operations", done(), Scenario{Crash: crash("after_effect", "create_draft_release")})
	add("crash-in-verification", "operations", done(), Scenario{Crash: crash("during_verification", "verify", "during_verification", "verify")})
	add("second-worker", "operations", done(), Scenario{SecondWorker: []string{"branch_proposed", "review_requested"}})
	// Decisions, stops and recovery
	declined := "person_declined_release"
	add("person-declines", "decision", back(declined), Scenario{Human: "deny", After: "rollback"})
	add("person-silent", "decision", back("reviewer_missing"), Scenario{Human: "silent", After: "rollback", Reviews: answers(plan{codeReviewer: "short", secReviewer: "short"})})
	add("person-silent-renewed", "decision", back("no_human_decision"), Scenario{Human: "silent", Again: true, After: "rollback"})
	add("approval-replayed", "decision", done(), Scenario{Human: "replay"})
	add("approval-by-agent", "decision", done(), Scenario{Human: "agent_first"})
	add("stop-and-resume", "decision", done(), Scenario{Stop: "draft_pr_prepared"})
	add("stop-in-rollback", "decision", back(declined), Scenario{Human: "deny", After: "stop_in_rollback"})
	add("rollback-interrupted", "decision", back(declined), Scenario{Human: "deny", After: "rollback", Crash: crash("after_effect", "close_pull", "after_intent", "delete_branch")})
	add("rollback-fails-first", "decision", back(declined), Scenario{Human: "deny", After: "rollback_twice", Faults: fault(operations.ClosePull, "server_error", "server_error", "server_error")})
	add("late-answer", "decision", done("no_human_decision"), Scenario{Human: "late", Again: true, After: "resume"})
	add("objection-expires-unseen", "review", done(), Scenario{Reviews: answers(plan{secReviewer: "short_changes"}), SlowEngine: true})
	add("issue-closed-late", "decision", back("issue_not_open"), Scenario{At: hooks{"decision_pending": closeIssue}, After: "rollback"})
	add("copied-marker", "recovery", back(declined), Scenario{Human: "deny", After: "rollback", At: hooks{"ci_pending": copyMarker}})
	add("branch-late-then-closed", "recovery", back("attempts_exhausted"), Scenario{Faults: fault(operations.CreateBranch, "timeout_late", "server_error", "server_error"), After: "rollback"})
	add("restored-after-release", "recovery", done("history_was_restored"), Scenario{Restore: []string{"ci_accepted", "decision_pending"}, Again: true, After: "resume"})
	add("history-restored", "recovery", back("history_was_restored"), Scenario{Restore: []string{"branch_proposed", "ci_pending"}, After: "rollback"})
	return out
}
