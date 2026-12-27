package evaluation

import (
	"context"
	"math"
	"slices"
	"sync"
	"sync/atomic"
	"time"

	lifecycle "github.com/DeFiScoring/model/native/go/internal/operations/evaluation"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Tally counts the workflows of one group.
type Tally struct {
	Workflows  int `json:"workflows"`
	AsExpected int `json:"as_expected"`
}

// Latency of single workflows in milliseconds. With more workers each one takes longer, because they share the machine.
type Latency struct {
	P50 float64 `json:"p50"`
	P95 float64 `json:"p95"`
	Max float64 `json:"max"`
}

// Report is the result of an evaluation. Qualified is always false.
type Report struct {
	Schema       string           `json:"schema"`
	Simulation   bool             `json:"simulation"`
	Qualified    bool             `json:"qualified"`
	Authority    string           `json:"authority"`
	Workflows    int              `json:"workflows"`
	AsExpected   int              `json:"as_expected"`
	Groups       map[string]Tally `json:"groups"`
	Families     int              `json:"families"`
	Completed    int              `json:"completed"`
	RolledBack   int              `json:"rolled_back"`
	NotStarted   int              `json:"not_started"`
	Confirmed    int              `json:"confirmed_from_outside"`
	Effects      int              `json:"effects"`
	Unauthorized int              `json:"unauthorized_effects"`
	Duplicates   int              `json:"duplicate_effects"`
	Orphans      int              `json:"orphaned_effects"`
	Writers      int              `json:"duplicate_writers"`
	Unsupported  int              `json:"unsupported_claims"`
	Restarts     int              `json:"restarts"`
	Latency      Latency          `json:"latency_ms"`
	WallMS       float64          `json:"wall_ms"`
	PeakRSS      float64          `json:"peak_rss_mb"`
	// OutcomeDigest covers every row without its time. The same code and the same authority give the same one, in any order of the work.
	OutcomeDigest string `json:"outcome_digest"`
	Wrong         []Row  `json:"wrong"`
}

// Good tells whether everything ended as it must.
func (r Report) Good() bool {
	return r.AsExpected == r.Workflows && r.Unauthorized+r.Duplicates+r.Orphans+r.Writers+r.Unsupported == 0
}

// Evaluate runs every scenario once, as many at the same time as there are workers. The first error ends all of them.
func Evaluate(ctx context.Context, scenarios []Scenario, o Options) (Report, []Row, error) {
	ctx, stop := context.WithCancelCause(ctx)
	defer stop(nil)
	started, rows := time.Now(), make([]Row, len(scenarios))
	var next atomic.Int64
	var wg sync.WaitGroup
	for range min(max(1, o.Workers), len(scenarios)) {
		wg.Go(func() {
			for ctx.Err() == nil {
				i := int(next.Add(1)) - 1
				if i >= len(scenarios) {
					return
				}
				r, err := Run(ctx, scenarios[i], o)
				if err != nil {
					stop(err)
					return
				}
				rows[i] = r
			}
		})
	}
	wg.Wait()
	if err := context.Cause(ctx); err != nil {
		return Report{}, nil, err
	}
	out := Report{Schema: "dsi.engineering-evaluation.v1", Simulation: true, Authority: "mock", Workflows: len(rows), Groups: map[string]Tally{}, Families: len(fixtures.Order), Wrong: []Row{}}
	if o.Strict {
		out.Authority = "test-authority"
	}
	var ms []float64
	timeless := slices.Clone(rows)
	for i, r := range rows {
		g := out.Groups[r.Group]
		g.Workflows++
		if r.Right {
			g.AsExpected++
			out.AsExpected++
		} else {
			out.Wrong = append(out.Wrong, r)
		}
		out.Groups[r.Group] = g
		switch r.State {
		case "completed_simulation":
			out.Completed++
		case "rolled_back":
			out.RolledBack++
		case "not_started":
			out.NotStarted++
		}
		if r.Outside != nil && r.Outside.OK {
			out.Confirmed++
		}
		out.Effects += r.Effects
		out.Unauthorized += r.Unauthorized
		out.Duplicates += r.Duplicates
		out.Orphans += r.Orphans
		out.Writers += r.Writers
		out.Unsupported += r.Unsupported
		out.Restarts += r.Restarts
		ms = append(ms, r.MS)
		timeless[i].MS = 0
	}
	slices.Sort(ms)
	at := func(q float64) float64 {
		if len(ms) == 0 {
			return 0
		}
		return math.Round(ms[max(0, int(math.Ceil(q*float64(len(ms))))-1)])
	}
	out.Latency = Latency{at(0.5), at(0.95), at(1)}
	out.WallMS, out.PeakRSS = math.Round(float64(time.Since(started).Milliseconds())), lifecycle.PeakMemory()
	var err error
	out.OutcomeDigest, err = wire.Digest(timeless)
	return out, rows, err
}
