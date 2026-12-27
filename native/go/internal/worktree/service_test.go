//go:build isolation && authority

package worktree

import (
	"context"
	"errors"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/bridge/servicetest"
	"github.com/DeFiScoring/model/native/go/internal/orchestration"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// real runs fn as the write step of a task with the real authority (#114). Its runner is the real one (#115).
func (w *world) real(s *servicetest.World, ttl time.Duration, fn func(ctx context.Context, tree *Tree)) error {
	w.t.Helper()
	w.addFor("a", orchestration.Actor(servicetest.Writer))
	ran := false
	r := s.Remote("worker")
	never := func(context.Context, orchestration.Case) (orchestration.Given, error) {
		return orchestration.Given{}, errStop
	}
	_, err := orchestration.RunTask(bg, orchestration.Run{
		Store: w.store, Authority: r, Leases: r, ID: "task.a", Actor: orchestration.Actor(servicetest.Writer), Worktree: "wt.1", Clock: wall, StepTimeout: time.Minute, TTL: ttl,
		Steps: orchestration.Steps{Verify: orchestration.Reviewer{ID: "actor.v", Review: never}, Security: orchestration.Reviewer{ID: "actor.s", Review: never}, Work: func(ctx context.Context, j *orchestration.Job) (any, error) {
			tree, err := w.m.Open(ctx, j, w.repo)
			check(w.t, err)
			ran = true
			fn(ctx, tree)
			return nil, errStop
		}},
	})
	if !ran {
		w.t.Fatal("the writer did not run", err)
	}
	return err
}

// jailed ends before the message about it does.
func jailed(line string) Command {
	c := sh(line)
	c.Limits = map[string]int64{"wall_ms": 20_000}
	return c
}

func hiddenWorld(t *testing.T) *world {
	w := newWorld(t)
	repo, _, shas := synthetic(t, map[string]string{"a.txt": "a\n", "run.sh": "echo x", ".env": "SYNTHETIC=1", "eval/HoldOut/x": "canary", "own/x": "canary"})
	w.repo, w.sha, w.m.LeaveOut = repo, shas[0], []string{"own/"}
	return w
}

func TestJobsInTheRealJail(t *testing.T) {
	t.Parallel()
	w, s := hiddenWorld(t), servicetest.New(t)
	runner := s.Runner(w.repo.Dir, "own/")
	var made []Change
	err := w.real(s, 0, func(ctx context.Context, tree *Tree) {
		put(t, tree.Dir, "new/b.txt", 0o644, []byte("b\n"))
		r, err := tree.Execute(ctx, runner, jailed("ls -A . new; cat a.txt new/b.txt; rm a.txt; mkdir a.txt; cp run.sh a.txt/c; exit 3"))
		check(t, err)
		refused(t, r.Err(), "command_failed")
		equal(t, r.Stdout, ".:\na.txt\nnew\nrun.sh\n\nnew:\nb.txt\na\nb\n") // and nothing hidden
		// The next job starts with what this one left.
		r, err = tree.Execute(ctx, runner, jailed("cat a.txt/c && test -x a.txt/c && echo d > d.txt"))
		check(t, err)
		check(t, r.Err())
		equal(t, r.Stdout, "echo x")
		c := jailed("while :; do echo xxxxxxxxxxxxxxxxxxxxxxxxxxxxxxx; done")
		r, err = tree.Execute(ctx, runner, c)
		check(t, err)
		refused(t, r.Err(), "output_limit")
		_, err = tree.Execute(ctx, runner, jailed("cp -s /work/run.sh l"))
		refused(t, err, "output_symlink")
		done, err := tree.Finish(ctx, HarvestOptions{})
		check(t, err)
		made = done.Files
		names := []string{}
		for _, c := range made {
			names = append(names, c.Path)
		}
		equal(t, names, []string{"a.txt", "a.txt/c", "d.txt", "new/b.txt"})
	})
	if !errors.Is(err, errStop) {
		t.Fatal(err)
	}
	w.empty()

	// A verifier opens a session of its own and runs the candidate without a lease.
	r := s.Remote("worker")
	v, err := r.Open(bg, bridge.Opening{Actor: servicetest.Verifier, Purpose: "verify", Task: "task.a", TTLMS: 600_000})
	check(t, err)
	base, err := ReadRevision(bg, w.repo, w.sha, w.m.LeaveOut)
	check(t, err)
	got, err := Check(bg, runner, v, base, made, jailed("cat d.txt new/b.txt; echo x > left"), w.m.LeaveOut)
	check(t, err)
	check(t, got.Err())
	equal(t, []any{got.Stdout, len(got.Changes)}, []any{"d\nb\n", 0})
	// Another rule about what is left out is another tree.
	base, err = ReadRevision(bg, w.repo, w.sha, nil)
	check(t, err)
	_, err = Check(bg, runner, v, base, nil, jailed("true"), nil)
	refused(t, err, "tree_mismatch")
	s.Halt()
	base, err = ReadRevision(bg, w.repo, w.sha, w.m.LeaveOut)
	check(t, err)
	_, err = Check(bg, runner, v, base, nil, jailed("true"), w.m.LeaveOut)
	refused(t, err, "halted")
	if open, _ := s.Command("status")["open"].([]any); len(open) != 0 {
		t.Error("work is still open at the authority", open)
	}
}

// Go and the runner leave out the same paths of the shared list. One path more or less would be another tree, which the runner refuses.
func TestTheRealJailHoldsNoPathOfTheSharedList(t *testing.T) {
	t.Parallel()
	held, open := sharedList(t)
	files := map[string]string{}
	for _, p := range held {
		files[p] = "canary"
	}
	for _, p := range open {
		files[p] = "fine"
	}
	repo, _, shas := synthetic(t, files)
	s := servicetest.New(t)
	v, err := s.Remote("worker").Open(bg, bridge.Opening{Actor: servicetest.Verifier, Purpose: "verify", Task: "task.a", TTLMS: 600_000})
	check(t, err)
	base, err := ReadRevision(bg, repo, shas[0], nil)
	check(t, err)
	got, err := Check(bg, s.Runner(repo.Dir), v, base, nil, jailed(`list() { for f in "$1"/*; do if [ -d "$f" ]; then (list "$f"); else echo "$f:$(cat "$f")"; fi; done; }; list .`), nil)
	check(t, err)
	check(t, got.Err())
	lines := strings.Fields(got.Stdout)
	slices.Sort(lines)
	want := []string{}
	for _, p := range open {
		want = append(want, "./"+p+":fine")
	}
	slices.Sort(want)
	equal(t, lines, want)
}

func TestAHaltEndsAJobInTheRealJail(t *testing.T) {
	t.Parallel()
	w, s := hiddenWorld(t), servicetest.New(t)
	runner := s.Runner(w.repo.Dir, "own/")
	err := w.real(s, 0, func(ctx context.Context, tree *Tree) {
		at := time.Now()
		halt := time.AfterFunc(6*time.Second, s.Halt)
		defer halt.Stop()
		r, err := tree.Execute(ctx, runner, jailed("echo begun; sleep 19"))
		if took := time.Since(at); took > 15*time.Second {
			t.Errorf("it ended after %s", took)
		}
		if err == nil && r.Err() == nil {
			t.Error("the job ran to its end", r)
		}
		if took := time.Since(at); took < 5*time.Second {
			t.Error("it ended before the halt", took)
		}
		if code := wire.CodeOf(errors.Join(err, r.Err())); code != "halted" {
			t.Error("it ended for another reason", code)
		}
		if _, err := tree.Finish(ctx, HarvestOptions{}); err == nil {
			t.Error("output was accepted after a halt")
		}
	})
	if err == nil {
		t.Error("the run ended well after a halt")
	}
	w.empty()
}
