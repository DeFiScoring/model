package orchestration

import (
	"context"
	"errors"
	"maps"
	"slices"
	"sync"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Plan says who works on a task, where and how.
type Plan struct {
	Actor    Actor
	Worktree string // only for a write task
	Steps    Steps
}

// Config of a dispatcher. Store, Actor and Plan are required.
type Config struct {
	Store     *Store
	Authority bridge.Authority // nil refuses everything
	Leases    bridge.Leases    // nil refuses everything
	Actor     Actor            // the orchestrator, who adds tasks
	// Plan is asked once for each time that a task waits. It must not block. An error leaves the task in the queue for a while.
	Plan func(Task) (Plan, error)
	// Priority of a task inside its owner. The higher one goes first. Nil gives all the same.
	Priority func(Task) int64
	Clock    func() int64 // milliseconds. Nil is SteadyClock

	Workers  int           // 4: goroutines that run tasks, also counting a step that does not stop
	Window   int64         // 256: tasks that are kept in memory. The others stay in the store
	Patience int64         // 8: how often a task can be passed over. See line
	TTL      time.Duration // one minute
	Wait     time.Duration // 5 seconds: for a worktree that another process has just taken
	Poll     time.Duration // 250 ms: how often to look for changes of other processes
	Retry    time.Duration // 1 second: pause of a task after a failure, doubled each time up to 64 times this
	// Adopt is the silence after which a sealed task counts as left behind, and its missing reviews are done here. It must be longer
	// than a review takes. 0 is twice the step timeout.
	Adopt                         time.Duration
	StepTimeout, AuthorityTimeout time.Duration
	Observe                       func(Transition)
}

type parked struct {
	until time.Time
	times int
}

// Dispatcher takes ready tasks from the store in fair order and runs them in a bounded number of goroutines.
//
// The store is the queue, so nothing is lost in a crash, and several dispatchers can share it. Each start needs the lease of the
// store, so a task that two of them choose runs once. The fair order holds for each dispatcher; between them, the waiting line of a
// worktree decides. The counts of the order are in memory and begin again with a restart.
type Dispatcher struct {
	c    Config
	gate gate
	wake chan struct{}
	stop chan struct{}
	once sync.Once
	life sync.Mutex // protects initialization and observation of the running context
	end  context.CancelCauseFunc
	ctx  context.Context // of the running tasks
	done chan struct{}   // the loop and all running tasks ended
	work sync.WaitGroup

	admitting chan struct{} // one caller at a time waits for room, in order

	mu     sync.Mutex
	busy   int // goroutines, with strays
	jobs   map[string]*job
	parked map[string]parked
	line   *line
}

type job struct {
	need
	cancel context.CancelCauseFunc
}

// NewDispatcher checks a configuration. Start begins the work.
func NewDispatcher(c Config) (*Dispatcher, error) {
	if c.Store == nil || c.Plan == nil || c.Actor.ID == "" {
		return nil, wire.Fail(wire.Usage, "dispatcher_not_configured")
	}
	def := func(v *time.Duration, d time.Duration) {
		if *v == 0 {
			*v = d
		}
	}
	def(&c.TTL, time.Minute)
	def(&c.Wait, 5*time.Second)
	def(&c.Poll, 250*time.Millisecond)
	def(&c.Retry, time.Second)
	def(&c.StepTimeout, 10*time.Minute)
	def(&c.Adopt, 2*c.StepTimeout)
	if c.Workers == 0 {
		c.Workers = 4
	}
	if c.Window == 0 {
		c.Window = 256
	}
	if c.Patience == 0 {
		c.Patience = 8
	}
	if c.Clock == nil {
		c.Clock = SteadyClock(nil)
	}
	if c.Workers < 0 || c.Window < 1 || c.Patience < 1 || min(c.TTL, c.Wait, c.Poll, c.Retry, c.StepTimeout, c.Adopt) < 0 {
		return nil, wire.Fail(wire.Usage, "dispatcher_not_configured")
	}
	return &Dispatcher{
		c: c, gate: newGate(c.Authority, c.Leases, c.Clock, c.AuthorityTimeout), wake: make(chan struct{}, 1), stop: make(chan struct{}), done: make(chan struct{}), admitting: make(chan struct{}, 1),
		jobs: map[string]*job{}, parked: map[string]parked{}, line: newLine(c.Patience, c.Store.limits),
	}, nil
}

func (d *Dispatcher) note(id, name string, from time.Time, err error) {
	(&attempt{Run: Run{ID: id, Clock: d.c.Clock, Observe: d.c.Observe}}).note(name, "", from, err)
}

func (d *Dispatcher) poke() {
	select {
	case d.wake <- struct{}{}:
	default: // it will look anyway
	}
}

// Start takes back what a dead process left, and then runs tasks until Stop or the end of the context. A dispatcher starts once.
// The end of the context stops the running tasks at once.
func (d *Dispatcher) Start(ctx context.Context) error {
	d.life.Lock()
	if d.stopped() {
		d.life.Unlock()
		return wire.Fail(wire.Unavailable, "dispatcher_stopped")
	}
	if d.ctx != nil {
		d.life.Unlock()
		return wire.Fail(wire.Refused, "dispatcher_already_started")
	}
	d.ctx, d.end = context.WithCancelCause(ctx)
	d.life.Unlock()
	from := time.Now()
	back, err := d.c.Store.Sweep(d.ctx, d.c.Clock())
	if err != nil {
		d.once.Do(func() { close(d.stop) })
		d.end(err)
		close(d.done)
		return err
	}
	go d.loop(back, from)
	return nil
}

func (d *Dispatcher) loop(back []string, from time.Time) {
	defer func() {
		d.work.Wait()
		close(d.done)
	}()
	for _, id := range back {
		d.note(id, "recover", from, nil)
	}
	for {
		select {
		case <-d.stop:
			return
		default:
		}
		if err := d.fill(); err != nil && d.ctx.Err() == nil {
			d.note("", "look", time.Now(), err)
		}
		t := time.NewTimer(d.c.Poll)
		select {
		case <-d.stop:
		case <-d.ctx.Done():
			t.Stop()
			return
		case <-d.wake:
		case <-t.C:
		}
		t.Stop()
	}
}

// fill starts as many tasks as there is room for.
func (d *Dispatcher) fill() error {
	s, ctx := d.c.Store, d.ctx
	now := d.c.Clock()
	if _, err := s.Sweep(ctx, now); err != nil {
		return err
	}
	if err := s.expireBlocked(ctx, now); err != nil {
		return err
	}
	if d.room() == 0 {
		return nil
	}
	left, err := s.Unreviewed(ctx, max(0, now-d.c.Adopt.Milliseconds()))
	if err != nil {
		return err
	}
	d.mu.Lock()
	resting := int64(len(d.parked)) // they must not hide the others
	d.mu.Unlock()
	waits, err := s.Backlog(ctx, now, max(1, d.c.Window/4)+resting, d.c.Window+resting)
	if err != nil || len(left)+len(waits) == 0 {
		return err
	}
	held, err := s.Held(ctx)
	if err != nil {
		return err
	}
	if why := d.gate.halted(ctx); why != "" || ctx.Err() != nil {
		return wire.Fail(wire.Refused, max(why, "cancelled")) // nothing starts, and the next look asks again
	}
	d.mu.Lock()
	defer d.mu.Unlock()
	for _, t := range left {
		if d.stopped() {
			return nil
		}
		if e := d.entry(Waiting{Task: t}); e != nil && d.busy < d.c.Workers {
			d.launch(e)
		}
	}
	entries := []*entry{}
	for _, w := range waits {
		if e := d.entry(w); e != nil {
			entries = append(entries, e)
		}
	}
	d.line.refresh(entries)
	in := []need{}
	for _, t := range held {
		if _, own := d.jobs[t.ID]; !own {
			n := need{task: t}
			if t.Lease != nil {
				n.worktree = t.Lease.Worktree
			}
			in = append(in, n)
		}
	}
	for d.busy < d.c.Workers && !d.stopped() {
		now := slices.Clone(in)
		for _, j := range d.jobs {
			now = append(now, j.need)
		}
		e := d.line.next(now)
		if e == nil {
			break
		}
		d.launch(e)
	}
	return nil
}

func (d *Dispatcher) room() int {
	d.mu.Lock()
	defer d.mu.Unlock()
	return d.c.Workers - d.busy
}

// entry plans a task, or gives nil when it runs here or has to rest. The caller holds the lock.
func (d *Dispatcher) entry(w Waiting) *entry {
	id := w.Task.ID
	if d.jobs[id] != nil || time.Now().Before(d.parked[id].until) {
		return nil
	}
	if old := d.line.waits[id]; old != nil && w.Task.UpdatedAt == old.Task.UpdatedAt {
		return old
	}
	from := time.Now()
	var p Plan
	var err error
	if d.line.possible(w.Task) {
		p, err = d.c.Plan(w.Task)
	} else {
		err = wire.Fail(wire.Refused, "budget_above_every_limit")
	}
	if err != nil {
		d.note(id, "plan", from, err)
		d.park(id)
		return nil
	}
	e := &entry{Waiting: w, plan: p}
	if d.c.Priority != nil {
		e.priority = d.c.Priority(w.Task)
	}
	return e
}

func (d *Dispatcher) park(id string) {
	p := d.parked[id]
	p.until = time.Now().Add(d.c.Retry << min(p.times, 6))
	p.times++
	d.parked[id] = p
	if len(d.parked) > 4*int(d.c.Window) { // forget the ones whose pause is over
		maps.DeleteFunc(d.parked, func(_ string, p parked) bool { return time.Now().After(p.until) })
	}
}

// launch runs one task in its own goroutine. The caller holds the lock.
func (d *Dispatcher) launch(e *entry) {
	ctx, cancel := context.WithCancelCause(d.ctx)
	id := e.Task.ID
	d.jobs[id] = &job{need{task: e.Task, worktree: e.plan.Worktree}, cancel}
	d.busy++
	d.work.Go(func() {
		defer cancel(nil)
		from := time.Now()
		a := newAttempt(Run{
			Store: d.c.Store, Authority: d.c.Authority, Leases: d.c.Leases, ID: id, Actor: e.plan.Actor, Worktree: e.plan.Worktree, Steps: e.plan.Steps, Clock: d.c.Clock,
			TTL: d.c.TTL, Wait: d.c.Wait, StepTimeout: d.c.StepTimeout, AuthorityTimeout: d.c.AuthorityTimeout, Observe: d.c.Observe,
		})
		_, err := a.run(ctx, e.Task.Mode)
		a.note("run", "", from, err)
		a.waitForCleanup() // a late step keeps its slot, profile, tokens and scope reserved here
		d.mu.Lock()
		delete(d.jobs, id)
		if err != nil {
			d.park(id)
		} else {
			delete(d.parked, id)
		}
		d.busy--
		d.mu.Unlock()
		d.poke()
	})
}

func (d *Dispatcher) stopped() bool {
	select {
	case <-d.stop:
		return true
	default:
		return false
	}
}

// TrySubmit adds tasks, all or none. It refuses with backlog_is_full when too many wait.
func (d *Dispatcher) TrySubmit(ctx context.Context, tasks ...Task) error {
	if d.stopped() {
		return wire.Fail(wire.Unavailable, "dispatcher_stopped")
	}
	from := time.Now()
	_, err := d.c.Store.Admit(ctx, tasks, d.c.Actor, d.c.Clock())
	if err == nil {
		for _, t := range tasks {
			d.note(t.ID, "admit", from, nil)
		}
		d.poke()
	}
	return err
}

// Submit adds tasks, all or none, and waits for room until the context ends. Callers that wait are served in order.
func (d *Dispatcher) Submit(ctx context.Context, tasks ...Task) error {
	select {
	case d.admitting <- struct{}{}:
	case <-ctx.Done():
		return stopCause(ctx)
	}
	defer func() { <-d.admitting }()
	for {
		changed := d.c.Store.Changed()
		err := d.TrySubmit(ctx, tasks...)
		if wire.CodeOf(err) != "backlog_is_full" || int64(len(tasks)) > d.c.Store.limits.MaxBacklog {
			return err
		}
		if !nap(ctx, d.c.Poll, changed) {
			return stopCause(ctx)
		}
	}
}

// Cancel ends a task and its subtasks. Their workers here stop at once, and those of other processes at their next question to the store.
func (d *Dispatcher) Cancel(ctx context.Context, id string, actor Actor) (Task, error) {
	from := time.Now()
	t, err := d.c.Store.Cancel(ctx, id, actor, d.c.Clock())
	d.note(id, "cancel", from, err)
	if err != nil {
		return t, err
	}
	d.mu.Lock()
	defer d.mu.Unlock()
	for k, j := range d.jobs {
		if k == id || j.task.Parent != nil && *j.task.Parent == id {
			j.cancel(wire.Fail(wire.Refused, "task_cancelled"))
		}
	}
	d.poke()
	return t, nil
}

// CancelAll ends every unfinished task of the store. It goes on after a failure and returns all of them.
func (d *Dispatcher) CancelAll(ctx context.Context, actor Actor) error {
	tasks, err := d.c.Store.List(ctx)
	if err != nil {
		return err
	}
	var all []error
	for _, t := range tasks {
		if !t.Ended() {
			_, err := d.Cancel(ctx, t.ID, actor)
			all = append(all, err)
		}
	}
	return errors.Join(all...)
}

// Resolve gives the decision of a person to the store, which has the authority use it up. See Store.Resolve.
func (d *Dispatcher) Resolve(ctx context.Context, id string, envelope any, effects map[string]any) (t Task, err error) {
	from := time.Now()
	defer func() { d.note(id, "resolve", from, err) }()
	if why := d.gate.halted(ctx); why != "" {
		return Task{}, wire.Fail(wire.Refused, why)
	}
	t, err = d.c.Store.Resolve(ctx, id, envelope, effects, d.c.Clock())
	d.poke()
	return t, err
}

// Stop takes no new task and waits for the running ones. When the context ends, it stops them too and waits up to five seconds
// until they gave their leases back. A step that ignores that is an error: its lease ends by itself after this process.
func (d *Dispatcher) Stop(ctx context.Context) error {
	d.once.Do(func() { close(d.stop) })
	d.life.Lock()
	end := d.end
	d.life.Unlock()
	if end == nil {
		return nil
	}
	select {
	case <-d.done:
		end(nil)
		return nil
	case <-ctx.Done():
	}
	end(wire.Fail(wire.Unavailable, "dispatcher_stopped"))
	select {
	case <-d.done:
		return nil
	case <-time.After(5 * time.Second):
		return wire.Fail(wire.Unavailable, "steps_still_running")
	}
}
