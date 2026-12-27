//go:build authority

package worktree

import (
	"context"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/bridge/servicetest"
	"github.com/DeFiScoring/model/native/go/internal/orchestration"
)

// An execution in a leased tree with a grant of the real authority service (#114).
func TestATreeRunsWithTheRealService(t *testing.T) {
	t.Parallel()
	w := newWorld(t)
	w.add("a")
	s := servicetest.New(t)
	real := s.Remote("worker")
	never := orchestration.Reviewer{ID: "actor.v", Review: func(context.Context, orchestration.Case) (orchestration.Given, error) {
		return orchestration.Given{}, errStop
	}}
	security := never
	security.ID = "actor.s"
	_, err := orchestration.RunTask(bg, orchestration.Run{
		Store: w.store, Authority: real, Leases: real, ID: "task.a", Actor: orchestration.Actor(servicetest.Writer), Worktree: "wt.1", Clock: wall, StepTimeout: time.Minute,
		Steps: orchestration.Steps{Verify: never, Security: security, Work: func(ctx context.Context, j *orchestration.Job) (any, error) {
			tree, err := w.m.Open(ctx, j, w.repo)
			check(t, err)
			out := ""
			check(t, tree.Execute(ctx, edit(t), "step.1", []string{"/usr/bin/true"}, &out))
			equal(t, out, "done")
			s.Halt()
			refused(t, tree.Execute(ctx, edit(t), "step.2", nil, &out), "halted")
			_, err = tree.Finish(ctx, HarvestOptions{})
			refused(t, err, "halted")
			return nil, errStop
		}},
	})
	if err == nil {
		t.Error("the run ended well after a halt")
	}
	w.empty()
}
