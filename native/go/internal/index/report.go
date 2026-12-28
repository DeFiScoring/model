package index

import (
	"slices"

	"github.com/DeFiScoring/model/native/go/internal/githubsnapshot"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// ReportFacts is what follows from the edges of the index. TestsToRun lists the tests that a change can affect and the changed tests themselves.
type ReportFacts struct {
	Cut           int             `json:"cut"`
	CutConfidence int             `json:"cut_confidence"`
	Docs          []Affected      `json:"docs"`
	PossibleCalls []PossibleCalls `json:"possible_calls,omitempty"`
	Routes        []AffectedRoute `json:"routes"`
	Sources       []Affected      `json:"sources"`
	Tables        []AffectedTable `json:"tables"`
	TestsToRun    []Affected      `json:"tests_to_run"`
	Unresolved    int             `json:"unresolved"`
}

// TouchedArea is an area with files that change or can be affected. Owners are the issues that own these files, and nil without an ownership file.
type TouchedArea struct {
	AffectedFiles int    `json:"affected_files"`
	ChangedFiles  int    `json:"changed_files"`
	Name          string `json:"name"`
	Owners        []int  `json:"owners"`
	Unowned       int    `json:"unowned_files"`
}

// ReportCompanion is a file that often changed with a changed file. InFacts tells whether the edges reach it too.
type ReportCompanion struct {
	Companion
	InFacts bool   `json:"in_facts"`
	Role    OrNull `json:"role"`
	With    string `json:"with"`
}

// ReportStatistics counts the past. It adds hints and never takes anything out of the facts.
type ReportStatistics struct {
	Companions []ReportCompanion `json:"companions"`
	History    HistoryScope      `json:"history"`
	LeftOut    int               `json:"left_out"`
	// MoreTests are tests that often changed with a changed file, although no edge leads to them.
	MoreTests []string `json:"more_tests"`
}

// ChangeReport is dsi.change-report.v1. It is advice for a person or a planner and permits nothing. Statistics is nil when no history was read.
type ChangeReport struct {
	Areas      []TouchedArea     `json:"areas"`
	Commit     string            `json:"commit"`
	Digest     string            `json:"digest,omitzero"`
	Facts      ReportFacts       `json:"facts"`
	Gaps       []string          `json:"gaps"`
	GroupedBy  string            `json:"grouped_by"`
	Repo       string            `json:"repo"`
	Schema     string            `json:"schema"`
	Start      []string          `json:"start"`
	Statistics *ReportStatistics `json:"statistics"`
}

// Report joins the impact of a change with its areas, their owners and the history. h can be nil.
func Report(x *Index, h *History, starts []string, impact ImpactOptions, areas MapOptions) (*ChangeReport, error) {
	if h != nil && (h.x.Commit != x.Commit || h.x.Repo != x.Repo) {
		return nil, wire.Fail(wire.Drift, "history_of_another_commit")
	}
	i, err := Impact(x, starts, impact)
	if err != nil {
		return nil, err
	}
	label, areaOf, err := areas.grouping()
	if err != nil {
		return nil, err
	}
	var shown shownPaths
	r := &ChangeReport{Schema: "dsi.change-report.v1", Repo: x.Repo, Commit: x.Commit, GroupedBy: label, Start: []string{}, Gaps: []string{}, Areas: []TouchedArea{}}
	changed, changedFiles, reached := map[string]bool{}, []string{}, map[string]bool{}
	tests := []Affected{}
	for _, s := range starts {
		path, symbol, err := place(x, s)
		if err != nil {
			return nil, err
		}
		text := shown.path(path)
		if symbol != "" {
			text += "#" + githubsnapshot.Line(symbol, 200)
		}
		r.Start = append(r.Start, text)
		if changed[path] {
			continue
		}
		changed[path] = true
		changedFiles = append(changedFiles, path)
		if x.Files[path].Role == "test" {
			tests = append(tests, Affected{1, path})
		}
	}
	for _, b := range i.Reached {
		if b.Node.Path != "" {
			reached[b.Node.Path] = true
		}
	}
	for _, t := range i.Tests {
		if !changed[t.Path] {
			tests = append(tests, t)
		}
	}
	clean := func(list []Affected) []Affected {
		out := []Affected{}
		for _, a := range list {
			out = append(out, Affected{a.Confidence, shown.path(a.Path)})
		}
		return out
	}
	r.Facts = ReportFacts{Cut: i.Cut, CutConfidence: i.CutConfidence, Unresolved: i.Unresolved, PossibleCalls: i.PossibleCalls, Docs: clean(i.Docs), Sources: clean(i.Sources), TestsToRun: clean(tests), Routes: i.Routes, Tables: i.Tables}
	r.areas(changed, reached, areaOf, areas.Owners, &shown)
	if h != nil {
		r.statistics(x, h, changedFiles, changed, reached, &shown)
	} else {
		r.Gaps = append(r.Gaps, "no_history")
	}
	if len(r.Facts.TestsToRun) == 0 {
		r.Gaps = append(r.Gaps, "no_test_found")
	}
	if i.Unresolved > 0 {
		r.Gaps = append(r.Gaps, "unresolved_references")
	}
	if len(i.PossibleCalls) > 0 {
		r.Gaps = append(r.Gaps, "calls_on_values")
	}
	if i.Cut > 0 {
		r.Gaps = append(r.Gaps, "depth_limit")
	}
	if i.CutConfidence > 0 {
		r.Gaps = append(r.Gaps, "confidence_limit")
	}
	if shown.altered > 0 {
		r.Gaps = append(r.Gaps, "altered_paths")
	}
	r.Digest, err = wire.Digest(r)
	return r, err
}

func (r *ChangeReport) areas(changed, reached map[string]bool, areaOf func(string) string, owners *wire.Ownership, shown *shownPaths) {
	touched, all, orphan := map[string]*TouchedArea{}, map[string]bool{}, false
	for p := range changed {
		all[p] = true
	}
	for p := range reached {
		all[p] = true
	}
	for _, p := range sortedKeys(all) {
		k := areaOf(p)
		a := touched[k]
		if a == nil {
			a = &TouchedArea{Name: shown.path(k)}
			if owners != nil {
				a.Owners = []int{}
			}
			touched[k] = a
		}
		if changed[p] {
			a.ChangedFiles++
		} else {
			a.AffectedFiles++
		}
		if owners == nil {
			continue
		}
		if n := owners.OwnerOf(p); n == 0 {
			a.Unowned++
			orphan = true
		} else if !slices.Contains(a.Owners, n) {
			a.Owners = append(a.Owners, n)
		}
	}
	for _, k := range sortedKeys(touched) {
		slices.Sort(touched[k].Owners)
		r.Areas = append(r.Areas, *touched[k])
	}
	if owners == nil {
		r.Gaps = append(r.Gaps, "no_ownership_file")
	} else if orphan {
		r.Gaps = append(r.Gaps, "files_without_owner")
	}
}

func (r *ChangeReport) statistics(x *Index, h *History, files []string, changed, reached map[string]bool, shown *shownPaths) {
	s := &ReportStatistics{Companions: []ReportCompanion{}, MoreTests: []string{}, History: h.with()}
	more := map[string]bool{}
	for _, p := range files {
		n := 0
		for _, c := range h.companions(p) {
			if changed[c.Path] {
				continue
			}
			role := x.Files[c.Path].Role
			if role == "test" && !reached[c.Path] {
				more[c.Path] = true // also when the list below is full
			}
			if n++; n > h.limits.List {
				s.LeftOut++
				continue
			}
			in := reached[c.Path]
			c.Path = shown.path(c.Path)
			s.Companions = append(s.Companions, ReportCompanion{Companion: c, InFacts: in, Role: role, With: shown.path(p)})
		}
	}
	for _, p := range sortedKeys(more) {
		s.MoreTests = append(s.MoreTests, shown.path(p))
	}
	if !s.History.Complete {
		r.Gaps = append(r.Gaps, "history_incomplete")
	}
	r.Statistics = s
}
