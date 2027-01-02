package orchestration

import (
	"context"
	"errors"
	"fmt"
	"maps"
	"math/rand/v2"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/orchestration/authoritytest"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// arena watches who writes where.
type arena struct {
	t     testing.TB
	mu    sync.Mutex
	in    map[string]Task // worktree → its writer
	now   int
	most  int
	order []string
}

func newArena(t testing.TB) *arena { return &arena{t: t, in: map[string]Task{}} }

func (a *arena) enter(j *Job) (leave func()) {
	a.mu.Lock()
	defer a.mu.Unlock()
	w := j.WriteLease().Worktree
	for other, x := range a.in {
		if other == w || sameScope(x, j.Task) {
			a.t.Errorf("%s and %s write at once", x.ID, j.Task.ID)
		}
	}
	a.in[w] = j.Task
	a.now++
	a.most = max(a.most, a.now)
	a.order = append(a.order, j.Task.ID)
	return func() { a.mu.Lock(); defer a.mu.Unlock(); a.now--; delete(a.in, w) }
}

func (a *arena) started() []string { a.mu.Lock(); defer a.mu.Unlock(); return slices.Clone(a.order) }

// goes is a work step that stays for some time.
func (a *arena) goes(d time.Duration) work {
	return func(ctx context.Context, j *Job) (any, error) {
		defer a.enter(j)()
		if !nap(ctx, d, nil) {
			return nil, stopCause(ctx)
		}
		return doc{"patch": j.Task.ID}, nil
	}
}

func here() func(*Task) { // a task of the real clock
	return func(x *Task) { x.CreatedAt, x.UpdatedAt = wire.FormatUTC(wall()), wire.FormatUTC(wall()) }
}

func fresh(id string, change ...func(*Task)) Task {
	return task(id, append([]func(*Task){here()}, change...)...)
}

func planned(w work, worktree func(Task) string) func(Task) (Plan, error) {
	return func(x Task) (Plan, error) {
		p := Plan{Actor: writer, Worktree: "wt." + x.ID, Steps: reviewed(w)}
		if worktree != nil {
			p.Worktree = worktree(x)
		}
		if x.Mode == ReadOnly {
			p.Actor = analyst(x.ID[len("task."):])
			p.Steps = reviewedFor(p.Actor, func(ctx context.Context, j *Job) (any, error) { return doc{"answer": 1}, nil })
		}
		return p, nil
	}
}

func dispatcher(t testing.TB, s *Store, f *authoritytest.Fake, plan func(Task) (Plan, error), change ...func(*Config)) *Dispatcher {
	t.Helper()
	c := Config{Store: s, Authority: f, Leases: f, Actor: lead, Plan: plan, Poll: 10 * time.Millisecond, Retry: 5 * time.Millisecond, Clock: wall}
	for _, x := range change {
		x(&c)
	}
	d := must(NewDispatcher(c))(t)
	t.Cleanup(func() { ctx, stop := context.WithCancel(bg); stop(); _ = d.Stop(ctx) })
	return d
}

func allIn(t testing.TB, s *Store, state string, n int) {
	t.Helper()
	eventually(t, fmt.Sprint(n, " tasks ", state), func() bool {
		k, err := count(s, "SELECT COUNT(*) FROM tasks WHERE json_extract(doc, '$.state') = ?", state)
		return err == nil && k == int64(n)
	})
}

func stopNow(t testing.TB, d *Dispatcher) {
	t.Helper()
	ctx, stop := context.WithTimeout(bg, 20*time.Second)
	defer stop()
	check(t, d.Stop(ctx))
}

func TestWorkersRunEachTaskOnceAndNeverTwoInOnePlace(t *testing.T) {
	t.Parallel()
	for _, workers := range []int{1, 2, 4, 8, 16, 32} {
		t.Run(strconv.Itoa(workers), func(t *testing.T) {
			t.Parallel()
			n := 2*workers + 4
			s, a := open(t, Limits{MaxRunning: 64, MaxTokens: 1e9, BackoffMS: 1, MaxAttempts: 9}).s, newArena(t)
			var runs sync.Map
			d := dispatcher(t, s, authoritytest.New(wall), planned(a.goes(2*time.Millisecond), func(x Task) string { return "wt." + strconv.Itoa(len(x.Title)%8) }), func(c *Config) {
				c.Workers = workers
				c.Observe = func(x Transition) {
					if x.Step == "seal" && x.Outcome == "ok" {
						if _, twice := runs.LoadOrStore(x.Task, true); twice {
							t.Errorf("%s was sealed twice", x.Task)
						}
					}
				}
			})
			check(t, d.Start(bg))
			for i := range n {
				x := fresh("t"+strconv.Itoa(i), func(x *Task) { x.Title = strings.Repeat("x", 1+i) })
				if i%5 == 0 {
					x.Scope.Write = []string{"src/common/"}
				}
				check(t, d.Submit(bg, x))
			}
			allIn(t, s, Verified, n)
			stopNow(t, d)
			if a.most > workers {
				t.Errorf("%d tasks at once", a.most)
			}
			equal(t, len(a.order), n)
		})
	}
}

func TestTwoDispatchersShareOneStore(t *testing.T) {
	t.Parallel()
	o := open(t, Limits{MaxRunning: 64, MaxTokens: 1e9, BackoffMS: 1, MaxAttempts: 9})
	other := must(Open(bg, o.file, o.o))(t)
	defer func() { _ = other.Close() }()
	a, f := newArena(t), authoritytest.New(wall)
	plan := planned(a.goes(3*time.Millisecond), func(x Task) string { return "wt." + x.ID[len(x.ID)-1:] })
	const n = 30
	for i := range n {
		must(o.s.Admit(bg, []Task{fresh("t" + strconv.Itoa(i))}, lead, wall()))(t)
	}
	for _, s := range []*Store{o.s, other} {
		d := dispatcher(t, s, f, plan)
		check(t, d.Start(bg))
		defer stopNow(t, d)
	}
	allIn(t, o.s, Verified, n)
	seen := slices.Sorted(slices.Values(a.started()))
	equal(t, len(slices.Compact(seen)), n)
	equal(t, len(seen), n)
}

// dispatchChild runs a dispatcher on a shared store until nothing is left to do.
func dispatchChild(a []string) error {
	limits := Limits{MaxRunning: 64, MaxTokens: 1e9, BackoffMS: 1, MaxAttempts: 50}
	s, err := Open(bg, a[0], Options{Anchor: a[1], Limits: limits})
	if err != nil {
		return err
	}
	f := authoritytest.New(wall)
	d, err := NewDispatcher(Config{Store: s, Authority: f, Leases: f, Actor: lead, Workers: 4, Clock: wall, TTL: 6 * time.Second, Poll: 20 * time.Millisecond, Retry: 20 * time.Millisecond, Adopt: 1500 * time.Millisecond, Plan: planned(func(ctx context.Context, j *Job) (any, error) {
		return j.Effect(ctx, "write", nil, func(ctx context.Context) (any, error) {
			f, err := os.OpenFile(a[2], os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0o600)
			if err != nil {
				return nil, err
			}
			_, err = fmt.Fprintln(f, j.Task.ID)
			nap(ctx, 10*time.Millisecond, nil)
			return doc{"wrote": j.Task.ID}, errors.Join(err, f.Close())
		})
	}, func(x Task) string { return "wt." + x.ID[len(x.ID)-1:] })})
	if err != nil {
		return err
	}
	if err := d.Start(bg); err != nil {
		return err
	}
	fmt.Println("ready")
	for {
		n, err := count(s, "SELECT COUNT(*) FROM tasks WHERE json_extract(doc, '$.state') <> 'verified'")
		if err != nil {
			return err
		}
		if n == 0 {
			break
		}
		time.Sleep(20 * time.Millisecond)
	}
	return errors.Join(d.Stop(bg), s.Close())
}

func TestProcessesThatDieLoseNothingAndRepeatNothing(t *testing.T) {
	t.Parallel()
	o := open(t, Limits{MaxRunning: 64, MaxTokens: 1e9, BackoffMS: 1, MaxAttempts: 50})
	wrote := filepath.Join(t.TempDir(), "wrote")
	const n = 40
	for i := range n {
		must(o.s.Admit(bg, []Task{fresh("t" + strconv.Itoa(i))}, lead, wall()))(t)
	}
	all := []*process{}
	for range 4 {
		all = append(all, launch(t, "dispatch", o.file, o.o.Anchor, wrote))
	}
	for _, p := range all {
		equal(t, p.line(), "ready")
	}
	for i := range 2 {
		time.Sleep(60 * time.Millisecond)
		all[i].kill()
	}
	// An open write keeps its worktree until a person said what happened, so somebody has to look.
	written := func() map[string]int {
		seen := map[string]int{}
		for _, id := range strings.Fields(string(bytesOf(t, wrote))) {
			seen[id]++
		}
		return seen
	}
	people := 0
	eventually(t, "all tasks verified", func() bool {
		left := 0
		for _, x := range must(o.s.List(bg))(t) {
			if x.State != Verified {
				left++
			}
			if x.State != AwaitingHuman {
				continue
			}
			people++
			equal(t, last(types(t, o.s, x.ID)), "effect_uncertain")
			effects := map[string]any{"write": doc{"done": false}}
			if written()[x.ID] > 0 {
				effects["write"] = doc{"done": true, "result": doc{"wrote": x.ID}}
			}
			must(o.s.Resolve(bg, x.ID, with(human(ReturnSubject(x, effects), "allow", "task"), doc{"expires_at": "2099-01-01T00:00:00Z"}), effects, wall()))(t)
		}
		return left == 0
	})
	for _, p := range all[2:] {
		equal(t, p.line(), "")
		check(t, p.wait())
	}
	seen := written()
	equal(t, len(seen), n)
	for id, k := range seen {
		equal(t, []any{id, k}, []any{id, 1})
	}
	if people > 8 { // two dead processes with four workers each
		t.Errorf("%d tasks waited for a person", people)
	}
	t.Logf("%d of %d tasks waited for a person after two kills", people, n)
	grows(t, o.s)
}

// grows checks in the history that the tokens of a worktree only rise.
func grows(t testing.TB, s *Store) {
	t.Helper()
	top := map[string]float64{}
	for _, d := range must(leased(s))(t) {
		v := must(wire.Parse([]byte(d)))(t).(map[string]any)
		w, k := v["worktree"].(string), v["token"].(float64)
		if k <= top[w] {
			t.Errorf("%s: token %v after %v", w, k, top[w])
		}
		top[w] = k
	}
}

func leased(s *Store) (out []string, err error) {
	err = s.look(bg, func(c *conn) error {
		out, err = column(c, "SELECT detail FROM events WHERE type = 'leased' ORDER BY seq")
		return err
	})
	return out, err
}

// ---- order

func waits(id, owner string, order int64, change ...func(*Task)) *entry {
	return &entry{Waiting: Waiting{task(id, change...), owner, order}, plan: Plan{Worktree: "wt." + id}}
}

func TestOwnersTakeTurnsAndPriorityAges(t *testing.T) {
	t.Parallel()
	l := newLine(2, wide)
	now := []*entry{}
	for i := range 6 {
		now = append(now, waits("a"+strconv.Itoa(i), "a", int64(i)))
	}
	now = append(now, waits("b0", "b", 10), waits("b1", "b", 11), waits("c0", "c", 12))
	now[5].priority = 9 // the youngest of a
	l.refresh(now)
	got := []string{}
	for e := l.next(nil); e != nil; e = l.next(nil) {
		got = append(got, e.Task.ID[len("task."):])
	}
	equal(t, got, strings.Fields("a5 b0 c0 a0 b1 a1 a2 a3 a4"))
	// A stream of important tasks does not starve an unimportant one.
	l = newLine(3, wide)
	low := waits("low", "a", 0)
	for i := int64(1); ; i++ {
		high := waits("high"+strconv.FormatInt(i, 10), "a", i)
		high.priority = 5
		l.refresh([]*entry{low, high})
		if l.next(nil) == low {
			equal(t, i, 4) // after three others
			break
		}
	}
}

// Random owners, priorities and arrivals: no task that nothing blocks waits longer than the bound of the comment on line.
func TestTheWaitOfATaskHasABound(t *testing.T) {
	t.Parallel()
	for seed := range uint64(40) {
		r := rand.New(rand.NewPCG(seed, 1))
		patience := int64(1 + r.IntN(6))
		l, waiting := newLine(patience, wide), map[string]*entry{}
		bound, came := map[string]int64{}, map[string]int64{}
		order := int64(0)
		for range 400 {
			for range r.IntN(3) {
				if len(waiting) > 40 {
					break
				}
				order++
				owner := string(rune('a' + r.IntN(5)))
				if r.IntN(2) == 0 {
					owner = "a" // one that asks for much more than its share
				}
				e := waits(strconv.FormatInt(order, 10), owner, order)
				e.priority = int64(r.IntN(4))
				older := int64(0)
				for _, x := range waiting {
					if x.Owner == owner {
						older++
					}
				}
				waiting[e.Task.ID] = e
				bound[e.Task.ID], came[e.Task.ID] = (patience+older+1)*5, l.starts
			}
			l.refresh(slices.Collect(maps.Values(waiting)))
			e := l.next(nil)
			if e == nil {
				continue
			}
			delete(waiting, e.Task.ID)
			if n := l.starts - came[e.Task.ID]; n > bound[e.Task.ID] {
				t.Fatalf("seed %d: %s waited for %d starts, the bound is %d", seed, e.Task.ID, n, bound[e.Task.ID])
			}
		}
	}
}

// A task that needs many tokens, or a directory that small tasks use all the time, still gets its turn.
func TestABlockedTaskIsReservedAfterItsPatience(t *testing.T) {
	t.Parallel()
	for name, big := range map[string]func(*Task){"tokens": func(x *Task) { x.Budget.MaxTokens = 100 }, "scope": writes("src/")} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			l := newLine(4, Limits{MaxRunning: 4, MaxTokens: 100})
			blocked := waits("big", "z", 0, big)
			held, now := []need{}, []*entry{blocked}
			for i := int64(1); i < 200; i++ {
				now = append(now, waits("s"+strconv.FormatInt(i, 10), "a", i, func(x *Task) { x.Budget.MaxTokens = 10 }))
				if i == 1 { // it is there first
					held = append(held, need{task: now[1].Task, worktree: "wt.first"})
					now = now[:1]
					continue
				}
				if i%2 == 0 && len(held) > 0 { // the oldest ends
					held = held[1:]
				}
				l.refresh(now)
				e := l.next(held)
				if e == blocked {
					if i > 40 {
						t.Errorf("only after %d looks", i)
					}
					return
				}
				if e != nil {
					held = append(held, need{task: e.Task, worktree: e.plan.Worktree})
					now = slices.DeleteFunc(now, func(x *entry) bool { return x == e })
				}
			}
			t.Error("it never started")
		})
	}
}

func TestABusyOwnerDoesNotHoldUpAnother(t *testing.T) {
	t.Parallel()
	s, a := open(t, Limits{BackoffMS: 1}).s, newArena(t)
	for i := range 20 {
		must(s.Admit(bg, []Task{fresh("a" + strconv.Itoa(i))}, lead, wall()))(t)
	}
	for i := range 3 {
		must(s.Admit(bg, []Task{fresh("b"+strconv.Itoa(i), func(x *Task) { x.Target.Repo = "example/other" })}, lead, wall()))(t)
	}
	d := dispatcher(t, s, authoritytest.New(wall), planned(a.goes(0), nil), func(c *Config) { c.Workers = 1; c.Window = 8 })
	check(t, d.Start(bg))
	allIn(t, s, Verified, 23)
	for i, id := range a.started() {
		if strings.HasPrefix(id, "task.b") && i > 6 {
			t.Errorf("%s started as number %d", id, i)
		}
	}
}

func TestAnAgedTaskReservesItsProfileSlot(t *testing.T) {
	t.Parallel()
	l := newLine(2, Limits{MaxRunning: 4, MaxTokens: 200000, MaxProfile: map[string]int64{writer.Role: 1}})
	older := waits("older", "z", 0)
	older.blocked = 2
	newer := waits("newer", "a", 1)
	other := waits("other", "b", 2, func(x *Task) { x.Profile = "research" })
	holder := need{task: task("holder"), worktree: "wt.holder"}
	l.refresh([]*entry{older, newer, other})
	if got := l.next([]need{holder}); got != other {
		t.Fatal("an unrelated profile was blocked by the reservation")
	}
	// The older task can take the free profile slot even though a different owner has the next ordinary turn.
	if got := l.next(nil); got != older {
		t.Fatal("a later claimant took the reserved profile slot")
	}
	if got := l.next(nil); got != newer {
		t.Fatal("the slot was not available after the older task left the queue")
	}
}

func TestDispatchAcceptsAPlanInCallerOrder(t *testing.T) {
	t.Parallel()
	s, arena := open(t, Limits{MaxRunning: 2, MaxTokens: 20}).s, newArena(t)
	d := dispatcher(t, s, authoritytest.New(wall), planned(arena.goes(0), nil))
	assemble := func(id string, prerequisites ...string) Task {
		return fresh(id, func(x *Task) {
			x.DependsOn = prerequisites
			x.Budget.MaxTokens = 10
		})
	}
	leaf := assemble("delivery", "task.review", "task.baseline")
	review := assemble("review", "task.baseline")
	root := assemble("baseline")
	check(t, d.Submit(bg, leaf, review, root))
	check(t, d.Start(bg))
	allIn(t, s, Verified, 3)
	stopNow(t, d)
	equal(t, arena.started(), []string{root.ID, review.ID, leaf.ID})
}

func TestDispatchRetiresTasksWhoseDependenciesFail(t *testing.T) {
	t.Parallel()
	s := open(t, Limits{MaxBacklog: 3}).s
	var plannedIDs sync.Map
	d := dispatcher(t, s, authoritytest.New(wall), func(x Task) (Plan, error) {
		plannedIDs.Store(x.ID, true)
		return planned(nil, nil)(x)
	}, func(c *Config) { c.Workers = 1 })
	dependent := func(id, dependency string) Task {
		return fresh(id, func(x *Task) { x.DependsOn = []string{"task." + dependency} })
	}
	check(t, d.Submit(bg, fresh("failed"), dependent("child", "failed"), dependent("grandchild", "child")))
	_, err := d.Cancel(bg, "task.failed", lead)
	check(t, err)
	check(t, d.Start(bg))
	allIn(t, s, Expired, 3)
	stopNow(t, d)
	for _, id := range []string{"task.child", "task.grandchild"} {
		st := must(s.Status(bg, id))(t)
		equal(t, reason(st.Task), "dependency_failed")
		equal(t, st.Attempts, int64(0))
		_, called := plannedIDs.Load(id)
		equal(t, called, false)
	}
	admitted := must(s.Admit(bg, []Task{fresh("replacement.a"), fresh("replacement.b"), fresh("replacement.c")}, lead, wall()))(t)
	equal(t, len(admitted), 3)
}

func TestStartAfterStopIsRefused(t *testing.T) {
	t.Parallel()
	d := dispatcher(t, open(t, Limits{}).s, authoritytest.New(wall), planned(nil, nil))
	stopNow(t, d)
	fails[struct{}](t, "dispatcher_stopped")(struct{}{}, d.Start(bg))
}

func TestConcurrentStartsCreateOneDispatcherLoop(t *testing.T) {
	t.Parallel()
	d := dispatcher(t, open(t, Limits{}).s, authoritytest.New(wall), planned(nil, nil))
	results := make(chan error, 2)
	together := make(chan struct{})
	for range cap(results) {
		go func() { <-together; results <- d.Start(bg) }()
	}
	close(together)
	started := 0
	for range cap(results) {
		if err := <-results; err == nil {
			started++
		} else {
			refused(t, err, "dispatcher_already_started")
		}
	}
	equal(t, started, 1)
	stopNow(t, d)
}

// ---- limits

func TestAFullBacklogRefusesOrWaits(t *testing.T) {
	t.Parallel()
	s, a := open(t, Limits{MaxBacklog: 3, BackoffMS: 1}).s, newArena(t)
	d := dispatcher(t, s, authoritytest.New(wall), planned(a.goes(0), nil), func(c *Config) { c.Workers = 1 })
	check(t, d.TrySubmit(bg, fresh("1"), fresh("2")))
	full := d.TrySubmit(bg, fresh("3"), fresh("4")) // all or none
	equal(t, kindCode(full), "unavailable:backlog_is_full")
	equal(t, len(must(s.List(bg))(t)), 2)
	refused(t, d.TrySubmit(bg, fresh("1")), "task_exists")
	check(t, d.TrySubmit(bg, fresh("3")))
	refused(t, d.Submit(bg, fresh("5"), fresh("6"), fresh("7"), fresh("8")), "backlog_is_full") // it never fits
	ctx, stop := context.WithTimeoutCause(bg, 50*time.Millisecond, nil)
	defer stop()
	refused(t, d.Submit(ctx, fresh("4")), "cancelled")
	done := make(chan error, 2)
	for _, id := range []string{"5", "6"} {
		go func() { done <- d.Submit(bg, fresh(id)) }()
	}
	select {
	case err := <-done:
		t.Error("it did not wait", err)
	case <-time.After(50 * time.Millisecond):
	}
	check(t, d.Start(bg))
	check(t, <-done)
	check(t, <-done)
	allIn(t, s, Verified, 5)
	stopNow(t, d)
	refused(t, d.TrySubmit(bg, fresh("9")), "dispatcher_stopped")
}

func TestTokensSlotsAndProfilesLimitWhatRuns(t *testing.T) {
	t.Parallel()
	for name, x := range map[string]struct {
		limits Limits
		most   int
	}{"slots": {Limits{MaxRunning: 2}, 2}, "tokens": {Limits{MaxRunning: 64, MaxTokens: 35}, 3}, "profile": {Limits{MaxRunning: 64, MaxProfile: map[string]int64{writer.Role: 1}}, 1}} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			x.limits.BackoffMS = 1
			s, a := open(t, x.limits).s, newArena(t)
			for i := range 8 {
				must(s.Admit(bg, []Task{fresh(strconv.Itoa(i), func(x *Task) { x.Budget.MaxTokens = 10 })}, lead, wall()))(t)
			}
			d := dispatcher(t, s, authoritytest.New(wall), planned(a.goes(20*time.Millisecond), nil), func(c *Config) { c.Workers = 8 })
			check(t, d.Start(bg))
			allIn(t, s, Verified, 8)
			stopNow(t, d)
			if a.most > x.most {
				t.Errorf("%d at once", a.most)
			}
		})
	}
}

func TestATaskAboveEveryLimitIsReportedAndBlocksNobody(t *testing.T) {
	t.Parallel()
	s, a := open(t, Limits{MaxTokens: 10, BackoffMS: 1}).s, newArena(t)
	must(s.Admit(bg, []Task{fresh("big", func(x *Task) { x.Budget.MaxTokens = 11 })}, lead, wall()))(t)
	must(s.Admit(bg, []Task{fresh("small")}, lead, wall()))(t)
	var said atomic.Bool
	var plannedOverLimit atomic.Bool
	d := dispatcher(t, s, authoritytest.New(wall), func(x Task) (Plan, error) {
		if x.ID == "task.big" {
			plannedOverLimit.Store(true)
		}
		return planned(a.goes(0), nil)(x)
	}, func(c *Config) {
		c.Observe = func(x Transition) { said.CompareAndSwap(false, x.Code == "budget_above_every_limit") }
	})
	check(t, d.Start(bg))
	allIn(t, s, Verified, 1)
	equal(t, said.Load(), true)
	equal(t, plannedOverLimit.Load(), false)
	equal(t, get(t, s, "task.big").State, Scoped)
}

// ---- failures, stops and restarts

func TestAFailedTaskIsTriedAgainAndThenGoesToAPerson(t *testing.T) {
	t.Parallel()
	s := open(t, Limits{BackoffMS: 1, MaxAttempts: 3}).s
	var n atomic.Int64
	d := dispatcher(t, s, authoritytest.New(wall), planned(func(_ context.Context, j *Job) (any, error) {
		if j.Task.ID == "task.bad" || n.Add(1) == 1 {
			return nil, errors.New("synthetic failure")
		}
		return doc{"patch": 1}, nil
	}, nil))
	check(t, d.Start(bg))
	check(t, d.Submit(bg, fresh("bad")))
	check(t, d.Submit(bg, fresh("shaky")))
	allIn(t, s, Verified, 1)
	allIn(t, s, AwaitingHuman, 1)
	equal(t, last(types(t, s, "task.bad")), "retries_exhausted")
	equal(t, n.Load(), 2)
}

func TestCancelStopsOneOrAll(t *testing.T) {
	t.Parallel()
	s, a := open(t, Limits{BackoffMS: 1}).s, newArena(t)
	d := dispatcher(t, s, authoritytest.New(wall), planned(a.goes(time.Hour), nil), func(c *Config) { c.Workers = 2 })
	check(t, d.Start(bg))
	for i := range 5 {
		check(t, d.Submit(bg, fresh(strconv.Itoa(i))))
	}
	running := func(n int) { eventually(t, "running", func() bool { return len(a.started()) == n }) }
	running(2)
	fails[Task](t, "not_allowed_to_cancel")(d.Cancel(bg, a.started()[0], writer))
	equal(t, must(d.Cancel(bg, a.started()[0], owner))(t).State, Expired)
	running(3) // its place is free at once
	check(t, d.CancelAll(bg, owner))
	allIn(t, s, Expired, 5)
	stopNow(t, d)
	equal(t, must(count(s, "SELECT COUNT(*) FROM tasks WHERE candidate IS NOT NULL"))(t), 0)
}

func TestStopWaitsForRunningTasksAndThenStopsThem(t *testing.T) {
	t.Parallel()
	s, a := open(t, Limits{BackoffMS: 1}).s, newArena(t)
	d := dispatcher(t, s, authoritytest.New(wall), planned(a.goes(100*time.Millisecond), nil), func(c *Config) { c.Workers = 1 })
	check(t, d.Start(bg))
	check(t, d.Submit(bg, fresh("1"), fresh("2")))
	eventually(t, "running", func() bool { return len(a.started()) == 1 })
	stopNow(t, d)
	equal(t, []string{get(t, s, "task.1").State, get(t, s, "task.2").State}, []string{Verified, Scoped})
	// Now without patience.
	b := newArena(t)
	d = dispatcher(t, s, authoritytest.New(wall), planned(b.goes(time.Hour), nil))
	check(t, d.Start(bg))
	eventually(t, "running", func() bool { return len(b.started()) == 1 })
	ctx, stop := context.WithTimeout(bg, 20*time.Millisecond)
	defer stop()
	check(t, d.Stop(ctx))
	x := get(t, s, "task.2")
	equal(t, []any{x.State, x.Lease}, []any{Scoped, nil})
	equal(t, last(types(t, s, "task.2")), "released")
}

func TestAStepThatDoesNotStopKeepsItsPlaceAndItsLease(t *testing.T) {
	t.Parallel()
	s := open(t, Limits{BackoffMS: 1}).s
	stuck, began := make(chan struct{}), make(chan struct{}, 2)
	d := dispatcher(t, s, authoritytest.New(wall), planned(func(context.Context, *Job) (any, error) { began <- struct{}{}; <-stuck; return doc{"patch": 1}, nil }, nil), func(c *Config) { c.Workers = 1; c.StepTimeout = 50 * time.Millisecond })
	check(t, d.Start(bg))
	check(t, d.Submit(bg, fresh("1"), fresh("2")))
	<-began
	time.Sleep(200 * time.Millisecond) // far after the limit of the step
	equal(t, []string{get(t, s, "task.1").State, get(t, s, "task.2").State}, []string{Running, Scoped})
	equal(t, len(began), 0)
	close(stuck)
	eventually(t, "the next one", func() bool { return len(began) > 0 })
}

// The worker gives up when its lease is lost, but the step is still there. It must count against the number of workers.
func TestAStepThatOutlivesItsLeaseKeepsItsPlace(t *testing.T) {
	t.Parallel()
	s, f := open(t, Limits{BackoffMS: 1}).s, authoritytest.New(wall)
	on(f, "renew", func(context.Context) error { return wire.Fail(wire.Refused, "lease_lost") })
	stuck, began, ended := make(chan struct{}), make(chan struct{}, 100), make(chan struct{}, 100)
	d := dispatcher(t, s, f, planned(func(context.Context, *Job) (any, error) { began <- struct{}{}; <-stuck; return doc{"patch": 1}, nil }, nil), func(c *Config) {
		c.Workers, c.TTL = 1, 6*time.Second
		c.Observe = func(x Transition) {
			if x.Step == "run" {
				ended <- struct{}{}
			}
		}
	})
	check(t, d.Start(bg))
	check(t, d.Submit(bg, fresh("1"), fresh("2")))
	<-began
	<-ended // the run of the first task is over, its step is not
	time.Sleep(200 * time.Millisecond)
	equal(t, len(began), 0)
	close(stuck)
	eventually(t, "the next one", func() bool { return len(began) > 0 })
}

func TestALateStepKeepsItsScopeUntilItReturns(t *testing.T) {
	t.Parallel()
	var shift atomic.Int64
	clock := func() int64 { return wall() + shift.Load() }
	s, f := open(t, Limits{MaxAttempts: 1, BackoffMS: 1}).s, authoritytest.New(clock)
	on(f, "renew", func(context.Context) error { return wire.Fail(wire.Refused, "lease_lost") })
	stuck, began, lost := make(chan struct{}), make(chan string, 3), make(chan struct{}, 1)
	var release sync.Once
	unstick := func() { release.Do(func() { close(stuck) }) }
	d := dispatcher(t, s, f, planned(func(_ context.Context, job *Job) (any, error) {
		began <- job.Task.ID
		if job.Task.ID == "task.old" {
			<-stuck
		}
		return doc{"patch": job.Task.ID}, nil
	}, nil), func(c *Config) {
		c.Clock, c.Workers, c.TTL = clock, 2, 6*time.Second
		c.Observe = func(x Transition) {
			if x.Step == "run" && x.Task == "task.old" {
				lost <- struct{}{}
			}
		}
	})
	t.Cleanup(unstick)
	next := func() string {
		select {
		case id := <-began:
			return id
		case <-time.After(20 * time.Second):
			t.Fatal("no task started")
			return ""
		}
	}
	check(t, d.Start(bg))
	check(t, d.Submit(bg, fresh("old", writes("src/shared/"))))
	equal(t, next(), "task.old")
	select {
	case <-lost:
	case <-time.After(20 * time.Second):
		t.Fatal("the first run never lost the lease")
	}
	shift.Store(10000)
	must(s.Sweep(bg, clock()))(t)
	check(t, d.Submit(bg, fresh("conflict", writes("src/shared/file")), fresh("independent")))
	equal(t, next(), "task.independent")
	allIn(t, s, Verified, 1)
	equal(t, get(t, s, "task.conflict").State, Scoped)
	unstick()
	equal(t, next(), "task.conflict")
	allIn(t, s, Verified, 2)
	stopNow(t, d)
}

func TestAnotherDispatcherCanWaitForACanceledWritersFence(t *testing.T) {
	t.Parallel()
	o := open(t, Limits{MaxAttempts: 1})
	other := must(Open(bg, o.file, o.o))(t)
	t.Cleanup(func() { _ = other.Close() })
	f := authoritytest.New(wall)
	started, returnStep := make(chan struct{}), make(chan struct{})
	var release sync.Once
	unstick := func() { release.Do(func() { close(returnStep) }) }
	var contended atomic.Bool
	f.On = func(_ context.Context, call authoritytest.Call) error {
		if call.Name == "acquire" && call.Asked.Session.Task == "task.next" && contended.CompareAndSwap(false, true) {
			unstick()
			return wire.Fail(wire.Refused, "worktree_has_a_writer")
		}
		return nil
	}
	plan := planned(func(ctx context.Context, job *Job) (any, error) {
		if job.Task.ID == "task.old" {
			close(started)
			<-ctx.Done()
			<-returnStep
			return nil, stopCause(ctx)
		}
		return doc{"patch": job.Task.ID}, nil
	}, func(Task) string { return "wt.shared" })
	done := make(chan string, 2)
	configure := func(c *Config) {
		c.Workers, c.TTL, c.Wait = 1, 6*time.Second, 5*time.Second
		c.Observe = func(x Transition) {
			if x.Step == "run" {
				done <- x.Task
			}
		}
	}
	first, second := dispatcher(t, o.s, f, plan, configure), dispatcher(t, other, f, plan, configure)
	t.Cleanup(unstick)
	check(t, first.Start(bg))
	check(t, first.Submit(bg, fresh("old")))
	select {
	case <-started:
	case <-time.After(15 * time.Second):
		t.Fatal("the first writer did not start")
	}
	_, err := second.Cancel(bg, "task.old", lead)
	check(t, err)
	check(t, second.Submit(bg, fresh("next")))
	check(t, second.Start(bg))
	for range 2 {
		select {
		case <-done:
		case <-time.After(15 * time.Second):
			t.Fatal("the writers did not return")
		}
	}
	stopNow(t, first)
	stopNow(t, second)
	st := must(o.s.Status(bg, "task.next"))(t)
	equal(t, contended.Load(), true)
	equal(t, st.Task.State, Verified)
	equal(t, st.Attempts, int64(1))
	equal(t, len(f.Held()), 0)
}

func TestAStartTakesBackWhatACrashLeft(t *testing.T) {
	t.Parallel()
	o := open(t, Limits{BackoffMS: 1})
	s := o.s
	then := wall() - 5000
	old := func(id string) Task {
		x := task(id)
		x.CreatedAt, x.UpdatedAt = wire.FormatUTC(then), wire.FormatUTC(then)
		return x
	}
	add(t, s, old("leased"), old("sealed"))
	begin(t, s, "task.leased", "wt.1", writer, 1000, then)
	k := begin(t, s, "task.sealed", "wt.2", writer, 1000, then)
	must(s.Submit(bg, "task.sealed", writer, k, doc{"patch": 1}, doc{"facts": []any{}, "specialist_called": true}, then))(t)
	var back atomic.Bool
	a := newArena(t)
	d := dispatcher(t, o.restart(), authoritytest.New(wall), planned(a.goes(0), nil), func(c *Config) {
		c.Adopt = time.Second
		c.Observe = func(x Transition) { back.CompareAndSwap(false, x.Step == "recover" && x.Task == "task.leased") }
	})
	check(t, d.Start(bg))
	allIn(t, o.s, Verified, 2)
	equal(t, back.Load(), true)
	equal(t, a.started(), []string{"task.leased"}) // the sealed one needed its reviews only
}

func TestAHaltStartsNothingUntilItEnds(t *testing.T) {
	t.Parallel()
	s, a, f := open(t, Limits{BackoffMS: 1}).s, newArena(t), authoritytest.New(wall)
	f.Halt(true)
	d := dispatcher(t, s, f, planned(a.goes(0), nil))
	check(t, d.Start(bg))
	check(t, d.Submit(bg, fresh("1")))
	time.Sleep(100 * time.Millisecond)
	equal(t, types(t, s, "task.1"), []string{"proposed", "scoped"})
	equal(t, len(f.Calls("authorize")), 0)
	f.Halt(false)
	allIn(t, s, Verified, 1)
}

// signedBy makes the fake accept envelopes that are the decision itself, as long as they are about what was asked.
func signedBy(f *authoritytest.Fake) {
	f.Rule = func(q bridge.DecisionRequest, envelope any) (bridge.Ruling, error) {
		var m map[string]any
		if err := recode(envelope, &m); err != nil {
			return bridge.Ruling{}, err
		}
		by := m["decided_by"].(map[string]any)["id"].(string)
		if subject := m["subject"].(map[string]any); subject["kind"] != q.Subject.Kind || subject["digest"] != q.Subject.Digest {
			return bridge.Ruling{}, wire.Fail(wire.Refused, "subject_changed")
		}
		if slices.Contains(q.Authors, by) {
			return bridge.Ruling{}, wire.Fail(wire.Refused, "reviewer_is_author")
		}
		return bridge.Ruling{Decision: m, Reviewer: by}, nil
	}
}

var host = Host{Actor: "host.one", Purpose: "delivery", Issue: func(string) int64 { return 1 }, Store: AskedTask{"task.store", "synthetic-owner/synthetic-repo", strings.Repeat("a", 40)}}

func TestAResolutionUsesUpOneSignedDecision(t *testing.T) {
	t.Parallel()
	f := authoritytest.New(wall)
	s := openWith(t, Options{Authenticate: AskAuthority(f, host), Limits: Limits{BackoffMS: 1, MaxAttempts: 1}}).s
	d := dispatcher(t, s, f, planned(patch, nil))
	add(t, s, task("a"))
	k := begin(t, s, "task.a", "wt.1", writer, 1000, at(1))
	must(s.Release(bg, "task.a", writer, k, at(1)))(t)
	x := get(t, s, "task.a")
	equal(t, x.State, AwaitingHuman)
	yes := with(human(x, "allow", "task"), doc{"expires_at": "2099-01-01T00:00:00Z"})
	f.Change(func() {
		f.On = func(context.Context, authoritytest.Call) error { return wire.Fail(wire.Refused, "synthetic_denial") }
	})
	fails[Task](t, "authority_silent")(d.Resolve(bg, "task.a", yes, nil))
	for _, name := range []string{"begin", "ready"} {
		signedBy(f)
		on(f, name, func(context.Context) error { return wire.Fail(wire.Refused, "synthetic_denial") })
		fails[Task](t, "synthetic_denial")(d.Resolve(bg, "task.a", yes, nil))
	}
	f.On, f.Rule = nil, nil
	fails[Task](t, "not_signed")(d.Resolve(bg, "task.a", yes, nil))
	f.Halt(true)
	fails[Task](t, "halted")(d.Resolve(bg, "task.a", yes, nil))
	f.Halt(false)
	equal(t, get(t, s, "task.a"), x)
	signedBy(f)
	equal(t, must(d.Resolve(bg, "task.a", yes, nil))(t).State, Scoped)
	q := last(f.Calls("begin")).Request
	subject := bridge.Subject{Kind: "task", Digest: wire.MustDigest(x)}
	equal(t, q, bridge.DecisionRequest{
		Operation: "task_resolve", Audience: "scheduler", Purpose: "delivery", Actor: "host.one", Task: "task.a", Issue: 1, Repo: x.Target.Repo, Revision: x.Target.BaseSHA,
		InputDigest: wire.MustDigest(doc{"effects": doc{}, "state": wire.MustDigest(x), "subject": subject}), Subject: subject, Authors: []string{writer.ID},
	})
	equal(t, last(f.Calls("finish")).State, bridge.Done)
	equal(t, len(f.Calls("authorize")), 0)
}

func TestSubtasksAndTheirParentRun(t *testing.T) {
	t.Parallel()
	s := open(t, Limits{BackoffMS: 1}).s
	d := dispatcher(t, s, authoritytest.New(wall), planned(patch, nil))
	check(t, d.Start(bg))
	r := readTask("r1", here(), under("task.root"))
	check(t, d.Submit(bg, fresh("root", func(x *Task) { x.DependsOn = nil }), r))
	check(t, d.Submit(bg, fresh("after", func(x *Task) { x.DependsOn = []string{"task.root"} })))
	eventually(t, "the end", func() bool { return get(t, s, "task.after").State == Verified })
}

func TestABadConfigurationIsRefused(t *testing.T) {
	t.Parallel()
	s := open(t, Limits{}).s
	plan := planned(patch, nil)
	for _, c := range []Config{{}, {Store: s, Actor: lead}, {Store: s, Plan: plan}, {Store: s, Plan: plan, Actor: lead, Workers: -1}, {Store: s, Plan: plan, Actor: lead, TTL: -1}} {
		fails[*Dispatcher](t, "dispatcher_not_configured")(NewDispatcher(c))
	}
}

// Nothing outside of tests can reach the fake authority.
func TestOnlyTestsImportTheFakeAuthority(t *testing.T) {
	t.Parallel()
	const fake = "github.com/DeFiScoring/model/native/go/internal/orchestration/authoritytest"
	out := must(exec.Command("go", "list", "-f", "{{.ImportPath}} {{join .Imports \" \"}}", "github.com/DeFiScoring/model/native/go/...").Output())(t)
	for l := range strings.Lines(string(out)) {
		f := strings.Fields(l)
		if slices.Contains(f[1:], fake) {
			t.Errorf("%s imports the fake authority", f[0])
		}
	}
	if !strings.Contains(string(out), "/internal/orchestration ") {
		t.Error("the list is not complete")
	}
}
