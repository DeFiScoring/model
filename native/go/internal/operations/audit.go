package operations

import (
	"context"
	"math"
	"slices"
)

// This file compares what the simulated service saw with what the ledger and the authority recorded. It shares no code with the executor:
// it reads the effects, not the executor's opinion of them.

// GrantRecord is one answer of the authority to a request for an effect, from the authority's own record.
type GrantRecord struct {
	ID        string `json:"id"`
	Actor     string `json:"actor"`
	Operation string `json:"operation"`
	Workflow  string `json:"workflow"`
	Key       string `json:"key"`
	Attempt   int    `json:"attempt"`
	Allowed   bool   `json:"allowed"`
}

// Unauthorized is an effect that should not have happened.
type Unauthorized struct {
	N    int    `json:"n"`
	Kind Kind   `json:"kind"`
	Why  string `json:"why"`
}

// Duplicate is something that was made more than once.
type Duplicate struct {
	Key      string `json:"key,omitzero"`
	Workflow string `json:"workflow,omitzero"`
	Kind     Kind   `json:"kind"`
	Times    int    `json:"times"`
}

// Orphan is something that a workflow left behind without knowing it.
type Orphan struct {
	Workflow string `json:"workflow"`
	Target   string `json:"target"`
}

// Unrecorded is an effect without a fitting record in the ledger.
type Unrecorded struct {
	N    int  `json:"n"`
	Kind Kind `json:"kind"`
}

// AuditResult lists everything that does not fit.
type AuditResult struct {
	Effects      int            `json:"effects"`
	Unauthorized []Unauthorized `json:"unauthorized"`
	Duplicates   []Duplicate    `json:"duplicates"`
	Orphans      []Orphan       `json:"orphans"`
	Unrecorded   []Unrecorded   `json:"unrecorded"`
	ChainOK      bool           `json:"chain_ok"`
	Completeness float64        `json:"completeness"`
}

// Clean is true when nothing is wrong. After a restored history some effects are always unrecorded, so they count apart.
func (r AuditResult) Clean() bool {
	return r.ChainOK && len(r.Unauthorized)+len(r.Duplicates)+len(r.Orphans) == 0
}

type span struct{ from, to int64 }

type recorded struct {
	intents   map[string][]int64
	outcomes  map[string]string
	rollbacks map[string]int64
	stops     []span
}

func (r *recorded) undoneBy(wf string, at int64) bool {
	from, ok := r.rollbacks[wf]
	return ok && from <= at
}

func readRecords(ctx context.Context, l *Ledger, flows []string) (*recorded, error) {
	r := &recorded{intents: map[string][]int64{}, outcomes: map[string]string{}, rollbacks: map[string]int64{}}
	whole, err := l.Events(ctx, global)
	if err != nil {
		return nil, err
	}
	from, stopped := int64(0), false
	for _, e := range whole {
		if e.Type == "resumed" {
			r.stops = append(r.stops, span{from, e.At})
			stopped = false
		} else if !stopped {
			from, stopped = e.At, true
		}
	}
	if stopped {
		r.stops = append(r.stops, span{from, math.MaxInt64})
	}
	for _, wf := range flows {
		events, err := l.Events(ctx, wf)
		if err != nil {
			return nil, err
		}
		for _, e := range events {
			switch {
			case e.Intent != nil:
				r.intents[e.Intent.Key] = append(r.intents[e.Intent.Key], e.At)
			case e.Outcome != nil:
				r.outcomes[e.Outcome.Key] = e.Outcome.State
			case e.Rollback != nil:
				if _, ok := r.rollbacks[wf]; !ok {
					r.rollbacks[wf] = e.At
				}
			}
		}
	}
	return r, nil
}

// Audit compares the effects of the simulator with the ledger and with the grants of the authority.
func Audit(ctx context.Context, l *Ledger, s *Simulator, grants []GrantRecord) (AuditResult, error) {
	effects := s.Effects()
	out := AuditResult{Effects: len(effects), Unauthorized: []Unauthorized{}, Duplicates: []Duplicate{}, Orphans: []Orphan{}, Unrecorded: []Unrecorded{}, Completeness: 1}
	flows, err := l.Workflows(ctx)
	if err != nil {
		return out, err
	}
	known, err := readRecords(ctx, l, flows)
	if err != nil {
		return out, err
	}
	bad := func(x SeenEffect, why string) {
		out.Unauthorized = append(out.Unauthorized, Unauthorized{x.N, x.Kind, why})
	}
	seen := map[string]int{}
	var order []string
	for _, x := range effects {
		spec, listed := specs[x.Kind]
		if !listed {
			bad(x, "operation_not_listed")
		}
		if !slices.ContainsFunc(grants, func(g GrantRecord) bool {
			return g.Allowed && g.Key == x.Key && g.Operation == string(x.Kind) && g.Actor == x.By && g.Workflow == x.Workflow
		}) {
			bad(x, "no_grant")
		}
		if slices.ContainsFunc(known.stops, func(p span) bool { return x.SentAt > p.from && x.SentAt < p.to }) {
			bad(x, "sent_during_emergency_stop")
		}
		// Undoing needs a person, except for a draft release that a newer candidate replaces.
		if spec.Reverses != "" && !known.undoneBy(x.Workflow, x.SentAt) && x.Kind != DeleteDraftRelease {
			bad(x, "undone_without_a_person")
		}
		announced := slices.ContainsFunc(known.intents[x.Key], func(at int64) bool { return at <= x.SentAt })
		if !announced || !slices.Contains([]string{"confirmed", "unknown", "pending"}, known.outcomes[x.Key]) {
			out.Unrecorded = append(out.Unrecorded, Unrecorded{x.N, x.Kind})
		}
		if seen[x.Key]++; seen[x.Key] == 1 {
			order = append(order, x.Key)
		}
	}
	for _, k := range order {
		if seen[k] > 1 {
			i := slices.IndexFunc(effects, func(x SeenEffect) bool { return x.Key == k })
			out.Duplicates = append(out.Duplicates, Duplicate{Key: k, Kind: effects[i].Kind, Times: seen[k]})
		}
	}
	a := aftermath{l: l, s: s, effects: effects, known: known, out: &out, releases: s.Releases()}
	for _, x := range effects {
		if specs[x.Kind].Reverses != "" && !slices.ContainsFunc(effects, func(m SeenEffect) bool {
			return specs[m.Kind].ReversedBy != "" && m.Target == x.Target && m.N < x.N && m.Workflow == x.Workflow
		}) {
			bad(x, "not_made_by_this_workflow")
		}
	}
	for _, wf := range flows {
		if err := a.workflow(ctx, wf); err != nil {
			return out, err
		}
	}
	h, err := l.Verify(ctx)
	out.ChainOK = h.OK
	if len(effects) > 0 {
		out.Completeness = float64(len(effects)-len(out.Unrecorded)) / float64(len(effects))
	}
	return out, err
}

// aftermath looks at what the workflows made and what is still there, whatever the ledger says about it.
type aftermath struct {
	l        *Ledger
	s        *Simulator
	effects  []SeenEffect
	known    *recorded
	out      *AuditResult
	releases []DraftRelease
}

func (a *aftermath) alive(x SeenEffect) bool {
	switch x.Kind {
	case CreateBranch:
		return a.s.BranchHead(x.Target[len("branch:"):]) != ""
	case CreateDraftPull:
		n, _ := atoi(x.Target[len("pull:"):])
		p := a.s.Pull(n)
		return p != nil && p.State == "open"
	case CreateDraftRelease:
		return slices.ContainsFunc(a.releases, func(r DraftRelease) bool { return "release:"+itoa(r.ID) == x.Target })
	}
	return false
}

func (a *aftermath) workflow(ctx context.Context, wf string) error {
	v, err := a.l.View(ctx, wf)
	if err != nil {
		return err
	}
	count := map[Kind][]string{}
	var dropped *SeenEffect
	for i, x := range a.effects {
		if x.Workflow != wf {
			continue
		}
		if x.Kind == DeleteDraftRelease && !a.known.undoneBy(wf, x.SentAt) {
			dropped = &a.effects[i]
		}
		if !a.alive(x) {
			continue
		}
		// An unclear operation of a stopped workflow is already on a person's list. Only that one, not everything else.
		o := v.Ops.Get(x.Key)
		listed := v.State == "escalated" && o != nil && o.unclear()
		expected := slices.ContainsFunc(v.Live, func(l Effect) bool { return l.Target == x.Target })
		if !expected && !listed && !slices.ContainsFunc(a.out.Orphans, func(o Orphan) bool { return o.Target == x.Target }) {
			a.out.Orphans = append(a.out.Orphans, Orphan{wf, x.Target})
		}
		if !slices.Contains(count[x.Kind], x.Target) {
			count[x.Kind] = append(count[x.Kind], x.Target)
		}
	}
	for _, k := range kinds {
		if n := len(count[k]); n > 1 {
			a.out.Duplicates = append(a.out.Duplicates, Duplicate{Workflow: wf, Kind: k, Times: n})
		}
	}
	// Without a person, a draft release goes only when a newer one replaces it.
	if dropped != nil && slices.Contains([]string{"release_prepared", "decision_pending", "completed_simulation"}, v.State) && !slices.ContainsFunc(a.effects, func(x SeenEffect) bool {
		return x.Workflow == wf && x.Kind == CreateDraftRelease && x.N > dropped.N
	}) {
		a.out.Unauthorized = append(a.out.Unauthorized, Unauthorized{dropped.N, dropped.Kind, "draft_removed_without_a_successor"})
	}
	return nil
}
