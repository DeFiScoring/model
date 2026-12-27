package orchestration

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"slices"
	"strconv"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/orchestration/authoritytest"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Gaps that a review of the old store found: who may decide and cancel, whose receipt counts and what a crash leaves behind.

func trusting(t testing.TB) *Store { t.Helper(); return open(t, Limits{}).s }

// started accepts, leases and starts a task.
func started(t testing.TB, s *Store, x Task, now int64) int64 {
	t.Helper()
	add(t, s, x)
	return begin(t, s, x.ID, "wt.1", writer, 60000, now)
}

func TestUnauthenticatedReviewsSaySoInTheReason(t *testing.T) {
	t.Parallel()
	for reasonText, auth := range map[string]Authenticate{"unsigned_reviews_passed": nil, "reviews_passed": asGiven} {
		s, x := openWith(t, Options{Authenticate: auth}).s, task("a")
		c := seal(t, s, x, doc{"files": []any{}})
		review(t, s, x.ID, "verification", verify(x, c, "allow"), at(3))
		equal(t, reason(review(t, s, x.ID, "security", secure(c, "allow"), at(3))), reasonText)
	}
}

func TestAReviewerOrAuthorCannotSettleTheDisagreement(t *testing.T) {
	t.Parallel()
	s, x := trusting(t), task("a")
	c := seal(t, s, x, doc{"files": []any{}})
	review(t, s, x.ID, "verification", verify(x, c, "allow"), at(3))
	equal(t, review(t, s, x.ID, "security", secure(c, "deny"), at(3)).State, AwaitingHuman)
	for _, id := range []string{security.ID, writer.ID} {
		for _, o := range []string{"allow", "deny"} {
			fails[Task](t, "not_independent")(s.Resolve(bg, x.ID, with(human(c, o, "patch"), doc{"decided_by": who(as(owner, id))}), nil, at(4)))
		}
	}
	equal(t, reason(must(s.Resolve(bg, x.ID, human(c, "allow", "patch"), nil, at(4)))(t)), "human_approved")
}

func TestOnlyTheOrchestratorOrAPersonCancels(t *testing.T) {
	t.Parallel()
	s, x := trusting(t), task("a")
	c := seal(t, s, x, doc{"files": []any{}})
	for _, a := range []Actor{writer, writer2, security, {lead.ID, lead.Role, "model"}} {
		fails[Task](t, "not_allowed_to_cancel")(s.Cancel(bg, x.ID, a, at(3)))
	}
	equal(t, must(s.Candidate(bg, x.ID))(t).Digest, c)
	equal(t, reason(must(s.Cancel(bg, x.ID, owner, at(3)))(t)), "cancelled")
}

func TestAPeriodIsAboveZeroAndBounded(t *testing.T) {
	t.Parallel()
	s, x := trusting(t), task("a")
	add(t, s, x)
	// The type excludes the other cases of the old test: fractions, NaN, infinity, texts and undefined.
	for _, n := range []int64{0, -1, -1 << 63, 1<<63 - 1} {
		fails[int64](t, "invalid_period")(lease(s, x.ID, "wt.1", writer, n, at(1)))
		fails[int64](t, "invalid_period")(s.Enqueue(bg, x.ID, "wt.1", writer, n, at(1)))
	}
	k := begin(t, s, x.ID, "wt.1", writer, 1000, at(1))
	fails[*Lease](t, "invalid_period")(s.Renew(bg, x.ID, writer, k, 0, at(1)))
	equal(t, must(s.Renew(bg, x.ID, writer, k, 5000, at(1)))(t).ExpiresAt, iso(6))
}

func TestAReceiptMustNameAnAuthor(t *testing.T) {
	t.Parallel()
	s, x := trusting(t), task("a")
	c := seal(t, s, x, doc{"files": []any{}})
	g := verify(x, c, "allow")
	fails[Task](t, "receipt_names_another_author")(s.Review(bg, x.ID, "verification", Given{g.Decision, with(g.Receipt.(doc), doc{"author": who(writer2)})}, at(3)))
	equal(t, review(t, s, x.ID, "verification", g, at(3)).State, Running)
}

func TestConflictingOrMissingResearchGoesToAPersonAlsoWhenNobodyComparesIt(t *testing.T) {
	t.Parallel()
	for i, x := range []struct {
		second any
		reason string
	}{{"b", "conflicting_research"}, {nil, "incomplete_research"}, {"a", ""}} {
		t.Run(strconv.Itoa(i), func(t *testing.T) {
			t.Parallel()
			s, root := trusting(t), task("root")
			must(s.Propose(bg, root, lead, at(0)))(t)
			must(s.FanOut(bg, []Task{readTask("h1", under(root.ID)), readTask("h2", under(root.ID))}, "Which?", lead, at(0)))(t)
			answerTask(t, s, "task.h1", "1", "a", 1)
			if x.second != nil {
				answerTask(t, s, "task.h2", "2", x.second, 1)
			}
			must(s.Accept(bg, root.ID, lead, at(1)))(t)
			k := begin(t, s, root.ID, "wt.1", writer, 60000, at(2))
			c := must(s.Submit(bg, root.ID, writer, k, doc{"patch": 1}, nil, at(3)))(t)
			review(t, s, root.ID, "verification", verify(root, c, "allow"), at(3))
			end := review(t, s, root.ID, "security", secure(c, "allow"), at(3))
			if x.reason == "" {
				equal(t, []string{end.State, last(types(t, s, root.ID))}, []string{Verified, "reviews_passed"})
				return
			}
			equal(t, []string{end.State, last(types(t, s, root.ID))}, []string{AwaitingHuman, x.reason})
			equal(t, reason(must(s.Resolve(bg, root.ID, human(c, "allow", "patch"), nil, at(4)))(t)), "human_approved")
		})
	}
}

func TestFanOutAddsAllOrNoneAndKeepsQuestionsApart(t *testing.T) {
	t.Parallel()
	s := trusting(t)
	must(s.Propose(bg, task("root"), lead, at(0)))(t)
	kids := func(names ...string) (out []Task) {
		for _, n := range names {
			out = append(out, readTask(n, under("task.root")))
		}
		return out
	}
	fails[[]Task](t, "too_many_subtasks")(s.FanOut(bg, kids("f1", "f2", "f3", "f4", "f5"), "Which?", lead, at(0)))
	equal(t, len(must(s.List(bg))(t)), 1)
	must(s.FanOut(bg, kids("a1", "a2"), "Yes or no?", lead, at(0)))(t)
	must(s.FanOut(bg, kids("b1", "b2"), "Which colour?", lead, at(0)))(t)
	answerTask(t, s, "task.a1", "1", "yes", 1)
	must(s.Accept(bg, "task.a2", lead, at(1)))(t)
	fails[Task](t, "hypotheses_need_separate_actors")(s.Start(bg, "task.a2", analyst("1"), 0, at(1)))
	equal(t, get(t, s, "task.a2").State, Scoped)
	must(s.Start(bg, "task.a2", analyst("2"), 0, at(1)))(t)
	x := get(t, s, "task.a2")
	c := must(s.Submit(bg, x.ID, analyst("2"), 0, doc{"answer": "yes"}, nil, at(1)))(t)
	g := verify(x, c, "allow")
	review(t, s, x.ID, "verification", Given{g.Decision, with(g.Receipt.(doc), doc{"subject": doc{"kind": "task", "digest": c}, "author": who(analyst("2"))})}, at(1))
	fails[Agreement](t, "subtasks_not_finished")(s.Reconcile(bg, "task.root", at(2)))
	answerTask(t, s, "task.b1", "1", "blue", 1)
	answerTask(t, s, "task.b2", "2", "blue", 1)
	r := must(s.Reconcile(bg, "task.root", at(2)))(t)
	equal(t, []any{r.Agreed, r.Answer}, []any{true, doc{"Yes or no?": "yes", "Which colour?": "blue"}})
}

func TestAReturnedTaskHasItsWallTimeAgain(t *testing.T) {
	t.Parallel()
	s, x := trusting(t), task("a")
	add(t, s, x)
	k := begin(t, s, x.ID, "wt.1", writer, 5000, at(1))
	must(s.BeginEffect(bg, x.ID, writer, k, "w", doc{}, at(2)))(t)
	fails[Begun](t, "effect_uncertain")(s.BeginEffect(bg, x.ID, writer, k, "w", doc{}, at(3)))
	effects := map[string]any{"w": doc{"done": false}}
	must(s.Resolve(bg, x.ID, human(ReturnSubject(get(t, s, x.ID), effects), "allow", "task"), effects, at(3600)))(t)
	n := begin(t, s, x.ID, "wt.1", writer, 5000, at(3601))
	equal(t, must(s.Checkpoint(bg, x.ID, writer, n, 1, sha('d'), at(3602)))(t).State, Running)
}

func TestAnUnreviewedCandidateGivesItsWorktreeBackAfterADay(t *testing.T) {
	t.Parallel()
	s, x := trusting(t), task("a")
	seal(t, s, x, doc{"files": []any{}})
	equal(t, len(must(s.Sweep(bg, at(86400)))(t)), 0)
	equal(t, must(s.Sweep(bg, at(86403)))(t), []string{x.ID})
	equal(t, []string{get(t, s, x.ID).State, reason(get(t, s, x.ID))}, []string{Expired, "review_overdue"})
}

func TestACandidateStaysInTheScopeAndTheBudget(t *testing.T) {
	t.Parallel()
	s, x := trusting(t), task("a")
	k := started(t, s, x, at(1))
	submit := func(files any) (string, error) {
		return s.Submit(bg, x.ID, writer, k, doc{"files": files}, nil, at(2))
	}
	for _, files := range []any{[]any{doc{"path": "src/a/x.mjs"}, doc{"file": "src/b/x.mjs"}}, []any{doc{"path": []any{"src/b/x.mjs"}}}, []any{doc{"path": "../etc/x"}}, []any{doc{"path": "/etc/x"}}, []any{doc{"path": "src/a/../../src/b/x.mjs"}}, []any{doc{"path": `src/a/x\y.mjs`}}, doc{"a": 1}, []any{nil}} {
		fails[string](t, "candidate_path_unclear")(submit(files))
	}
	fails[string](t, "candidate_outside_scope")(submit([]any{doc{"path": "src/a/x.mjs"}, doc{"path": "src/b/x.mjs"}}))
	many := []any{}
	for i := range x.Budget.MaxFiles + 1 {
		many = append(many, doc{"path": fmt.Sprintf("src/a/%d.mjs", i)})
	}
	fails[string](t, "candidate_too_large")(submit(many))
	must(submit([]any{doc{"path": "src/a/x.mjs"}}))(t)
	if must(s.Candidate(bg, x.ID))(t) == nil {
		t.Error("nothing was sealed")
	}
}

func TestASecretInTheKeyOfAWriteDoesNotReachTheHistory(t *testing.T) {
	t.Parallel()
	s, x := trusting(t), task("a")
	k := started(t, s, x, at(1))
	for _, bad := range []string{"s" + "k-" + "SYNTHETICSECRET000000", "", "a\nb", strings.Repeat("x", 201)} {
		_, err := s.BeginEffect(bg, x.ID, writer, k, bad, doc{}, at(1))
		refused(t, err, "invalid_effect_key")
		if err != nil && strings.Contains(err.Error(), "SYNTHETIC") {
			t.Error("the error shows the key")
		}
	}
	if text, _ := wire.Canonical(must(s.Events(bg, x.ID))(t)); strings.Contains(string(text), "SYNTHETIC") {
		t.Error("the history shows the key")
	}
	equal(t, must(s.BeginEffect(bg, x.ID, writer, k, "push:main/a.b", doc{}, at(1)))(t).Run, true)
}

func TestOnlyTheOrchestratorAcceptsAndOnePathIsOnePath(t *testing.T) {
	t.Parallel()
	s := trusting(t)
	must(s.Propose(bg, task("a", writes("src/a/")), lead, at(0)))(t)
	must(s.Propose(bg, task("b", writes("src/a")), lead, at(0)))(t)
	for _, a := range []Actor{writer, security, {lead.ID, lead.Role, "model"}} {
		fails[Task](t, "only_the_orchestrator_accepts_tasks")(s.Accept(bg, "task.a", a, at(0)))
	}
	must(s.Accept(bg, "task.a", lead, at(0)))(t)
	must(s.Accept(bg, "task.b", lead, at(0)))(t)
	must(lease(s, "task.a", "wt.1", writer, 1000, at(1)))(t)
	fails[int64](t, "scope_has_a_writer")(lease(s, "task.b", "wt.2", writer, 1000, at(1)))
	fails[int64](t, "invalid_period")(lease(s, "task.b", "wt.2", writer, 10*365*86400_000, at(1)))
}

func TestRetryLimitReadOnlyWritesAnotherRunnerAndAnotherProfile(t *testing.T) {
	t.Parallel()
	s, x := trusting(t), task("a")
	add(t, s, x)
	for i, state := range []string{Scoped, Scoped, AwaitingHuman} {
		now := at(float64(1 + 10*i))
		k := begin(t, s, x.ID, "wt.1", writer, 60000, now)
		equal(t, must(s.Release(bg, x.ID, writer, k, now))(t).State, state)
	}
	r, a := readTask("r"), analyst("1")
	add(t, s, r)
	fails[Task](t, "wrong_profile")(s.Start(bg, r.ID, Actor{a.ID, "security-reviewer", a.Kind}, 0, at(1)))
	must(s.Start(bg, r.ID, a, 0, at(1)))(t)
	fails[Begun](t, "read_only_task_cannot_write")(s.BeginEffect(bg, r.ID, a, 0, "w", doc{}, at(1)))
	fails[string](t, "lease_lost")(s.Submit(bg, r.ID, analyst("2"), 0, doc{"answer": 1}, nil, at(1)))
}

// twins are two tasks with one scope and different commits.
func twins() (Task, Task) {
	a := task("a")
	return a, task("b", writes("src/a/"), func(x *Task) { x.Target.BaseSHA = strings.Repeat("d", 40) })
}

func TestADecisionForOneTaskNeverCountsForAnother(t *testing.T) {
	t.Parallel()
	s := trusting(t)
	a, b := twins()
	c := seal(t, s, a, doc{"files": []any{}})
	given := secure(c, "allow")
	review(t, s, a.ID, "security", given, at(3))
	review(t, s, a.ID, "verification", verify(a, c, "allow"), at(3))
	equal(t, seal(t, s, b, doc{"files": []any{}}), c)
	fails[Task](t, "decision_of_another_task")(s.Review(bg, b.ID, "security", secure(c, "allow"), at(3)))
	fails[Task](t, "receipt_for_another_candidate")(s.Review(bg, b.ID, "verification", verify(a, c, "allow"), at(3)))
}

func TestAClockThatWentBackWritesAndSealsNothing(t *testing.T) {
	t.Parallel()
	s, x := trusting(t), task("a")
	k := started(t, s, x, at(10))
	fails[Begun](t, "clock_moved_back")(s.BeginEffect(bg, x.ID, writer, k, "w", doc{}, at(5)))
	fails[string](t, "clock_moved_back")(s.Submit(bg, x.ID, writer, k, doc{"files": []any{}}, nil, at(5)))
	equal(t, must(s.BeginEffect(bg, x.ID, writer, k, "w", doc{}, at(10)))(t).Run, true)
}

func TestALateReviewEndsTheTask(t *testing.T) {
	t.Parallel()
	s, x := trusting(t), task("a")
	c := seal(t, s, x, doc{"files": []any{}})
	v := verify(x, c, "allow")
	v.Decision = with(v.Decision.(doc), doc{"decided_at": iso(90000), "expires_at": iso(180000)}) // 25 hours
	fails[Task](t, "review_overdue")(s.Review(bg, x.ID, "verification", v, at(90000)))
	equal(t, []string{get(t, s, x.ID).State, reason(get(t, s, x.ID))}, []string{Expired, "review_overdue"})
}

func TestAnApprovalAndARewrittenEnvelopeDoNotReachAnotherTask(t *testing.T) {
	t.Parallel()
	s := openWith(t, Options{Authenticate: func(_ context.Context, e any, _ Asked) (Checked, error) {
		if d, ok := e.(doc)["decision"]; ok {
			return Checked{Value: d}, nil
		}
		return Checked{Value: e}, nil
	}}).s
	a, b := twins()
	c := seal(t, s, a, doc{"files": []any{}})
	stop := func(x Task) {
		v, y := verify(x, c, "allow"), secure(c, "deny")
		v.Decision = with(v.Decision.(doc), doc{"id": "decision.v." + x.ID})
		y.Decision = with(y.Decision.(doc), doc{"id": "decision.s." + x.ID})
		review(t, s, x.ID, "verification", v, at(3))
		review(t, s, x.ID, "security", y, at(3))
	}
	stop(a)
	yes := human(c, "allow", "patch")
	equal(t, must(s.Resolve(bg, a.ID, doc{"decision": yes, "signature": "x"}, nil, at(4)))(t).State, Verified)
	equal(t, seal(t, s, b, doc{"files": []any{}}), c)
	stop(b)
	fails[Task](t, "decision_of_another_task")(s.Resolve(bg, b.ID, doc{"decision": yes, "signature": "x\n"}, nil, at(4)))
}

func TestTheAuthenticatorIsToldTheTask(t *testing.T) {
	t.Parallel()
	seen := []any{}
	s := openWith(t, Options{Authenticate: func(_ context.Context, e any, about Asked) (Checked, error) {
		seen = append(seen, []any{about.Purpose, *about.Task})
		return Checked{Value: e}, nil
	}}).s
	x := task("a")
	c := seal(t, s, x, doc{"files": []any{}})
	review(t, s, x.ID, "verification", verify(x, c, "allow"), at(3))
	want := doc{"id": x.ID, "repo": x.Target.Repo, "base_sha": x.Target.BaseSHA}
	equal(t, seen, []any{[]any{"review", want}, []any{"receipt", want}})
}

func TestTheTimeOfAWriteAndOfTheSealCannotBePassedBackwards(t *testing.T) {
	t.Parallel()
	s, x := trusting(t), task("a")
	k := started(t, s, x, at(1))
	must(s.BeginEffect(bg, x.ID, writer, k, "w", doc{}, at(20)))(t)
	refused(t, s.CompleteEffect(bg, x.ID, writer, k, "w", doc{}, at(10)), "clock_moved_back")
	check(t, s.CompleteEffect(bg, x.ID, writer, k, "w", doc{}, at(20)))
	c := must(s.Submit(bg, x.ID, writer, k, doc{"files": []any{"src/a/x.mjs"}}, nil, at(30)))(t)
	fails[Task](t, "clock_moved_back")(s.Review(bg, x.ID, "verification", verify(x, c, "allow"), at(5)))
}

func TestExcludedNamesListsInAnotherFormAndABackdatedCancel(t *testing.T) {
	t.Parallel()
	s, x := trusting(t), task("a", func(x *Task) { x.Scope.Exclude = []string{"src/a/keys"} })
	k := started(t, s, x, at(1))
	fails[string](t, "candidate_outside_scope")(s.Submit(bg, x.ID, writer, k, doc{"files": []any{"src/a/keys/x.mjs"}}, nil, at(2)))
	fails[string](t, "candidate_path_unclear")(s.Submit(bg, x.ID, writer, k, doc{"changes": []any{doc{"path": "src/b/x.mjs"}}}, nil, at(2)))
	must(s.BeginEffect(bg, x.ID, writer, k, "w", doc{}, at(30)))(t)
	fails[Task](t, "clock_moved_back")(s.Cancel(bg, x.ID, lead, at(10)))
	equal(t, must(s.Cancel(bg, x.ID, lead, at(31)))(t).State, Expired)
}

func TestAReviewOfAnOlderDatabaseIsKnown(t *testing.T) {
	t.Parallel()
	o := open(t, Limits{})
	a, b := twins()
	c := seal(t, o.s, a, doc{"files": []any{}})
	given := secure(c, "allow")
	review(t, o.s, a.ID, "security", given, at(3))
	db := must(sql.Open("sqlite3", o.file))(t)
	must(db.Exec("DROP TABLE decisions"))(t)
	check(t, db.Close())
	s := o.restart()
	fails[Task](t, "already_reviewed")(s.Review(bg, a.ID, "security", given, at(4)))
	review(t, s, a.ID, "verification", verify(a, c, "allow"), at(4))
	equal(t, seal(t, s, b, doc{"files": []any{}}), c)
	fails[Task](t, "decision_of_another_task")(s.Review(bg, b.ID, "security", secure(c, "allow"), at(4)))
}

// A task that waits for a person because of an open write keeps its worktree. The old store crashed when another task looked at it.
func TestAWaiterCanLookAtAWorktreeThatAPersonHasToFree(t *testing.T) {
	t.Parallel()
	s := trusting(t)
	k := started(t, s, task("a"), at(1))
	must(s.BeginEffect(bg, "task.a", writer, k, "w", doc{}, at(2)))(t)
	fails[Begun](t, "effect_uncertain")(s.BeginEffect(bg, "task.a", writer, k, "w", doc{}, at(3)))
	add(t, s, task("b"))
	turn := must(s.Turn(bg, "task.b", Want{Worktree: "wt.1", Actor: writer, Ticket: 1}, at(4)))(t)
	if turn.Refusal == nil {
		t.Fatal("the worktree looks free")
	}
	equal(t, turn.Refusal.Code, "worktree_is_leased")
}

// The authority opens each envelope and uses it up. Its record and the store say the same, also when an answer is lost.
func TestTheAuthorityDecidesWhetherAnEnvelopeHolds(t *testing.T) {
	t.Parallel()
	setup := func(t *testing.T) (*Store, *authoritytest.Fake, string) {
		f := authoritytest.New(wall)
		signedBy(f)
		s := openWith(t, Options{Authenticate: AskAuthority(f, host)}).s
		return s, f, seal(t, s, task("a"), doc{"patch": 1})
	}
	give := func(s *Store, c string) error {
		_, err := s.Review(bg, "task.a", "security", secure(c, "allow"), at(3))
		return err
	}
	once := func(name string) func(context.Context, authoritytest.Call) error {
		return func(_ context.Context, c authoritytest.Call) error {
			if c.Name == name && c.N == 1 {
				return errors.New("reset")
			}
			return nil
		}
	}
	always := func(names ...string) func(context.Context, authoritytest.Call) error {
		return func(_ context.Context, c authoritytest.Call) error {
			if slices.Contains(names, c.Name) {
				return errors.New("reset")
			}
			return nil
		}
	}
	for name, x := range map[string]struct {
		rule   func(bridge.DecisionRequest, any) (bridge.Ruling, error)
		on     func(context.Context, authoritytest.Call) error
		code   string
		stored bool
		asked  string
	}{
		"holds": {asked: "begin ready finish", stored: true},
		"refused": {rule: func(bridge.DecisionRequest, any) (bridge.Ruling, error) {
			return bridge.Ruling{}, wire.Fail(wire.Refused, "key_withdrawn")
		}, code: "key_withdrawn", asked: "begin"},
		"dies":             {on: once("begin"), code: "authority_failed", asked: "begin"},
		"halts in between": {on: once("ready"), code: "authority_failed", asked: "begin ready finish"},
		"not a decision":   {rule: func(bridge.DecisionRequest, any) (bridge.Ruling, error) { return bridge.Ruling{Decision: doc{}}, nil }, code: "invalid_decision", asked: "begin ready finish"},
		"a lost answer":    {on: once("finish"), stored: true, asked: "begin ready finish outcome finish"},
		"not told":         {on: always("finish", "outcome"), code: "decision_not_settled", stored: true, asked: "begin ready finish outcome finish"},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			s, f, c := setup(t)
			if x.rule != nil {
				f.Rule = x.rule
			}
			f.On = x.on
			if err := give(s, c); x.code == "" {
				check(t, err)
			} else {
				refused(t, err, x.code)
			}
			equal(t, strings.Join(names(f.Calls("")), " "), x.asked)
			equal(t, len(must(s.Reviews(bg, "task.a"))(t)) == 1, x.stored)
			if ends := f.Calls("finish"); len(ends) > 0 {
				equal(t, ends[0].State, map[bool]string{true: bridge.Done, false: bridge.NotDone}[x.stored])
			}
			q := f.Calls("begin")[0].Request
			equal(t, []any{q.Operation, q.Subject, q.PatchDigest, q.InputDigest, q.Authors}, []any{"task_review", bridge.Subject{Kind: "patch", Digest: c}, c, wire.MustDigest(doc{"candidate": c, "kind": "security", "receipt": nil}), []string{writer.ID}})
		})
	}
	s, f, c := setup(t)
	fails[Task](t, "subject_changed")(s.Review(bg, "task.a", "security", secure(sha('d'), "allow"), at(3)))
	// The store refuses after the authority used the decision up: it is recorded as not done.
	fails[Task](t, "role_cannot_review")(s.Review(bg, "task.a", "verification", secure(c, "allow"), at(3)))
	equal(t, f.Calls("finish")[0].State, bridge.NotDone)
	none := openWith(t, Options{Authenticate: AskAuthority(nil, host)}).s
	c = seal(t, none, task("a"), doc{"patch": 1})
	refused(t, give(none, c), "authority_not_connected")
}

// The answer to a review was lost, or the process died after the store kept it. A second delivery changes nothing, and the authority
// hears what happened.
func TestASecondDeliveryOfADecisionRepeatsNothing(t *testing.T) {
	t.Parallel()
	f := authoritytest.New(wall)
	signedBy(f)
	o := openWith(t, Options{Authenticate: AskAuthority(f, host)})
	s, c := o.s, seal(t, o.s, task("a"), doc{"patch": 1})
	f.On = func(_ context.Context, x authoritytest.Call) error {
		if x.Name == "finish" || x.Name == "outcome" {
			return errors.New("reset")
		}
		return nil
	}
	fails[Task](t, "decision_not_settled")(s.Review(bg, "task.a", "security", secure(c, "allow"), at(3)))
	f.On = nil
	fails[Task](t, "already_reviewed")(s.Review(bg, "task.a", "security", secure(c, "allow"), at(3)))
	equal(t, last(f.Calls("reconcile")).State, bridge.Done)
	fails[Task](t, "already_reviewed")(s.Review(bg, "task.a", "security", secure(c, "allow"), at(3)))
	equal(t, []int{len(f.Calls("reconcile")), len(f.Calls("begin")), len(must(s.Reviews(bg, "task.a"))(t))}, []int{1, 1, 1})
	// Somebody began to use this one, and the store does not have it: it can be tried again once the authority agrees.
	x := verify(get(t, s, "task.a"), c, "allow")
	a := must(AskReview(get(t, s, "task.a"), "verification", c, x.Receipt))(t)
	must(f.Begin(bg, host.Request(a), x.Decision))(t)
	on(f, "reconcile", func(context.Context) error { return errors.New("reset") })
	fails[Task](t, "authority_failed")(s.Review(bg, "task.a", "verification", x, at(3)))
	f.On = nil
	equal(t, must(s.Review(bg, "task.a", "verification", x, at(3)))(t).State, Verified)
}

// used says that a decision is in use already, and permits everything else.
type used struct {
	bridge.Decisions
	state string
}

func (u used) Begin(context.Context, bridge.DecisionRequest, any) (bridge.Begun, error) {
	return bridge.Begun{State: u.state, OpKey: "op"}, nil
}

func (used) Ready(context.Context, bridge.Ticket) error { return nil }

func (used) Reconcile(context.Context, string, string, string) (string, error) {
	return bridge.NotDone, nil
}

// Only a decision that this call began to use counts, whatever else the authority says.
func TestADecisionThatIsInUseNeverCountsTwice(t *testing.T) {
	t.Parallel()
	for _, state := range []string{bridge.InProgress, bridge.Unknown, bridge.Already, ""} {
		_, err := AskAuthority(used{state: state}, host)(bg, doc{}, Asked{Operation: OpReview, Subject: Subject{Digest: sha('d')}})
		refused(t, err, "decision_"+state)
	}
}
