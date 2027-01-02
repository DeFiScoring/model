package orchestration

import (
	"context"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"testing"

	"os"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

func TestProfiles(t *testing.T) {
	t.Parallel()
	seen := map[string]bool{}
	for name, p := range Profiles {
		for _, w := range p.Work {
			if seen[w] {
				t.Errorf("two profiles for %s", w)
			}
			seen[w] = true
		}
		if p.MayWrite && slices.Contains(p.Reviews, "security") {
			t.Errorf("%s writes and gives the security review", name)
		}
	}
	equal(t, len(Profiles), 16)
	equal(t, must(ProfileFor("code-analysis", ReadOnly))(t), "repository-analyst")
	_, err := ProfileFor("solidity-deployment", Write)
	equal(t, kindCode(err), "abstained:unsupported_specialty")
	fails[string](t, "unsupported_specialty")(ProfileFor("toString", ReadOnly))
	fails[string](t, "profile_cannot_write")(ProfileFor("security-analysis", Write))
}

func TestAFullPassNeedsALeaseASealedCandidateAndTwoReviews(t *testing.T) {
	t.Parallel()
	s, x := open(t, Limits{}).s, task("a")
	c := seal(t, s, x, doc{"patch": "p"})
	equal(t, get(t, s, x.ID).State, Running)
	equal(t, review(t, s, x.ID, "verification", verify(x, c, "allow"), at(3)).State, Running)
	d := review(t, s, x.ID, "security", secure(c, "allow"), at(3))
	equal(t, []any{d.State, reason(d), d.Lease}, []any{Verified, "reviews_passed", nil})
	equal(t, types(t, s, x.ID), []string{"proposed", "scoped", "leased", "started", "candidate_sealed", "reviewed", "reviewed", "reviews_passed"})
}

func TestOverlappingScopesHaveOneWriter(t *testing.T) {
	t.Parallel()
	s := open(t, Limits{}).s
	other := func(x *Task) { x.Target.Repo = "example/other" }
	add(t, s, task("a"), task("b", writes("src/a/x.mjs")), task("c"), task("d", writes("src/a/"), other))
	must(lease(s, "task.a", "wt.1", writer, 1000, at(1)))(t)
	fails[int64](t, "scope_has_a_writer")(lease(s, "task.b", "wt.2", writer, 1000, at(1)))
	must(lease(s, "task.c", "wt.3", writer, 1000, at(1)))(t)
	must(lease(s, "task.d", "wt.4", writer, 1000, at(1)))(t)
}

func TestALateWorkerCannotWriteAfterItsLease(t *testing.T) {
	t.Parallel()
	s := open(t, Limits{}).s
	add(t, s, task("a"))
	save := func(a Actor, k, step int64, now float64) error {
		_, err := s.Checkpoint(bg, "task.a", a, k, step, sha('d'), at(now))
		return err
	}
	k := begin(t, s, "task.a", "wt.1", writer, 10000, at(1))
	check(t, save(writer, k, 1, 2))
	fails[Begun](t, "lease_lost")(s.BeginEffect(bg, "task.a", writer, k, "write-1", doc{}, at(11)))
	fails[int64](t, "wrong_state")(lease(s, "task.a", "wt.1", writer2, 10000, at(5)))
	equal(t, begin(t, s, "task.a", "wt.1", writer2, 10000, at(20)), 2)
	for _, x := range []struct {
		a Actor
		k int64
	}{{writer, 1}, {writer, 2}, {writer2, 1}} {
		fails[string](t, "lease_lost")(s.Submit(bg, "task.a", x.a, x.k, doc{}, nil, at(21)))
	}
	// The next holder continues after the saved checkpoint.
	equal(t, get(t, s, "task.a").Checkpoint.Step, 1)
	refused(t, save(writer2, 2, 1, 21), "checkpoint_out_of_order")
	check(t, save(writer2, 2, 2, 21))
	equal(t, must(s.Renew(bg, "task.a", writer2, 2, 60000, at(22)))(t).ExpiresAt, iso(82))
}

func TestARestartDoesNotRepeatAWriteAndAnUnknownOneStopsForAPerson(t *testing.T) {
	t.Parallel()
	o := open(t, Limits{})
	add(t, o.s, task("a"))
	k := begin(t, o.s, "task.a", "wt.1", writer, 60000, at(1))
	do := func(key string, v int, now float64) (Begun, error) {
		return o.s.BeginEffect(bg, "task.a", writer, k, key, doc{"v": v}, at(now))
	}
	equal(t, must(do("one", 1, 2))(t), doc{"run": true, "result": nil})
	check(t, o.s.CompleteEffect(bg, "task.a", writer, k, "one", doc{"wrote": "x"}, at(2)))
	equal(t, must(do("two", 2, 3))(t).Run, true)
	// The process dies here, before "two" is recorded.
	s := o.restart()
	equal(t, must(do("one", 1, 4))(t), doc{"run": false, "result": doc{"wrote": "x"}})
	fails[Begun](t, "effect_key_reused")(do("one", 9, 4))
	fails[string](t, "effect_not_closed")(s.Submit(bg, "task.a", writer, k, doc{}, nil, at(4)))
	fails[Begun](t, "effect_uncertain")(do("two", 2, 4))
	equal(t, get(t, s, "task.a").State, AwaitingHuman)
	refused(t, s.CompleteEffect(bg, "task.a", writer, k, "two", doc{}, at(5)), "wrong_state")
	settle := func(signed any, effects map[string]any) (Task, error) {
		return s.Resolve(bg, "task.a", human(signed, "allow", "task"), effects, at(5))
	}
	now := get(t, s, "task.a")
	effects := map[string]any{"two": doc{"done": true, "result": doc{"wrote": "y"}}}
	fails[Task](t, "effect_outcome_required")(settle(now, nil))
	fails[Task](t, "subject_changed")(settle(now, effects)) // the person did not sign what happened
	fails[Task](t, "subject_changed")(settle(ReturnSubject(now, map[string]any{"two": doc{"done": false}}), effects))
	equal(t, must(settle(ReturnSubject(now, effects), effects))(t).State, Scoped)
	k = begin(t, s, "task.a", "wt.1", writer, 60000, at(6))
	equal(t, must(do("two", 2, 6))(t), doc{"run": false, "result": doc{"wrote": "y"}})
}

func TestARestartCannotSkipReview(t *testing.T) {
	t.Parallel()
	o, x := open(t, Limits{}), task("a")
	c := seal(t, o.s, x, doc{"patch": "p"})
	review(t, o.s, x.ID, "verification", verify(x, c, "allow"), at(3))
	s := o.restart()
	equal(t, get(t, s, x.ID).State, Running)
	fails[int64](t, "wrong_state")(lease(s, x.ID, "wt.9", writer, 1, at(1000)))
	fails[string](t, "candidate_is_sealed")(s.Submit(bg, x.ID, writer, 1, doc{"patch": "other"}, nil, at(4)))
	fails[Begun](t, "candidate_is_sealed")(s.BeginEffect(bg, x.ID, writer, 1, "late", doc{}, at(4)))
	fails[Task](t, "wrong_state")(s.Resolve(bg, x.ID, human(c, "allow", "patch"), nil, at(4)))
	fails[Task](t, "already_reviewed")(s.Review(bg, x.ID, "verification", verify(x, c, "allow"), at(1001)))
	equal(t, review(t, s, x.ID, "security", secure(c, "allow"), at(1001)).State, Verified)
}

func TestAnAuthorNeverReviews(t *testing.T) {
	t.Parallel()
	s := open(t, Limits{}).s
	x := task("a", func(x *Task) { x.Profile = verifier.Role })
	add(t, s, x)
	first, second := as(verifier, "actor.shared"), as(verifier, "actor.second")
	// The first writer loses the lease. It is still an author.
	must(lease(s, x.ID, "wt.1", first, 1000, at(1)))(t)
	k := begin(t, s, x.ID, "wt.1", second, 60000, at(10))
	c := must(s.Submit(bg, x.ID, second, k, doc{"patch": 1}, nil, at(11)))(t)
	by := func(a Actor, kind string) (Task, error) {
		return s.Review(bg, x.ID, kind, Given{decision(a, "patch", c, "allow"), with(receipt(x, c), doc{"author": who(second), "verifier": who(a)})}, at(12))
	}
	fails[Task](t, "author_cannot_review")(by(first, "verification"))
	fails[Task](t, "author_cannot_review")(by(second, "verification"))
	fails[Task](t, "author_cannot_review")(by(as(second, "actor.Second"), "verification"))
	fails[Task](t, "role_cannot_review")(by(writer, "verification"))
	fails[Task](t, "role_cannot_review")(by(security, "verification"))
	must(by(verifier, "verification"))(t)
	fails[Task](t, "reviewer_identity_reused")(by(as(security, verifier.ID), "security"))
	equal(t, must(by(security, "security"))(t).State, Verified)
}

func TestAVerificationNeedsAPassedIndependentReceipt(t *testing.T) {
	t.Parallel()
	s, x := open(t, Limits{}).s, task("a")
	c := seal(t, s, x, doc{"patch": "p"})
	r := receipt(x, c)
	failed := with(r, doc{"result": "failed", "counts": doc{"passed": 0, "failed": 1, "skipped": 0, "not_run": 0}, "checks": []any{with(r["checks"].([]any)[0].(doc), doc{"outcome": "failed", "exit_code": 1})}})
	for _, y := range []struct {
		receipt any
		code    string
	}{
		{nil, "receipt_required"}, {failed, "receipt_not_passed"}, {receipt(x, sha('d')), "receipt_for_another_candidate"}, {with(r, doc{"base_sha": strings.Repeat("b", 40)}), "receipt_for_another_candidate"},
		{with(r, doc{"independent": false}), "receipt_not_independent"}, {with(r, doc{"verifier": who(security)}), "receipt_not_independent"},
	} {
		fails[Task](t, y.code)(s.Review(bg, x.ID, "verification", Given{verify(x, c, "allow").Decision, y.receipt}, at(3)))
	}
	good := secure(c, "allow").Decision.(doc)
	fails[Task](t, "review_of_another_candidate")(s.Review(bg, x.ID, "security", secure(sha('d'), "allow"), at(3)))
	fails[Task](t, "review_not_current")(s.Review(bg, x.ID, "security", Given{Decision: with(good, doc{"expires_at": iso(1), "decided_at": iso(0)})}, at(3)))
	fails[Task](t, "invalid_decision")(s.Review(bg, x.ID, "security", Given{Decision: with(good, doc{"kind": "gate"})}, at(3)))
	equal(t, len(must(s.Reviews(bg, x.ID))(t)), 0)
}

func TestReviewersThatDisagreeGoToAPerson(t *testing.T) {
	t.Parallel()
	s := open(t, Limits{}).s
	a, b, c := task("a"), task("b"), task("c")
	ca, cb, cc := seal(t, s, a, doc{"patch": a.ID}), seal(t, s, b, doc{"patch": b.ID}), seal(t, s, c, doc{"patch": c.ID})
	settle := func(id string, d doc) (Task, error) { return s.Resolve(bg, id, d, nil, at(4)) }
	review(t, s, a.ID, "verification", verify(a, ca, "allow"), at(3))
	equal(t, review(t, s, a.ID, "security", secure(ca, "deny"), at(3)).State, AwaitingHuman)
	yes := human(ca, "allow", "patch")
	fails[Task](t, "subject_changed")(settle(a.ID, human(cb, "allow", "patch")))
	fails[Task](t, "wrong_decision_kind")(settle(a.ID, with(yes, doc{"kind": "review"})))
	fails[Task](t, "invalid_decision")(settle(a.ID, with(yes, doc{"decided_by": who(writer)})))
	equal(t, reason(must(settle(a.ID, yes))(t)), "human_approved")
	equal(t, get(t, s, a.ID).State, Verified)
	review(t, s, b.ID, "verification", verify(b, cb, "deny"), at(3))
	review(t, s, b.ID, "security", secure(cb, "allow"), at(3))
	fails[Task](t, "verification_did_not_pass")(settle(b.ID, human(cb, "allow", "patch")))
	equal(t, must(settle(b.ID, human(cb, "deny", "patch")))(t).State, Rejected)
	review(t, s, c.ID, "verification", verify(c, cc, "deny"), at(3))
	equal(t, review(t, s, c.ID, "security", secure(cc, "deny"), at(3)).State, Rejected)
}

func TestARetryStormBacksOffAndThenStopsForAPerson(t *testing.T) {
	t.Parallel()
	s := open(t, Limits{MaxAttempts: 3, BackoffMS: 10000}).s
	add(t, s, task("a"))
	try := func(now float64) (int64, error) { return lease(s, "task.a", "wt.1", writer, 1000, at(now)) }
	must(try(0))(t)
	fails[int64](t, "retry_too_soon")(try(5))
	must(try(10))(t)
	fails[int64](t, "retry_too_soon")(try(25))
	equal(t, must(try(30))(t), 3)
	fails[int64](t, "wrong_state")(try(200))
	equal(t, get(t, s, "task.a").State, AwaitingHuman)
	equal(t, last(types(t, s, "task.a")), "retries_exhausted")
	equal(t, must(s.Resolve(bg, "task.a", human(get(t, s, "task.a"), "allow", "task"), nil, at(201)))(t).State, Scoped)
	equal(t, must(try(202))(t), 4)
}

func TestCancelingStopsSubtasksAndLateResults(t *testing.T) {
	t.Parallel()
	s := open(t, Limits{}).s
	add(t, s, task("root"), readTask("child", under("task.root")), task("next", func(x *Task) { x.DependsOn = []string{"task.root"} }))
	must(s.Start(bg, "task.child", analyst("1"), 0, at(1)))(t)
	k := begin(t, s, "task.root", "wt.1", writer, 60000, at(1))
	fails[int64](t, "dependency_not_finished")(lease(s, "task.next", "wt.2", writer, 1, at(1)))
	x := must(s.Cancel(bg, "task.root", lead, at(2)))(t)
	equal(t, []string{x.State, reason(x), reason(get(t, s, "task.child"))}, []string{Expired, "cancelled", "parent_cancelled"})
	fails[string](t, "wrong_state")(s.Submit(bg, "task.child", analyst("1"), 0, doc{"answer": 1}, nil, at(3)))
	fails[Begun](t, "wrong_state")(s.BeginEffect(bg, "task.root", writer, k, "w", doc{}, at(3)))
	fails[int64](t, "dependency_failed")(lease(s, "task.next", "wt.2", writer, 1, at(3)))
	fails[Task](t, "parent_is_finished")(s.Propose(bg, readTask("late", under("task.root")), lead, at(3)))
	equal(t, must(s.Cancel(bg, "task.root", lead, at(4)))(t).UpdatedAt, iso(2))
}

func TestAdmitOrdersParentsAndRejectsInvalidTaskGraphsAtomically(t *testing.T) {
	t.Parallel()
	s := open(t, Limits{}).s
	needs := func(id string) func(*Task) {
		return func(x *Task) { x.DependsOn = []string{id} }
	}
	root, child := task("root"), readTask("child", under("task.root"))
	fails[[]Task](t, "unknown_task")(s.Admit(bg, []Task{root, task("other", needs("task.missing"))}, lead, at(0)))
	equal(t, len(must(s.List(bg))(t)), 0)
	fails[[]Task](t, "task_exists")(s.Admit(bg, []Task{root, root}, lead, at(0)))
	equal(t, len(must(s.List(bg))(t)), 0)
	fails[[]Task](t, "task_dependency_cycle")(s.Admit(bg, []Task{task("root", needs(child.ID)), child}, lead, at(0)))
	equal(t, len(must(s.List(bg))(t)), 0)
	got := must(s.Admit(bg, []Task{child, root}, lead, at(0)))(t)
	equal(t, []string{got[0].ID, got[1].ID}, []string{child.ID, root.ID})
	equal(t, []string{got[0].State, got[1].State}, []string{Scoped, Scoped})
}

func TestOnlyTheOrchestratorAddsTasks(t *testing.T) {
	t.Parallel()
	s := open(t, Limits{}).s
	propose := func(x Task, a Actor) (Task, error) { return s.Propose(bg, x, a, at(0)) }
	must(propose(task("root"), lead))(t)
	fails[Task](t, "only_the_orchestrator_adds_tasks")(propose(task("x"), writer))
	fails[Task](t, "only_the_orchestrator_adds_tasks")(propose(task("x"), Actor{lead.ID, lead.Role, "model"}))
	must(propose(readTask("child", under("task.root")), lead))(t)
	for _, x := range []struct {
		task Task
		code string
	}{
		{readTask("deep", under("task.child")), "no_nested_subtasks"}, {task("w", under("task.root")), "subtasks_are_read_only"}, {task("root"), "task_exists"},
		{task("x", func(x *Task) { x.DependsOn = []string{"task.none"} }), "unknown_task"}, {task("x", func(x *Task) { x.Profile = "security-reviewer" }), "profile_cannot_write"}, {task("x", func(x *Task) { x.Profile = "human-owner" }), "not_an_agent_profile"},
	} {
		fails[Task](t, x.code)(propose(x.task, lead))
	}
	for _, n := range []string{"c2", "c3", "c4"} {
		must(propose(readTask(n, under("task.root")), lead))(t)
	}
	fails[Task](t, "too_many_subtasks")(propose(readTask("c5", under("task.root")), lead))
}

// answerTask takes a subtask to a verified answer.
func answerTask(t testing.TB, s *Store, id, n string, value any, now float64) Task {
	t.Helper()
	x, a := get(t, s, id), analyst(n)
	must(s.Accept(bg, id, lead, at(now)))(t)
	must(s.Start(bg, id, a, 0, at(now)))(t)
	c := must(s.Submit(bg, id, a, 0, doc{"answer": value}, nil, at(now)))(t)
	g := verify(x, c, "allow")
	g.Receipt = with(g.Receipt.(doc), doc{"subject": doc{"kind": "task", "digest": c}, "author": who(a)})
	return review(t, s, id, "verification", g, at(now))
}

// studied asks one question. A nil answer is a canceled subtask.
func studied(t testing.TB, answers ...any) *Store {
	t.Helper()
	s := open(t, Limits{}).s
	add(t, s, task("root"))
	kids := []Task{}
	for i := range answers {
		kids = append(kids, readTask("h"+strconv.Itoa(i), under("task.root")))
	}
	must(s.FanOut(bg, kids, "Which change caused the failure?", lead, at(0)))(t)
	for i, x := range kids {
		if answers[i] == nil {
			must(s.Cancel(bg, x.ID, lead, at(2)))(t)
			continue
		}
		answerTask(t, s, x.ID, strconv.Itoa(i), answers[i], 2)
	}
	return s
}

func TestFanOutNeedsAComparison(t *testing.T) {
	t.Parallel()
	s := open(t, Limits{}).s
	add(t, s, task("root"))
	kids := []Task{readTask("h1", under("task.root")), readTask("h2", under("task.root"))}
	fails[[]Task](t, "comparison_required")(s.FanOut(bg, kids, " ", lead, at(0)))
	fails[[]Task](t, "bad_fan_out")(s.FanOut(bg, kids[:1], "Which?", lead, at(0)))
	fails[Agreement](t, "nothing_to_compare")(s.Reconcile(bg, "task.root", at(0)))
	equal(t, must(studied(t, "a", "a").Reconcile(bg, "task.root", at(4)))(t), doc{"agreed": true, "answer": "a", "from": []string{"task.h0", "task.h1"}})
	split := studied(t, "a", "b")
	equal(t, must(split.Reconcile(bg, "task.root", at(4)))(t).Agreed, false)
	equal(t, get(t, split, "task.root").State, AwaitingHuman)
	got := []any{}
	for _, a := range last(must(split.Events(bg, "task.root"))(t)).Detail.(map[string]any)["answers"].([]any) {
		got = append(got, a.(map[string]any)["answer"])
	}
	equal(t, got, []string{"a", "b"})
	partial := studied(t, "a", nil)
	equal(t, must(partial.Reconcile(bg, "task.root", at(4)))(t).Agreed, false)
	equal(t, last(types(t, partial, "task.root")), "incomplete_research")
}

func TestAPersonCannotApproveACandidateThatLacksAReview(t *testing.T) {
	t.Parallel()
	s := studied(t, "a", "b")
	k := begin(t, s, "task.root", "wt.1", writer, 60000, at(4))
	c := must(s.Submit(bg, "task.root", writer, k, doc{"patch": 1}, nil, at(5)))(t)
	review(t, s, "task.root", "verification", verify(get(t, s, "task.root"), c, "allow"), at(5))
	must(s.Reconcile(bg, "task.root", at(6)))(t)
	equal(t, get(t, s, "task.root").State, AwaitingHuman)
	fails[Task](t, "review_missing")(s.Resolve(bg, "task.root", human(c, "allow", "patch"), nil, at(7)))
}

func TestANewHolderCannotCloseAnOlderWrite(t *testing.T) {
	t.Parallel()
	s := open(t, Limits{}).s
	add(t, s, task("a"))
	must(s.BeginEffect(bg, "task.a", writer, begin(t, s, "task.a", "wt.1", writer, 5000, at(1)), "one", doc{}, at(2)))(t)
	k := begin(t, s, "task.a", "wt.1", writer2, 5000, at(10))
	refused(t, s.CompleteEffect(bg, "task.a", writer2, k, "one", doc{}, at(11)), "effect_not_open")
	fails[Begun](t, "effect_uncertain")(s.BeginEffect(bg, "task.a", writer2, k, "one", doc{}, at(11)))
}

func TestStepsWallTimeSlotsAndTokensAreBounded(t *testing.T) {
	t.Parallel()
	s := open(t, Limits{MaxRunning: 2, MaxTokens: 100}).s
	budget := func(tokens int64) func(*Task) {
		return func(x *Task) { x.Budget.MaxSteps, x.Budget.MaxWallMS, x.Budget.MaxTokens = 1, 5000, tokens }
	}
	add(t, s, task("a", budget(60)), task("b", budget(60)), task("c", budget(0)), task("d", budget(0)))
	a := begin(t, s, "task.a", "wt.a", writer, 60000, at(1))
	fails[int64](t, "token_reserve_exhausted")(lease(s, "task.b", "wt.b", writer, 60000, at(1)))
	c := begin(t, s, "task.c", "wt.c", writer, 60000, at(1))
	fails[int64](t, "no_free_slot")(lease(s, "task.d", "wt.d", writer, 60000, at(1)))
	must(s.Checkpoint(bg, "task.a", writer, a, 1, sha('d'), at(2)))(t)
	fails[Task](t, "step_budget_exhausted")(s.Checkpoint(bg, "task.a", writer, a, 2, sha('d'), at(2)))
	fails[Begun](t, "wall_budget_exhausted")(s.BeginEffect(bg, "task.c", writer, c, "w", doc{}, at(7)))
	equal(t, []string{get(t, s, "task.a").State, get(t, s, "task.c").State}, []string{Expired, Expired})
	// A reader that died is cleaned up by the same limit.
	add(t, s, readTask("r", budget(60)))
	must(s.Start(bg, "task.r", analyst("1"), 0, at(8)))(t)
	must(s.Sweep(bg, at(60)))(t)
	equal(t, reason(get(t, s, "task.r")), "wall_budget_exhausted")
}

func TestAClockThatMovesBackAndABadTimeAreRefused(t *testing.T) {
	t.Parallel()
	s := open(t, Limits{}).s
	must(s.Propose(bg, task("a"), lead, at(0)))(t)
	fails[Task](t, "clock_moved_back")(s.Accept(bg, "task.a", lead, at(-86400)))
	for _, now := range []int64{-1, 1 << 60} { // the old code refused texts that are no time
		fails[Task](t, "invalid_time")(s.Accept(bg, "task.a", lead, now))
	}
	equal(t, get(t, s, "task.a").State, Proposed)
}

func TestARestoredBackupCannotBringBackDeadWork(t *testing.T) {
	t.Parallel()
	o := open(t, Limits{})
	add(t, o.s, task("a"))
	old := begin(t, o.s, "task.a", "wt.1", writer, 5000, at(1))
	copyFile(t, o.file, o.file+".bak")
	must(lease(o.s, "task.a", "wt.1", writer2, 60000, at(10)))(t)
	must(o.s.Cancel(bg, "task.a", lead, at(11)))(t)
	check(t, o.s.Close())
	copyFile(t, o.file+".bak", o.file)
	s := o.restart()
	equal(t, get(t, s, "task.a").State, Running)
	_, err := s.Submit(bg, "task.a", writer, old, doc{"patch": 1}, nil, at(2))
	equal(t, kindCode(err), "drift:store_rolled_back")
	fails[int64](t, "store_rolled_back")(lease(s, "task.a", "wt.1", writer, 1, at(20)))
	refused(t, s.AdoptRestored(bg, human(doc{"wrong": 1}, "allow", "evidence"), at(21)), "subject_changed")
	check(t, s.AdoptRestored(bg, human(must(s.Rollback(bg))(t), "allow", "evidence"), at(21)))
	if must(s.Rollback(bg))(t) != nil {
		t.Error("still rolled back")
	}
	equal(t, get(t, s, "task.a").State, AwaitingHuman)
	refused(t, s.AdoptRestored(bg, human(doc{}, "allow", "evidence"), at(22)), "nothing_was_restored")
	must(s.Resolve(bg, "task.a", human(get(t, s, "task.a"), "allow", "task"), nil, at(22)))(t)
	// Tokens 1 and 2 were given out before the restore. Neither is given out again, also for a new worktree.
	add(t, s, task("b"))
	for i, id := range []string{"task.a", "task.b"} {
		if k := must(lease(s, id, []string{"wt.1", "wt.new"}[i], writer, 60000, at(23)))(t); k <= 2 {
			t.Errorf("%s got the token %d again", id, k)
		}
	}
}

func TestADeletedDatabaseADamagedAnchorAndASecondStoreAreRefused(t *testing.T) {
	t.Parallel()
	o := open(t, Limits{})
	add(t, o.s, task("a"))
	propose := func(s *Store, id string) error { _, err := s.Propose(bg, task(id), lead, at(0)); return err }
	good := bytesOf(t, o.o.Anchor)
	check(t, os.Remove(o.o.Anchor))
	refused(t, propose(o.s, "b"), "anchor_missing")
	check(t, os.WriteFile(o.o.Anchor, []byte("{"), 0o600))
	refused(t, propose(o.s, "b"), "anchor_damaged")
	check(t, os.WriteFile(o.o.Anchor, good, 0o600))
	add(t, o.s, task("b"))
	other := must(Open(bg, filepath.Join(t.TempDir(), "other.sqlite"), Options{Anchor: o.o.Anchor}))(t)
	defer func() { _ = other.Close() }()
	refused(t, propose(other, "c"), "store_rolled_back")
	for anchor, code := range map[string]string{"": "anchor_required", o.file: "anchor_beside_database", filepath.Join(filepath.Dir(o.file), "sub", "a.json"): "anchor_beside_database"} {
		fails[*Store](t, code)(Open(bg, o.file, Options{Anchor: anchor}))
	}
	// A link that leads beside the database is the same place.
	link := filepath.Join(t.TempDir(), "link")
	check(t, os.Symlink(filepath.Dir(o.file), link))
	fails[*Store](t, "anchor_beside_database")(Open(bg, o.file, Options{Anchor: filepath.Join(link, "a.json")}))
}

func TestTheSealedDigestCoversTheCandidateOnly(t *testing.T) {
	t.Parallel()
	a := open(t, Limits{}).s
	add(t, a, task("a"))
	k := begin(t, a, "task.a", "wt.1", writer, 60000, at(1))
	equal(t, must(a.Submit(bg, "task.a", writer, k, doc{"patch": 1}, doc{"facts": []string{"x"}}, at(2)))(t), wire.MustDigest(doc{"patch": 1}))
	equal(t, must(a.Candidate(bg, "task.a"))(t).Context, doc{"facts": []string{"x"}})
	b, x := openWith(t, Options{Authenticate: asGiven, DigestOf: func(any) (string, error) { return sha('d'), nil }}).s, task("b")
	c := seal(t, b, x, doc{"patch": "p"})
	equal(t, c, sha('d'))
	review(t, b, x.ID, "verification", verify(x, c, "allow"), at(3))
	equal(t, review(t, b, x.ID, "security", secure(c, "deny"), at(3)).State, AwaitingHuman)
	equal(t, must(b.Resolve(bg, x.ID, human(c, "allow", "patch"), nil, at(4)))(t).State, Verified)
}

func TestRecordsAreCheckedByTheAuthenticator(t *testing.T) {
	t.Parallel()
	x := task("a")
	signed := func(v any) doc { return doc{"signed": v} }
	s := openWith(t, Options{Authenticate: func(_ context.Context, e any, about Asked) (Checked, error) {
		if v, ok := e.(doc)["signed"]; ok {
			return Checked{Value: v}, nil
		}
		return Checked{}, wire.Fail(wire.Refused, "not_signed", about.Purpose)
	}}).s
	c := seal(t, s, x, doc{"patch": "p"})
	v := verify(x, c, "allow")
	fails[Task](t, "not_signed")(s.Review(bg, x.ID, "verification", v, at(3)))
	fails[Task](t, "not_signed")(s.Review(bg, x.ID, "verification", Given{signed(v.Decision), v.Receipt}, at(3)))
	review(t, s, x.ID, "verification", Given{signed(v.Decision), signed(v.Receipt)}, at(3))
	review(t, s, x.ID, "security", Given{Decision: signed(secure(c, "deny").Decision)}, at(3))
	fails[Task](t, "not_signed")(s.Resolve(bg, x.ID, human(c, "allow", "patch"), nil, at(4)))
	equal(t, must(s.Resolve(bg, x.ID, signed(human(c, "allow", "patch")), nil, at(4)))(t).State, Verified)
	reviews := must(s.Reviews(bg, x.ID))(t)
	equal(t, len(reviews), 2)
	for _, r := range reviews {
		if !r.Authenticated || r.Decision.(map[string]any)["signed"] == nil {
			t.Errorf("%s: the envelope was not kept", r.Kind)
		}
	}
	plain := openWith(t, Options{}).s
	d := seal(t, plain, x, doc{"patch": "p"})
	review(t, plain, x.ID, "security", secure(d, "allow"), at(3))
	equal(t, must(plain.Reviews(bg, x.ID))(t)[0].Authenticated, false)
	review(t, plain, x.ID, "verification", verify(x, d, "deny"), at(3))
	for _, o := range []string{"allow", "deny"} {
		fails[Task](t, "authenticator_required")(plain.Resolve(bg, x.ID, human(d, o, "patch"), nil, at(4)))
	}
	refused(t, plain.AdoptRestored(bg, human(doc{}, "allow", "evidence"), at(4)), "authenticator_required")
	equal(t, get(t, plain, x.ID).State, AwaitingHuman)
}

func TestLosingOnlyTheLastChangeIsNoticed(t *testing.T) {
	t.Parallel()
	o := open(t, Limits{})
	add(t, o.s, task("a"))
	copyFile(t, o.file, o.file+".bak")
	must(o.s.Cancel(bg, "task.a", lead, at(1)))(t)
	check(t, o.s.Close())
	copyFile(t, o.file+".bak", o.file)
	fails[int64](t, "store_rolled_back")(lease(o.restart(), "task.a", "wt.1", writer, 1, at(2)))
}
