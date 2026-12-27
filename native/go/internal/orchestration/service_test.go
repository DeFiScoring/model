//go:build authority

package orchestration

import (
	"context"
	"errors"
	"fmt"
	"slices"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/bridge/servicetest"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// The scheduler with the real authority service (#114). The first part ports the scheduler tests of test/authority/integration.test.mjs. The
// second part breaks a run in every way that involves both sides.

type by = servicetest.By

var (
	modelWriter = Actor(servicetest.Writer)
	hostActor   = Actor(servicetest.Host)
	toolJudge   = Actor(servicetest.Verifier)
	toolGuard   = Actor(servicetest.Security)
)

// between lets a test act right before or after one command of the service, or lose its answer.
type between struct {
	bridge.Caller
	mu     sync.Mutex
	before map[string]func() error
	after  map[string]func() error
	asked  []string
}

func (b *between) Call(ctx context.Context, command string, input, out any) error {
	take := func(m map[string]func() error) error {
		b.mu.Lock()
		f := m[command]
		b.mu.Unlock()
		if f == nil {
			return nil
		}
		return f()
	}
	b.mu.Lock()
	b.asked = append(b.asked, command)
	b.mu.Unlock()
	if err := take(b.before); err != nil {
		return err
	}
	if err := b.Caller.Call(ctx, command, input, out); err != nil {
		return err
	}
	return take(b.after)
}

func (b *between) set(before bool, command string, f func() error) {
	b.mu.Lock()
	defer b.mu.Unlock()
	if before {
		b.before[command] = f
	} else {
		b.after[command] = f
	}
}

func (b *between) clear() {
	b.mu.Lock()
	defer b.mu.Unlock()
	b.before, b.after = map[string]func() error{}, map[string]func() error{}
}

func (b *between) count(command string) (n int) {
	b.mu.Lock()
	defer b.mu.Unlock()
	for _, c := range b.asked {
		if c == command {
			n++
		}
	}
	return n
}

func watching(c bridge.Caller) *between {
	return &between{Caller: c, before: map[string]func() error{}, after: map[string]func() error{}}
}

var errLost = wire.Fail(wire.Unavailable, "peer_failed")

func lose() error { return errLost }

type real struct {
	testing.TB
	w            *servicetest.World
	o            *opened
	worker, host *between
}

var realHost = Host{Actor: servicetest.Host.ID, Purpose: "delivery", Issue: func(string) int64 { return 122 }, Store: AskedTask{"task.store", "synthetic-owner/synthetic-repo", strings.Repeat("a", 40)}}

func withService(t testing.TB, change ...func(doc)) *real {
	t.Helper()
	w := servicetest.New(t, change...)
	r := &real{TB: t, w: w, worker: watching(w.Process("worker")), host: watching(w.Process("host"))}
	r.o = openWith(t, Options{Authenticate: AskAuthority(servicetest.RemoteBy(r.host), realHost), Limits: Limits{BackoffMS: 1, MaxAttempts: 20, MaxRunning: 64, MaxTokens: 1e9}})
	return r
}

func realTask(id string) Task {
	return task(id, func(t *Task) { t.Profile = modelWriter.Role })
}

func realReceipt(t Task, candidate string) doc {
	return with(receipt(t, candidate), doc{"author": who(modelWriter), "verifier": who(toolJudge)})
}

// seal takes a new task to a sealed candidate, without the authority.
func (r *real) seal(id string) Task {
	r.Helper()
	x := realTask(id)
	now := wall()
	must(r.o.s.Propose(bg, x, hostActor, now))(r.TB)
	must(r.o.s.Accept(bg, x.ID, hostActor, now))(r.TB)
	k := begin(r.TB, r.o.s, x.ID, "wt."+x.ID, modelWriter, 60000, now)
	must(r.o.s.Submit(bg, x.ID, modelWriter, k, doc{"patch": id}, nil, wall()))(r.TB)
	return get(r.TB, r.o.s, x.ID)
}

// signed is a review that names the present candidate of a task.
func (r *real) signed(x Task, kind string, receipt any, how by) Given {
	r.Helper()
	c := must(r.o.s.Candidate(bg, x.ID))(r.TB)
	a := must(AskReview(x, kind, c.Digest, receipt))(r.TB)
	if how.Actor.ID == "" {
		how.Actor = map[string]bridge.Actor{"verification": servicetest.Verifier, "security": servicetest.Security}[kind]
	}
	return Given{r.w.Approve(realHost.Request(a), how), receipt}
}

func (r *real) verification(x Task) Given {
	r.Helper()
	return r.signed(x, "verification", realReceipt(x, must(r.o.s.Candidate(bg, x.ID))(r.TB).Digest), by{})
}

func (r *real) review(id, kind string, g Given) error {
	_, err := r.o.s.Review(bg, id, kind, g, wall())
	return err
}

func (r *real) stored(id string) int { return len(must(r.o.s.Reviews(bg, id))(r.TB)) }

func (r *real) settlement(id string, effects doc, how by) doc {
	r.Helper()
	return r.w.Approve(realHost.Request(must(r.o.s.AskResolve(bg, id, effects))(r.TB)), how)
}

func (r *real) resolve(id string, envelope any, effects doc) error {
	_, err := r.o.s.Resolve(bg, id, envelope, effects, wall())
	return err
}

func (r *real) standing(a Asked) error {
	return servicetest.RemoteBy(r.host).Standing(bg, realHost.Request(a))
}

func denies(a bridge.Actor) by { return by{Actor: a, Decision: doc{"outcome": "deny"}} }

func yes(t testing.TB, err error) { t.Helper(); check(t, err) }

func TestReviewsNeedASignatureForThisTask(t *testing.T) {
	t.Parallel()
	r := withService(t)
	a, b := r.seal("a"), r.seal("b")
	good := r.verification(a)
	unsigned := Given{decision(verifier, "patch", must(r.o.s.Candidate(bg, a.ID))(t).Digest, "allow"), good.Receipt}
	refused(t, r.review(a.ID, "verification", unsigned), "envelope_malformed")
	refused(t, r.review(b.ID, "verification", good), "wrong_task")
	refused(t, r.review(a.ID, "verification", Given{good.Decision, with(good.Receipt.(doc), doc{"id": "receipt.two"})}), "input_changed")
	// The reviewer signs the digest of the receipt, so nobody can put another one beside the decision. A receipt of somebody else does not count.
	foreign := with(good.Receipt.(doc), doc{"verifier": who(toolGuard)})
	refused(t, r.review(a.ID, "verification", r.signed(a, "verification", foreign, by{})), "receipt_not_independent")
	refused(t, r.review(a.ID, "verification", r.signed(a, "verification", good.Receipt, by{Key: "somebody else"})), "signature_invalid")
	refused(t, r.review(a.ID, "verification", r.signed(a, "verification", good.Receipt, by{Actor: servicetest.Writer})), "reviewer_not_allowed")
	equal(t, r.stored(a.ID), 0)
	yes(t, r.review(a.ID, "verification", good))
	refused(t, r.review(a.ID, "verification", good), "already_reviewed")
	reviews := must(r.o.s.Reviews(bg, a.ID))(t)
	equal(t, []any{len(reviews), reviews[0].Kind, reviews[0].Authenticated}, []any{1, "verification", true})
	yes(t, r.standing(must(AskReview(a, "verification", reviews[0].Receipt.(doc)["subject"].(doc)["digest"].(string), good.Receipt))(t)))
	r.o.restart()
	equal(t, r.stored(a.ID), 1)
}

func TestAWithdrawnVerifierCountsForNobody(t *testing.T) {
	t.Parallel()
	for _, gone := range [][3]string{{"signing-key", "key-" + toolJudge.ID, "key_withdrawn"}, {"actor", toolJudge.ID, "reviewer_withdrawn"}} {
		r := withService(t)
		a := r.seal("a")
		own := r.verification(a)
		// The receipt counts only with a decision of its own verifier, so nobody else can bring it in.
		others := r.signed(a, "verification", own.Receipt, by{Actor: servicetest.Reviewer})
		r.w.Revoke(gone[0], gone[1])
		refused(t, r.review(a.ID, "verification", own), gone[2])
		refused(t, r.review(a.ID, "verification", others), "receipt_not_independent")
		equal(t, r.stored(a.ID), 0)
	}
}

func TestTwoNamesOfOneReviewerAreOneReview(t *testing.T) {
	t.Parallel()
	r := withService(t, func(p doc) {
		people := p["principals"].(doc)
		people[toolGuard.ID].(doc)["identity"] = people[toolJudge.ID].(doc)["identity"]
	})
	a := r.seal("a")
	yes(t, r.review(a.ID, "verification", r.verification(a)))
	refused(t, r.review(a.ID, "security", r.signed(a, "security", nil, by{})), "reviewer_is_author")
	equal(t, []any{get(t, r.o.s, a.ID).State, r.stored(a.ID)}, []any{Running, 1})
}

func TestOnlyAPersonSettlesADisagreementOnce(t *testing.T) {
	t.Parallel()
	r := withService(t)
	a := r.seal("a")
	refused(t, r.resolve(a.ID, r.settlement(a.ID, nil, by{}), nil), "wrong_state")
	yes(t, r.review(a.ID, "verification", r.verification(a)))
	refused(t, r.review(a.ID, "security", r.signed(a, "security", nil, by{Actor: servicetest.Reviewer})), "role_cannot_review")
	equal(t, get(t, r.o.s, a.ID).State, Running)
	yes(t, r.review(a.ID, "security", r.signed(a, "security", nil, denies(servicetest.Security))))
	equal(t, get(t, r.o.s, a.ID).State, AwaitingHuman)
	refused(t, r.resolve(a.ID, r.settlement(a.ID, nil, by{Actor: servicetest.Security}), nil), "wrong_decision_kind")
	refused(t, r.resolve(a.ID, r.settlement(a.ID, nil, by{Key: "somebody else"}), nil), "signature_invalid")
	e := r.settlement(a.ID, nil, by{})
	yes(t, r.resolve(a.ID, e, nil))
	equal(t, get(t, r.o.s, a.ID).State, Verified)
	refused(t, r.resolve(a.ID, e, nil), "input_changed")
}

// sec-human is another name of owner-1.
func TestAReviewerDoesNotSettleUnderASecondName(t *testing.T) {
	t.Parallel()
	second := bridge.Actor{ID: "sec-human", Role: "security-reviewer", Kind: "human"}
	r := withService(t, func(p doc) {
		people := p["principals"].(doc)
		people[second.ID] = doc{"identity": people[servicetest.Owner.ID].(doc)["identity"], "kind": "human", "roles": []string{second.Role}, "status": "active"}
		all := p["issuers"].(doc)["issuer-people"].(doc)
		all["principals"] = append(all["principals"].([]string), second.ID)
	})
	a := r.seal("a")
	yes(t, r.review(a.ID, "verification", r.verification(a)))
	yes(t, r.review(a.ID, "security", r.signed(a, "security", nil, by{Actor: second, Decision: doc{"kind": "review", "outcome": "deny"}})))
	for _, p := range []bridge.Actor{servicetest.Owner, servicetest.OwnerTwice} {
		refused(t, r.resolve(a.ID, r.settlement(a.ID, nil, by{Actor: p}), nil), "reviewer_is_author")
		equal(t, get(t, r.o.s, a.ID).State, AwaitingHuman)
	}
	yes(t, r.resolve(a.ID, r.settlement(a.ID, nil, by{Actor: servicetest.OwnerTwo}), nil))
	equal(t, get(t, r.o.s, a.ID).State, Verified)
}

// crashed leaves a task whose writer announced a write and never said whether it arrived.
func (r *real) crashed() string {
	r.Helper()
	x, now := realTask("crash"), wall()
	must(r.o.s.Propose(bg, x, hostActor, now))(r.TB)
	must(r.o.s.Accept(bg, x.ID, hostActor, now))(r.TB)
	k := begin(r.TB, r.o.s, x.ID, "wt.crash", modelWriter, 60000, now)
	must(r.o.s.BeginEffect(bg, x.ID, modelWriter, k, "write-1", doc{"n": 1}, wall()))(r.TB)
	fails[Begun](r.TB, "effect_uncertain")(r.o.s.BeginEffect(bg, x.ID, modelWriter, k, "write-1", doc{"n": 1}, wall()))
	return x.ID
}

func happened(done bool) doc {
	if done {
		return doc{"write-1": doc{"done": true, "result": doc{"n": 1}}}
	}
	return doc{"write-1": doc{"done": false}}
}

func TestAPersonSignsWhatHappenedToAnUnfinishedWrite(t *testing.T) {
	t.Parallel()
	for _, done := range []bool{true, false} {
		r := withService(t)
		id := r.crashed()
		signed := r.settlement(id, happened(done), by{})
		if code := wire.CodeOf(r.resolve(id, signed, happened(!done))); code != "input_changed" && code != "subject_changed" {
			t.Error("another outcome than the signed one:", code)
		}
		refused(t, r.resolve(id, r.settlement(id, nil, by{}), nil), "effect_outcome_required")
		equal(t, get(t, r.o.s, id).State, AwaitingHuman)
		yes(t, r.resolve(id, signed, happened(done)))
		equal(t, get(t, r.o.s, id).State, Scoped)
	}
}

func TestAnOvertakenSettlementIsNotRecorded(t *testing.T) {
	t.Parallel()
	r := withService(t)
	id := r.crashed()
	about := must(r.o.s.AskResolve(bg, id, happened(true)))(t)
	envelope := r.settlement(id, happened(true), by{})
	// Another process cancels the task after the approval was used and before the store settles.
	r.host.set(false, "operation.check", func() error { _, err := r.o.s.Cancel(bg, id, hostActor, wall()); return err })
	refused(t, r.resolve(id, envelope, happened(true)), "wrong_state")
	r.host.clear()
	refused(t, r.standing(about), "not_recorded")
}

// The old adapter had to guess from the events whose settlement the store had taken. Here the store knows how its own change ended.
func TestASettlementCountsOnlyForWhoMadeIt(t *testing.T) {
	t.Parallel()
	r := withService(t)
	id := r.crashed()
	about := must(r.o.s.AskResolve(bg, id, happened(true)))(t)
	first, second := r.settlement(id, happened(true), by{}), r.settlement(id, happened(true), by{Actor: servicetest.OwnerTwo})
	var other error
	r.host.set(false, "operation.check", func() error { other = r.resolve(id, second, happened(true)); return nil })
	yes(t, r.resolve(id, first, happened(true)))
	r.host.clear()
	refused(t, other, "decision_in_progress")
	yes(t, r.standing(about))
	// The store cannot answer after the approval was used: it is recorded as not done, and a new approval works.
	r = withService(t)
	id = r.crashed()
	about = must(r.o.s.AskResolve(bg, id, happened(true)))(t)
	envelope := r.settlement(id, happened(true), by{})
	r.host.set(false, "operation.check", func() error { return r.o.s.Close() })
	refused(t, r.resolve(id, envelope, happened(true)), "store_is_closed")
	r.host.clear()
	r.o.s = must(Open(bg, r.o.file, r.o.o))(t)
	refused(t, r.standing(about), "not_recorded")
	refused(t, r.resolve(id, envelope, happened(true)), "decision_used")
	yes(t, r.resolve(id, r.settlement(id, happened(true), by{}), happened(true)))
	yes(t, r.standing(about))
}

// restored puts an older copy of the database in place of a newer one.
func (r *real) restored() string {
	r.Helper()
	x := r.seal("a")
	copyFile(r.TB, r.o.file, r.o.file+".bak")
	check(r.TB, r.o.s.Close())
	copyFile(r.TB, r.o.file, r.o.file+".bak")
	r.o.s = must(Open(bg, r.o.file, r.o.o))(r.TB)
	must(r.o.s.Cancel(bg, x.ID, hostActor, wall()))(r.TB)
	check(r.TB, r.o.s.Close())
	copyFile(r.TB, r.o.file+".bak", r.o.file)
	r.o.s = must(Open(bg, r.o.file, r.o.o))(r.TB)
	return x.ID
}

func (r *real) adoption(how by) (Asked, doc) {
	r.Helper()
	a := must(r.o.s.AskAdoption(bg))(r.TB)
	return a, r.w.Approve(realHost.Request(a), how)
}

func TestARestoredStoreIsNotAdoptedTwice(t *testing.T) {
	t.Parallel()
	r := withService(t)
	r.restored()
	about, envelope := r.adoption(by{})
	r.host.set(false, "operation.check", func() error {
		o := r.o.o
		o.Authenticate = asGiven
		other := must(Open(bg, r.o.file, o))(t)
		defer func() { _ = other.Close() }()
		return other.AdoptRestored(bg, with(human(must(other.Rollback(bg))(t), "allow", "evidence"), doc{"expires_at": "2099-01-01T00:00:00Z"}), wall())
	})
	refused(t, r.o.s.AdoptRestored(bg, envelope, wall()), "nothing_was_restored")
	r.host.clear()
	refused(t, r.standing(about), "not_recorded")
	// It failed before anything was adopted: the store still waits.
	r = withService(t)
	r.restored()
	about, envelope = r.adoption(by{})
	r.host.set(false, "operation.check", func() error { return r.o.s.Close() })
	refused(t, r.o.s.AdoptRestored(bg, envelope, wall()), "store_is_closed")
	r.host.clear()
	refused(t, r.standing(about), "not_recorded")
	r.o.s = must(Open(bg, r.o.file, r.o.o))(t)
	if must(r.o.s.Rollback(bg))(t) == nil {
		t.Error("the store does not wait any more")
	}
}

func TestAStoreWithoutTheCheckNeverYieldsASignedReview(t *testing.T) {
	t.Parallel()
	r := withService(t)
	r.o.o.Authenticate = nil
	r.o.restart()
	a := r.seal("a")
	c := must(r.o.s.Candidate(bg, a.ID))(t).Digest
	receipt := realReceipt(a, c)
	d := with(decision(verifier, "patch", c, "allow"), doc{"decided_by": who(toolJudge), "expires_at": "2099-01-01T00:00:00Z"})
	yes(t, r.review(a.ID, "verification", Given{d, receipt}))
	equal(t, must(r.o.s.Reviews(bg, a.ID))(t)[0].Authenticated, false)
	refused(t, r.standing(must(AskReview(a, "verification", c, receipt))(t)), "not_recorded")
	refused(t, r.review(a.ID, "security", r.signed(a, "security", nil, by{})), "invalid_decision")
	equal(t, r.host.count("operation.begin"), 0)
}

func TestARestoredStoreIsAdoptedByASignedDecision(t *testing.T) {
	t.Parallel()
	r := withService(t)
	id := r.restored()
	refused(t, r.o.s.AdoptRestored(bg, human(must(r.o.s.Rollback(bg))(t), "allow", "evidence"), wall()), "envelope_malformed")
	_, unknown := r.adoption(by{Actor: bridge.Actor{ID: "nobody", Role: "human-owner", Kind: "human"}})
	refused(t, r.o.s.AdoptRestored(bg, unknown, wall()), "reviewer_unknown")
	_, e := r.adoption(by{})
	yes(t, r.o.s.AdoptRestored(bg, e, wall()))
	equal(t, get(t, r.o.s, id).State, AwaitingHuman)
	refused(t, r.resolve(id, r.settlement(id, nil, by{}), nil), "review_missing")
}

// ---- whole runs

// steps are a writer and two reviewers who sign for the real service.
func (r *real) steps(w work) Steps {
	judge := func(kind string, by_ bridge.Actor) Reviewer {
		return Reviewer{by_.ID, func(_ context.Context, c Case) (Given, error) {
			if kind == "verification" {
				return r.signed(c.Task, kind, realReceipt(c.Task, c.Digest), by{}), nil
			}
			return r.signed(c.Task, kind, nil, by{}), nil
		}}
	}
	return Steps{Work: w, Verify: judge("verification", servicetest.Verifier), Security: judge("security", servicetest.Security)}
}

func (r *real) run(id string, w work) Run {
	r.Helper()
	x, now := realTask(id), wall()
	must(r.o.s.Propose(bg, x, hostActor, now))(r.TB)
	must(r.o.s.Accept(bg, x.ID, hostActor, now))(r.TB)
	worker := servicetest.RemoteBy(r.worker)
	return Run{Store: r.o.s, Authority: worker, Leases: worker, ID: x.ID, Actor: modelWriter, Worktree: "wt.1", Clock: wall, StepTimeout: time.Minute, Steps: r.steps(w)}
}

func patching(context.Context, *Job) (any, error) { return doc{"patch": 1}, nil }

func TestARunWithTheRealService(t *testing.T) {
	t.Parallel()
	r := withService(t)
	x := r.run("a", patching)
	out := must(RunTask(bg, x))(t)
	equal(t, []string{out.Task.State, reason(out.Task)}, []string{Verified, "reviews_passed"})
	equal(t, r.worker.asked, strings.Fields("status status session.open lease.acquire authorize redeem settle status lease.accept lease.release status status"))
	equal(t, r.host.asked, strings.Fields("operation.begin operation.confirm operation.check operation.finish operation.begin operation.confirm operation.check operation.finish"))
	if open, _ := r.w.Command("status")["open"].([]any); len(open) != 0 {
		t.Error("work is still open at the authority", open)
	}
}

// Several tasks at once.
func TestADispatcherWithTheRealService(t *testing.T) {
	t.Parallel()
	r := withService(t)
	worker := servicetest.RemoteBy(r.w.Process("worker"))
	steps := r.steps(func(ctx context.Context, j *Job) (any, error) {
		return doc{"patch": j.Task.ID}, nil
	})
	d := must(NewDispatcher(Config{
		Store: r.o.s, Authority: worker, Leases: worker, Actor: hostActor, Poll: 10 * time.Millisecond, Retry: 5 * time.Millisecond, StepTimeout: time.Minute,
		Plan: func(x Task) (Plan, error) {
			return Plan{Actor: modelWriter, Worktree: "wt." + x.ID, Steps: steps}, nil
		},
	}))(t)
	t.Cleanup(func() { ctx, stop := context.WithCancel(bg); stop(); _ = d.Stop(ctx) })
	check(t, d.Start(bg))
	const n = 5
	for i := range n {
		check(t, d.Submit(bg, justNow(realTask(fmt.Sprint("d", i)))))
	}
	allIn(t, r.o.s, Verified, n)
	check(t, d.Stop(bg)) // the last answer to the authority follows the change of the store
	if open, _ := r.w.Command("status")["open"].([]any); len(open) != 0 {
		t.Error("work is still open at the authority", open)
	}
}

// justNow gives a task the present time, as a new one has.
func justNow(x Task) Task {
	x.CreatedAt = wire.FormatUTC(wall())
	x.UpdatedAt = x.CreatedAt
	return x
}

func TestTheRealServiceDeniesAnEffectAndAStranger(t *testing.T) {
	t.Parallel()
	r := withService(t)
	x := r.run("a", func(ctx context.Context, j *Job) (any, error) {
		return j.Effect(ctx, "file", nil, func(context.Context) (any, error) {
			t.Error("an effect without an operation in the policy")
			return nil, nil
		})
	})
	fails[Outcome](t, "operation_unknown")(RunTask(bg, x))
	equal(t, get(t, r.o.s, x.ID).State, Scoped)
	x.Actor = as(modelWriter, "nobody")
	time.Sleep(20 * time.Millisecond)
	fails[Outcome](t, "session_signature")(RunTask(bg, x)) // nobody has a key for that name
	x.Actor, x.Purpose = modelWriter, "plan"
	fails[Outcome](t, "purpose_not_allowed")(RunTask(bg, x))
	equal(t, must(r.o.s.Candidate(bg, x.ID))(t) == nil, true)
}

// The writer runs when the authority stops, withdraws it or takes its lease. Its step ends soon, and nothing is sealed.
func TestAStopDuringAStepOfARealRun(t *testing.T) {
	t.Parallel()
	for name, x := range map[string]struct {
		stop func(*servicetest.World)
		code string
	}{
		"halt": {(*servicetest.World).Halt, "halted"}, "announced": {(*servicetest.World).Announce, "halted"}, "revoked": {func(w *servicetest.World) { w.Revoke("actor", modelWriter.ID) }, "actor_revoked"},
		"key revoked": {func(w *servicetest.World) { w.Revoke("signing-key", "key-"+modelWriter.ID) }, "session_key_revoked"},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			r := withService(t)
			run := r.run("a", func(ctx context.Context, _ *Job) (any, error) {
				x.stop(r.w)
				select {
				case <-ctx.Done():
				case <-time.After(20 * time.Second):
					t.Error("the step went on")
				}
				return doc{"patch": 1}, nil
			})
			run.TTL = 1500 * time.Millisecond
			_, err := RunTask(bg, run)
			refused(t, err, x.code)
			equal(t, must(r.o.s.Candidate(bg, run.ID))(t) == nil, true)
		})
	}
}

func TestAnExpiredGrantAndAnExpiredLease(t *testing.T) {
	t.Parallel()
	r := withService(t)
	real := servicetest.RemoteBy(r.worker)
	s := must(real.Open(bg, bridge.Opening{Actor: servicetest.Writer, Purpose: "implement", Task: "task.a", TTLMS: 60000}))(t)
	q := bridge.LeaseRequest{Session: s, Worktree: "wt.1", BaseSHA: strings.Repeat("a", 40), TTLMS: 2000}
	l := must(real.Acquire(bg, q))(t)
	// A program whose clock is behind asks for a grant that is almost over.
	real.Now = func() int64 { return wall() - 29_300 }
	g := must(real.Authorize(bg, bridge.Action{Session: s, Operation: OpWrite, Key: "k", Attempt: 1, Paths: []string{"worktree/src/"}, Lease: &l, Limits: bridge.Limits{Bytes: 1, WallMS: 100}}))(t)
	real.Now = wall
	yes(t, real.Check(bg, g))
	time.Sleep(time.Duration(g.ExpiresAt-wall()+20) * time.Millisecond)
	refused(t, real.Check(bg, g), "grant_expired")
	time.Sleep(time.Duration(l.ExpiresAt-wall()+20) * time.Millisecond)
	refused(t, real.Accept(bg, l), "lease_not_current")
	fails[bridge.WriteLease](t, "lease_not_current")(real.Renew(bg, l, 2000))
	yes(t, real.Settle(bg, g, bridge.Usage{Calls: 1})) // what it used still counts
	// The next writer gets a higher token, and the first one stays out.
	next := must(real.Acquire(bg, q))(t)
	if next.Token <= l.Token {
		t.Error("the token did not grow", l.Token, next.Token)
	}
	refused(t, real.Accept(bg, l), "lease_not_current")
	yes(t, real.Accept(bg, next))
}

// The real service gives the lease, but its answer comes after the worker stopped waiting. The next try must not wait until that lease expires.
func TestALateRealLeaseIsGivenBack(t *testing.T) {
	t.Parallel()
	r := withService(t)
	run := r.run("a", patching)
	gone := make(chan struct{})
	r.worker.set(false, "lease.acquire", func() error { <-gone; return nil })
	ctx, cancel := context.WithCancel(bg)
	r.worker.set(true, "lease.acquire", func() error { time.AfterFunc(time.Second, cancel); return nil })
	if _, err := RunTask(ctx, run); err == nil {
		t.Fatal("it worked")
	}
	equal(t, r.worker.count("lease.release"), 0)
	close(gone)
	eventually(t, "the lease is given back", func() bool { return r.worker.count("lease.release") == 1 })
	r.worker.clear()
	eventually(t, "the next run works", func() bool { _, err := RunTask(bg, run); return err == nil })
	equal(t, get(t, r.o.s, run.ID).State, Verified)
}

// A worker sleeps through its lease, another one takes over, and the first one comes back with its old token.
func TestALateWorkerOfARealRunIsRefused(t *testing.T) {
	t.Parallel()
	r := withService(t)
	real := servicetest.RemoteBy(r.worker)
	run := r.run("a", patching)
	var second bridge.WriteLease
	r.worker.set(true, "lease.accept", func() error {
		s, err := real.Open(bg, bridge.Opening{Actor: servicetest.WriterTwo, Purpose: "implement", Task: "task.b", TTLMS: 60000})
		if err == nil {
			err = errors.New("busy")
			for end := time.Now().Add(10 * time.Second); err != nil && time.Now().Before(end); time.Sleep(20 * time.Millisecond) {
				second, err = servicetest.RemoteBy(r.w.Process("worker")).Acquire(bg, bridge.LeaseRequest{Session: s, Worktree: "wt.1", BaseSHA: strings.Repeat("a", 40), TTLMS: 60000})
			}
		}
		return err
	})
	run.TTL = 2 * time.Second
	fails[Outcome](t, "lease_not_current")(RunTask(bg, run))
	r.worker.clear()
	equal(t, must(r.o.s.Candidate(bg, run.ID))(t) == nil, true)
	yes(t, real.Accept(bg, second))
}

// realChild runs one task in a process and a store of its own. Only the authority is shared.
func realChild(a []string) error {
	p := bridge.Process{Program: a[3], Args: a[4:], Timeout: 20 * time.Second}
	s, err := Open(bg, a[0], Options{Anchor: a[1]})
	if err != nil {
		return err
	}
	defer func() { _ = s.Close() }()
	x, r := realTask(a[2]), servicetest.RemoteBy(p)
	if _, err := s.Propose(bg, x, hostActor, wall()); err != nil {
		return err
	}
	if _, err := s.Accept(bg, x.ID, hostActor, wall()); err != nil {
		return err
	}
	_, err = RunTask(bg, Run{Store: s, Authority: r, Leases: r, ID: x.ID, Actor: Actor(servicetest.WriterTwo), Worktree: "wt.1", Clock: wall, StepTimeout: time.Minute, Steps: reviewedFor(Actor(servicetest.WriterTwo), func(context.Context, *Job) (any, error) {
		fmt.Println("writes")
		return doc{"patch": 1}, nil
	})})
	if err != nil {
		fmt.Println("refused", wire.CodeOf(err))
	} else {
		fmt.Println("done")
	}
	return nil
}

func init() { parts["authority"] = realChild }

func TestTwoProcessesForOneWorktree(t *testing.T) {
	t.Parallel()
	r := withService(t)
	other := func(id string) string {
		service := r.w.Process("worker")
		p := launch(t, "authority", append([]string{t.TempDir() + "/t.sqlite", t.TempDir() + "/anchor.json", id, service.Program}, service.Args...)...)
		out := []string{}
		for l := p.line(); l != ""; l = p.line() {
			out = append(out, l)
		}
		if err := p.wait(); err != nil {
			t.Error(err, out)
		}
		return strings.Join(out, " ")
	}
	during := ""
	run := r.run("a", func(context.Context, *Job) (any, error) { during = other("b"); return doc{"patch": 1}, nil })
	equal(t, must(RunTask(bg, run))(t).Task.State, Verified)
	equal(t, []string{during, other("c")}, []string{"refused lease_not_current", "writes done"})
}

// Many ask for one worktree at the same moment. Exactly one gets it, and each token is new.
func TestARaceForOneRealLease(t *testing.T) {
	t.Parallel()
	r := withService(t)
	real := servicetest.RemoteBy(r.worker)
	seen := map[int64]bool{}
	for round := range 3 {
		var won atomic.Int64
		var wg sync.WaitGroup
		leases := make([]bridge.WriteLease, 6)
		for i := range leases {
			who := []bridge.Actor{servicetest.Writer, servicetest.WriterTwo}[i%2]
			s := must(real.Open(bg, bridge.Opening{Actor: who, Purpose: "implement", Task: "task." + fmt.Sprint(i), TTLMS: 60000}))(t)
			wg.Go(func() {
				l, err := real.Acquire(bg, bridge.LeaseRequest{Session: s, Worktree: "wt.race", BaseSHA: strings.Repeat("a", 40), TTLMS: 60000})
				if err == nil {
					won.Add(1)
					leases[i] = l
				} else if !slices.Contains([]string{"lease_not_current", "store_busy", "authority_busy"}, wire.CodeOf(err)) {
					t.Error(err)
				}
			})
		}
		wg.Wait()
		equal(t, won.Load(), 1)
		for _, l := range leases {
			if l.Token != 0 {
				equal(t, seen[l.Token], false)
				seen[l.Token] = true
				yes(t, real.Release(bg, l))
			}
		}
		_ = round
	}
}

// Nobody hears how an operation ended. The store and the authority still agree in the end, and nothing is done twice.
func TestALostReplyIsReconciled(t *testing.T) {
	t.Parallel()
	r := withService(t)
	a := r.seal("a")
	g := r.verification(a)
	about := must(AskReview(a, "verification", must(r.o.s.Candidate(bg, a.ID))(t).Digest, g.Receipt))(t)
	// The authority recorded the end, and only its answer was lost.
	r.host.set(false, "operation.finish", lose)
	yes(t, r.review(a.ID, "verification", g))
	equal(t, []int{r.host.count("operation.outcome"), r.host.count("operation.begin")}, []int{1, 1})
	r.host.clear()
	yes(t, r.standing(about))

	// The authority never heard it: the process died between the change of the store and the report.
	security := r.signed(a, "security", nil, by{})
	about = must(AskReview(a, "security", must(r.o.s.Candidate(bg, a.ID))(t).Digest, nil))(t)
	r.host.set(true, "operation.finish", lose)
	refused(t, r.review(a.ID, "security", security), "decision_not_settled")
	r.host.clear()
	equal(t, []any{r.stored(a.ID), get(t, r.o.s, a.ID).State}, []any{2, Verified})
	refused(t, r.standing(about), "not_recorded")
	refused(t, r.review(a.ID, "security", security), "already_reviewed")
	yes(t, r.standing(about))
	equal(t, r.host.count("operation.reconcile"), 1)
}

// The answer to begin is lost, so the store changes nothing. After the deadline a new decision works, and the lost one stays used.
func TestALostBeginBlocksOnlyUntilItsDeadline(t *testing.T) {
	t.Parallel()
	r := withService(t, func(p doc) { p["operations"].(doc)["task_review"].(doc)["max_run_ms"] = 1500 })
	a := r.seal("a")
	g := r.verification(a)
	r.host.set(false, "operation.begin", lose)
	refused(t, r.review(a.ID, "verification", g), "peer_failed")
	r.host.clear()
	refused(t, r.review(a.ID, "verification", g), "decision_in_progress")
	time.Sleep(1600 * time.Millisecond)
	refused(t, r.review(a.ID, "verification", g), "decision_used")
	equal(t, r.stored(a.ID), 0)
	yes(t, r.review(a.ID, "verification", r.verification(a)))
	equal(t, r.stored(a.ID), 1)
}

// killing ends the process of the service at a random moment of one command.
type killing struct {
	bridge.Process
	command string
	after   time.Duration
}

func (k *killing) Call(ctx context.Context, command string, input, out any) error {
	if command == k.command && k.after > 0 {
		ctx, cancel := context.WithTimeout(ctx, k.after)
		defer cancel()
		k.after = 0
		return k.Process.Call(ctx, command, input, out)
	}
	return k.Process.Call(ctx, command, input, out)
}

func TestTheServiceIsKilledAtAnyMoment(t *testing.T) {
	t.Parallel()
	for _, command := range []string{"operation.begin", "operation.confirm", "operation.check", "operation.finish"} {
		t.Run(command, func(t *testing.T) {
			t.Parallel()
			r := withService(t, func(p doc) { p["operations"].(doc)["task_review"].(doc)["max_run_ms"] = 1500 })
			k := &killing{Process: r.w.Process("host"), command: command}
			r.host.Caller = k
			for i, ms := range []int{2, 4, 6, 9, 13} {
				a := r.seal(fmt.Sprint("t", i))
				g := r.verification(a)
				k.after = time.Duration(ms) * time.Millisecond
				err := r.review(a.ID, "verification", g)
				if (r.stored(a.ID) == 1) != (err == nil || wire.CodeOf(err) == "decision_not_settled") {
					t.Error("the answer does not say what the store has", err)
				}
				for end := time.Now().Add(15 * time.Second); r.stored(a.ID) == 0 || r.standing(must(AskReview(a, "verification", must(r.o.s.Candidate(bg, a.ID))(t).Digest, g.Receipt))(t)) != nil; {
					if time.Now().After(end) {
						t.Fatal("never settled", err)
					}
					// The same receipt, so this is the same operation under a new signature.
					err = r.review(a.ID, "verification", r.signed(a, "verification", g.Receipt, by{}))
					time.Sleep(50 * time.Millisecond)
				}
				equal(t, r.stored(a.ID), 1)
			}
		})
	}
}

// inParallel runs work b.N times with one and with two callers at the same time, and reports the usual and the slow case. make gives one caller its work.
func inParallel(b *testing.B, make func() func()) {
	for _, callers := range []int{1, 2} {
		b.Run(fmt.Sprint(callers, "x"), func(b *testing.B) {
			var mu sync.Mutex
			var next atomic.Int64
			took := []time.Duration{}
			works := []func(){}
			for range callers {
				works = append(works, make())
			}
			b.ResetTimer()
			var wg sync.WaitGroup
			for _, work := range works {
				wg.Go(func() {
					for next.Add(1) <= int64(b.N) {
						from := time.Now()
						work()
						mu.Lock()
						took = append(took, time.Since(from))
						mu.Unlock()
					}
				})
			}
			wg.Wait()
			slices.Sort(took)
			at := func(q int) float64 { return float64(took[(len(took)-1)*q/100].Microseconds()) / 1000 }
			b.ReportMetric(at(50), "p50-ms")
			b.ReportMetric(at(95), "p95-ms")
		})
	}
}

// Each command is a new process of the service, so this is also the price of its start. A session has 1000 calls, so use a fixed -benchtime.
func BenchmarkRealService(b *testing.B) {
	b.Run("grant", func(b *testing.B) {
		w := servicetest.New(b)
		var trees atomic.Int64
		inParallel(b, func() func() {
			r := w.Remote("worker")
			s := must(r.Open(bg, bridge.Opening{Actor: servicetest.Writer, Purpose: "implement", Task: "task.bench", TTLMS: 3600_000}))(b)
			l := must(r.Acquire(bg, bridge.LeaseRequest{Session: s, Worktree: fmt.Sprint("wt.", trees.Add(1)), BaseSHA: strings.Repeat("a", 40), TTLMS: 900_000}))(b)
			n := 0
			return func() {
				n++
				if _, err := r.Authorize(bg, bridge.Action{Session: s, Operation: "sandbox_execute", Key: fmt.Sprint(n), Attempt: 1, Paths: []string{"worktree/"}, Lease: &l, Limits: bridge.Limits{Bytes: 1, WallMS: 100}}); err != nil {
					b.Error(err)
				}
			}
		})
	})
	b.Run("task", func(b *testing.B) {
		r := withService(b)
		worker := servicetest.RemoteBy(r.w.Process("worker"))
		var n atomic.Int64
		inParallel(b, func() func() {
			return func() {
				x := justNow(realTask(fmt.Sprint("b", n.Add(1))))
				_, err := r.o.s.Admit(bg, []Task{x}, hostActor, wall())
				if err == nil {
					_, err = RunTask(bg, Run{Store: r.o.s, Authority: worker, Leases: worker, ID: x.ID, Actor: modelWriter, Worktree: "wt." + x.ID, Clock: wall, StepTimeout: time.Minute, Steps: r.steps(patching)})
				}
				if err != nil {
					b.Error(err)
				}
			}
		})
	})
}
