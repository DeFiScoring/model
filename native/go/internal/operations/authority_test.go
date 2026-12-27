package operations_test

import (
	"context"
	"encoding/json/jsontext"
	"encoding/json/v2"
	"errors"
	"fmt"
	"slices"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/operations/evaluation"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// The lifecycle with a strict authority: signatures are bound to a task, an issue, a repository, a revision and a question, each approval
// is used up once, and a halt ends all earlier ones. These are the rules of the authority of #47. The mock imitates them. The real service
// is tested where it lives.

// tuple is a row of vectors.
type tuple []jsontext.Value

func (x tuple) text(t *testing.T, i int) (s string) {
	t.Helper()
	must(t, json.Unmarshal(x[i], &s))
	return s
}

func strictly(t *testing.T, s evaluation.Scenario, state string, changes ...change) (*kit, *operations.Ledger, *operations.Engine, *operations.View) {
	t.Helper()
	k := setupAs(t, s, 0, true)
	l := k.ledger()
	e := k.engine(l, changes...)
	k.start(e)
	return k, l, e, k.until(e, state)
}

func (k *kit) question(v *operations.View) operations.Question {
	return operations.Question{
		Kind: "review", SubjectKind: "patch", Subject: v.PatchDigest, Actor: k.w.Engine.ID, Epoch: 1, Exclude: v.Author.ID,
		About: operations.About{TaskID: v.Task.ID, Issue: v.Issue, Repo: v.Repo, Revision: v.BaseSHA, ExcludePerson: v.AuthorPerson},
	}
}

// each approval counts for one subject, one task, one epoch and one signer
func TestApprovalCountsForOneThing(t *testing.T) {
	t.Parallel()
	k, l, e, v := strictly(t, evaluation.Scenario{}, "decision_pending")
	type st = evaluation.Statement
	q, base := questions{t, k.w.Authority}, k.question(v)
	ok := st{Kind: "review", SubjectKind: "patch", Subject: v.PatchDigest}
	sign := func(by string, f func(*st)) map[string]any {
		s := ok
		f(&s)
		return k.w.Sign(by, s)
	}
	about := func(f func(*operations.About)) func(*operations.Question) {
		return func(q *operations.Question) { f(&q.About) }
	}
	good, plain := sign("reviewer.ada", func(*st) {}), func(*operations.Question) {}
	equal(t, []string{q.ask(good, base), q.ask(good, base)}, []string{"", ""}, "a review can be read again")
	for want, x := range map[string]struct {
		envelope any
		change   func(*operations.Question)
	}{
		"input_changed":         {good, func(q *operations.Question) { q.Subject = wire.MustDigest("other") }},
		"wrong_task":            {good, about(func(a *operations.About) { a.TaskID = "task.other" })},
		"revision_changed":      {good, about(func(a *operations.About) { a.Revision = long("b", 40) })},
		"wrong_repository":      {good, about(func(a *operations.About) { a.Repo = "example/other" })},
		"issue_out_of_scope":    {good, about(func(a *operations.About) { a.Issue = 8 })},
		"wrong_operation":       {good, func(q *operations.Question) { q.Kind = "human-approval" }},
		"signature_invalid":     {sign("reviewer.ada", func(s *st) { s.Key = "reviewer.cyn" }), plain},
		"reviewer_is_author":    {sign("reviewer.wes2", func(*st) {}), plain},
		"from_an_earlier_epoch": {good, func(q *operations.Question) { q.Epoch = 2 }},
		"expired":               {sign("reviewer.ada", func(s *st) { s.Back, s.Life = hour, ptr(hour) }), plain},
		"not_yet_valid":         {sign("reviewer.ada", func(s *st) { s.Back = -5 }), plain},
		"decision_lifetime":     {sign("reviewer.ada", func(s *st) { s.Life = ptr(24*hour + 1) }), plain},
	} {
		equal(t, q.ask(x.envelope, base, x.change), want)
	}
	// The readable part is only a copy. Whoever changes it gets nothing.
	for i, x := range []any{
		with(good, "decision", with(inner(good, "decision"), "outcome", "deny")), nil, map[string]any{}, with(good, "epoch", "1"), with(good, "envelope", with(inner(good, "envelope"), "payload", "e30=")), with(good, "envelope", nil),
	} {
		equal(t, q.ask(x, base), "malformed", i)
	}
	// A model cannot decide, and neither can a signature for another step.
	for _, x := range []any{
		k.w.Sign("reviewer.ada", st{Kind: "review", SubjectKind: "release", Subject: v.ReleaseDigest}), k.w.Approve("release", wire.MustDigest("another release"), "", st{}), k.w.Resolution(v, "rollback"), k.w.Approve("task", v.ReleaseDigest, "", st{}),
	} {
		if _, err := e.Decide(t.Context(), k.wf, x); err == nil || !strings.HasPrefix(wire.CodeOf(err), "approval_") {
			t.Error(err)
		}
	}
	equal(t, k.view(l).State, "decision_pending")
	_, done, _ := k.w.Authority.Counts()
	equal(t, done, 0)
}

func (k *kit) counts() []int { a, b, c := k.w.Authority.Counts(); return []int{a, b, c} }

// tooEarly tries to complete without the verdict. The approval is accepted, and the step fails.
func (k *kit) tooEarly(l *operations.Ledger, v *operations.View, envelope any) error {
	k.t.Helper()
	fence, err := l.Acquire(k.t.Context(), k.wf, "worker.1", 30*minute, k.w.Clock.Now())
	must(k.t, err)
	_, err = l.Transition(k.t.Context(), k.wf, fence, "complete", operations.Facts{ReleaseDigest: v.ReleaseDigest}, k.w.Clock.Now(), &operations.Signed{Envelope: envelope, Action: "release"}, operations.Said{})
	return err
}

// an approval is consumed once at the authority, and only when the step was recorded
func TestApprovalIsConsumedOnce(t *testing.T) {
	t.Parallel()
	k, l, _, v := strictly(t, evaluation.Scenario{}, "decision_pending")
	good := k.w.Approve("release", v.ReleaseDigest, "", evaluation.Statement{})
	refused(t, k.tooEarly(l, v, good), "evidence_missing_verdict")
	equal(t, k.counts(), []int{0, 0, 1})
	refused(t, k.tooEarly(l, v, good), "approval_decision_used")
	k.w.Clock.Advance(31 * minute)
	equal(t, k.decide(k.engine(l, holder("worker.2")), k.w.Approve("release", v.ReleaseDigest, "", evaluation.Statement{})).State, "completed_simulation")
	equal(t, k.counts(), []int{0, 1, 1})
}

// after a person said no and resumed, the same release is a new question
func TestSameReleaseIsANewQuestion(t *testing.T) {
	t.Parallel()
	k, l, e, v := strictly(t, evaluation.Scenario{}, "decision_pending")
	approve := func(outcome string, question int) any {
		return k.w.Approve("release", v.ReleaseDigest, outcome, evaluation.Statement{Question: question})
	}
	yes := approve("", 0)
	k.decide(e, approve("deny", 0))
	k.resolve(e, "resume", k.w.Resolution(k.inspect(e), "resume"))
	n := k.view(l)
	equal(t, []string{n.State, n.ReleaseDigest}, []string{"decision_pending", v.ReleaseDigest})
	_, err := e.Decide(t.Context(), k.wf, yes)
	refused(t, err, "approval_input_changed")
	equal(t, k.decide(e, approve("", n.Escalations)).State, "completed_simulation")
}

// deaf never hears what became of an approval.
type deaf struct{ operations.Authority }

func (deaf) Finish(context.Context, string, bool) error { return errors.New("no connection") }

// A crash between the two records is cleared up by asking the ledger. Every approval is used under the write lock of the ledger, so there
// is no moment in which the process that used it may still be alive, as there was in the first implementation.
func TestCrashBetweenTheTwoRecords(t *testing.T) {
	t.Parallel()
	for _, recorded := range []bool{true, false} {
		k, l, _, v := strictly(t, evaluation.Scenario{}, "decision_pending")
		must(t, l.Close())
		bad := deaf{k.w.Authority}
		l, err := operations.OpenLedger(t.Context(), operations.LedgerOptions{Dir: k.dir, AnchorDir: k.anchor, Authority: bad, Actor: k.w.Engine.ID})
		must(t, err)
		good := k.w.Approve("release", v.ReleaseDigest, "", evaluation.Statement{})
		state := "decision_pending"
		if recorded {
			state = "completed_simulation"
			equal(t, k.decide(k.engine(l, func(o *operations.EngineOptions) { o.Authority = bad }), good).State, state)
		} else if k.tooEarly(l, v, good) == nil {
			t.Fatal("completed without a verdict")
		}
		equal(t, l.Owed(), 1, "the answer is kept for later")
		must(t, l.Close())
		equal(t, k.counts(), []int{1, 0, 0})
		l = k.ledger()
		must(t, l.Recover(t.Context(), k.w.Authority.Unsettled()))
		equal(t, k.counts(), map[bool][]int{true: {0, 1, 0}, false: {0, 0, 1}}[recorded])
		equal(t, len(k.w.Authority.Unsettled()), 0)
		equal(t, k.view(l).State, state)
	}
}

// an announced stop counts before it is durable
func TestAnnouncedStopCounts(t *testing.T) {
	t.Parallel()
	k, _, e, v := strictly(t, evaluation.Scenario{}, "tests_passed")
	n := len(k.w.GitHub.Effects())
	authorize := func() error {
		_, err := k.w.Authority.Authorize(t.Context(), bridge.Action{Session: bridge.Session{Actor: bridge.Actor(k.w.Engine)}, Operation: "create_draft_pull", Subject: v.ID, Key: "k", Attempt: 1})
		return err
	}
	must(t, authorize())
	k.w.Authority.AnnounceHalt()
	refused(t, authorize(), "halted")
	_, err := e.Run(t.Context(), k.wf, 200, nil)
	must(t, err)
	equal(t, len(k.w.GitHub.Effects()), n, "no effect leaves")
	// A new review waits. An objection from before stays.
	c, _, _, x := strictly(t, evaluation.Scenario{}, "review_requested")
	s := c.w.Sign("reviewer.ada", evaluation.Statement{Kind: "review", SubjectKind: "patch", Subject: x.PatchDigest})
	q := questions{t, c.w.Authority}
	equal(t, q.ask(s, c.question(x)), "")
	c.w.Authority.AnnounceHalt()
	equal(t, []string{q.ask(s, c.question(x)), q.ask(s, c.question(x), func(q *operations.Question) { q.Historic = true })}, []string{"authority_halted", ""})
}

// a halt at the authority stops every effect, ends approvals and keeps objections
func TestHaltAtTheAuthority(t *testing.T) {
	t.Parallel()
	k, l, e, _ := strictly(t, evaluation.Scenario{}, "tests_passed")
	n := len(k.w.GitHub.Effects())
	k.w.Authority.Halt()
	r := k.step(e)
	equal(t, []string{r.Status, r.State}, []string{"stopped", "tests_passed"})
	equal(t, len(k.w.GitHub.Effects()), n)
	equal(t, k.view(l).State, "tests_passed", "the workflow is not lost")
	// The halt can also come after the grant and before the request leaves.
	armed := false
	var b *kit
	b, bl, be, _ := strictly(t, evaluation.Scenario{}, "tests_passed", hook(func(point, _ string) error {
		if armed && point == "after_intent" {
			b.w.Authority.Halt()
		}
		return nil
	}))
	armed, n = true, len(b.w.GitHub.Effects())
	equal(t, b.step(be).Status, "stopped")
	equal(t, len(b.w.GitHub.Effects()), n)
	o := b.view(bl).Ops
	equal(t, o[len(o)-1].Code, "emergency_stop")
	// Approvals from before the halt end with it. An objection does not.
	c, _, _, v := strictly(t, evaluation.Scenario{Reviews: []plan{{codeR: "allow", secR: "changes"}}}, "review_requested")
	c.w.Review(v)
	c.w.Authority.Halt()
	verdict := c.judge(v, c.w.GitHub.Reviews(v.Pull), 1)
	equal(t, []any{verdict.Status, len(verdict.Accepted), len(verdict.Objections)}, []any{"changes_requested", 0, 1})
}

// a withdrawn reviewer and a withdrawn second name lose the approval at once
func TestWithdrawnReviewer(t *testing.T) {
	t.Parallel()
	k, _, _, v := strictly(t, evaluation.Scenario{}, "ci_accepted")
	envelopes := k.w.GitHub.Reviews(v.Pull)
	i := slices.IndexFunc(envelopes, func(x any) bool { return strings.Contains(text(t, x), "reviewer.ada") })
	q := questions{t, k.w.Authority}
	equal(t, q.ask(envelopes[i], k.question(v)), "")
	k.w.Revoke("reviewer.ada")
	equal(t, q.ask(envelopes[i], k.question(v)), "reviewer_withdrawn")
	k.w.Revoke("reviewer.wes2")
	equal(t, k.w.Authority.IsRevoked("writer.wes"), true, "one person with two names")
}

// An actor that is not in the policy gets no grant, and there is no engine without an authority. The first implementation also checked the
// class of the authority. In Go every authority has the same interface, and which one a program gets is decided where it starts.
func TestActorMustBeInThePolicy(t *testing.T) {
	t.Parallel()
	k := setupAs(t, evaluation.Scenario{}, 0, true)
	l := k.ledger()
	k.engine(l)
	_, err := operations.NewEngine(k.options(l, func(o *operations.EngineOptions) { o.Authority = nil }))
	refused(t, err, "authority_integration_pending")
	for _, actor := range []string{"constructor", "", "writer.wes"} {
		_, err := k.w.Authority.Authorize(t.Context(), bridge.Action{Session: bridge.Session{Actor: bridge.Actor{ID: actor}}, Operation: "create_branch", Subject: k.wf, Key: "k", Attempt: 1})
		refused(t, err, "operation_not_allowed")
	}
}

// wrongGrant answers for another action.
type wrongGrant struct{ operations.Authority }

func (w wrongGrant) Authorize(ctx context.Context, a bridge.Action) (bridge.Grant, error) {
	a.Attempt++
	return w.Authority.Authorize(ctx, a)
}

// shortGrant is over before the effect can leave.
type shortGrant struct {
	operations.Authority
	now func() int64
}

func (s shortGrant) Authorize(ctx context.Context, a bridge.Action) (bridge.Grant, error) {
	g, err := s.Authority.Authorize(ctx, a)
	g.ExpiresAt = s.now()
	return g, err
}

// A grant for another attempt, or one that is over, lets nothing out.
func TestGrantMustFit(t *testing.T) {
	t.Parallel()
	for reason, wrap := range map[string]func(*kit) operations.Authority{
		"grant_for_something_else": func(k *kit) operations.Authority { return wrongGrant{k.w.Authority} },
		"grant_expired":            func(k *kit) operations.Authority { return shortGrant{k.w.Authority, k.w.Clock.Now} },
	} {
		k := setup(t, evaluation.Scenario{})
		l := k.ledger()
		e := k.engine(l, func(o *operations.EngineOptions) { o.Authority = wrap(k) })
		k.start(e)
		var err error
		for i := 0; i < 8 && err == nil; i++ {
			_, err = e.Step(t.Context(), k.wf)
		}
		if reason == "grant_expired" {
			refused(t, err, reason)
		} else {
			equal(t, k.view(l).Reason, reason)
		}
		equal(t, len(k.w.GitHub.Effects()), 0, reason)
	}
}

// noWord is an authority that gives no answer about accounts.
type noWord struct {
	operations.Authority
	err error
}

func (n *noWord) Verify(ctx context.Context, q operations.Question) (operations.Ruling, error) {
	if q.SubjectKind == "reviewer" && n.err != nil {
		return operations.Ruling{}, n.err
	}
	return n.Authority.Verify(ctx, q)
}

// A halt or a silent service withdraws nobody, so it replaces no reviewer and chooses none.
func TestNoWordAboutAnAccountReplacesNobody(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{Reviews: []plan{{codeR: "silent", secR: "silent"}}})
	a, l := &noWord{Authority: k.w.Authority}, k.ledger()
	e := k.engine(l, func(o *operations.EngineOptions) { o.Authority = a })
	k.start(e)
	was := k.until(e, "review_requested")
	for _, a.err = range []error{wire.Fail(wire.Refused, "halted"), wire.Fail(wire.Unavailable, "call_timeout")} {
		_, err := e.Step(t.Context(), k.wf)
		refused(t, err, wire.CodeOf(a.err))
		now := k.view(l)
		equal(t, []any{now.State, now.Reviewers}, []any{was.State, was.Reviewers})
	}
	a.err = nil
	k.w.Authority.Revoke(was.Reviewers[0].ID)
	_, err := e.Step(t.Context(), k.wf)
	must(t, err)
	if now := k.view(l); now.Reviewers[0].ID == was.Reviewers[0].ID {
		t.Error("a withdrawn reviewer was kept")
	}
}

// The digests, keys and answers of the first implementation.
func TestDigestsAndSignaturesMatchTheFirstImplementation(t *testing.T) {
	t.Parallel()
	var x struct {
		Patches []tuple `json:"patches"`
		Keys    []tuple `json:"keys"`
		Marker  string  `json:"marker"`
		Subject string  `json:"subject"`
		Rows    []tuple `json:"rows"`
	}
	vectors(t, "digests", &x)
	for i, p := range x.Patches {
		var files []operations.FileChange
		must(t, json.Unmarshal(p[0], &files))
		d, err := operations.PatchDigest("example/synthetic", long("a", 40), files)
		must(t, err)
		equal(t, d, p.text(t, 1), i)
	}
	for _, p := range x.Keys {
		var a operations.Args
		must(t, json.Unmarshal(p[1], &a))
		key, err := operations.OperationKey("wf.a", operations.Kind(p.text(t, 0)), a)
		must(t, err)
		equal(t, key, p.text(t, 2), p.text(t, 0))
	}
	equal(t, len(x.Keys), len(operations.Kinds()))
	equal(t, operations.Marker("wf.a", "k"), x.Marker)
	q := questions{t, setup(t, evaluation.Scenario{ID: "rows"}).w.Authority}
	for i, p := range x.Rows {
		var about struct {
			Kind        string `json:"kind"`
			SubjectKind string `json:"subject_kind"`
			Action      string `json:"action"`
			Exclude     *struct {
				ID     string `json:"id"`
				Person string `json:"person"`
			} `json:"exclude"`
		}
		var envelope any
		must(t, json.Unmarshal(p[0], &envelope))
		must(t, json.Unmarshal(p[1], &about))
		b := operations.Question{Kind: about.Kind, SubjectKind: about.SubjectKind, Subject: x.Subject, Epoch: 1}
		a := operations.About{Action: about.Action}
		if about.Exclude != nil {
			b.Exclude, a.ExcludePerson = about.Exclude.ID, about.Exclude.Person
		}
		b.About = a
		equal(t, q.ask(envelope, b), p.text(t, 2), i)
	}
	t.Log(fmt.Sprint(len(x.Patches), " patches, ", len(x.Keys), " keys, ", len(x.Rows), " signed decisions compared"))
}
