package index

import (
	"slices"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Slices are edges that a person read from the source. Precision needs a complete scope, so each group names the part of
// the graph that it lists in full. Every other edge in that scope counts as wrong.
type Slices struct {
	Schema string  `json:"schema"`
	Repo   string  `json:"repo"`
	Commit string  `json:"commit"`
	Note   string  `json:"note,omitzero"`
	Slices []Slice `json:"slices"`
}

// Slice is one part of the product.
type Slice struct {
	Name   string       `json:"name"`
	Groups []SliceGroup `json:"groups"`
}

// SliceGroup lists all edges of a type in a scope. Grain is "file", "symbol" or "file-to-symbol".
type SliceGroup struct {
	Name     string      `json:"name"`
	Type     string      `json:"type"`
	Grain    string      `json:"grain"`
	Select   SliceScope  `json:"select"`
	Expected [][2]string `json:"expected"`
}

// SliceScope limits the edges of a group. A missing list is no limit.
type SliceScope struct {
	From     []string `json:"from,omitzero"`
	To       []string `json:"to,omitzero"`
	Role     string   `json:"role,omitzero"`
	External bool     `json:"external,omitzero"` // without edges inside one file
	Handlers bool     `json:"handlers,omitzero"` // only functions. The route table itself also implements a route
}

func label(n Node, grain string) string {
	switch {
	case n.Route != nil:
		method := "*"
		if n.Route.Method != nil {
			method = *n.Route.Method
		}
		return method + " " + n.Route.Path
	case n.Path == "":
		return n.Table
	case grain == "symbol" && Text(n.Symbol) != "":
		return n.Path + "#" + *n.Symbol
	}
	return n.Path
}

func within(list []string, n Node) bool {
	return list == nil || slices.Contains(list, label(n, "symbol")) || n.Path != "" && slices.Contains(list, n.Path)
}

func observed(x *Index, g SliceGroup) map[string]bool {
	a, b, s := g.Grain, g.Grain, g.Select
	if g.Grain == "file-to-symbol" {
		a, b = "file", "symbol"
	}
	found := map[string]bool{}
	for i := range x.Edges {
		e := &x.Edges[i]
		if e.Type != g.Type || !within(s.From, e.From) || !within(s.To, e.To) ||
			s.Role != "" && string(x.Files[e.From.Path].Role) != s.Role ||
			s.External && e.From.Path == e.To.Path ||
			s.Handlers && Text(e.From.Symbol) == "" {
			continue
		}
		found[label(e.From, a)+" -> "+label(e.To, b)] = true
	}
	return found
}

// Rate counts edges. Precision and recall are nil when there is nothing to divide by.
type Rate struct {
	Extra     int      `json:"extra"`
	Matched   int      `json:"matched"`
	Missed    int      `json:"missed"`
	Precision *float64 `json:"precision"`
	Recall    *float64 `json:"recall"`
}

func rate(matched, extra, missed int) Rate {
	part := func(other int) *float64 {
		if matched+other == 0 {
			return nil
		}
		v := float64(matched) / float64(matched+other)
		return &v
	}
	return Rate{Matched: matched, Extra: extra, Missed: missed, Precision: part(extra), Recall: part(missed)}
}

func sum(rates ...Rate) Rate {
	var m, e, s int
	for _, r := range rates {
		m, e, s = m+r.Matched, e+r.Extra, s+r.Missed
	}
	return rate(m, e, s)
}

// GroupResult names each wrong and each missed edge.
type GroupResult struct {
	Name string `json:"name"`
	Type string `json:"type"`
	Rate
	ExtraEdges  []string `json:"extra_edges"`
	MissedEdges []string `json:"missed_edges"`
}

// SliceResult is the result of one slice.
type SliceResult struct {
	Name string `json:"name"`
	Rate
	Groups []GroupResult `json:"groups"`
}

// Measurement has the precision and recall of each group, of each slice and in total.
type Measurement struct {
	Commit string        `json:"commit"`
	Slices []SliceResult `json:"slices"`
	Total  Rate          `json:"total"`
}

// Measure compares an index with edges that a person read.
func Measure(x *Index, s *Slices) (*Measurement, error) {
	if s.Schema != "dsi.index-slices.v1" {
		return nil, wire.Fail(wire.Usage, "bad_slices")
	}
	if x.Repo != s.Repo {
		return nil, wire.Fail(wire.Drift, "index_repository_mismatch")
	}
	if err := RequireRevision(x, s.Commit); err != nil {
		return nil, err
	}
	m := &Measurement{Commit: x.Commit, Slices: []SliceResult{}}
	var totals []Rate
	for _, one := range s.Slices {
		r := SliceResult{Name: one.Name, Groups: []GroupResult{}}
		var rates []Rate
		for _, g := range one.Groups {
			got, want := observed(x, g), map[string]bool{}
			for _, e := range g.Expected {
				want[e[0]+" -> "+e[1]] = true
			}
			extra, missed := without(got, want), without(want, got)
			rates = append(rates, rate(len(want)-len(missed), len(extra), len(missed)))
			r.Groups = append(r.Groups, GroupResult{Name: g.Name, Type: g.Type, Rate: rates[len(rates)-1], ExtraEdges: extra, MissedEdges: missed})
		}
		r.Rate = sum(rates...)
		totals = append(totals, r.Rate)
		m.Slices = append(m.Slices, r)
	}
	m.Total = sum(totals...)
	return m, nil
}

func without(a, b map[string]bool) []string {
	out := []string{}
	for k := range a {
		if !b[k] {
			out = append(out, k)
		}
	}
	slices.SortFunc(out, wire.Compare)
	return out
}
