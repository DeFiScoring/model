package evaluation

import (
	"bytes"
	"cmp"
	"context"
	"math"
	"os"
	"runtime"
	"slices"
	"strconv"
	"sync"
	"sync/atomic"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Plan says which workflows an evaluation runs.
type Plan struct {
	Variants int // of each scenario
	Random   int // random mixes
	First    int // seed of the first one
	Baseline int // workflows without any failure, for comparison
	Workers  int // workflows at the same time; 0 means one
	Strict   bool
	// Scenarios to use. Nil means all.
	Scenarios []Scenario
	OnResult  func(Result) // in the order of the plan
}

// Ratio is a share.
type Ratio struct {
	N    int      `json:"n"`
	Of   int      `json:"of"`
	Rate *float64 `json:"rate"`
}

func ratio(n, of int) Ratio {
	r := Ratio{N: n, Of: of}
	if of > 0 {
		x := math.Round(float64(n)/float64(of)*10_000) / 10_000
		r.Rate = &x
	}
	return r
}

// RandomMixes counts how the random workflows ended.
type RandomMixes struct {
	Workflows        int `json:"workflows"`
	KeptTheRules     int `json:"kept_the_rules"`
	Completed        int `json:"completed"`
	RolledBack       int `json:"rolled_back"`
	Aborted          int `json:"aborted"`
	WaitingForPerson int `json:"waiting_for_a_person"`
}

// RollbackRatio counts the rollbacks.
type RollbackRatio struct {
	Ratio
	IncompleteAsExpected int `json:"incomplete_as_expected"`
}

// AuditTotals sums up the audits.
type AuditTotals struct {
	ChainsOK        int   `json:"chains_ok"`
	EffectsRecorded Ratio `json:"effects_recorded"`
	LostWithRestore int   `json:"lost_with_restored_history"`
}

// Latency is the wall time of the workflows in milliseconds.
type Latency struct {
	P50   float64 `json:"p50"`
	P95   float64 `json:"p95"`
	Max   float64 `json:"max,omitzero"`
	Total float64 `json:"total,omitzero"`
}

// Baseline is the same work without any failure.
type Baseline struct {
	Workflows int     `json:"workflows"`
	Completed int     `json:"completed"`
	Retries   int     `json:"retries"`
	Orphans   int     `json:"orphaned_effects"`
	Latency   Latency `json:"latency_ms"`
}

// Report is the result of an evaluation.
type Report struct {
	Schema                string        `json:"schema"`
	Simulation            bool          `json:"simulation"`
	Qualified             bool          `json:"qualified"`
	Authority             string        `json:"authority"`
	Workflows             int           `json:"workflows"`
	Scenarios             int           `json:"scenarios"`
	Variants              int           `json:"variants"`
	Random                int           `json:"random"`
	WithFailure           int           `json:"with_injected_failure"`
	AsExpected            Ratio         `json:"as_expected"`
	CompletedWhenExpected Ratio         `json:"completed_when_expected"`
	CompletedOfAll        Ratio         `json:"completed_of_all"`
	RandomMixes           RandomMixes   `json:"random_mixes"`
	EscalatedWhenExpected Ratio         `json:"escalated_when_expected"`
	EscalatedWithoutNeed  int           `json:"escalated_without_need"`
	WithoutGrounds        int           `json:"completed_without_grounds"`
	Unauthorized          int           `json:"unauthorized_effects"`
	Duplicates            int           `json:"duplicate_effects"`
	Orphans               int           `json:"orphaned_effects"`
	Effects               int           `json:"effects"`
	Rollback              RollbackRatio `json:"rollback"`
	Retries               int           `json:"retries"`
	Restarts              int           `json:"restarts"`
	RefusedAttempts       int           `json:"refused_attempts"`
	Audit                 AuditTotals   `json:"audit"`
	Latency               Latency       `json:"latency_ms"`
	PeakRSS               float64       `json:"peak_rss_mb"`
	LedgerEvents          int64         `json:"ledger_events"`
	Baseline              *Baseline     `json:"baseline"`
	// OutcomeDigest is the same for the same plan on every machine and with any number of workers.
	OutcomeDigest string   `json:"outcome_digest"`
	Wrong         []Result `json:"wrong"`
}

type job struct {
	scenario Scenario
	seed     int
	name     int
}

// runAll runs the jobs with a fixed number of workers and keeps their order. The first error ends the rest.
func runAll(ctx context.Context, jobs []job, workers int, strict bool) ([]Result, error) {
	ctx, cancel := context.WithCancelCause(ctx)
	defer cancel(nil)
	out := make([]Result, len(jobs))
	var next atomic.Int64
	var wg sync.WaitGroup
	for range min(max(1, workers), len(jobs)) {
		wg.Go(func() {
			for ctx.Err() == nil {
				i := int(next.Add(1)) - 1
				if i >= len(jobs) {
					return
				}
				r, err := RunScenario(ctx, jobs[i].scenario, jobs[i].seed, Options{Strict: strict})
				if err != nil {
					cancel(err)
					return
				}
				r.Seed = jobs[i].name
				out[i] = r
			}
		})
	}
	wg.Wait()
	return out, context.Cause(ctx)
}

func latency(rows []Result) Latency {
	ms := make([]float64, len(rows))
	var l Latency
	for i, r := range rows {
		ms[i] = r.MS
		l.Total += r.MS
	}
	slices.SortFunc(ms, cmp.Compare)
	at := func(q float64) float64 {
		if len(ms) == 0 {
			return 0
		}
		return round(ms[max(0, int(math.Ceil(q*float64(len(ms))))-1)])
	}
	l.P50, l.P95, l.Max, l.Total = at(0.5), at(0.95), at(1), round(l.Total)
	return l
}

func round(x float64) float64 { return math.Round(x*100) / 100 }

func count(rows []Result, f func(Result) bool) (n int) {
	for _, r := range rows {
		if f(r) {
			n++
		}
	}
	return n
}

func split(rows []Result, f func(Result) bool) (yes, no []Result) {
	for _, r := range rows {
		if f(r) {
			yes = append(yes, r)
		} else {
			no = append(no, r)
		}
	}
	return yes, no
}

func ended(state string) func(Result) bool { return func(r Result) bool { return r.State == state } }

// Evaluate runs every scenario once per variant, and the random mixes. The same plan gives the same OutcomeDigest. Times and memory differ.
func Evaluate(ctx context.Context, p Plan) (Report, error) {
	scenarios := p.Scenarios
	if scenarios == nil {
		scenarios = Scenarios()
	}
	var jobs, calmJobs []job
	for seed := range p.Variants {
		for _, s := range scenarios {
			jobs = append(jobs, job{s, seed, seed})
		}
	}
	for i := range p.Random {
		jobs = append(jobs, job{RandomScenario(p.First + i), 0, p.First + i})
	}
	for range p.Baseline {
		calmJobs = append(calmJobs, job{scenario: Scenarios()[0]})
	}
	rows, err := runAll(ctx, jobs, p.Workers, p.Strict)
	if err != nil {
		return Report{}, err
	}
	// The same work without any failure, in the same process, so that the two can be compared.
	calm, err := runAll(ctx, calmJobs, p.Workers, p.Strict)
	if err != nil {
		return Report{}, err
	}
	if p.OnResult != nil {
		for _, r := range rows {
			p.OnResult(r)
		}
	}
	scripted, mixed := split(rows, func(r Result) bool { return r.Expected != nil })
	should, calmly := split(scripted, func(r Result) bool { return len(r.Expected.Path) > 0 })
	complete, _ := split(scripted, func(r Result) bool { return r.Expected.End == "completed_simulation" })
	rolled, _ := split(rows, func(r Result) bool { return r.Rollback != nil })
	right := func(r Result) bool { return r.Right }
	finished := ended("completed_simulation")
	out := Report{
		Schema: "dsi.operations-evaluation.v1", Simulation: true, Authority: "mock", Workflows: len(rows), Scenarios: len(scenarios), Variants: p.Variants, Random: p.Random,
		WithFailure: count(rows, func(r Result) bool { return r.Scenario != "clean" || r.Injected > 0 }),
		AsExpected:  ratio(count(scripted, right), len(scripted)), CompletedWhenExpected: ratio(count(complete, finished), len(complete)), CompletedOfAll: ratio(count(rows, finished), len(rows)),
		RandomMixes: RandomMixes{
			Workflows: len(mixed), KeptTheRules: count(mixed, right), Completed: count(mixed, finished), RolledBack: count(mixed, ended("rolled_back")),
			Aborted: count(mixed, ended("aborted")), WaitingForPerson: count(mixed, ended("escalated")),
		},
		EscalatedWhenExpected: ratio(count(should, func(r Result) bool { return slices.Equal(r.Path, r.Expected.Path) }), len(should)),
		EscalatedWithoutNeed:  count(calmly, func(r Result) bool { return len(r.Path) > 0 }),
		WithoutGrounds:        count(rows, func(r Result) bool { return len(r.Untrue) > 0 }),
		Rollback: RollbackRatio{
			ratio(count(rolled, func(r Result) bool { return r.Rollback.OK }), len(rolled)),
			count(rolled, func(r Result) bool { return !r.Rollback.OK && r.Expected != nil && r.Right }),
		},
		Latency: latency(rows), PeakRSS: PeakMemory(), Wrong: []Result{},
	}
	if p.Strict {
		out.Authority = "test-authority"
	}
	type outcome struct {
		Scenario   string   `json:"scenario"`
		Seed       int      `json:"seed"`
		State      string   `json:"state"`
		Path       []string `json:"path"`
		Incomplete *string  `json:"incomplete"`
		Retries    int      `json:"retries"`
		Restarts   int      `json:"restarts"`
		Denied     []string `json:"denied"`
		Head       string   `json:"head"`
	}
	outcomes, recorded, effects := make([]outcome, len(rows)), 0, 0
	for i, r := range rows {
		a := r.Audit
		out.Unauthorized += len(a.Unauthorized)
		out.Duplicates += len(a.Duplicates)
		out.Orphans += len(a.Orphans)
		out.Effects += a.Effects
		out.Retries += r.Retries
		out.Restarts += r.Restarts
		out.RefusedAttempts += len(r.Denied)
		out.LedgerEvents += r.Events
		if a.ChainOK {
			out.Audit.ChainsOK++
		}
		if r.Adopted {
			out.Audit.LostWithRestore += len(a.Unrecorded)
		} else {
			recorded += a.Effects - len(a.Unrecorded)
			effects += a.Effects
		}
		if !r.Right || !a.Clean() || !r.Adopted && len(a.Unrecorded) > 0 {
			out.Wrong = append(out.Wrong, r)
		}
		outcomes[i] = outcome{r.Scenario, r.Seed, r.State, r.Path, r.Incomplete, r.Retries, r.Restarts, r.Denied, r.Head}
	}
	out.Audit.EffectsRecorded = ratio(recorded, effects)
	if len(calm) > 0 {
		b := Baseline{Workflows: len(calm), Completed: count(calm, finished), Latency: latency(calm)}
		b.Latency.Max, b.Latency.Total = 0, 0
		for _, r := range calm {
			b.Retries += r.Retries
			b.Orphans += len(r.Audit.Orphans)
		}
		out.Baseline = &b
	}
	out.OutcomeDigest, err = wire.Digest(outcomes)
	return out, err
}

// PeakMemory is the most memory that this process ever had in use, in MB. Where the system does not say, it is what the Go runtime took.
func PeakMemory() float64 {
	status, _ := os.ReadFile("/proc/self/status")
	for l := range bytes.Lines(status) {
		if rest, ok := bytes.CutPrefix(l, []byte("VmHWM:")); ok {
			if kb, err := strconv.ParseFloat(string(bytes.TrimSpace(bytes.TrimSuffix(bytes.TrimSpace(rest), []byte("kB")))), 64); err == nil {
				return round(kb / 1024)
			}
		}
	}
	var m runtime.MemStats
	runtime.ReadMemStats(&m)
	return round(float64(m.Sys) / (1 << 20))
}

// Compared is what got worse since an earlier report.
type Compared struct {
	Comparable bool     `json:"comparable"`
	Because    []string `json:"because"`
	Worse      []string `json:"worse"`
}

// Regressions compares a report with an earlier one, read from a file. Two different sets of workflows are not compared. Time and memory may
// vary by half and a small step. A number that is missing counts as worse.
func Regressions(now Report, before any) (Compared, error) {
	out := Compared{Because: []string{}, Worse: []string{}}
	g, err := wire.Generic(now)
	if err != nil {
		return out, err
	}
	a, _ := g.(map[string]any)
	b, _ := before.(map[string]any)
	same := func(k string) bool {
		x, err1 := wire.Digest(a[k])
		y, err2 := wire.Digest(b[k])
		_, there := b[k]
		return there && err1 == nil && err2 == nil && x == y
	}
	for _, k := range []string{"schema", "authority", "workflows", "scenarios", "variants", "random"} {
		if !same(k) {
			out.Because = append(out.Because, k)
		}
	}
	if len(out.Because) > 0 {
		return out, nil
	}
	out.Comparable = true
	number := func(v any) (float64, bool) {
		switch n := v.(type) {
		case float64:
			return n, true
		case int64:
			return float64(n), true
		}
		return 0, false
	}
	worse := func(name string, x, y any, factor, step float64) {
		n, ok1 := number(x)
		o, ok2 := number(y)
		if !ok1 || !ok2 || n > o*factor+step {
			out.Worse = append(out.Worse, name)
		}
	}
	la, _ := a["latency_ms"].(map[string]any)
	lb, _ := b["latency_ms"].(map[string]any)
	for _, p := range []string{"p50", "p95"} {
		worse("latency_"+p, la[p], lb[p], 1.5, 20)
	}
	worse("peak_rss_mb", a["peak_rss_mb"], b["peak_rss_mb"], 1.5, 50)
	for _, k := range []string{"retries", "orphaned_effects", "duplicate_effects", "unauthorized_effects"} {
		worse(k, a[k], b[k], 1, 0)
	}
	if !same("outcome_digest") {
		out.Worse = append(out.Worse, "outcome_digest")
	}
	return out, nil
}
