package operations_test

import (
	"encoding/json/v2"
	"maps"
	"regexp"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/operations/authoritytest"
	"github.com/DeFiScoring/model/native/go/internal/operations/evaluation"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Exact limits and rare branches. A mutation check showed that the other tests let changes here pass.

type questions struct {
	t *testing.T
	a *authoritytest.Authority
}

func (q questions) ask(envelope any, base bridge.Question, changes ...func(*bridge.Question)) string {
	q.t.Helper()
	base.Envelope = envelope
	for _, f := range changes {
		f(&base)
	}
	r, err := q.a.Verify(q.t.Context(), base)
	must(q.t, err)
	return r.Reason
}

func with(envelope map[string]any, name string, v any) map[string]any {
	out := maps.Clone(envelope)
	out[name] = v
	return out
}

func inner(envelope map[string]any, name string) map[string]any {
	return envelope[name].(map[string]any)
}

// the authority at its exact limits
func TestAuthorityLimits(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{ID: "limits"})
	w, subject := k.w, wire.MustDigest("s")
	q := questions{t, w.Authority}
	base := bridge.Question{Kind: "review", SubjectKind: "patch", Subject: subject, Epoch: 1}
	sign := func(s evaluation.Statement) map[string]any {
		if s.Kind == "" {
			s.Kind = "review"
		}
		s.SubjectKind, s.Subject = "patch", subject
		return w.Sign("reviewer.ada", s)
	}
	type st = evaluation.Statement
	const limit = authoritytest.MaxApprovalMS
	e := sign(st{})
	resigned := func(name string, v any) any {
		d := inner(e, "decision")
		return authoritytest.Sign(with(d, "decided_by", with(inner(d, "decided_by"), name, v)), 1, authoritytest.KeyFrom("reviewer.ada"))
	}
	for i, x := range []struct {
		envelope any
		want     string
	}{
		{sign(st{}), ""}, {sign(st{Back: hour, Life: ptr(hour)}), "expired"}, {sign(st{Back: hour, Life: ptr(hour + 1)}), ""}, {sign(st{Back: -1}), "not_yet_valid"}, {sign(st{Life: ptr(int64(limit))}), ""},
		{sign(st{Life: ptr(int64(limit + 1))}), "bad_lifetime"}, {sign(st{Life: ptr(int64(0))}), "bad_lifetime"},
		// The shared contract already refuses an approval by a model.
		{sign(st{Kind: "human-approval"}), "malformed"}, {w.Approve("patch", subject, "", st{}), "wrong_kind"},
		{resigned("role", secR), "not_registered"}, {resigned("kind", "tool"), "not_registered"},
		{with(e, "epoch", 1.5), "malformed"}, {with(e, "epoch", "1"), "malformed"}, {with(e, "signature", 7), "malformed"}, {with(e, "schema", "x"), "malformed"}, {with(e, "signature", ""), "bad_signature"},
	} {
		equal(t, q.ask(x.envelope, base), x.want, i)
	}
	equal(t, q.ask(e, base, func(x *bridge.Question) { x.SubjectKind = "release" }), "for_something_else")
	for _, x := range [][3]string{{"REVIEWER.ADA", "x", "not_independent"}, {"x", "ada", "not_independent"}, {"x", "y", ""}} {
		equal(t, q.ask(e, base, func(q *bridge.Question) { q.Exclude, q.About = x[0], operations.About{ExcludePerson: x[1]} }), x[2])
	}
	own := w.Approve("task", subject, "", st{})
	for action, want := range map[string]string{"resume": "", "merge": "not_allowed_to_approve"} {
		equal(t, q.ask(own, bridge.Question{Kind: "human-approval", SubjectKind: "task", Subject: subject, Epoch: 1, About: operations.About{Action: action}}), want)
	}
	// A model that is registered with a right to approve still is no person.
	odd := questions{t, authoritytest.New(authoritytest.Options{Now: w.Clock.Now, Principals: []authoritytest.Principal{{ID: "reviewer.ada", Person: "ada", Kind: "model", Role: codeR, Approves: []string{"resume"}}}})}
	equal(t, odd.ask(sign(st{Kind: "human-approval"}), bridge.Question{Kind: "human-approval", SubjectKind: "patch", Subject: subject, Epoch: 1, About: operations.About{Action: "resume"}}), "malformed")
}

// a CI result that is no result is neither accepted nor pending
func TestNoResultIsNotPending(t *testing.T) {
	t.Parallel()
	for _, c := range []*operations.CIResult{nil, {}, {SHA: ciHead, Event: "pull_request", Gaps: []string{}}} {
		g := gated(c)
		equal(t, []any{g.Accepted, g.Pending, g.Reasons}, []any{false, false, []string{"no_result"}})
	}
	// Other forms of JSON do not decode into a result at all.
	for _, s := range []string{`7`, `"passed"`, `{"checks":"x"}`} {
		var c *operations.CIResult
		if err := json.Unmarshal([]byte(s), &c); err == nil {
			t.Error(s)
		}
	}
}

// the log of another job is not used, and only its own block explains a failed test
func TestLogOfAnotherJob(t *testing.T) {
	t.Parallel()
	run := func(state, check, workflow, log string) string {
		c := verdict(state)
		return operations.Analyze(operations.CIFacts{CI: c, Gate: gated(c), Tree: evaluation.Tree(), Logs: []operations.JobLog{{Check: check, Workflow: workflow, Text: log}}}).Kind
	}
	for _, x := range [][2]string{{"Other", ciFile}, {"Check", "other.yml"}} {
		equal(t, run("cancelled", x[0], x[1], evaluation.Logs["timeout"].Text), "canceled")
		equal(t, run("failed", x[0], x[1], evaluation.Logs["unit"].Text), "unknown")
	}
	read := func(s string) *operations.FirstFailure { return operations.ReadFailure(s, evaluation.Tree(), "") }
	f := read("ok 1 - a\nnot ok 2 - first\nnot ok 3 - second\n  location: '/x/test/app/main.test.mjs:9:1'\n  error: 'ENOSPC'")
	if f.LogLine != 2 || *f.Test != "first" || f.Path != nil || f.Line != nil || f.Inside != nil || f.Failures != 2 {
		t.Fatalf("%+v", f)
	}
	if read("not ok 1 - far\n"+long("x\n", 80)+"  location: '/x/test/app/main.test.mjs:9:1'").Path != nil {
		t.Fatal("a block has an end")
	}
}

// an object is ours only with the marker and the account
func TestMarkerAndAccount(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{})
	x, err := operations.NewExecutor(operations.ExecutorOptions{Ledger: k.ledger(), Service: k.w.GitHub, Authority: k.w.Authority, Clock: k.w.Clock, Actor: operations.Actor{ID: "me"}})
	must(t, err)
	mark, out := operations.Marker("wf.a", "k"), k.w.GitHub.Outside()
	for i, p := range []operations.Pull{{By: "me", Body: mark}, {By: "me", Body: "x"}, {By: "other", Body: mark}, {By: "me", Body: mark, State: "closed"}, {By: "me", Body: mark}, {By: "me", Body: mark, Branch: "b5"}} {
		p.Number = int64(i + 1)
		if p.Branch == "" {
			p.Branch = "b" + string(rune('1'+i))
		}
		out.AddPull(p)
	}
	for i, want := range []string{"ours", "taken", "taken", "nothing", "taken"} {
		r, taken := x.Look("wf.a", "k", operations.CreateDraftPull, operations.Args{Branch: "b" + string(rune('1'+i))})
		got := "nothing"
		if taken {
			got = "taken"
		}
		if r != nil {
			got = "ours"
			equal(t, *r, operations.Result{Target: "pull:1", Number: 1})
		}
		equal(t, got, want, i+1)
	}
}

// our own late request that arrives between the look and the second send is recognized
func TestOwnLateRequest(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{})
	n := 0
	e := k.engine(k.ledger(), hook(func(point, kind string) error {
		if point == "after_intent" && kind == "create_draft_pull" {
			if n++; n == 2 {
				k.w.Clock.Advance(100_000)
			}
		}
		return nil
	}))
	k.start(e)
	k.fault(operations.CreateDraftPull, "timeout_late")
	o := ops(k.until(e, "draft_pr_prepared"), operations.CreateDraftPull)
	equal(t, []any{n, o.Attempts, o.State, o.Via, len(k.w.GitHub.OpenPulls())}, []any{2, 3, "confirmed", "already_there", 1})
}

// An operation takes exactly its arguments. A name that Args does not have cannot be written in Go, so another argument stands for it.
func TestExactArguments(t *testing.T) {
	t.Parallel()
	key := func(a operations.Args) (string, error) {
		return operations.OperationKey("wf.a", operations.ClosePull, a)
	}
	s, err := key(operations.Args{Pull: 1})
	must(t, err)
	if !regexp.MustCompile(`^[0-9a-f]{64}$`).MatchString(s) {
		t.Fatal(s)
	}
	for _, bad := range []operations.Args{{}, {Branch: "x"}, {Pull: 1, Branch: "x"}, {Pull: 1, Reviewers: []string{}}} {
		_, err := key(bad)
		refused(t, err, "operation_arguments")
	}
}

// a decision that is awaited again keeps its first date
func TestDecisionKeepsItsFirstDate(t *testing.T) {
	t.Parallel()
	k, _, e, v := ready(t, evaluation.Scenario{Again: true, Reviews: []plan{{secR: "short"}}, ShortLife: 3 * hour}, "decision_pending")
	k.until(e, "review_requested")
	equal(t, *k.until(e, "decision_pending").AskedAt, *v.AskedAt)
}

// a stopped workflow accepts only an undo, and only after a person approved the rollback
func TestStoppedWorkflowAcceptsOnlyAnUndo(t *testing.T) {
	t.Parallel()
	k, l, _, v := ready(t, evaluation.Scenario{Reviews: []plan{{secR: "reject"}}}, "escalated")
	now, f := k.w.Clock.Now(), v.Lease.Fence
	intend := func(kind operations.Kind) error {
		_, err := l.Intend(t.Context(), k.wf, f, operations.Announcement{Key: string(kind), Kind: kind, Args: operations.Args{Pull: v.Pull}, Grant: "g"}, now)
		return err
	}
	for _, kind := range []operations.Kind{operations.ClosePull, operations.CreateComment} {
		refused(t, intend(kind), "workflow_is_escalated")
	}
	must(t, l.StartRollback(t.Context(), k.wf, f, k.w.Resolution(v, "rollback"), now))
	refused(t, intend(operations.CreateComment), "workflow_is_escalated")
	must(t, intend(operations.ClosePull))
}

// with equal expertise the less busy reviewer is asked
func TestLessBusyReviewer(t *testing.T) {
	t.Parallel()
	r := func(id string, load int, expertise ...string) operations.Account {
		return operations.Account{ID: id, Person: id, Role: codeR, Expertise: append(expertise, "src/"), Load: load}
	}
	pick := func(paths []string, registry ...operations.Account) string {
		chosen, _, err := operations.SelectReviewers(operations.Selection{Registry: registry, AuthorID: "w", AuthorName: "w", Paths: paths})
		must(t, err)
		return chosen[0].ID
	}
	one := []string{"src/a"}
	equal(t, []string{pick(one, r("a", 5), r("b", 1)), pick(one, r("b", 1), r("a", 1)), pick([]string{"src/a", "test/b"}, r("a", 0), r("b", 9, "test/"))}, []string{"b", "a", "b"})
}

// a check that has not appeared yet is waited for, a refused one is not
func TestWaitingForChecks(t *testing.T) {
	t.Parallel()
	required := []operations.Required{{Name: "x", Workflow: "y"}, {Name: "z", Workflow: "y"}}
	for _, x := range []struct {
		states []string
		want   bool
	}{{[]string{"passed"}, true}, {[]string{"passed", "pending"}, true}, {[]string{"failed", "pending"}, false}, {[]string{"passed", "skipped"}, false}, {[]string{"passed", "passed"}, false}} {
		c := &operations.CIResult{SHA: "a", Event: "pull_request", Gaps: []string{}, Checks: []operations.CheckRun{}}
		for i, s := range x.states {
			c.Checks = append(c.Checks, operations.CheckRun{Name: required[i].Name, Workflow: "y", State: s})
		}
		equal(t, operations.CheckGate(c, "a", required).Pending, x.want, x.states)
	}
}

// the scope step takes exactly the proposed, valid write task
func TestScopeStep(t *testing.T) {
	t.Parallel()
	w := setup(t, evaluation.Scenario{ID: "scope"}).w
	check := func(proposed, given operations.Task) (string, string) {
		v := &operations.View{Proposal: operations.Proposal{Task: proposed, BaseSHA: w.Base}, State: "task_proposed"}
		return operations.Check(v, "verify_scope", &operations.Facts{Task: &given, IssueOpen: true, BaseHead: w.Base, SnapshotDigest: "x"})
	}
	to, why := check(w.Task, w.Task)
	equal(t, []string{to, why}, []string{"scope_verified", ""})
	other, invalid, reading := w.Task, w.Task, w.Task
	other.Title, invalid.Goal, reading.Mode, reading.Scope.Write = "Another title", "", "read-only", []string{}
	for i, x := range [][2]operations.Task{{w.Task, other}, {invalid, invalid}, {reading, reading}} {
		_, why := check(x[0], x[1])
		equal(t, why, "task_is_a_valid_write_task", i)
	}
}

// run goes on while there is something to do and ends where a person is needed
func TestRunEndsWhereAPersonIsNeeded(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{})
	l := k.ledger()
	e := k.engine(l)
	k.start(e)
	run := func(idle func(*operations.View) bool) []string {
		t.Helper()
		r, err := e.Run(t.Context(), k.wf, 200, idle)
		must(t, err)
		return []string{r.Status, r.State}
	}
	equal(t, run(nil), []string{"waiting", "review_requested"})
	equal(t, run(func(v *operations.View) bool {
		if v.State == "review_requested" {
			return k.w.Review(v)
		}
		return v.State == "ci_pending" && k.w.CI(v)
	}), []string{"waiting", "decision_pending"})
	k.halt(l)
	equal(t, run(nil)[0], "stopped")
	_, err := e.Run(t.Context(), k.wf, 0, nil)
	refused(t, err, "workflow_does_not_settle")
}
