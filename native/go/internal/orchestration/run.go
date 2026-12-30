package orchestration

import (
	"context"
	"errors"
	"log/slog"
	"maps"
	"slices"
	"strconv"
	"sync"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// View is what a tool sees: its own copies.
type View struct {
	Task  Task             `json:"task"`
	Facts []map[string]any `json:"facts"`
}

// Found is what a tool found out. Resolved is a candidate, or nil.
type Found struct {
	Resolved any
	Facts    map[string]any
}

// Tool is a deterministic step that is tried before the specialist.
type Tool struct {
	ID  string
	Run func(ctx context.Context, view View) (Found, error)
}

// Case is what a reviewer sees: its own copies, and nothing about the other reviewer.
type Case struct {
	Task   Task
	Body   any
	Digest string
	Facts  []any
}

// Reviewer judges a sealed candidate. ID is the actor that decides.
type Reviewer struct {
	ID     string
	Review func(ctx context.Context, c Case) (Given, error)
}

// Steps are the parts of a run that the caller supplies.
type Steps struct {
	Tools    []Tool
	Work     func(ctx context.Context, job *Job) (candidate any, err error) // called only when the tools did not resolve the task
	Verify   Reviewer
	Security Reviewer // only for a write task
}

// Transition is one record of what happened to a task. It holds no input and no text of an error.
type Transition struct {
	At         string `json:"at"`
	Task       string `json:"task"`
	Trace      string `json:"trace"` // the same for all steps of one run
	Attempt    int64  `json:"attempt"`
	Token      int64  `json:"token"`
	Step       string `json:"step"`
	Key        string `json:"key,omitzero"` // of an effect
	Outcome    string `json:"outcome"`      // ok, refused or failed
	Code       string `json:"code,omitzero"`
	DurationMS int64  `json:"duration_ms"`
}

// LogTransitions writes each record as one structured line.
func LogTransitions(l *slog.Logger) func(Transition) {
	return func(t Transition) {
		level := slog.LevelInfo
		if t.Outcome != "ok" {
			level = slog.LevelWarn
		}
		l.LogAttrs(context.Background(), level, "task", slog.String("at", t.At), slog.String("task", t.Task), slog.String("trace", t.Trace), slog.Int64("attempt", t.Attempt), slog.Int64("token", t.Token),
			slog.String("step", t.Step), slog.String("key", t.Key), slog.String("outcome", t.Outcome), slog.String("code", t.Code), slog.Int64("duration_ms", t.DurationMS))
	}
}

// Run describes one run of one task.
type Run struct {
	Store     *Store
	Authority bridge.Authority // nil refuses everything
	Leases    bridge.Leases    // nil refuses everything. The write lease of the authority is the only truth about who may write
	ID        string
	Actor     Actor  // who works
	Worktree  string // only for a write task
	Purpose   string // why the actor works, in the words of the policy. "" is PurposeWork
	Steps     Steps
	Clock     func() int64  // milliseconds
	TTL       time.Duration // of both leases, renewed after each third. 0 is one minute
	Wait      time.Duration // for a busy worktree, in order. 0 refuses at once
	// Limits for one step and for one answer of the authority. 0 is ten minutes and ten seconds.
	StepTimeout, AuthorityTimeout time.Duration
	Observe                       func(Transition) // several goroutines can call it
}

// Outcome is the end of a run. The task can still wait for a person.
type Outcome struct {
	Task             Task
	SpecialistCalled bool
	Facts            []any
}

type attempt struct {
	Run
	gate         gate
	number       int64
	token        int64
	epoch        int64
	trace        string
	strays       sync.WaitGroup // steps that did not return when they had to stop
	leaseCleanup chan struct{}  // a lost lease is returned after any late step exits

	mu      sync.Mutex
	session bridge.Session
	right   bridge.WriteLease       // of the authority
	grants  map[string]bridge.Grant // of the steps that run now
}

func (a *attempt) writeLease() bridge.WriteLease {
	a.mu.Lock()
	defer a.mu.Unlock()
	return a.right
}

func (a *attempt) setWriteLease(l bridge.WriteLease) {
	a.mu.Lock()
	defer a.mu.Unlock()
	a.right = l
}

func (a *attempt) waitForCleanup() {
	a.strays.Wait()
	if a.leaseCleanup != nil {
		<-a.leaseCleanup
	}
}

// RunTask runs one write task: deterministic tools, one writer and two separate reviewers. It decides order, identity and what
// each step may see. The actor opens a session with the authority before the lease in the store, and takes the write lease of the
// authority with it. Each step of the writer and each effect needs its own grant. The last question to the authority comes before the
// candidate or the result of an effect is taken over.
//
// Both leases are renewed in the background, and the grants of the running steps are checked with them. When one is lost, the context
// of the writer ends and nothing of it is taken over.
// A step that ignores the end of its context keeps the leases as long as it runs, so nobody else gets the worktree in the meantime.
func RunTask(ctx context.Context, r Run) (Outcome, error) { return newAttempt(r).run(ctx, Write) }

// RunReadTask runs one read-only task: the same steps without a worktree, and one reviewer.
func RunReadTask(ctx context.Context, r Run) (Outcome, error) {
	return newAttempt(r).run(ctx, ReadOnly)
}

func newAttempt(r Run) *attempt {
	if r.TTL == 0 {
		r.TTL = time.Minute
	}
	if r.StepTimeout == 0 {
		r.StepTimeout = 10 * time.Minute
	}
	if r.Purpose == "" {
		r.Purpose = PurposeWork
	}
	return &attempt{Run: r, trace: newID(), grants: map[string]bridge.Grant{}, gate: newGate(r.Authority, r.Leases, r.Clock, r.AuthorityTimeout)}
}

// note records one transition.
func (a *attempt) note(name, key string, from time.Time, err error) {
	if a.Observe == nil {
		return
	}
	t := Transition{At: wire.FormatUTC(a.Clock()), Task: a.ID, Trace: a.trace, Attempt: a.number, Token: a.token, Step: name, Key: key, Outcome: "ok", DurationMS: time.Since(from).Milliseconds()}
	if err != nil {
		t.Outcome, t.Code = "failed", wire.CodeOf(err)
		if bridge.IsRefusal(err) {
			t.Outcome = "refused"
		}
	}
	a.Observe(t)
}

func (a *attempt) noted(name string, fn func() error) error {
	from := time.Now()
	err := fn()
	a.note(name, "", from, err)
	return err
}

// proceed refuses when the caller stopped the run or the authority stopped all work.
func (a *attempt) proceed(ctx context.Context) error {
	why := a.gate.halted(ctx)
	if ctx.Err() != nil {
		return stopCause(ctx)
	}
	if why != "" {
		return wire.Fail(wire.Refused, why)
	}
	return nil
}

func (a *attempt) separate(mode string) error {
	reviewers, names := []Reviewer{a.Steps.Verify}, []string{a.Actor.ID, a.Steps.Verify.ID}
	if mode == Write {
		reviewers, names = append(reviewers, a.Steps.Security), append(names, a.Steps.Security.ID)
	}
	for i, x := range reviewers {
		if x.Review == nil || x.ID == "" {
			return wire.Fail(wire.Unavailable, "reviewer_missing", []string{"verify", "security"}[i])
		}
	}
	for i, x := range names {
		if slices.ContainsFunc(names[:i], func(y string) bool { return same(x, y) }) {
			return wire.Fail(wire.Refused, "reviewers_must_be_separate")
		}
	}
	return nil
}

func (a *attempt) run(ctx context.Context, mode string) (Outcome, error) {
	if err := a.separate(mode); err != nil {
		return Outcome{}, err
	}
	// After a crash the task still belongs to the worker that died. When its lease is over it goes back to the queue here.
	if _, err := a.Store.Sweep(ctx, a.Clock()); err != nil {
		return Outcome{}, err
	}
	st, err := a.Store.Status(ctx, a.ID)
	if err != nil {
		return Outcome{}, err
	}
	if st.Task.Mode != mode {
		return Outcome{}, wire.Fail(wire.Usage, map[string]string{Write: "write_task_required", ReadOnly: "read_task_required"}[mode])
	}
	a.number, a.epoch = st.Attempts, st.Epoch
	if l := st.Task.Lease; l != nil {
		a.token = l.FencingToken
	}
	if st.Task.State == Scoped {
		if err := a.work(ctx, st); err != nil {
			return Outcome{}, err
		}
	}
	return a.review(ctx, mode)
}

// work takes the task from the queue to a sealed candidate.
func (a *attempt) work(ctx context.Context, st Status) error {
	if err := a.proceed(ctx); err != nil {
		return err
	}
	a.number = st.Attempts + 1
	from := time.Now() // before the lease begins, so the local end of the lease is never later than the stored one
	if st.Task.Mode == Write {
		var err error
		if from, err = a.lease(ctx); err != nil {
			return err
		}
	}
	if err := a.noted("start", func() error {
		_, err := a.Store.Start(always, a.ID, a.Actor, a.token, a.Clock())
		return err
	}); err != nil {
		return err
	}
	held, lose := context.WithCancelCause(always)
	defer lose(nil)
	stopBeat := func() {}
	err := a.acquireRight(ctx, st, from)
	if err == nil {
		stopBeat = a.beat(held, lose, from)
		err = a.produce(ctx, held, st.Task, stopBeat)
	}
	stopBeat()
	lost := held.Err() != nil
	if lost {
		err = stopCause(held)
	}
	if l := a.writeLease(); l.Token != 0 {
		release := func() { _ = a.noted("release_right", func() error { return a.gate.release(always, l) }) }
		if lost {
			// The store or authority may already have revoked its lease. The authority only releases the exact old token.
			// A step can still be unwinding, so wait in the background without admitting more work into its reservation.
			a.leaseCleanup = make(chan struct{})
			go func() {
				defer close(a.leaseCleanup)
				a.strays.Wait()
				release()
			}()
		} else {
			release()
		}
	}
	// A failed attempt gives the lease back. After a loss there is nothing to give back in most cases. When the authority took the
	// right away while the store still counts the lease, that one ends by itself, because the step can still run.
	if err != nil && !lost {
		_ = a.noted("release", func() error {
			_, gone := a.Store.Release(always, a.ID, a.Actor, a.token, a.Clock())
			return gone
		})
	}
	return err
}

// lease gets the worktree in the store, for an actor that has a session. It returns a time before the lease began. The store only keeps
// the order here: acquireRight asks the authority who may write.
func (a *attempt) lease(ctx context.Context) (from time.Time, err error) {
	permit := func(ctx context.Context) error {
		if a.session.Token == "" {
			// It has to last for the wait, for each step and for the last questions.
			steps := time.Duration(len(a.Steps.Tools)+1) * a.StepTimeout
			o := bridge.Opening{Actor: bridge.Actor(a.Actor), Purpose: a.Purpose, Task: a.ID, TTLMS: (a.Wait + steps + 2*a.TTL).Milliseconds()}
			if err := a.noted("open_session", func() (err error) { a.session, err = a.gate.open(ctx, o); return err }); err != nil {
				return err
			}
		}
		from = time.Now()
		return nil
	}
	want := Want{Worktree: a.Worktree, Actor: a.Actor, TTLMS: a.TTL.Milliseconds()}
	err = a.noted("lease", func() error {
		var l Lease
		var err error
		if a.Wait > 0 {
			l, err = LeaseWhenFree(ctx, a.Store, a.ID, want, Line{Clock: a.Clock, Wait: a.Wait, Stopped: a.gate.halted, Before: permit})
		} else if err = permit(ctx); err == nil {
			l, err = a.Store.Lease(ctx, a.ID, want, a.Clock())
		}
		a.token = l.FencingToken
		return err
	})
	return from, err
}

// acquireRight takes the write lease of the authority. A canceled task can still be returning its authority lease
// after its store lease ends. Wait for that contention inside this attempt, bounded by the wait and store lease.
func (a *attempt) acquireRight(ctx context.Context, st Status, from time.Time) error {
	if st.Task.Mode != Write {
		return nil
	}
	return a.noted("acquire_right", func() error {
		want := bridge.LeaseRequest{Session: a.session, Worktree: a.Worktree, BaseSHA: st.Task.Target.BaseSHA, TTLMS: a.TTL.Milliseconds()}
		deadline := time.Now().Add(a.Wait)
		if expires := from.Add(a.TTL); expires.Before(deadline) {
			deadline = expires
		}
		l, err := a.gate.acquire(ctx, want)
		for looks := int64(0); a.Wait > 0 && time.Now().Before(deadline); looks++ {
			if code := wire.CodeOf(err); code != "lease_not_current" && code != "worktree_has_a_writer" {
				break
			}
			until, cancel := context.WithDeadline(ctx, deadline)
			if !nap(until, pause(0, looks), nil) {
				cancel()
				break
			}
			if err = a.Store.Covers(until, a.ID, a.Worktree, a.Actor.ID, a.token, a.Clock()); err == nil {
				l, err = a.gate.acquire(until, want)
			} else {
				cancel()
				break
			}
			cancel()
		}
		a.setWriteLease(l)
		return err
	})
}

// allowed gets a grant for one step and returns how to end its use. While the step runs, each heartbeat checks the grant.
func (a *attempt) allowed(ctx context.Context, operation, name, key string, paths []string, input any, task Task) (done func(), err error) {
	sum, err := digest(map[string]any{"input": input, "key": key, "task": a.ID, "token": a.token, "worktree": a.Worktree})
	if err != nil {
		return nil, err
	}
	action := bridge.Action{
		Session: a.session, Operation: operation, Subject: a.ID, Key: key, Attempt: int(a.number), InputDigest: sum, Revision: task.Target.BaseSHA, Epoch: a.epoch, Paths: paths,
		Limits: bridge.Limits{Bytes: stepBytes, Files: task.Budget.MaxFiles, Lines: task.Budget.MaxChangedLines, WallMS: a.StepTimeout.Milliseconds()},
	}
	if l := a.writeLease(); l.Token != 0 {
		action.Lease = &l
	}
	var grant bridge.Grant
	if err := a.noted("authorize_"+name, func() (err error) { grant, err = a.gate.allow(ctx, action); return err }); err != nil {
		return nil, err
	}
	from := time.Now()
	a.mu.Lock()
	a.grants[grant.ID] = grant
	a.mu.Unlock()
	return func() {
		a.mu.Lock()
		delete(a.grants, grant.ID)
		a.mu.Unlock()
		// Without this report the authority charges the whole limit, so a failure here is no reason to stop.
		_ = a.noted("settle_"+name, func() error {
			return a.gate.settle(context.WithoutCancel(ctx), grant, bridge.Usage{Calls: 1, Bytes: stepBytes, WallMS: time.Since(from).Milliseconds()})
		})
	}, nil
}

// running checks the grants of the steps that run now.
func (a *attempt) running(ctx context.Context) error {
	a.mu.Lock()
	all := slices.Collect(maps.Values(a.grants))
	a.mu.Unlock()
	for _, g := range all {
		if err := a.gate.check(ctx, g); err != nil {
			a.mu.Lock()
			_, still := a.grants[g.ID]
			a.mu.Unlock()
			if still { // otherwise its step ended meanwhile
				return err
			}
		}
	}
	return nil
}

// workspace is the name of the leased worktree in the paths of the policy.
const workspace = "worktree/"

// writeStep runs a step of the writer. In a write task it needs a grant for the paths that the task may change.
func writeStep[T any](ctx, held context.Context, a *attempt, name, key string, task Task, input any, fn func(context.Context) (T, error)) (T, error) {
	if task.Mode != Write {
		return step(ctx, held, a, name, fn)
	}
	var none T
	paths := make([]string, len(task.Scope.Write))
	for i, p := range task.Scope.Write {
		paths[i] = workspace + p
	}
	done, err := a.allowed(ctx, OpWrite, name, key, paths, input, task)
	if err != nil {
		return none, err
	}
	defer done()
	if held.Err() != nil {
		return none, stopCause(held)
	}
	return step(ctx, held, a, name, fn)
}

// left is the end in real time of a lease that began not before from.
func (a *attempt) left(from time.Time) time.Time {
	end := from.Add(a.TTL)
	if l := a.writeLease(); l.Token != 0 {
		if other := time.Now().Add(time.Duration(l.ExpiresAt-a.Clock()) * time.Millisecond); other.Before(end) {
			end = other
		}
	}
	return end
}

// beat renews both leases in the background until the returned function is called. When one is lost it ends the held context.
// It uses real time for its own deadline, so a clock that stands still or goes back cannot keep a worker alive.
func (a *attempt) beat(held context.Context, lose context.CancelCauseFunc, from time.Time) (stop func()) {
	ctx, cancel := context.WithCancel(held)
	done := make(chan struct{})
	ttl := a.TTL.Milliseconds()
	go func() {
		defer close(done)
		end, next := a.left(from), a.TTL/3
		for {
			if !nap(ctx, min(next, time.Until(end)), nil) {
				return
			}
			asked := time.Now()
			limited, free := context.WithDeadline(ctx, end)
			_, err := a.Store.Renew(limited, a.ID, a.Actor, a.token, ttl, a.Clock())
			var typed *wire.Error
			again := err != nil && (!errors.As(err, &typed) || typed.Kind == wire.Unavailable || typed.Code == "clock_moved_back")
			if l := a.writeLease(); err == nil && l.Token != 0 {
				// Only the authority can say that the right goes on. Any other answer, and none, ends the work at once.
				if l, err = a.gate.renew(limited, l, ttl); err == nil {
					a.setWriteLease(l)
					err = a.running(limited)
				}
			}
			free()
			switch {
			case ctx.Err() != nil:
				return
			case err == nil:
				end, next = a.left(asked), a.TTL/3
				continue
			case again && time.Now().Before(end):
				next = a.TTL / 24 // the store can still answer before the end of the lease
				continue
			case again:
				err = wire.Fail(wire.Drift, "lease_lost")
			}
			a.note("renew", "", asked, err)
			lose(err)
			return
		}
	}()
	return func() { cancel(); <-done }
}

// step runs one part of the caller with a time limit. When it has to stop, it waits until the part returns or the lease is lost.
func step[T any](ctx, held context.Context, a *attempt, name string, fn func(context.Context) (T, error)) (T, error) {
	var none T
	from := time.Now()
	ctx, cancel := context.WithTimeoutCause(ctx, a.StepTimeout, wire.Fail(wire.Unavailable, "step_timeout"))
	defer cancel()
	ctx, end := context.WithCancelCause(ctx)
	defer end(nil)
	defer context.AfterFunc(held, func() { end(stopCause(held)) })()
	got := make(chan answered[T], 1)
	a.strays.Go(func() {
		defer func() {
			if recover() != nil { // its text can hold input
				got <- answered[T]{none, wire.Fail(wire.Internal, "step_panicked")}
			}
		}()
		v, err := fn(ctx)
		got <- answered[T]{v, err}
	})
	var x answered[T]
	select {
	case x = <-got:
	case <-ctx.Done():
		select {
		case <-got:
		case <-held.Done():
		}
	}
	if ctx.Err() != nil { // a late answer does not count
		x = answered[T]{none, stopCause(ctx)}
	}
	a.note(name, "", from, x.err)
	return x.v, x.err
}

// taken asks the authority the last question before output is taken over.
func (a *attempt) taken(ctx context.Context) error {
	l := a.writeLease()
	if l.Token == 0 {
		return nil // a read-only task
	}
	return a.noted("accept", func() error { return a.gate.accept(ctx, l) })
}

func (a *attempt) produce(ctx, held context.Context, task Task, stopBeat func()) error {
	facts := []map[string]any{}
	var candidate any
	for i, tool := range a.Steps.Tools {
		view, err := copied(View{task, facts})
		if err != nil {
			return err
		}
		found, err := writeStep(ctx, held, a, "tool", "tool."+strconv.Itoa(i+1), task, view, func(ctx context.Context) (Found, error) { return tool.Run(ctx, view) })
		if err != nil {
			return err
		}
		fact := map[string]any{"tool": tool.ID}
		maps.Copy(fact, found.Facts)
		if fact, err = copied(fact); err != nil {
			return err
		}
		facts = append(facts, fact)
		if candidate = found.Resolved; candidate != nil {
			break
		}
	}
	called := candidate == nil
	if called {
		if a.Steps.Work == nil {
			return wire.Fail(wire.Abstained, "no_specialist")
		}
		view, err := copied(View{task, facts})
		if err != nil {
			return err
		}
		job := &Job{Task: view.Task, Facts: view.Facts, Token: a.token, a: a, held: held}
		candidate, err = writeStep(ctx, held, a, "work", "work", task, view, func(ctx context.Context) (any, error) { return a.Steps.Work(ctx, job) })
		if err != nil {
			return err
		}
		if candidate == nil {
			return wire.Fail(wire.Abstained, "no_candidate")
		}
	}
	if err := a.proceed(ctx); err != nil {
		return err
	}
	stopBeat() // no renewal beside the last question
	if held.Err() != nil {
		return stopCause(held)
	}
	if err := a.taken(ctx); err != nil {
		return err
	}
	return a.noted("seal", func() error {
		_, err := a.Store.Submit(always, a.ID, a.Actor, a.token, candidate, map[string]any{"facts": facts, "specialist_called": called}, a.Clock())
		return err
	})
}

func (a *attempt) review(ctx context.Context, mode string) (Outcome, error) {
	t, err := a.Store.Get(ctx, a.ID)
	if err != nil {
		return Outcome{}, err
	}
	reviews, err := a.Store.Reviews(ctx, a.ID)
	if err != nil {
		return Outcome{}, err
	}
	steps := map[string]Reviewer{"verification": a.Steps.Verify, "security": a.Steps.Security}
	out := Outcome{}
	for _, kind := range append(required(Task{Mode: mode}), "") { // the last turn only reads what the outcome needs
		// Each reviewer gets its own copy and no result of the other reviewer.
		own, err := a.Store.Candidate(ctx, a.ID)
		if err != nil {
			return Outcome{}, err
		}
		if own == nil {
			return Outcome{}, wire.Fail(wire.Refused, "wrong_state", t.State)
		}
		made, _ := own.Context.(map[string]any)
		facts, _ := made["facts"].([]any)
		if kind == "" {
			out.Task, out.Facts = t, facts
			out.SpecialistCalled, _ = made["specialist_called"].(bool)
			break
		}
		if slices.ContainsFunc(reviews, func(x Review) bool { return x.Kind == kind }) || t.State != Running {
			continue
		}
		if err := a.proceed(ctx); err != nil {
			return Outcome{}, err
		}
		view, err := copied(t)
		if err != nil {
			return Outcome{}, err
		}
		given, err := step(ctx, always, a, kind, func(ctx context.Context) (Given, error) {
			return steps[kind].Review(ctx, Case{view, own.Body, own.Digest, facts})
		})
		if err != nil {
			return Outcome{}, err
		}
		if err := a.noted("record_"+kind, func() (err error) {
			t, err = a.Store.Review(always, a.ID, kind, given, a.Clock())
			return err
		}); err != nil {
			return Outcome{}, err
		}
	}
	return out, nil
}

// copied is a deep copy through the canonical form. A step can change its copy and nothing else.
func copied[T any](v T) (out T, err error) {
	if recode(v, &out) != nil {
		return out, wire.Fail(wire.Usage, "value_not_canonical")
	}
	return out, nil
}

// Job is what the worker of one attempt may use. It stops to work when the attempt ends.
type Job struct {
	Task  Task
	Facts []map[string]any
	Token int64 // fencing token of the store, or 0 for a read-only task
	a     *attempt
	held  context.Context
}

// WriteLease is the current write lease of the authority, for a call of the isolated runner.
func (j *Job) WriteLease() bridge.WriteLease { return j.a.writeLease() }

// Session is the one of the attempt, for a call of the isolated runner, which asks the authority itself. Whoever has its token can act in it.
func (j *Job) Session() bridge.Session { return j.a.session }

// Worktree is the one that this attempt may write in, or "" for a read-only task.
func (j *Job) Worktree() string { return j.a.Worktree }

// Holder is the actor that has the lease.
func (j *Job) Holder() string { return j.a.Actor.ID }

// Covered refuses unless both leases of the worktree are current: the one of the authority, and the one in the store.
func (j *Job) Covered(ctx context.Context) error {
	if err := j.live(ctx); err != nil {
		return err
	}
	if err := j.a.gate.current(j.WriteLease(), j.Worktree(), 0); err != nil {
		return err
	}
	return j.a.Store.Covers(ctx, j.a.ID, j.Worktree(), j.a.Actor.ID, j.Token, j.a.Clock())
}

// Accept asks the authority whether output of this worktree may still be taken over. It must be the last question before that.
func (j *Job) Accept(ctx context.Context) error {
	if err := j.Covered(ctx); err != nil {
		return err
	}
	return j.a.taken(ctx)
}

func (j *Job) live(ctx context.Context) error {
	if j.held.Err() != nil {
		return stopCause(j.held)
	}
	if ctx.Err() != nil {
		return stopCause(ctx)
	}
	return nil
}

// Checkpoint saves the next step. After a crash the next worker finds it in Task.Checkpoint.
func (j *Job) Checkpoint(ctx context.Context, step int64, stateDigest string) error {
	if err := j.live(ctx); err != nil {
		return err
	}
	return j.a.noted("checkpoint", func() error {
		_, err := j.a.Store.Checkpoint(always, j.a.ID, j.a.Actor, j.Token, step, stateDigest, j.a.Clock())
		return err
	})
}

// Effect does a write at most once, also across restarts, and only with a grant of the authority. The context of act ends when a
// lease is lost. When act fails, or the authority does not accept its result, nobody knows enough: the write stays open, the task
// cannot be sealed, and the next attempt stops for a person who says what happened. It is never repeated blindly.
func (j *Job) Effect(ctx context.Context, key string, input any, act func(context.Context) (any, error)) (result any, err error) {
	from, a, shown := time.Now(), j.a, ""
	defer func() { a.note("effect", shown, from, err) }()
	if err := effectKey(key); err != nil {
		return nil, err
	}
	shown = key
	sum, err := digest(input)
	if err != nil {
		return nil, err
	}
	known, err := a.Store.EffectKnown(ctx, a.ID, key)
	if err != nil {
		return nil, err
	}
	if !known { // a known one never runs again, so it needs no grant
		done, err := a.allowed(ctx, OpEffect, "effect", key, nil, sum, j.Task)
		if err != nil {
			return nil, err
		}
		defer done()
	}
	if err := j.live(ctx); err != nil {
		return nil, err
	}
	begun, err := a.Store.BeginEffect(always, a.ID, a.Actor, j.Token, key, input, a.Clock())
	if err != nil {
		return nil, err
	}
	if !begun.Run {
		return begun.Result, nil
	}
	a.Store.at("effect_announced")
	if known { // it was there before a grant was asked for, and is gone now
		return nil, wire.Fail(wire.Drift, "lease_lost")
	}
	if err := j.live(ctx); err != nil {
		return nil, err
	}
	ctx, end := context.WithCancelCause(ctx)
	defer end(nil)
	defer context.AfterFunc(j.held, func() { end(stopCause(j.held)) })()
	if result, err = act(ctx); err != nil {
		return nil, err
	}
	a.Store.at("effect_done")
	if err := a.taken(context.WithoutCancel(ctx)); err != nil {
		return nil, err
	}
	if err := a.Store.CompleteEffect(always, a.ID, a.Actor, j.Token, key, result, a.Clock()); err != nil {
		return nil, err
	}
	return result, nil
}
