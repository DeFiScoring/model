package planning

import (
	"encoding/json/jsontext"
	json "encoding/json/v2"
	"maps"
	"math"
	"regexp"
	"slices"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// PlanSchema and CheckpointSchema name the stored forms of a plan.
const (
	PlanSchema       = "dsi.work-plan.v1"
	CheckpointSchema = "dsi.plan-checkpoint.v1"
)

// Hours are the low, likely and high estimate of one item.
type Hours [3]float64

// noEstimate is used when an item has no estimate. The range is wide on purpose, and the plan says so.
var noEstimate = Hours{4, 16, 60}

var risks = []string{"low", "medium", "high"}

// Scopes are the paths that an item writes. nil means that nobody knows them yet, and an empty list means that it writes nothing.
type Scopes []string

// MarshalJSON writes null for unknown scopes.
func (s Scopes) MarshalJSON() ([]byte, error) {
	if s == nil {
		return []byte("null"), nil
	}
	return json.Marshal([]string(s))
}

// UnmarshalJSON keeps null and an empty list apart.
func (s *Scopes) UnmarshalJSON(b []byte) error {
	*s = nil
	if jsontext.Value(b).Kind() == 'n' {
		return nil
	}
	out := []string{}
	if err := json.Unmarshal(b, &out); err != nil {
		return err
	}
	*s = out
	return nil
}

func (s Scopes) writes() bool { return s == nil || len(s) > 0 }

// WorkItem is one piece of work before it has a place in a plan. DependenciesUnknown holds an item whose dependencies could not be read.
type WorkItem struct {
	ID                  string
	Title               string
	Deps                []string
	Write               Scopes
	Hours               *Hours
	Risk                string
	Work                string
	DependenciesUnknown bool
}

// Clash is why two items cannot be written at the same time. An unknown scope can touch anything.
type Clash struct {
	Reason string   `json:"reason"`
	Paths  []string `json:"paths"`
}

func clash(a, b Scopes) *Clash {
	if a == nil && b.writes() || b == nil && a.writes() {
		return &Clash{"write_scope_unknown", []string{}}
	}
	var paths []string
	for _, x := range a {
		for _, y := range b {
			if overlaps(x, y) {
				paths = append(paths, x, y)
			}
		}
	}
	if len(paths) == 0 {
		return nil
	}
	return &Clash{"same_files", sortedUnique(paths)}
}

// Review is a check that an item needs from somebody else.
type Review struct {
	Kind string `json:"kind"`
	Rule string `json:"rule"`
}

func reviewsFor(x WorkItem) []Review {
	need := []Review{{"verification", "not_an_author"}}
	if x.Risk == "high" || x.Risk == "medium" && x.Write == nil {
		need = append(need, Review{"security", "not_an_author_and_not_the_verifier"})
	}
	if x.Risk == "high" {
		need = append(need, Review{"human", "decides_before_merge"})
	}
	return need
}

// Delay is the first reason why an item that was ready had to wait.
type Delay struct {
	Reason string   `json:"reason"`
	With   *string  `json:"with"`
	Paths  []string `json:"paths"`
}

// Worktree is a proposal for the place of the work. It is no lease.
type Worktree struct {
	Name  string `json:"name"`
	Rule  string `json:"rule"`
	Scope Scopes `json:"scope"`
}

// PlanItem is one item with its place in the plan.
type PlanItem struct {
	ID          string    `json:"id"`
	Title       string    `json:"title"`
	Work        *string   `json:"work"`
	Deps        []string  `json:"deps"`
	Write       Scopes    `json:"write"`
	Hours       Hours     `json:"hours"`
	Estimated   bool      `json:"estimated"`
	Risk        string    `json:"risk"`
	Readiness   string    `json:"readiness"`
	WaitsFor    []string  `json:"waits_for"`
	SlackLikely *float64  `json:"slack_likely"`
	DelayedBy   *Delay    `json:"delayed_by"`
	Worktree    *Worktree `json:"worktree"`
	Reviews     []Review  `json:"reviews"`
}

// PlanConflict is two items that change the same files.
type PlanConflict struct {
	A      string   `json:"a"`
	B      string   `json:"b"`
	Reason string   `json:"reason"`
	Paths  []string `json:"paths"`
}

// PlanGroup is a set of items that start together.
type PlanGroup struct {
	Start float64  `json:"start"`
	Items []string `json:"items"`
}

// PlanHours sums the estimates. Nobody has validated them.
type PlanHours struct {
	PathLow               float64 `json:"path_low"`
	PathLikely            float64 `json:"path_likely"`
	PathHigh              float64 `json:"path_high"`
	WorkLow               float64 `json:"work_low"`
	WorkLikely            float64 `json:"work_likely"`
	WorkHigh              float64 `json:"work_high"`
	WithWriterLimitLikely float64 `json:"with_writer_limit_likely"`
	WithoutEstimate       int     `json:"without_estimate"`
	Validated             bool    `json:"validated"`
}

// Plan is an order of work with conflicts and reviews. It grants no lease and starts nothing.
type Plan struct {
	Schema       string            `json:"schema"`
	Context      map[string]string `json:"context"`
	MaxWriters   int               `json:"max_writers"`
	Order        []string          `json:"order"`
	Cycles       [][]string        `json:"cycles"`
	CriticalPath []string          `json:"critical_path"`
	Hours        PlanHours         `json:"hours"`
	Groups       []PlanGroup       `json:"groups"`
	Items        []PlanItem        `json:"items"`
	Conflicts    []PlanConflict    `json:"conflicts"`
}

// Planned is a plan with its digest.
type Planned struct {
	Plan   Plan   `json:"plan"`
	Digest string `json:"digest"`
}

// ScheduleOptions set the limits of a plan. External holds the state of dependencies outside the list: open, closed or unknown.
type ScheduleOptions struct {
	MaxWriters int // 0 means 3
	Done       []string
	External   map[string]string
	Context    map[string]string
}

type work struct {
	WorkItem
	hours       Hours
	wait        []string
	given       []string
	users       []*work
	held        bool
	start, end  [3]float64
	late        [3]float64
	missing     int
	begun       float64
	turn        int
	ended       bool
	delay       *Delay
	slack, tail float64
}

func hours2(n float64) float64 { return roundTo(n, 100) }

// criticalPath finds the earliest and latest times for one of the three estimates, without a limit for writers.
func criticalPath(order []*work, which int) (total float64) {
	for _, x := range order {
		x.end[which] = x.start[which] + x.hours[which]
		total = max(total, x.end[which])
		for _, u := range x.users {
			u.start[which] = max(u.start[which], x.end[which])
		}
	}
	for _, x := range slices.Backward(order) {
		x.late[which] = total
		for _, u := range x.users {
			x.late[which] = min(x.late[which], u.late[which]-u.hours[which])
		}
	}
	return total
}

// Schedule orders work items, finds conflicts and says what can run in parallel.
func Schedule(list []WorkItem, o ScheduleOptions) (*Planned, error) {
	if o.MaxWriters == 0 {
		o.MaxWriters = 3
	}
	if o.MaxWriters < 1 {
		return nil, wire.Fail(wire.Usage, "bad_max_writers")
	}
	ids, finished := make(map[string]bool, len(list)), setOf(o.Done)
	for _, x := range list {
		if ids[x.ID] {
			return nil, wire.Fail(wire.Usage, "duplicate_item")
		}
		ids[x.ID] = true
	}
	graph := make([]node[string], 0, len(list))
	for _, x := range list {
		ok := slices.Contains(risks, x.Risk)
		if h := x.Hours; h != nil {
			ok = ok && h[0] >= 0 && h[0] <= h[1] && h[1] <= h[2] && !math.IsInf(h[2], 1)
		}
		if !ok {
			return nil, wire.Fail(wire.Usage, "bad_item")
		}
		graph = append(graph, node[string]{x.ID, x.Deps})
	}
	loops := cycles(graph, byID)

	by, items := map[string]*work{}, []*work{}
	graph = graph[:0]
	for _, x := range list {
		if finished[x.ID] {
			continue
		}
		w := &work{WorkItem: x, hours: noEstimate, wait: []string{}, given: slices.Clone(x.Deps)}
		if x.Hours != nil {
			w.hours = *x.Hours
		}
		w.Deps = nil
		for _, d := range x.Deps {
			if finished[d] {
				continue
			}
			if ids[d] {
				w.Deps = append(w.Deps, d)
			} else if o.External[d] != "closed" {
				w.wait = append(w.wait, d)
			}
		}
		by[x.ID] = w
		items = append(items, w)
		graph = append(graph, node[string]{x.ID, w.Deps})
	}
	order, stuck := topological(graph, byID)
	// Work that waits for something outside the list, or behind it, has no date.
	for _, id := range stuck {
		by[id].held = true
	}
	var free []*work
	goOrder := []string{}
	for _, id := range order {
		x := by[id]
		x.held = x.DependenciesUnknown || len(x.wait) > 0 || slices.ContainsFunc(x.Deps, func(d string) bool { return by[d].held })
		if !x.held {
			free = append(free, x)
			goOrder = append(goOrder, id)
			for _, d := range sortedUnique(x.Deps) {
				by[d].users = append(by[d].users, x)
				x.missing++
			}
		}
	}
	var totals [3]float64
	for which := range totals {
		totals[which] = criticalPath(free, which)
	}
	for _, x := range free {
		x.slack = x.late[1] - x.end[1]
		x.tail = totals[1] - (x.late[1] - x.hours[1])
	}
	limited := simulate(free, o.MaxWriters)

	p := Plan{Schema: PlanSchema, Context: o.Context, MaxWriters: o.MaxWriters, Order: goOrder, Cycles: loops, CriticalPath: []string{}, Groups: []PlanGroup{}, Items: []PlanItem{}, Conflicts: []PlanConflict{}}
	if p.Context == nil {
		p.Context = map[string]string{}
	}
	var sums Hours
	for _, x := range items {
		if x.held {
			continue
		}
		for i := range sums {
			sums[i] += x.hours[i]
		}
		if x.Hours == nil {
			p.Hours.WithoutEstimate++
		}
	}
	p.Hours.PathLow, p.Hours.PathLikely, p.Hours.PathHigh = hours2(totals[0]), hours2(totals[1]), hours2(totals[2])
	p.Hours.WorkLow, p.Hours.WorkLikely, p.Hours.WorkHigh = hours2(sums[0]), hours2(sums[1]), hours2(sums[2])
	p.Hours.WithWriterLimitLikely = hours2(limited)

	// Items of one group start together. Work without a duration still ends before the next group.
	turns := map[int]int{}
	for _, x := range free {
		if x.slack < 1e-9 {
			p.CriticalPath = append(p.CriticalPath, x.ID)
		}
		i, ok := turns[x.turn]
		if !ok {
			i = len(p.Groups)
			turns[x.turn] = i
			p.Groups = append(p.Groups, PlanGroup{Start: float64(x.turn)})
		}
		p.Groups[i].Items = append(p.Groups[i].Items, x.ID)
	}
	slices.SortFunc(p.Groups, func(a, b PlanGroup) int { return int(a.Start) - int(b.Start) })
	for i := range p.Groups {
		p.Groups[i].Start = hours2(by[p.Groups[i].Items[0]].begun)
	}
	looped := map[string]bool{}
	for _, l := range loops {
		for _, id := range l {
			looped[id] = true
		}
	}
	scopes := make([][]string, len(items))
	for i, x := range items {
		scopes[i] = x.Write
		out := PlanItem{ID: x.ID, Title: x.Title, Deps: x.given, Write: x.Write, Hours: x.hours, Estimated: x.Hours != nil, Risk: x.Risk, WaitsFor: x.wait, DelayedBy: x.delay, Reviews: reviewsFor(x.WorkItem)}
		if x.Work != "" {
			out.Work = &x.Work
		}
		switch {
		case looped[x.ID]:
			out.Readiness = "in_a_cycle"
		case x.held && len(x.wait) > 0:
			out.Readiness = "waits_for_other_work"
		case x.held && x.DependenciesUnknown:
			out.Readiness = "dependencies_unknown"
		case x.held:
			out.Readiness = "behind_held_work"
		case len(x.Deps) > 0:
			out.Readiness = "waits_in_this_plan"
		default:
			out.Readiness = "ready"
		}
		if !x.held {
			s := hours2(x.slack)
			out.SlackLikely = &s
		}
		if x.Write.writes() {
			out.Worktree = &Worktree{"wt." + x.ID, "one_writer_while_leased", x.Write}
			if x.Write == nil {
				out.Worktree.Rule = "no_lease_until_scope_is_known"
			}
		}
		p.Items = append(p.Items, out)
	}
	for _, pair := range overlappingPairs(scopes) {
		a, b := items[pair[0]], items[pair[1]]
		if c := clash(a.Write, b.Write); c != nil && c.Reason == "same_files" {
			p.Conflicts = append(p.Conflicts, PlanConflict{a.ID, b.ID, c.Reason, c.Paths})
		}
	}
	d, err := wire.Digest(p)
	if err != nil {
		return nil, wire.Fail(wire.Usage, "bad_item")
	}
	return &Planned{p, d}, nil
}

// simulate starts the item with the longest remaining path first. Conflicting or surplus writers wait.
func simulate(free []*work, writersMax int) (last float64) {
	first := func(a, b *work) int {
		if a.tail != b.tail {
			if a.tail > b.tail {
				return -1
			}
			return 1
		}
		return byID(a.ID, b.ID)
	}
	var ready, running []*work
	for _, x := range free {
		if x.missing == 0 {
			ready = append(ready, x)
		}
	}
	slices.SortStableFunc(ready, first)
	left, now := len(free), 0.0
	for turn := 1; left > 0 || len(running) > 0; turn++ {
		writers := 0
		for _, r := range running {
			if r.Write.writes() {
				writers++
			}
		}
		var waiting []*work
		for _, x := range ready {
			full := x.Write.writes() && writers >= writersMax
			// With every writer busy, an item that already has its reason only keeps waiting.
			if x.delay != nil && full {
				waiting = append(waiting, x)
				continue
			}
			var c *Clash
			for _, r := range running {
				if c = clash(x.Write, r.Write); c != nil {
					if x.delay == nil {
						x.delay = &Delay{c.Reason, &r.ID, c.Paths}
					}
					break
				}
			}
			if c == nil && full {
				if x.delay == nil {
					x.delay = &Delay{"writer_limit", nil, []string{}}
				}
			}
			if c != nil || full {
				waiting = append(waiting, x)
				continue
			}
			x.begun, x.turn = now, turn
			left--
			running = append(running, x)
			if x.Write.writes() {
				writers++
			}
		}
		now = math.Inf(1)
		for _, r := range running {
			now = min(now, r.begun+r.hours[1])
		}
		var freed []*work
		for _, r := range running {
			if r.begun+r.hours[1] > now {
				continue
			}
			r.ended = true
			last = max(last, now)
			for _, u := range r.users {
				if u.missing--; u.missing == 0 {
					freed = append(freed, u)
				}
			}
		}
		running = slices.DeleteFunc(running, func(x *work) bool { return x.ended })
		ready = waiting
		if len(freed) > 0 {
			ready = append(ready, freed...)
			slices.SortStableFunc(ready, first)
		}
	}
	return last
}

var held = []string{"in_a_cycle", "waits_for_other_work", "behind_held_work", "dependencies_unknown"}
var receiptForm = regexp.MustCompile(`^[0-9a-f]{64}$`)

// completedProblem is why a list of finished work does not fit a plan, or nil.
func completedProblem(p *Plan, completed map[string]string) *wire.Error {
	by := map[string]*PlanItem{}
	for i := range p.Items {
		by[p.Items[i].ID] = &p.Items[i]
	}
	ids := sortedKeys(completed)
	slices.SortFunc(ids, byID)
	for _, id := range ids {
		x := by[id]
		switch {
		case x == nil:
			return wire.Fail(wire.Usage, "item_not_in_plan")
		case !receiptForm.MatchString(completed[id]):
			return wire.Fail(wire.Usage, "receipt_digest_required")
		case slices.Contains(held, x.Readiness):
			return wire.Fail(wire.Drift, "completed_while_held")
		}
		for _, d := range x.Deps {
			if _, done := completed[d]; by[d] != nil && !done {
				return wire.Fail(wire.Drift, "completed_before_its_dependency")
			}
		}
	}
	return nil
}

// Checkpoint is what is needed to continue later. It names the exact plan, so finished work is never credited to another one.
// Its digest is no signature: it shows damage, not who wrote it.
type Checkpoint struct {
	Schema     string            `json:"schema"`
	Plan       string            `json:"plan"`
	Context    map[string]string `json:"context"`
	Completed  map[string]string `json:"completed"`
	Checkpoint struct {
		Step        int    `json:"step"`
		StateDigest string `json:"state_digest"`
		At          string `json:"at"`
	} `json:"checkpoint"`
}

func (c *Checkpoint) seal() string {
	return wire.MustDigest(struct {
		Plan      string            `json:"plan"`
		Context   map[string]string `json:"context"`
		Completed map[string]string `json:"completed"`
		Step      int               `json:"step"`
		At        string            `json:"at"`
	}{c.Plan, c.Context, c.Completed, c.Checkpoint.Step, c.Checkpoint.At})
}

// Checkpoint records finished items with the digests of their receipts.
func (p *Planned) Checkpoint(completed map[string]string, step int, at string) (*Checkpoint, error) {
	if bad := completedProblem(&p.Plan, completed); bad != nil {
		return nil, bad
	}
	if step < 1 {
		return nil, wire.Fail(wire.Usage, "bad_checkpoint")
	}
	c := &Checkpoint{Schema: CheckpointSchema, Plan: p.Digest, Context: maps.Clone(p.Plan.Context), Completed: maps.Clone(completed)}
	c.Checkpoint.Step, c.Checkpoint.At = step, at
	c.Checkpoint.StateDigest = c.seal()
	return c, nil
}

// ResumeProblems are the reasons why a checkpoint cannot be continued. An empty list means it can.
func (p *Planned) ResumeProblems(saved *Checkpoint) []string {
	r := gapSet{}
	r.add(saved.Checkpoint.StateDigest != saved.seal(), "checkpoint_altered")
	if saved.Plan != p.Digest {
		r["plan_changed"] = true
	} else if bad := completedProblem(&p.Plan, saved.Completed); bad != nil {
		r[bad.Code] = true
	}
	for _, pair := range [][2]map[string]string{{saved.Context, p.Plan.Context}, {p.Plan.Context, saved.Context}} {
		for k, v := range pair[0] {
			if w, ok := pair[1][k]; !ok || w != v {
				r[k+"_changed"] = true
			}
		}
	}
	return r.list()
}

// BacklogItems are the open issues as work items, with the state of everything else that they can wait for.
// An issue has no estimate, so the plan reports only a wide range.
func BacklogItems(s *Snapshot) (items []WorkItem, external map[string]string) {
	external = map[string]string{}
	for i := range s.Issues {
		x := &s.Issues[i]
		if x.State == "closed" {
			external[itoa(x.Number)] = "closed"
			if x.StateReason != nil && *x.StateReason == "not_planned" {
				external[itoa(x.Number)] = "unknown"
			}
			continue
		}
		w := WorkItem{ID: itoa(x.Number), Title: x.Title, Deps: []string{}, DependenciesUnknown: x.Truncated || x.Parsed.DependenciesUnclear, Risk: "medium"}
		for _, d := range x.Parsed.DependsOn {
			w.Deps = append(w.Deps, itoa(d.Number))
		}
		if len(x.Parsed.OwnedPaths) > 0 && !x.Parsed.OwnershipUnclear && !x.Truncated {
			for _, p := range x.Parsed.OwnedPaths {
				w.Write = append(w.Write, p.Path)
			}
		}
		if p := x.Parsed.Priority; p != nil && *p == "P0" {
			w.Risk = "high"
		}
		items = append(items, w)
	}
	for _, p := range s.Pulls {
		id := itoa(p.Number)
		if external[id] != "" {
			continue
		}
		external[id] = "open"
		if p.State == "merged" {
			external[id] = "closed"
		}
	}
	return items, external
}
