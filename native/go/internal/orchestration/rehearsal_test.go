package orchestration

import (
	"context"
	"fmt"
	"sync"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/orchestration/authoritytest"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

func TestSyntheticAssignmentRehearsal(t *testing.T) {
	for _, n := range []int{48, 96} {
		for _, interrupted := range []bool{false, true} {
			name := "calm"
			if interrupted {
				name = "interrupted"
			}
			t.Run(fmt.Sprintf("%d/%s", n, name), func(t *testing.T) { rehearseAssignments(t, n, interrupted) })
		}
	}
}

func rehearseAssignments(t *testing.T, n int, interrupted bool) {
	const retry, timeout = "task.job-003", "task.job-004"
	const canceled = "task.job-000"
	const secondProfile = "python-ml-engineer"
	workers := n / 6
	o := open(t, Limits{MaxRunning: int64(workers), MaxAttempts: 3, BackoffMS: 1, MaxTokens: 240, MaxProfile: map[string]int64{writer.Role: 3}})
	other := must(Open(bg, o.file, o.o))(t)
	t.Cleanup(func() { _ = other.Close() })
	tasks := make([]Task, 0, n)
	byID, places := map[string]Task{}, map[string]string{}
	for i := range n {
		x := fresh(fmt.Sprintf("job-%03d", i), func(x *Task) {
			x.Target.Repo = fmt.Sprintf("example/synthetic-%d", i%3)
			x.Budget.MaxTokens = int64(24 + (i%2)*40)
			if i%3 == 2 {
				x.Profile = secondProfile
			}
			if i%4 == 0 {
				x.Scope.Write = []string{"src/common/"}
			} else if i%4 == 1 {
				x.Scope.Write = []string{"src/common/item.txt"}
			}
			if (i == 1 || i == 2) && interrupted || i%8 == 7 {
				x.DependsOn = []string{fmt.Sprintf("task.job-%03d", i-1)}
			}
		})
		tasks = append(tasks, x)
		byID[x.ID], places[x.ID] = x, fmt.Sprintf("wt.%d", i%8)
	}
	must(o.s.Admit(bg, tasks, lead, wall()))(t)
	started := make(chan struct{})
	f, a := authoritytest.New(wall), newArena(t)
	var mu sync.Mutex
	attempts, firstWait, effects := map[string]int{}, map[string]float64{}, map[string]int{}
	var starts []string
	var from time.Time
	work := func(ctx context.Context, job *Job) (any, error) {
		id := job.Task.ID
		mu.Lock()
		starts = append(starts, id)
		attempts[id]++
		attempt := attempts[id]
		if attempt == 1 {
			firstWait[id] = float64(time.Since(from).Microseconds()) / 1000
		}
		mu.Unlock()
		if interrupted {
			switch {
			case id == canceled:
				close(started)
				<-ctx.Done()
				return nil, stopCause(ctx)
			case id == timeout:
				<-ctx.Done()
				return nil, stopCause(ctx)
			case id == retry && attempt == 1:
				return nil, wire.Fail(wire.Unavailable, "synthetic_retry")
			}
		}
		for _, prerequisite := range job.Task.DependsOn {
			pre, err := o.s.Get(ctx, prerequisite)
			if err != nil || pre.State != Verified {
				t.Errorf("%s started with prerequisite %s in %s: %v", id, prerequisite, pre.State, err)
			}
		}
		return job.Effect(ctx, "write", nil, func(ctx context.Context) (any, error) {
			defer a.enter(job)()
			mu.Lock()
			effects[id]++
			mu.Unlock()
			if !nap(ctx, 10*time.Millisecond, nil) {
				return nil, stopCause(ctx)
			}
			return doc{"patch": id}, nil
		})
	}
	plan := func(x Task) (Plan, error) {
		actor := writer
		if x.Profile == secondProfile {
			actor = Actor{ID: "actor.python", Role: secondProfile, Kind: "model"}
		}
		return Plan{Actor: actor, Worktree: places[x.ID], Steps: reviewedFor(actor, work)}, nil
	}
	from = time.Now()
	var dispatchers []*Dispatcher
	for _, s := range []*Store{o.s, other} {
		d := dispatcher(t, s, f, plan, func(c *Config) { c.Workers, c.StepTimeout = workers/2, 2*time.Second })
		check(t, d.Start(bg))
		dispatchers = append(dispatchers, d)
	}
	wantVerified := n
	if interrupted {
		select {
		case <-started:
		case <-time.After(20 * time.Second):
			t.Fatal("the task selected for cancellation never started")
		}
		_, err := dispatchers[0].Cancel(bg, canceled, lead)
		check(t, err)
		wantVerified -= 4
	}
	for deadline := time.Now().Add(60 * time.Second); ; time.Sleep(10 * time.Millisecond) {
		done := must(count(o.s, "SELECT COUNT(*) FROM tasks WHERE json_extract(doc, '$.state') = 'verified'"))(t)
		if done == int64(wantVerified) {
			break
		}
		if time.Now().After(deadline) {
			for _, x := range tasks {
				st := must(o.s.Status(bg, x.ID))(t)
				if st.Task.State != Verified {
					log := types(t, o.s, x.ID)
					t.Logf("%s in %s, attempts=%d, reason=%s, recent=%v", x.ID, st.Task.State, st.Attempts, reason(st.Task), log[max(0, len(log)-4):])
				}
			}
			t.Fatalf("verified %d of %d expected assignments", done, wantVerified)
		}
	}
	if interrupted {
		allIn(t, o.s, Expired, 3)
		allIn(t, o.s, AwaitingHuman, 1)
	}
	elapsed := time.Since(from)
	for _, d := range dispatchers {
		stopNow(t, d)
	}
	for _, x := range tasks {
		st := must(o.s.Status(bg, x.ID))(t)
		if st.Task.State == Verified {
			equal(t, effects[x.ID], 1)
		} else {
			equal(t, effects[x.ID], 0)
		}
		if interrupted && (x.ID == "task.job-001" || x.ID == "task.job-002") {
			equal(t, reason(st.Task), "dependency_failed")
			equal(t, st.Attempts, int64(0))
		}
	}
	if interrupted {
		equal(t, attempts[retry], 2)
		equal(t, attempts[timeout], 3)
		equal(t, reason(get(t, o.s, canceled)), "cancelled")
	}
	if a.most > workers {
		t.Errorf("peak of %d active writers exceeds %d workers", a.most, workers)
	}
	equal(t, len(f.Held()), 0)
	equal(t, len(must(o.s.Held(bg))(t)), 0)
	equal(t, must(count(o.s, "SELECT COUNT(*) FROM locks"))(t), int64(0))
	equal(t, must(count(o.s, "SELECT COUNT(*) FROM waiters"))(t), int64(0))
	order, seen := []string{}, map[string]bool{}
	for _, id := range starts {
		if !seen[id] && len(byID[id].DependsOn) == 0 {
			seen[id] = true
			order = append(order, id)
		}
	}
	overtakes := 0
	for i, id := range order {
		passed := 0
		for _, before := range order[:i] {
			if before > id && byID[before].Target.Repo == byID[id].Target.Repo {
				passed++
			}
		}
		overtakes = max(overtakes, passed)
	}
	waits := make([]float64, 0, len(firstWait))
	for _, ms := range firstWait {
		waits = append(waits, ms)
	}
	t.Logf("offered=%d verified=%d attempts=%d concurrent_writers=%d verified_per_s=%.2f first_start_p50_ms=%.1f first_start_p95_ms=%.1f first_start_max_ms=%.1f max_same_owner_overtakes=%d peak_mib=%d residual_leases=0 residual_waiters=0",
		n, wantVerified, len(starts), a.most, float64(wantVerified)/elapsed.Seconds(), quantile(waits, .5), quantile(waits, .95), quantile(waits, 1), overtakes, peakMiB())
}
