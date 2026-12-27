package planning

import (
	"cmp"
	"regexp"
	"slices"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// RelatedSchema names a list of related issues.
const RelatedSchema = "dsi.related-issues.v1"

// Reasons tell why a person should read an issue, strongest first. A shared place counts more than shared words.
var Reasons = []string{"names_the_same_code", "title_describes_the_same_code", "names_connected_code", "similar_words"}

// Candidate is an issue to read before work starts on another one.
type Candidate struct {
	Number     int     `json:"number"`
	State      string  `json:"state"`
	Reason     string  `json:"reason"`
	Words      float64 `json:"words"`
	Dependency bool    `json:"dependency"`
}

// Related ranks issues for one issue. Different words for one fault cannot be told from two faults in one place, so the
// status is always unknown. Gaps say what could not be looked at.
type Related struct {
	Schema     string      `json:"schema"`
	Repo       string      `json:"repo"`
	Issue      int         `json:"issue"`
	Status     string      `json:"status"`
	Route      string      `json:"route"`
	Candidates []Candidate `json:"candidates"`
	NotShown   int         `json:"not_shown"`
	Gaps       []string    `json:"gaps"`
}

var extension = regexp.MustCompile(`\.\w+$`)

// insideOf are the words inside a name: `ledgerClient` and `src/ledger/client.mjs` are both about "ledger" and "client".
// One word is too little.
func insideOf(name string) []string {
	parts := strings.Split(name, "/")
	l := words(extension.ReplaceAllString(strings.Join(parts[max(0, len(parts)-2):], " "), ""))
	l = slices.DeleteFunc(l, func(w string) bool { return w == "src" })
	if len(setOf(l)) < 2 {
		return nil
	}
	return l
}

func pathsOf(x *Issue) []string {
	var out []string
	for _, m := range x.Parsed.Mentions {
		out = append(out, m.Path)
	}
	for _, m := range x.Parsed.OwnedPaths {
		out = append(out, m.Path)
	}
	return out
}

// Relatives is one backlog, prepared to answer for any number of issues. It is safe for concurrent use.
type Relatives struct {
	s      *Snapshot
	facts  *Facts
	names  []map[string]bool
	inside [][][]string
	titles []map[string]bool
	places *scopeIndex
	alike  vectorSet
}

// NewRelatives prepares a backlog. facts can be nil. Only facts with a code index tell which files are connected.
func NewRelatives(s *Snapshot, facts *Facts) *Relatives {
	n := len(s.Issues)
	r := &Relatives{s: s, names: make([]map[string]bool, n), inside: make([][][]string, n), titles: make([]map[string]bool, n), alike: vectors(issuePointers(s.Issues))}
	if facts != nil && facts.Data.Repo == s.Repo && facts.Data.Edges != nil {
		r.facts = facts
	}
	_ = each(n, func(i int) error {
		x := &s.Issues[i]
		r.names[i], r.titles[i] = namesOf(x), setOf(words(x.Title))
		for name := range r.names[i] {
			if l := insideOf(name); l != nil {
				r.inside[i] = append(r.inside[i], l)
			}
		}
		return nil
	})
	var entries []scopeEntry
	for i := range s.Issues {
		for _, p := range pathsOf(&s.Issues[i]) {
			entries = append(entries, scopeEntry{i, p})
		}
	}
	r.places = newScopeIndex(entries)
	return r
}

func (r *Relatives) describes(i, j int) bool {
	return slices.ContainsFunc(r.inside[j], func(l []string) bool {
		return !slices.ContainsFunc(l, func(w string) bool { return !r.titles[i][w] })
	})
}

// To ranks the issues that a person should read before new work starts on one. limit is from 1 to 50.
func (r *Relatives) To(number, limit int) (*Related, error) {
	if limit < 1 || limit > 50 {
		return nil, wire.Fail(wire.Usage, "bad_limit", "1 to 50")
	}
	me := r.s.issue(number)
	if me == nil {
		return nil, wire.Fail(wire.Usage, "unknown_issue")
	}
	issues := r.s.Issues
	at := slices.IndexFunc(issues, func(x Issue) bool { return x.Number == number })
	same, connected, alike := make([]bool, len(issues)), make([]bool, len(issues)), r.alike.likeness(at)
	mine := map[string]bool{}
	for _, p := range pathsOf(me) {
		r.places.near(p, func(i int) { same[i] = true })
		if r.facts != nil {
			for _, f := range r.facts.Under(p) {
				mine[f] = true
			}
		}
	}
	if r.facts != nil {
		next := map[string]bool{}
		for _, e := range r.facts.Data.Edges {
			if mine[e.From] {
				next[e.To] = true
			}
			if mine[e.To] {
				next[e.From] = true
			}
		}
		for p := range next {
			r.places.near(p, func(i int) { connected[i] = true })
		}
	}
	linked := map[int]bool{}
	for _, d := range me.Parsed.DependsOn {
		linked[d.Number] = true
	}
	type rankedIssue struct {
		Candidate
		tier int
	}
	var rows []rankedIssue
	for i := range issues {
		x := &issues[i]
		if i == at {
			continue
		}
		why := 3
		switch {
		case same[i] || meet(r.names[at], r.names[i]):
			why = 0
		case r.describes(at, i) || r.describes(i, at):
			why = 1
		case connected[i]:
			why = 2
		case alike[i] <= 0:
			continue
		}
		depends := linked[x.Number] || slices.ContainsFunc(x.Parsed.DependsOn, func(d Mention) bool { return d.Number == number })
		rows = append(rows, rankedIssue{Candidate{x.Number, x.State, Reasons[why], roundTo(alike[i], 1e4), depends}, max(0, why-1)})
	}
	slices.SortFunc(rows, func(a, b rankedIssue) int {
		return cmp.Or(cmp.Compare(a.tier, b.tier), cmp.Compare(b.Words, a.Words), cmp.Compare(a.Number, b.Number))
	})
	out := &Related{Schema: RelatedSchema, Repo: r.s.Repo, Issue: number, Status: unknown, Route: "human_review", Candidates: []Candidate{}, NotShown: max(0, len(rows)-limit), Gaps: []string{}}
	for _, x := range first(rows, limit) {
		out.Candidates = append(out.Candidates, x.Candidate)
	}
	if r.facts == nil {
		out.Gaps = append(out.Gaps, "connected_code_not_supplied")
	}
	if !r.s.Complete.Issues {
		out.Gaps = append(out.Gaps, "issues_incomplete")
	}
	if len(r.names[at]) == 0 {
		out.Gaps = append(out.Gaps, "issue_names_no_code")
	}
	return out, nil
}

// RelatedIssues answers "is this known already?" for one issue. limit 0 means 5.
func RelatedIssues(s *Snapshot, number int, facts *Facts, limit int) (*Related, error) {
	if limit == 0 {
		limit = 5
	}
	return NewRelatives(s, facts).To(number, limit)
}
