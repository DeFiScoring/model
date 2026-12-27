package planning

import (
	"fmt"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/planning/synthetic"
)

// BenchmarkPlanning measures the parts of the planner at 1,640 records and at twice as many.
func BenchmarkPlanning(b *testing.B) {
	for _, n := range []int{1640, 3280} {
		g := must[*synthetic.Backlog](b)(synthetic.Generate(synthetic.Options{Seed: 11, Issues: n * 61 / 100, Pulls: n * 39 / 100}))
		dir := b.TempDir()
		built := must[synthetic.Built](b)(g.BuildRepository(b.Context(), dir))
		in := must[Input](b)(ReadInput(must[[]byte](b)(g.Input(built.SHAs))))
		facts := must[*Facts](b)(ReadRepository(b.Context(), ReadOptions{Clone: dir, Repo: synthetic.Repo, Rev: built.Head, HistoryLimit: 20000}))
		s := must[*Snapshot](b)(Normalize(in))
		items, external := BacklogItems(s)
		b.Run(fmt.Sprintf("normalize/%d", n), func(b *testing.B) {
			for b.Loop() {
				must[*Snapshot](b)(Normalize(in))
			}
		})
		b.Run(fmt.Sprintf("reconcile/%d", n), func(b *testing.B) {
			for b.Loop() {
				must[*Reconciled](b)(Reconcile(b.Context(), s, facts, ReconcileOptions{}))
			}
		})
		b.Run(fmt.Sprintf("schedule/%d", n), func(b *testing.B) {
			for b.Loop() {
				must[*Planned](b)(Schedule(items, ScheduleOptions{External: external}))
			}
		})
	}
}
