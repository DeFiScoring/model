package githubsnapshot_test

import (
	"path/filepath"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/githubsnapshot"
	"github.com/DeFiScoring/model/native/go/internal/orchestration"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

func TestAGitHubIssueBecomesAReadOnlyTaskThatOnlyTheOrchestratorAdmits(t *testing.T) {
	t.Parallel()
	ctx, p := t.Context(), githubsnapshot.SyntheticPacket(t)
	if p.Status != "ready" || p.Task == nil || p.Task.Mode != "read-only" {
		t.Fatal("no read-only plan", p.Status, p.BlockedBy)
	}
	raw, err := wire.Canonical(p.Task)
	if err != nil {
		t.Fatal(err)
	}
	task, err := orchestration.ParseTask(raw)
	if err != nil {
		t.Fatal(err)
	}
	now, ok := wire.UTCMillis(task.UpdatedAt)
	if !ok {
		t.Fatal("no time")
	}
	store, err := orchestration.Open(ctx, filepath.Join(t.TempDir(), "tasks.sqlite"), orchestration.Options{Anchor: filepath.Join(t.TempDir(), "anchor.json")})
	if err != nil {
		t.Fatal(err)
	}
	defer func() { _ = store.Close() }()
	refused := func(err error, code string) {
		t.Helper()
		if err == nil || wire.CodeOf(err) != code {
			t.Errorf("got %v, want %s", err, code)
		}
	}
	lead, model := orchestration.Actor{ID: "lead", Role: "lead-orchestrator", Kind: "tool"}, orchestration.Actor{ID: "lead", Role: "lead-orchestrator", Kind: "model"}

	// A reader cannot put its own work into the queue. The orchestrator proposes it again as new.
	_, err = store.Propose(ctx, task, lead, now)
	refused(err, "task_not_new")
	task.State = "proposed"
	_, err = store.Propose(ctx, task, model, now)
	refused(err, "only_the_orchestrator_adds_tasks")
	if _, err := store.Propose(ctx, task, lead, now); err != nil {
		t.Fatal(err)
	}
	if _, err := store.Accept(ctx, task.ID, lead, now); err != nil {
		t.Fatal(err)
	}
	analyst := orchestration.Actor{ID: "actor.analyst", Role: "repository-analyst", Kind: "model"}
	if _, err := store.Start(ctx, task.ID, analyst, 0, now); err != nil {
		t.Fatal(err)
	}
	_, err = store.BeginEffect(ctx, task.ID, analyst, 0, "write", map[string]any{}, now)
	refused(err, "read_only_task_cannot_write")
}
