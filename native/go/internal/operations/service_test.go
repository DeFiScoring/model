//go:build authority

package operations_test

import (
	"maps"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/bridge/servicetest"
	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/operations/evaluation"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// The lifecycle with the real authority service (#114).

var realHost = operations.Host{Purpose: "delivery", Ledger: operations.About{TaskID: "task.operations-ledger", Issue: 123, Repo: "synthetic-owner/synthetic-repo", Revision: long("a", 40)}}

type signing struct {
	*testing.T
	w *servicetest.World
	a operations.Authority
}

func withService(t *testing.T, change ...func(servicetest.Object)) signing {
	w := servicetest.New(t, change...)
	return signing{t, w, operations.Connect(w.Remote("worker"), w.Remote("host"), realHost)}
}

// sign gives an envelope for a question, with the readable copy beside it.
func (s signing) sign(q operations.Question, by servicetest.By) map[string]any {
	s.Helper()
	outcome, _ := by.Decision["outcome"].(string)
	r, err := realHost.Request(q, outcome)
	must(s.T, err)
	e := s.w.Approve(r, by)
	return map[string]any{"schema": operations.Carrier, "epoch": q.Epoch, "envelope": e, "decision": payloadOf(s.T, e)}
}

func payloadOf(t *testing.T, envelope map[string]any) any {
	t.Helper()
	v, err := wire.Parse(servicetest.Payload(envelope))
	must(t, err)
	return v.(map[string]any)["decision"]
}

func (s signing) ask(q operations.Question, envelope any) (operations.Ruling, string) {
	s.Helper()
	q.Envelope = envelope
	r, err := s.a.Verify(s.Context(), q)
	if err != nil {
		return r, wire.CodeOf(err)
	}
	return r, r.Reason
}

func (s signing) says(q operations.Question, envelope any, want string) {
	s.Helper()
	r, got := s.ask(q, envelope)
	equal(s.T, got, want)
	if r.Ticket != "" {
		must(s.T, s.a.Finish(s.Context(), r.Ticket, false))
	}
}

func aboutTask() operations.About {
	return operations.About{TaskID: "task.one", Issue: 7, Repo: "example/synthetic", Revision: long("b", 40), Question: new(int)}
}

func approval(action string) operations.Question {
	q := operations.Question{Kind: "human-approval", SubjectKind: "task", Subject: wire.MustDigest("same"), Actor: servicetest.Host.ID, Epoch: 1, Exclude: servicetest.Writer.ID, About: aboutTask()}
	q.About.Action = action
	if action == "release" {
		q.SubjectKind = "release"
	}
	return q
}

var actions = []string{"release", "resume", "rollback", "close", "resume_all", "adopt"}

// each step of the lifecycle has its own operation, and the owner can give each to other people
func TestEachStepOfTheLifecycleHasItsOwnOperation(t *testing.T) {
	t.Parallel()
	s := withService(t, func(p servicetest.Object) { delete(p["operations"].(servicetest.Object), "workflow_rollback") })
	seen := map[string]bool{}
	for _, a := range actions {
		r, err := realHost.Request(approval(a), "allow")
		must(t, err)
		equal(t, r.Audience, "operations")
		seen[r.Operation] = true
	}
	equal(t, len(seen), len(actions))
	for _, a := range actions {
		want := ""
		if a == "rollback" {
			want = "operation_not_enabled" // a policy that does not name an operation does not allow it
		}
		s.says(approval(a), s.sign(approval(a), servicetest.By{}), want)
	}
	s = withService(t)
	for _, a := range actions {
		for _, b := range actions {
			if a != b {
				if _, code := s.ask(approval(b), s.sign(approval(a), servicetest.By{})); code == "" {
					t.Errorf("an approval for %s counts for %s", a, b)
				}
			}
		}
	}
	if _, err := realHost.Request(approval("merge"), "allow"); wire.CodeOf(err) != "operation_unknown" {
		t.Error(err)
	}
}

func TestAnApprovalOfARealPersonIsUsedOnce(t *testing.T) {
	t.Parallel()
	s := withService(t)
	q := approval("release")
	e := s.sign(q, servicetest.By{})
	r, code := s.ask(q, e)
	equal(t, []any{code, r.DecidedBy, r.Outcome, r.Ticket != ""}, []any{"", servicetest.Owner.ID, "allow", true})
	_, code = s.ask(q, s.sign(q, servicetest.By{Actor: servicetest.OwnerTwo}))
	equal(t, code, "authority_in_progress")
	must(t, s.a.Finish(t.Context(), r.Ticket, true))
	must(t, s.a.Finish(t.Context(), r.Ticket, true)) // a second report changes nothing
	_, code = s.ask(q, e)
	equal(t, code, "authority_already_done")

	q.About.Question = ptr(1) // the same release after a "no"
	s.says(q, e, "input_changed")
	s.says(q, s.sign(q, servicetest.By{Actor: servicetest.Verifier}), "issuer_not_allowed")
	changed := s.sign(q, servicetest.By{})
	changed["decision"] = with(inner(changed, "decision"), "outcome", "deny")
	s.says(q, changed, "malformed")
	equal(t, len(s.w.Command("status")["open"].([]any)), 0)
}

func reviewOf(v *operations.View) operations.Question {
	return operations.ReviewQuestion(v, servicetest.Host.ID, 1)
}

func TestRealReviewCannotBeReusedWithOtherEvidence(t *testing.T) {
	t.Parallel()
	s := withService(t)
	_, _, _, v := ready(t, evaluation.Scenario{}, "review_requested")
	v.Author.ID, v.AuthorPerson = servicetest.Writer.ID, "model-one"
	q := reviewOf(v)
	envelope := s.sign(q, servicetest.By{Actor: servicetest.Reviewer})
	s.says(q, envelope, "")
	for name, change := range map[string]func(*operations.View){
		"head":  func(x *operations.View) { x.Head = long("a", 40) },
		"scope": func(x *operations.View) { x.Task.Scope.Write = []string{"docs/unrelated.md"} },
		"test run": func(x *operations.View) {
			receipt := *x.Receipt
			receipt.OutputDigests = []string{wire.MustDigest("replaced test result")}
			x.Receipt = &receipt
		},
	} {
		t.Run(name, func(t *testing.T) {
			changed := *v
			change(&changed)
			s.says(reviewOf(&changed), envelope, "input_changed")
		})
	}
	q.About.ReviewEvidence = ""
	s.says(q, envelope, "review_evidence_missing")
}

// The rules for reviews: an objection stays when its time is over, an approval does not, and a changed copy counts for nothing.
func TestReviewsWithTheRealService(t *testing.T) {
	t.Parallel()
	s := withService(t)
	_, _, _, v := ready(t, evaluation.Scenario{}, "review_requested")
	v.Author.ID, v.AuthorPerson = servicetest.Writer.ID, "model-one"
	v.Reviewers = []operations.Reviewer{{ID: servicetest.Reviewer.ID, Person: "model-three", Role: codeR}, {ID: servicetest.Security.ID, Person: "tool-two", Role: secR}}
	q := reviewOf(v)
	now := servicetest.Now()
	judge := func(envelopes ...any) operations.Verdict {
		t.Helper()
		out, err := operations.Judge(t.Context(), operations.Hearing{View: v, Envelopes: envelopes, Authority: s.a, Actor: servicetest.Host.ID, Epoch: q.Epoch, Now: servicetest.Now()})
		must(t, err)
		return out
	}
	old := func(outcome, reason string) servicetest.Object {
		return servicetest.Object{"outcome": outcome, "reason": reason, "decided_at": wire.FormatUTC(now - 60_000), "expires_at": wire.FormatUTC(now - 1000)}
	}
	code := s.sign(q, servicetest.By{Actor: servicetest.Reviewer})
	guard := s.sign(q, servicetest.By{Actor: servicetest.Security})
	equal(t, judge(code, guard).Status, "approved")
	equal(t, judge(code).Status, "pending")

	over := judge(code, s.sign(q, servicetest.By{Actor: servicetest.Security, Decision: old("allow", "reviewed")}))
	equal(t, []any{over.Status, len(over.Refused), over.Refused[0].Code}, []any{"pending", 1, "expired"})
	objection := s.sign(q, servicetest.By{Actor: servicetest.Security, Decision: old("deny", "defect_found")})
	held := judge(code, objection)
	equal(t, []any{held.Status, len(held.Objections)}, []any{"rejected", 1})
	equal(t, judge(code, objection, guard).Status, "approved") // the same reviewer said something newer

	// An old envelope with another readable copy cannot replace the objection.
	forged := maps.Clone(objection)
	forged["decision"] = with(with(inner(objection, "decision"), "outcome", "allow"), "decided_at", wire.FormatUTC(now-50_000))
	equal(t, judge(code, objection, forged).Status, "rejected")

	silent := judge(code, s.sign(q, servicetest.By{Actor: servicetest.Security, Decision: servicetest.Object{"outcome": "abstain", "reason": "out_of_scope"}}))
	equal(t, []any{silent.Status, silent.Waiting[0].Abstained}, []any{"pending", true})
	s.says(q, s.sign(q, servicetest.By{Actor: servicetest.Writer}), "reviewer_not_allowed")

	// A new generation of the ledger ends approvals and keeps objections.
	q.Epoch = 2
	after := judge(code, objection)
	equal(t, []any{after.Status, len(after.Accepted), len(after.Objections)}, []any{"rejected", 0, 1})

	// A halt and a restart of the authority end approvals, too. An objection still holds, also one whose time was not over.
	q.Epoch = 1
	fresh := s.sign(q, servicetest.By{Actor: servicetest.Security, Decision: servicetest.Object{"outcome": "deny", "reason": "defect_found"}})
	s.w.Halt()
	s.w.Resume()
	for _, e := range []any{objection, fresh} {
		after = judge(s.sign(q, servicetest.By{Actor: servicetest.Reviewer}), guard, e)
		equal(t, []any{after.Status, len(after.Accepted), len(after.Objections)}, []any{"rejected", 1, 1})
	}
	equal(t, judge(fresh, forged, s.sign(q, servicetest.By{Actor: servicetest.Security})).Status, "pending") // the same reviewer, after the restart
	s.w.Revoke("actor", servicetest.Security.ID)
	equal(t, len(judge(objection, fresh).Objections), 0)
}

// The real policy wants the role that submits and the signature of a person for each effect. The engine has neither yet, so the first one
// stops the workflow for a person.
func TestTheRealServiceLetsNoEffectOut(t *testing.T) {
	t.Parallel()
	s := withService(t)
	k := setup(t, evaluation.Scenario{})
	l, err := operations.OpenLedger(t.Context(), operations.LedgerOptions{Dir: k.dir, AnchorDir: k.anchor, Authority: s.a, Actor: servicetest.Host.ID})
	must(t, err)
	t.Cleanup(func() { _ = l.Close() })
	e := k.engine(l, func(o *operations.EngineOptions) {
		o.Authority, o.Actor = s.a, operations.Actor(servicetest.Host)
	})
	k.start(e)
	for i := 0; i < 20 && k.view(l).State != "escalated"; i++ {
		if _, err := e.Step(t.Context(), k.wf); err != nil {
			t.Fatal(err)
		}
	}
	v := k.view(l)
	equal(t, []any{v.State, len(k.w.GitHub.Effects())}, []any{"escalated", 0})
	equal(t, v.Reason, "operation_not_allowed")
	s.w.Halt()
	if err := s.a.Check(t.Context(), bridge.Grant{ID: "none"}); wire.CodeOf(err) != "halted" {
		t.Error(err)
	}
}

// A person resumes a stopped ledger with one signature, and the authority hears how it ended.
func TestALedgerResumesWithARealSignature(t *testing.T) {
	t.Parallel()
	s := withService(t)
	k := setup(t, evaluation.Scenario{})
	l, err := operations.OpenLedger(t.Context(), operations.LedgerOptions{Dir: k.dir, AnchorDir: k.anchor, Authority: s.a, Actor: servicetest.Host.ID})
	must(t, err)
	t.Cleanup(func() { _ = l.Close() })
	k.halt(l)
	status, err := l.Status(t.Context())
	must(t, err)
	q := operations.Question{Kind: "human-approval", SubjectKind: "task", Subject: k.stopSubject(l), Actor: servicetest.Host.ID, Epoch: status.Generation, About: operations.About{Action: "resume_all"}}
	e := s.sign(q, servicetest.By{})
	wrong := q
	wrong.About.Action = "adopt"
	refused(t, l.ResumeAll(t.Context(), s.sign(wrong, servicetest.By{}), k.w.Clock.Now()), "approval_wrong_operation")
	must(t, l.ResumeAll(t.Context(), e, k.w.Clock.Now()))
	equal(t, l.Owed(), 0)
	r, err := realHost.Request(q, "allow")
	must(t, err)
	must(t, s.w.Remote("host").Standing(t.Context(), r))
}

// Who may be chosen as a reviewer. A halt is no answer about anybody.
func TestTheRealServiceSaysWhoMayReview(t *testing.T) {
	t.Parallel()
	s := withService(t)
	ask := func(id string) string {
		r, err := s.a.Verify(t.Context(), operations.Question{Kind: "review", SubjectKind: "reviewer", Actor: servicetest.Host.ID, About: operations.About{Reviewer: id}})
		must(t, err) // a clear answer, also when it is no
		if r.Reason == "" {
			equal(t, []any{r.DecidedBy, r.Ticket}, []any{id, ""})
		}
		return r.Reason
	}
	equal(t, ask("nobody"), "reviewer_unknown")
	for _, a := range []string{servicetest.Reviewer.ID, servicetest.Security.ID, servicetest.OwnerTwice.ID} {
		equal(t, ask(a), "")
	}
	s.w.Revoke("signing-key", "key-"+servicetest.Reviewer.ID)
	s.w.Revoke("actor", servicetest.Owner.ID)
	equal(t, ask(servicetest.Reviewer.ID), "key_withdrawn")
	equal(t, ask(servicetest.OwnerTwice.ID), "reviewer_withdrawn") // the same person
	equal(t, ask(servicetest.OwnerTwo.ID), "")
	s.w.Halt()
	_, err := s.a.Verify(t.Context(), operations.Question{Kind: "review", SubjectKind: "reviewer", About: operations.About{Reviewer: servicetest.Security.ID}})
	refused(t, err, "halted")
}
