package worktree

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/orchestration"
	"github.com/DeFiScoring/model/native/go/internal/orchestration/authoritytest"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

func wall() int64 { return time.Now().UnixMilli() }

var (
	lead   = orchestration.Actor{ID: "actor.lead", Role: "lead-orchestrator", Kind: "tool"}
	writer = orchestration.Actor{ID: "actor.writer", Role: "typescript-cloudflare-engineer", Kind: "model"}
	later  = orchestration.Actor{ID: "actor.later", Role: writer.Role, Kind: "model"}
)

type world struct {
	t     *testing.T
	m     *Manager
	store *orchestration.Store
	fake  *authoritytest.Fake
	repo  gitread.Repo
	sha   string
}

func newWorld(t *testing.T) *world {
	t.Helper()
	s, err := orchestration.Open(bg, filepath.Join(t.TempDir(), "t.sqlite"), orchestration.Options{Anchor: filepath.Join(t.TempDir(), "a.json"), Limits: orchestration.Limits{MaxRunning: 32, BackoffMS: 1}})
	check(t, err)
	t.Cleanup(func() { _ = s.Close() })
	m, err := NewManager(filepath.Join(t.TempDir(), "trees"))
	check(t, err)
	repo, _, shas := synthetic(t, map[string]string{"a.txt": "a\n", "src/b.txt": "b", ".env": "SYNTHETIC=1", "gone.txt": "x"})
	return &world{t, m, s, authoritytest.New(wall), repo, shas[0]}
}

func (w *world) add(id string) {
	w.t.Helper()
	now := wire.FormatUTC(wall())
	_, err := w.store.Admit(bg, []orchestration.Task{{
		Schema: "dsi.task.v1", ID: "task." + id, Title: "Synthetic", Goal: "Repair.", Profile: writer.Role, Mode: orchestration.Write, State: orchestration.Proposed,
		Target: orchestration.Target{Repo: "example/synthetic", BaseSHA: w.sha}, Scope: orchestration.Scope{Read: []string{"src/"}, Write: []string{id + "/"}},
		Budget: orchestration.Budget{MaxSteps: 9, MaxWallMS: 60000, MaxFiles: 9, MaxChangedLines: 99}, CreatedAt: now, UpdatedAt: now,
	}}, lead, wall())
	check(w.t, err)
}

var errStop = errors.New("the test is over")

// with runs fn as the write step of a task. The run ends without a candidate, so there is no review.
func (w *world) with(id, worktree string, who orchestration.Actor, ttl time.Duration, fn func(context.Context, *orchestration.Job)) error {
	never := func(context.Context, orchestration.Case) (orchestration.Given, error) {
		return orchestration.Given{}, errStop
	}
	_, err := orchestration.RunTask(bg, orchestration.Run{
		Store: w.store, Authority: w.fake, Leases: w.fake, ID: "task." + id, Actor: who, Worktree: worktree, Clock: wall, TTL: ttl, AuthorityTimeout: time.Second,
		Steps: orchestration.Steps{Work: func(ctx context.Context, j *orchestration.Job) (any, error) { fn(ctx, j); return nil, errStop }, Verify: orchestration.Reviewer{ID: "actor.v", Review: never}, Security: orchestration.Reviewer{ID: "actor.s", Review: never}},
	})
	return err
}

func (w *world) empty() {
	w.t.Helper()
	entries, err := os.ReadDir(w.m.dir)
	check(w.t, err)
	for _, e := range entries {
		if filepath.Ext(e.Name()) != ".lock" {
			w.t.Errorf("%s was left", e.Name())
		}
	}
}

// runner is a stand-in for the isolated runner. It works in the directory without any isolation, so it only fits a test.
type runner func(ctx context.Context, x Execution) error

func (r runner) Call(ctx context.Context, method string, in, out any) error {
	if method != OpExecute {
		return wire.Fail(wire.Usage, "unknown_method")
	}
	if err := r(ctx, in.(Execution)); err != nil {
		return err
	}
	*out.(*string) = "done"
	return nil
}

func edit(t *testing.T) runner {
	return func(_ context.Context, x Execution) error {
		put(t, x.Directory, "a.txt", 0o644, []byte("b\n"))
		put(t, x.Directory, "n/new.sh", 0o755, []byte("n"))
		return os.Remove(filepath.Join(x.Directory, "gone.txt"))
	}
}

func TestALeasedTreeRunsAndItsOutputIsAccepted(t *testing.T) {
	t.Parallel()
	w := newWorld(t)
	w.add("a")
	err := w.with("a", "wt.1", writer, time.Minute, func(ctx context.Context, j *orchestration.Job) {
		tree, err := w.m.Open(ctx, j, w.repo)
		check(t, err)
		equal(t, tree.Masked, []string{".env"})
		_, err = w.m.Open(ctx, j, w.repo)
		refused(t, err, "workspace_busy")
		for _, name := range []string{".git", ".env"} {
			if _, err := os.Lstat(filepath.Join(tree.Dir, name)); err == nil {
				t.Errorf("%s is there", name)
			}
		}
		out := ""
		check(t, tree.Execute(ctx, edit(t), "step.1", []string{"/usr/bin/true"}, &out))
		equal(t, out, "done")
		done, err := tree.Finish(ctx, HarvestOptions{})
		check(t, err)
		equal(t, done, map[string]any{"base_sha": w.sha, "files": []any{
			map[string]any{"path": "a.txt", "mode": "100644", "content": "b\n"}, map[string]any{"path": "gone.txt", "mode": nil, "content": nil}, map[string]any{"path": "n/new.sh", "mode": "100755", "content": "n"},
		}, "files_digest": wire.MustDigest(done.Files), "fencing_token": j.WriteLease().Token})
		_, err = tree.Finish(ctx, HarvestOptions{})
		refused(t, err, "worktree_closed")
		refused(t, tree.Execute(ctx, edit(t), "step.2", nil, &out), "worktree_closed")
		check(t, tree.Abandon())
		w.empty()
	})
	if !errors.Is(err, errStop) {
		t.Fatal(err)
	}
	calls := w.fake.Calls("")
	order := []string{}
	for _, c := range calls[len(calls)-4:] {
		order = append(order, c.Name)
	}
	equal(t, order, []string{"settle", "accept", "settle", "release"}) // of the execution, the output, the work, the lease
	a := w.fake.Calls("authorize")[1].Action
	equal(t, []any{a.Operation, a.Key, a.Revision, a.Subject, a.Paths, a.Lease != nil}, []any{OpExecute, "step.1", w.sha, "task.a", []string{"worktree/"}, true})
}

func TestNoGrantMeansNoExecution(t *testing.T) {
	t.Parallel()
	w := newWorld(t)
	w.add("a")
	ran := runner(func(context.Context, Execution) error { t.Error("it ran"); return nil })
	_ = w.with("a", "wt.1", writer, time.Minute, func(ctx context.Context, j *orchestration.Job) {
		tree, err := w.m.Open(ctx, j, w.repo)
		check(t, err)
		out := ""
		refused(t, tree.Execute(ctx, nil, "k", nil, &out), "runner_not_connected")
		w.fake.On = func(_ context.Context, c authoritytest.Call) error {
			if c.Name == "authorize" {
				return wire.Fail(wire.Refused, "budget_exhausted")
			}
			return nil
		}
		refused(t, tree.Execute(ctx, ran, "k", nil, &out), "budget_exhausted")
		w.fake.On, w.fake.Grant = nil, func(g bridge.Grant) bridge.Grant { g.ActionDigest = strings.Repeat("0", 64); return g }
		refused(t, tree.Execute(ctx, ran, "k", nil, &out), "grant_for_something_else")
		w.fake.Grant = nil
		w.fake.Halt(true)
		refused(t, tree.Execute(ctx, ran, "k", nil, &out), "halted")
		w.fake.Halt(false)
		w.fake.On = func(_ context.Context, c authoritytest.Call) error {
			if c.Name == "accept" {
				return wire.Fail(wire.Refused, "stale_token")
			}
			return nil
		}
		_, err = tree.Finish(ctx, HarvestOptions{})
		refused(t, err, "stale_token")
		w.empty() // refused output is gone as well
	})
}

func TestOneOperationAtATime(t *testing.T) {
	t.Parallel()
	w := newWorld(t)
	w.add("a")
	_ = w.with("a", "wt.1", writer, time.Minute, func(ctx context.Context, j *orchestration.Job) {
		tree, err := w.m.Open(ctx, j, w.repo)
		check(t, err)
		in, finish := make(chan struct{}), make(chan struct{})
		var all sync.WaitGroup
		all.Go(func() {
			out := ""
			if err := tree.Execute(ctx, runner(func(context.Context, Execution) error { close(in); <-finish; return nil }), "k", nil, &out); err != nil {
				t.Error(err)
			}
		})
		<-in
		out := ""
		refused(t, tree.Execute(ctx, edit(t), "k", nil, &out), "workspace_busy")
		_, err = tree.Finish(ctx, HarvestOptions{})
		refused(t, err, "workspace_busy")
		refused(t, tree.Abandon(), "workspace_busy")
		close(finish)
		all.Wait()
		check(t, tree.Abandon())
	})
	w.empty()
}

func TestAHaltStopsARunningExecution(t *testing.T) {
	t.Parallel()
	w := newWorld(t)
	w.add("a")
	returned := make(chan struct{})
	err := w.with("a", "wt.1", writer, 600*time.Millisecond, func(ctx context.Context, j *orchestration.Job) {
		defer close(returned)
		tree, err := w.m.Open(ctx, j, w.repo)
		check(t, err)
		out := ""
		err = tree.Execute(ctx, runner(func(ctx context.Context, _ Execution) error {
			w.fake.Halt(true)
			select {
			case <-ctx.Done():
			case <-time.After(20 * time.Second):
				t.Error("the halt did not stop it")
			}
			return wire.Fail(wire.Unavailable, "call_cancelled")
		}), "k", nil, &out)
		refused(t, err, "call_cancelled")
		_, err = tree.Finish(ctx, HarvestOptions{})
		if err == nil {
			t.Error("output was accepted after a halt")
		}
	})
	refused(t, err, "halted")
	<-returned // the run gives up at once, and does not wait for the step
	equal(t, len(w.fake.Calls("accept")), 0)
	w.empty()
}

func TestALostLeaseStopsTheExecutionAndTheNextWriterHasItsOwnTree(t *testing.T) {
	t.Parallel()
	w := newWorld(t)
	w.add("a")
	w.add("b")
	var old *Tree
	stopped := make(chan struct{})
	err := w.with("a", "wt.1", writer, 900*time.Millisecond, func(ctx context.Context, j *orchestration.Job) {
		defer close(stopped)
		tree, err := w.m.Open(ctx, j, w.repo)
		check(t, err)
		old = tree
		out := ""
		err = tree.Execute(ctx, runner(func(ctx context.Context, _ Execution) error {
			if _, err := w.store.Cancel(bg, "task.a", lead, wall()); err != nil {
				return err
			}
			<-ctx.Done()
			return wire.Fail(wire.Unavailable, "call_cancelled")
		}), "k", nil, &out)
		refused(t, err, "call_cancelled")
	})
	refused(t, err, "wrong_state")
	<-stopped
	time.Sleep(900 * time.Millisecond) // the lease of the authority was not given back, because the step could still run
	err = w.with("b", "wt.1", later, time.Minute, func(ctx context.Context, j *orchestration.Job) {
		tree, err := w.m.Open(ctx, j, w.repo)
		check(t, err)
		if tree.Dir == old.Dir {
			t.Error("two leases share a directory")
		}
		// The late worker gets nothing through, and does not remove the tree of its successor.
		out := ""
		refused(t, old.Execute(bg, edit(t), "k", nil, &out), "wrong_state")
		_, err = old.Finish(bg, HarvestOptions{})
		if err == nil {
			t.Error("late output was accepted")
		}
		if _, err := os.Lstat(filepath.Join(tree.Dir, "a.txt")); err != nil {
			t.Error(err)
		}
		_, err = tree.Finish(ctx, HarvestOptions{})
		check(t, err)
	})
	if !errors.Is(err, errStop) {
		t.Error(err)
	}
	w.empty()
}

func TestUnsafeOutputIsRefusedAndRemoved(t *testing.T) {
	t.Parallel()
	w := newWorld(t)
	for i, x := range []struct{ kind, name, code string }{
		{"link", "l", "output_symlink"}, {"dirlink", "d", "output_symlink"}, {"hard", "h", "output_special_file"}, {"setuid", "s", "output_special_file"}, {"fifo", "f", "output_special_file"},
		{"latin", "b", "output_binary"}, {"bad", ".git/config", "output_path_refused"}, {"many", "m", "output_too_large"},
	} {
		id := strconv.Itoa(i)
		w.add(id)
		_ = w.with(id, "wt."+id, writer, time.Minute, func(ctx context.Context, j *orchestration.Job) {
			tree, err := w.m.Open(ctx, j, w.repo)
			check(t, err)
			odd(t, tree.Dir, x.kind, x.name)
			_, err = tree.Finish(ctx, HarvestOptions{Files: 10})
			refused(t, err, x.code)
		})
	}
	w.empty()
	equal(t, len(w.fake.Calls("accept")), 0)
}

func TestParallelTreesStayApart(t *testing.T) {
	t.Parallel()
	w := newWorld(t)
	var all sync.WaitGroup
	for i := range 8 {
		id := strconv.Itoa(i)
		w.add(id)
		all.Go(func() {
			_ = w.with(id, "wt."+id, writer, time.Minute, func(ctx context.Context, j *orchestration.Job) {
				tree, err := w.m.Open(ctx, j, w.repo)
				if err != nil {
					t.Error(err)
					return
				}
				out := ""
				err = tree.Execute(ctx, runner(func(_ context.Context, x Execution) error {
					return os.WriteFile(filepath.Join(x.Directory, "id"), []byte(id), 0o600)
				}), "k", nil, &out)
				if err != nil {
					t.Error(err)
				}
				done, err := tree.Finish(ctx, HarvestOptions{})
				if err != nil || len(done.Files) != 1 || *done.Files[0].Content != id {
					t.Error(done, err)
				}
			})
		})
	}
	all.Wait()
	w.empty()
}

func TestASweepRemovesWhatACrashLeftAndKeepsLiveTrees(t *testing.T) {
	t.Parallel()
	w := newWorld(t)
	w.add("dead")
	w.add("live")
	// A crash leaves the tree. Here the step just forgets it.
	_ = w.with("dead", "wt.dead", writer, time.Minute, func(ctx context.Context, j *orchestration.Job) {
		tree, err := w.m.Open(ctx, j, w.repo)
		check(t, err)
		check(t, os.Chmod(filepath.Join(tree.Dir, "src"), 0o500)) //nolint:gosec // a command took away its own rights
	})
	half := filepath.Join(w.m.dir, strings.Repeat("0", 32)) // the crash came before the journal
	check(t, os.Mkdir(half, 0o700))
	check(t, os.WriteFile(filepath.Join(half, "lease.json"), []byte(`{"schema":`), 0o600))
	_ = w.with("live", "wt.live", writer, time.Minute, func(ctx context.Context, j *orchestration.Job) {
		tree, err := w.m.Open(ctx, j, w.repo)
		check(t, err)
		removed, kept, err := w.m.Sweep(ctx, w.store, wall())
		check(t, err)
		equal(t, []int{len(removed), len(kept)}, []int{2, 1})
		_, err = tree.Finish(ctx, HarvestOptions{})
		check(t, err)
	})
	w.empty()
	check(t, os.WriteFile(filepath.Join(w.m.dir, "other"), nil, 0o600))
	_, _, err := w.m.Sweep(bg, w.store, wall())
	refused(t, err, "state_dir_unexpected")
}

func TestAnOlderLeaseNeverReplacesANewerTree(t *testing.T) {
	t.Parallel()
	w := newWorld(t)
	w.add("a")
	place := w.m.place("wt.1")
	check(t, os.Mkdir(place, 0o700))
	check(t, writeJournal(place, journal{journalSchema, "wt.1", "task.x", "actor.x", 9, 9, w.sha}))
	_ = w.with("a", "wt.1", writer, time.Minute, func(ctx context.Context, j *orchestration.Job) {
		_, err := w.m.Open(ctx, j, w.repo)
		refused(t, err, "lease_not_current")
	})
	if readJournal(place) == nil {
		t.Error("the newer tree is gone")
	}
	_, err := NewManager("relative")
	refused(t, err, "state_dir_not_absolute")
}
