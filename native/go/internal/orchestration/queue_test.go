package orchestration

import (
	"context"
	"math"
	"path/filepath"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/orchestration/authoritytest"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

const shared = "wt.shared"

func wall() int64 { return time.Now().UnixMilli() }

func inLine(l Line) Line {
	if l.Clock == nil {
		l.Clock = wall
	}
	if l.Wait == 0 {
		l.Wait = 20 * time.Second
	}
	return l
}

func wait(ctx context.Context, s *Store, id string, l Line) (Lease, error) {
	return LeaseWhenFree(ctx, s, "task."+id, Want{Worktree: shared, Actor: writer, TTLMS: 60000}, inLine(l))
}

type waited struct {
	l   Lease
	err error
}

// later runs a wait in the background.
func later(fn func() (Lease, error)) <-chan waited {
	c := make(chan waited, 1)
	go func() { l, err := fn(); c <- waited{l, err} }()
	return c
}

func hold(t testing.TB, s *Store, id string, ttl int64) int64 {
	t.Helper()
	return must(lease(s, "task."+id, shared, writer, ttl, wall()))(t)
}

// queued waits until n tasks stand in the queue.
func queued(t testing.TB, s *Store, n int64) {
	t.Helper()
	eventually(t, "queued", func() bool {
		turn, err := s.Turn(bg, "task.a", Want{Worktree: shared, Actor: writer, Ticket: math.MaxInt64}, wall())
		return err == nil && turn.Ahead >= n
	})
}

func tasks(t testing.TB, s *Store, ids ...string) {
	t.Helper()
	for _, id := range ids {
		add(t, s, task(id))
	}
}

func end(t testing.TB, s *Store, id string) {
	t.Helper()
	must(s.Cancel(bg, "task."+id, lead, wall()))(t)
}

func TestWaitingTasksGetTheWorktreeInOrder(t *testing.T) {
	t.Parallel()
	s := open(t, Limits{}).s
	tasks(t, s, "a", "b", "c", "d", "e")
	hold(t, s, "a", 3600_000)
	var mu sync.Mutex
	order, all := []any{}, sync.WaitGroup{}
	for i, id := range []string{"d", "b", "c"} {
		all.Go(func() {
			l, err := wait(bg, s, id, Line{})
			if err != nil {
				t.Error(err)
			}
			mu.Lock()
			order = append(order, []any{id, l.FencingToken})
			mu.Unlock()
			_, err = s.Cancel(bg, "task."+id, lead, wall())
			if err != nil {
				t.Error(err)
			}
		})
		queued(t, s, int64(i+1))
	}
	// Someone who does not queue cannot go first, also when the worktree is free. Inside one transaction nobody can be faster.
	check(t, s.locked(bg, true, func(c *conn) error {
		if err := c.exec("DELETE FROM locks"); err != nil {
			return err
		}
		r, err := getRow(c, "task.e")
		check(t, err)
		refused(t, s.free(c, r, Want{Worktree: shared, Actor: writer}, wall(), true), "worktree_is_awaited")
		return c.exec("INSERT INTO locks VALUES ('task.a', ?)", shared)
	}))
	end(t, s, "a")
	all.Wait()
	equal(t, order, []any{[]any{"d", 2}, []any{"b", 3}, []any{"c", 4}})
	equal(t, hold(t, s, "e", 1000), 5)
}

func TestAWaitIsBoundedAndLeavesNoPlace(t *testing.T) {
	t.Parallel()
	s := open(t, Limits{}).s
	tasks(t, s, "a", "b")
	hold(t, s, "a", 3600_000)
	from := time.Now()
	_, err := wait(bg, s, "b", Line{Wait: 60 * time.Millisecond})
	equal(t, kindCode(err), "unavailable:wait_timed_out")
	if time.Since(from) > 10*time.Second {
		t.Error("the wait took too long")
	}
	equal(t, must(count(s, "SELECT COUNT(*) FROM waiters"))(t), 0)
	equal(t, get(t, s, "task.b").State, Scoped)
	for _, l := range []Line{{Wait: -1}, {Hold: time.Millisecond}} { // a duration cannot be NaN
		fails[Lease](t, "bad_wait")(wait(bg, s, "b", l))
	}
}

func TestCancelAbortAndHaltEndTheWait(t *testing.T) {
	t.Parallel()
	s := open(t, Limits{}).s
	tasks(t, s, "a", "b", "c", "d")
	hold(t, s, "a", 3600_000)
	var halted atomic.Bool
	stopped := func(context.Context) string {
		if halted.Load() {
			return "halted"
		}
		return ""
	}
	ctx, stop := context.WithCancel(bg)
	defer stop()
	b := later(func() (Lease, error) { return wait(bg, s, "b", Line{}) })
	c := later(func() (Lease, error) { return wait(ctx, s, "c", Line{}) })
	d := later(func() (Lease, error) { return wait(bg, s, "d", Line{Stopped: stopped}) })
	queued(t, s, 3)
	end(t, s, "b")
	stop()
	halted.Store(true)
	refused(t, (<-b).err, "wrong_state")
	refused(t, (<-c).err, "wait_canceled")
	refused(t, (<-d).err, "halted")
	end(t, s, "a")
	fails[Lease](t, "halted")(wait(bg, s, "d", Line{Stopped: stopped}))
	equal(t, must(count(s, "SELECT COUNT(*) FROM events WHERE type = 'leased' AND task_id IN ('task.c', 'task.d')"))(t), 0)
	equal(t, must(count(s, "SELECT COUNT(*) FROM waiters"))(t), 0)
}

func TestTheHaltIsAskedAgainDirectlyBeforeTheGrant(t *testing.T) {
	t.Parallel()
	s := open(t, Limits{}).s
	tasks(t, s, "a")
	asked := 0
	fails[Lease](t, "halted")(wait(bg, s, "a", Line{Stopped: func(context.Context) string {
		if asked++; asked > 2 { // once to join, once to look
			return "halted"
		}
		return ""
	}}))
	equal(t, get(t, s, "task.a").State, Scoped)
}

func TestTheLeaseOfACrashedHolderExpires(t *testing.T) {
	t.Parallel()
	s := open(t, Limits{}).s
	tasks(t, s, "a", "b")
	old := hold(t, s, "a", 3000)
	must(s.Start(bg, "task.a", writer, old, wall()))(t)
	next := must(LeaseWhenFree(bg, s, "task.b", Want{Worktree: shared, Actor: writer2, TTLMS: 60000}, inLine(Line{})))(t)
	equal(t, next.FencingToken, old+1)
	fails[string](t, "wrong_state")(s.Submit(bg, "task.a", writer, old, doc{"patch": 1}, nil, wall()))
	equal(t, get(t, s, "task.a").State, Scoped)
}

func TestAKilledWaiterDoesNotBlockTheQueue(t *testing.T) {
	t.Parallel()
	o := open(t, Limits{})
	tasks(t, o.s, "a", "b", "c")
	hold(t, o.s, "a", 3600_000)
	p := launch(t, "wait", o.file, o.o.Anchor, "task.b", "400")
	equal(t, p.line(), "waiting")
	p.kill()
	c := later(func() (Lease, error) { return wait(bg, o.s, "c", Line{}) })
	end(t, o.s, "a")
	r := <-c
	check(t, r.err)
	equal(t, r.l.FencingToken, 2)
	equal(t, get(t, o.s, "task.b").State, Scoped)
}

func TestALongWaitKeepsItsPlace(t *testing.T) {
	t.Parallel()
	// Time passes only when b looks, and by 100 ms at most. So a slow disk or processor cannot use up the place of b between two looks.
	// With real time it can: then c is right to go first, but that is not the question here.
	var mu sync.Mutex
	passed, seen, start := time.Duration(0), time.Now(), wall()
	clock := func() int64 {
		mu.Lock()
		defer mu.Unlock()
		return start + passed.Milliseconds()
	}
	look := func() int64 {
		mu.Lock()
		n := time.Now()
		passed += min(n.Sub(seen), 100*time.Millisecond)
		seen = n
		mu.Unlock()
		return clock()
	}
	s := open(t, Limits{}).s
	tasks(t, s, "a", "b", "c")
	must(lease(s, "task.a", shared, writer, 3600_000, clock()))(t)
	order := make(chan string, 2)
	var all sync.WaitGroup
	run := func(id string, l Line) {
		all.Go(func() {
			if _, err := wait(bg, s, id, l); err != nil {
				t.Error(err)
			}
			order <- id
			if _, err := s.Cancel(bg, "task."+id, lead, clock()); err != nil {
				t.Error(err)
			}
		})
	}
	places := func(id string) int64 {
		return must(count(s, "SELECT COUNT(*) FROM waiters WHERE task_id = 'task."+id+"'"))(t)
	}
	stand := func(id string) { eventually(t, "in line", func() bool { return places(id) == 1 }) }
	run("b", Line{Clock: look, Hold: 1500 * time.Millisecond, Wait: 2 * time.Minute})
	stand("b")
	from := clock()
	eventually(t, "long wait", func() bool { return clock() >= from+4000 })
	run("c", Line{Clock: clock, Wait: 2 * time.Minute})
	stand("c")
	equal(t, places("b"), 1) // c removes every place that ran out
	must(s.Cancel(bg, "task.a", lead, clock()))(t)
	all.Wait()
	equal(t, []string{<-order, <-order}, []string{"b", "c"})
}

func TestARefusalThatWaitingCannotChangeIsGivenAtOnce(t *testing.T) {
	t.Parallel()
	s := open(t, Limits{MaxWaiting: 1}).s
	tasks(t, s, "a", "b", "c")
	add(t, s, readTask("r"))
	hold(t, s, "a", 3600_000)
	fails[Lease](t, "read_only_task_has_no_lease")(wait(bg, s, "r", Line{}))
	fails[Lease](t, "wrong_profile")(LeaseWhenFree(bg, s, "task.b", Want{Worktree: shared, Actor: Actor{writer.ID, "security-reviewer", "model"}, TTLMS: 60000}, inLine(Line{})))
	fails[Lease](t, "wrong_state")(wait(bg, s, "a", Line{}))
	fails[Lease](t, "unknown_task")(wait(bg, s, "none", Line{}))
	b := later(func() (Lease, error) { return wait(bg, s, "b", Line{}) })
	queued(t, s, 1)
	fails[Lease](t, "task_is_waiting")(wait(bg, s, "b", Line{}))
	_, err := wait(bg, s, "c", Line{})
	equal(t, kindCode(err), "unavailable:queue_is_full")
	end(t, s, "b")
	refused(t, (<-b).err, "wrong_state")
}

func TestAnotherWorktreeWithOverlappingFilesWaitsToo(t *testing.T) {
	t.Parallel()
	s := open(t, Limits{}).s
	add(t, s, task("a", writes("src/x/")), task("b", writes("src/x/inner/")), task("c", writes("src/y/")))
	must(lease(s, "task.a", "wt.1", writer, 3600_000, wall()))(t)
	in := func(id, worktree string) (Lease, error) {
		return LeaseWhenFree(bg, s, id, Want{Worktree: worktree, Actor: writer, TTLMS: 60000}, inLine(Line{}))
	}
	b := later(func() (Lease, error) { return in("task.b", "wt.2") })
	equal(t, must(in("task.c", "wt.3"))(t).Worktree, "wt.3")
	time.Sleep(30 * time.Millisecond)
	equal(t, get(t, s, "task.b").State, Scoped)
	end(t, s, "a")
	r := <-b
	check(t, r.err)
	equal(t, r.l.Worktree, "wt.2")
}

func TestAskingChangesNothingProtectedAndARestoreEmptiesTheQueue(t *testing.T) {
	t.Parallel()
	o := open(t, Limits{})
	s, want := o.s, Want{Worktree: shared, Actor: writer, TTLMS: 3600_000}
	tasks(t, s, "a", "b")
	must(s.Lease(bg, "task.a", want, at(1)))(t)
	before := string(bytesOf(t, o.o.Anchor))
	want.Ticket = must(s.Enqueue(bg, "task.b", shared, writer, 1e6, at(1)))(t)
	equal(t, len(must(s.Sweep(bg, at(2)))(t)), 0)
	fails[Lease](t, "worktree_is_leased")(s.Lease(bg, "task.b", want, at(2)))
	equal(t, must(s.Turn(bg, "task.b", want, at(2)))(t).Refusal.Code, "worktree_is_leased")
	equal(t, string(bytesOf(t, o.o.Anchor)), before)
	backup := filepath.Join(filepath.Dir(o.file), "old.sqlite")
	copyFile(t, o.file, backup)
	must(s.Cancel(bg, "task.a", lead, at(3)))(t)
	old := must(Open(bg, backup, o.o))(t)
	defer func() { _ = old.Close() }()
	fails[[]string](t, "store_rolled_back")(old.Sweep(bg, at(4)))
	fails[int64](t, "store_rolled_back")(old.Enqueue(bg, "task.b", "wt.9", writer, 100, at(4)))
	fails[Lease](t, "store_rolled_back")(old.Lease(bg, "task.b", want, at(4)))
	check(t, old.AdoptRestored(bg, human(must(old.Rollback(bg))(t), "allow", "evidence"), at(5)))
	equal(t, must(old.Stay(bg, want.Ticket, 100, at(5)))(t), false)
}

func TestARunCanWaitForItsWorktree(t *testing.T) {
	t.Parallel()
	s := open(t, Limits{}).s
	tasks(t, s, "a", "b")
	hold(t, s, "a", 3600_000)
	fake := authoritytest.New(wall)
	r := Run{Store: s, Authority: fake, Leases: fake, ID: "task.b", Actor: writer, Worktree: shared, Clock: wall, Steps: reviewed(func(context.Context, *Job) (any, error) { return doc{"patch": 1}, nil })}
	fails[Outcome](t, "worktree_is_leased")(RunTask(bg, r))
	fake.Halt(true)
	fails[Outcome](t, "halted")(RunTask(bg, r))
	fake.Halt(false)
	r.Wait = 20 * time.Second
	done := make(chan error, 1)
	var out Outcome
	go func() { var err error; out, err = RunTask(bg, r); done <- err }()
	eventually(t, "in line", func() bool { n, err := count(s, "SELECT COUNT(*) FROM waiters"); return err == nil && n == 1 })
	end(t, s, "a")
	check(t, <-done)
	equal(t, out.Task.State, Verified)
}

func TestThePauseGrowsAndHasALimit(t *testing.T) {
	t.Parallel()
	if pause(0, 0) >= pause(1, 0) || pause(1, 0) >= pause(1, 3) || pause(500, 500) != pauseLast {
		t.Error("wrong pause")
	}
}

// reviewed are steps with two reviewers that pass everything. The receipt names the writer of this run.
func reviewed(work func(context.Context, *Job) (any, error)) Steps { return reviewedFor(writer, work) }

func reviewedFor(author Actor, work func(context.Context, *Job) (any, error)) Steps {
	now := func(g Given) Given { // the real clock is later than the synthetic decisions
		d := with(g.Decision.(doc), doc{"id": "decision." + wire.MustDigest(g.Decision)[:12], "expires_at": "2099-01-01T00:00:00.000Z"})
		g.Decision = d
		return g
	}
	return Steps{
		Work: work,
		Verify: Reviewer{verifier.ID, func(_ context.Context, c Case) (Given, error) {
			g := verify(c.Task, c.Digest, "allow")
			change := doc{"author": who(author)}
			if c.Task.Mode == ReadOnly {
				change["subject"] = doc{"kind": "task", "digest": c.Digest}
			}
			g.Receipt = with(g.Receipt.(doc), change)
			return now(taskBound(g, c.Task.ID)), nil
		}},
		Security: Reviewer{security.ID, func(_ context.Context, c Case) (Given, error) {
			return now(taskBound(secure(c.Digest, "allow"), c.Task.ID)), nil
		}},
	}
}

// taskBound makes the decision of each task a different one, also for equal patches.
func taskBound(g Given, id string) Given {
	g.Decision = with(g.Decision.(doc), doc{"id": "decision." + id})
	return g
}

var _ bridge.Leases = (*authoritytest.Fake)(nil)
