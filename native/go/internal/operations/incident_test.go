package operations_test

import (
	"regexp"
	"slices"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/githubsnapshot"
	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/operations/evaluation"
)

func clean(s string, limit int) string { return githubsnapshot.Sanitize(s, limit).Text }

func (k *kit) incident(l *operations.Ledger, f operations.Findings) *operations.Incident {
	k.t.Helper()
	f.Clean = clean
	r, err := operations.BuildIncident(k.t.Context(), l, k.wf, f, k.w.Clock.Now())
	must(k.t, err)
	return r
}

// an incident report says what is known and lists the rest as open
func TestIncidentReport(t *testing.T) {
	t.Parallel()
	k, l, _, _ := ready(t, evaluation.Scenario{CI: [][]map[string]string{{{"Check": "dependency"}}}}, "escalated")
	cause := func(s, confidence string, evidence ...string) *operations.Cause {
		return &operations.Cause{Statement: s, Confidence: confidence, Evidence: evidence}
	}
	r := k.incident(l, operations.Findings{Cause: cause("A | peer <b>conflict</b>\n# x", "high", "d"), Remediation: []string{"Pin the version."}})
	equal(t, r.RootCause.Confidence, "medium", "no high confidence without a reproduction that failed")
	equal(t, r.Symptoms, []string{"CI failure of kind dependency", "Stopped: ci_dependency"})
	events, err := l.Events(t.Context(), k.wf)
	must(t, err)
	equal(t, []int{len(r.Timeline), len(r.Effects.StillInPlace)}, []int{len(events), 2})
	for _, x := range []string{"Confirm the root cause", "Reproduce the failure in a disposable workspace", "Add a regression test that fails without the fix"} {
		if !slices.Contains(r.CorrectiveActions.Open, x) {
			t.Error(x)
		}
	}
	known := func(ran operations.RanReproduction) string {
		return k.incident(l, operations.Findings{Cause: cause("x", "high", "d"), Reproduction: ran}).RootCause.Confidence
	}
	equal(t, []string{known(operations.RanReproduction{Ran: true, Runs: 3, Failures: 3}), known(operations.RanReproduction{Ran: true, Runs: 3, Failures: 1}), known(operations.RanReproduction{Runs: 3, Failures: 3}), known(operations.RanReproduction{Ran: true})}, []string{"high", "medium", "medium", "medium"})
	if s := r.Render(); regexp.MustCompile(`<b>|\n# x`).MatchString(s) || !regexp.MustCompile("## Timeline").MatchString(s) {
		t.Fatal(s)
	}
	odd := *r
	odd.Remediation = []string{"![i](https://x.example/a) [l](www.x.example) @someone **b**"}
	if s := odd.Render(); regexp.MustCompile(`[^\\]\[[il]|://|@|[^\\]\*\*|www\.`).MatchString(s) {
		t.Fatal(s)
	}
	equal(t, k.incident(l, operations.Findings{Cause: cause("x", "medium")}).RootCause.Confidence, "low", "no evidence")
	equal(t, k.incident(l, operations.Findings{}), k.incident(l, operations.Findings{}))
	// Without something that cleans it, text of people is refused, and a report without such text still works.
	_, err = operations.BuildIncident(t.Context(), l, k.wf, operations.Findings{Remediation: []string{"x"}}, 0)
	refused(t, err, "text_cleaner_required")
	_, err = operations.BuildIncident(t.Context(), l, k.wf, operations.Findings{}, 0)
	must(t, err)
	calm := setup(t, evaluation.Scenario{})
	cl := calm.ledger()
	calm.start(calm.engine(cl))
	_, err = operations.BuildIncident(t.Context(), cl, calm.wf, operations.Findings{}, 0)
	refused(t, err, "no_incident_recorded")
}

// a key that somebody writes into an incident does not reach the report
func TestIncidentHidesKeys(t *testing.T) {
	t.Parallel()
	k, l, _, _ := ready(t, evaluation.Scenario{CI: [][]map[string]string{{{"Check": "dependency"}}}}, "escalated")
	key := "gh" + "p_" + long("a", 36)
	s := text(t, k.incident(l, operations.Findings{
		Cause: &operations.Cause{Statement: "Leaked " + key, Confidence: "low"}, Remediation: []string{"Rotate " + key}, RegressionTests: []string{key},
		Actions: []operations.Action{{What: "Tell " + key, Done: true}, {What: key}},
	}))
	if regexp.MustCompile(key).MatchString(s) || !regexp.MustCompile(`\[token\]`).MatchString(s) {
		t.Fatal(s)
	}
}

// what stays visible after a rollback is listed, and an incident names what is unknown
func TestIncidentNamesTheUnknown(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{Reviews: []plan{{secR: "changes"}}})
	l := k.ledger()
	e := k.engine(l)
	k.start(e)
	k.fault(operations.CreateComment, "timeout_lost")
	v := k.until(e, "escalated")
	r := k.incident(l, operations.Findings{Reproduction: operations.RanReproduction{Runs: 1, Failures: 1}})
	equal(t, r.Effects.Unknown, []operations.Kind{operations.CreateComment})
	equal(t, r.Reproduction.Ran, false)
	if !slices.Contains(r.CorrectiveActions.Open, "Find out by hand whether create_comment happened") {
		t.Fatal(r.CorrectiveActions.Open)
	}
	if s := r.Render(); !regexp.MustCompile(`- Stopped: operation\\_outcome\\_unknown\n`).MatchString(s) || regexp.MustCompile(`- "`).MatchString(s) {
		t.Fatal(s)
	}
	equal(t, len(v.Live), 2)
	k.rollBack(e)
	equal(t, k.residue(l), []string{"request_reviewers"})
	equal(t, len(k.view(l).Live), 0)
}

func (k *kit) residue(l *operations.Ledger) []string {
	k.t.Helper()
	events, err := l.Events(k.t.Context(), k.wf)
	must(k.t, err)
	return events[len(events)-1].Transition.Facts.Residue
}

// the residue covers comments and reruns
func TestResidueCoversCommentsAndReruns(t *testing.T) {
	t.Parallel()
	k, l, e, v := ready(t, evaluation.Scenario{Human: "deny", Reviews: []plan{{secR: "changes"}}, CI: [][]map[string]string{{}, {{"Check": "network"}}}}, "decision_pending")
	k.decide(e, k.w.Approve("release", v.ReleaseDigest, "deny", evaluation.Statement{}))
	k.rollBack(e)
	r := slices.Clone(k.residue(l))
	slices.Sort(r)
	equal(t, slices.Compact(r), []string{"create_comment", "request_reviewers", "rerun_checks"})
}
