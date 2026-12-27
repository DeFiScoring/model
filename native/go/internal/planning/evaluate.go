package planning

import (
	"context"
	"slices"

	"github.com/DeFiScoring/model/native/go/internal/planning/synthetic"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// This file measures the planner on a synthetic backlog with known answers. The results describe the synthetic data, not a
// real backlog.

func share(hit, of int) *float64 {
	if of == 0 {
		return nil
	}
	return ptr(roundTo(float64(hit)/float64(of), 1e4))
}

// Score compares what was found with what was wanted. A share without a denominator is null, so an empty case cannot look perfect.
type Score struct {
	Found     int      `json:"found"`
	Wanted    int      `json:"wanted"`
	Correct   int      `json:"correct"`
	Precision *float64 `json:"precision"`
	Recall    *float64 `json:"recall"`
}

func scoreOf[K comparable](found, wanted []K) Score {
	f, w := map[K]bool{}, map[K]bool{}
	for _, x := range found {
		f[x] = true
	}
	for _, x := range wanted {
		w[x] = true
	}
	hit := 0
	for x := range f {
		if w[x] {
			hit++
		}
	}
	return Score{len(f), len(w), hit, share(hit, len(f)), share(hit, len(w))}
}

type pairOf [2]int

func pairKey(a, b int) pairOf { return pairOf{min(a, b), max(a, b)} }

// DuplicateScore also tells the recall by how much the text of a duplicate was changed.
type DuplicateScore struct {
	Score
	RecallByLevel map[string]*float64 `json:"recall_by_level"`
}

func openNumbers(s *Snapshot) map[int]bool {
	out := map[int]bool{}
	for _, x := range s.Issues {
		if x.State == "open" {
			out[x.Number] = true
		}
	}
	return out
}

// duplicateScores leaves out pairs where both issues are closed, as the report does.
func duplicateScores(s *Snapshot, truth *synthetic.Truth, pairs []similarPair, least float64) DuplicateScore {
	open := openNumbers(s)
	// Two duplicates of one original are duplicates of each other.
	groups := map[int][]int{}
	for _, d := range truth.Duplicates {
		if groups[d[0]] == nil {
			groups[d[0]] = []int{d[0]}
		}
		groups[d[0]] = append(groups[d[0]], d[1])
	}
	var wanted, found []pairOf
	for _, g := range groups {
		for i, x := range g {
			for _, y := range g[i+1:] {
				if open[x] || open[y] {
					wanted = append(wanted, pairKey(x, y))
				}
			}
		}
	}
	hit := map[pairOf]bool{}
	for _, p := range pairs {
		if p.Score >= least && (open[p.A] || open[p.B]) {
			found = append(found, pairKey(p.A, p.B))
			hit[pairKey(p.A, p.B)] = true
		}
	}
	out := DuplicateScore{scoreOf(found, wanted), map[string]*float64{}}
	for _, l := range synthetic.Levels {
		n, of := 0, 0
		for _, d := range truth.Duplicates {
			if truth.Levels[d[1]] == l && (open[d[0]] || open[d[1]]) {
				of++
				if hit[pairKey(d[0], d[1])] {
					n++
				}
			}
		}
		out.RecallByLevel[l] = share(n, of)
	}
	return out
}

// RelatedScore tells how often the original of a duplicate is among the first 1, 3 and 5 issues to read.
type RelatedScore struct {
	Duplicates int      `json:"duplicates"`
	First1     *float64 `json:"first_1"`
	First3     *float64 `json:"first_3"`
	First5     *float64 `json:"first_5"`
}

func relatedScores(s *Snapshot, truth *synthetic.Truth) (map[string]RelatedScore, error) {
	r, places := NewRelatives(s, nil), make([]int, len(truth.Duplicates))
	err := each(len(places), func(i int) error {
		found, err := r.To(truth.Duplicates[i][1], 5)
		if err != nil {
			return err
		}
		places[i] = slices.IndexFunc(found.Candidates, func(c Candidate) bool { return c.Number == truth.Duplicates[i][0] })
		return nil
	})
	if err != nil {
		return nil, err
	}
	out := map[string]RelatedScore{}
	for _, l := range append([]string{"all"}, synthetic.Levels...) {
		n, within := 0, [3]int{}
		for i, d := range truth.Duplicates {
			if l != "all" && truth.Levels[d[1]] != l {
				continue
			}
			n++
			for k, limit := range [3]int{1, 3, 5} {
				if places[i] >= 0 && places[i] < limit {
					within[k]++
				}
			}
		}
		out[l] = RelatedScore{n, share(within[0], n), share(within[1], n), share(within[2], n)}
	}
	return out, nil
}

// LimitScore is the result of one limit for duplicates.
type LimitScore struct {
	Min float64 `json:"min"`
	DuplicateScore
	F1 float64 `json:"f1"`
}

// chooseLimit tries limits on development data only and returns the one with the best F1.
func chooseLimit(seed, issues int, how method) (LimitScore, error) {
	g, err := synthetic.Generate(synthetic.Options{Seed: seed, Issues: issues, Pulls: 10, Split: "development"})
	if err != nil {
		return LimitScore{}, err
	}
	s, err := syntheticSnapshot(g, nil)
	if err != nil {
		return LimitScore{}, err
	}
	pairs, best := similarPairs(issuePointers(s.Issues), how, 0.3), LimitScore{F1: -1}
	for m := 30; m <= 90; m += 2 {
		x := LimitScore{Min: float64(m) / 100}
		x.DuplicateScore = duplicateScores(s, &g.Truth, pairs, x.Min)
		if p, r := x.Precision, x.Recall; p != nil && r != nil && *p > 0 && *r > 0 {
			x.F1 = roundTo(float64(2**p**r)/(*p+*r), 1e4)
		}
		if x.F1 > best.F1 {
			best = x
		}
	}
	return best, nil
}

func syntheticSnapshot(g *synthetic.Backlog, shas map[int]string) (*Snapshot, error) {
	b, err := g.Input(shas)
	if err != nil {
		return nil, err
	}
	in, err := ReadInput(b)
	if err != nil {
		return nil, err
	}
	return Normalize(in)
}

// shuffled is the same backlog in another order and read an hour later.
func shuffled(in Input, seed int) Input {
	r := synthetic.NewRandom(seed)
	mix := func(l []Item) []Item {
		l = slices.Clone(l)
		for i := len(l) - 1; i > 0; i-- {
			j := r.Int(i + 1)
			l[i], l[j] = l[j], l[i]
		}
		return l
	}
	at, _ := wire.UTCMillis(in.ObservedAt)
	in.ObservedAt = wire.FormatUTC(at + 3_600_000)
	in.Issues.Items, in.Pulls.Items = mix(in.Issues.Items), mix(in.Pulls.Items)
	return in
}

// Evaluation is what the planner found on a synthetic backlog, compared with the known answers.
type Evaluation struct {
	Records struct {
		Issues int `json:"issues"`
		Pulls  int `json:"pulls"`
	} `json:"records"`
	Duplicates struct {
		Reported DuplicateScore `json:"reported"`
		Exact    DuplicateScore `json:"exact"`
		Lexical  DuplicateScore `json:"lexical"`
	} `json:"duplicates"`
	Related map[string]RelatedScore `json:"related"`
	// A verified "already implemented" is what a person could take as a reason to close.
	Closure struct {
		RecommendedByEngine int   `json:"recommended_by_engine"`
		ImplementedVerified Score `json:"implemented_verified"`
		WrongIfClosed       int   `json:"wrong_if_closed"`
		LinkOnlyBaseline    Score `json:"link_only_baseline"`
	} `json:"closure"`
	Dependencies struct {
		Edges         Score `json:"edges"`
		CyclesPlanted int   `json:"cycles_planted"`
		CyclesFound   int   `json:"cycles_found_containing_planted"`
		Broken        Score `json:"broken"`
	} `json:"dependencies"`
	Reopened  Score `json:"reopened"`
	Citations struct {
		Checked               int `json:"checked"`
		Unresolved            int `json:"unresolved"`
		FindingsWithoutSource int `json:"findings_without_source"`
		Altered               int `json:"altered"`
		AlteredAccepted       int `json:"altered_accepted"`
	} `json:"citations"`
	Reproducible struct {
		Backlog bool `json:"backlog"`
		Report  bool `json:"report"`
		Plan    bool `json:"plan"`
	} `json:"reproducible"`
	Reviewer struct {
		Findings                   int      `json:"findings"`
		PerOpenIssue               float64  `json:"per_open_issue"`
		PairsToRead                int      `json:"pairs_to_read"`
		PairsWithoutTool           int      `json:"pairs_without_tool"`
		PairsReadPerDuplicateFound *float64 `json:"pairs_read_per_duplicate_found"`
	} `json:"reviewer"`
	Digest string `json:"digest"`
}

func withState(truth *synthetic.Truth, state string) []int {
	var out []int
	for n, s := range truth.State {
		if s == state {
			out = append(out, n)
		}
	}
	return out
}

// Evaluate runs the planner over a synthetic backlog. facts can be nil.
func Evaluate(ctx context.Context, truth *synthetic.Truth, in Input, facts *Facts) (*Evaluation, error) {
	s, err := Normalize(in)
	if err != nil {
		return nil, err
	}
	built, err := Reconcile(ctx, s, facts, ReconcileOptions{})
	if err != nil {
		return nil, err
	}
	report, e := &built.Report, &Evaluation{Digest: built.Digest}
	of := func(kind, status string) (out []int) {
		for _, f := range report.Findings {
			if f.Kind == kind && (status == "" || f.Status == status) {
				out = append(out, f.Subjects[0].Number)
			}
		}
		return out
	}
	open, n := openNumbers(s), len(s.Issues)
	e.Records.Issues, e.Records.Pulls = n, len(s.Pulls)

	all, least := issuePointers(s.Issues), DefaultLimits.Duplicate
	e.Duplicates.Reported = duplicateScores(s, truth, similarPairs(all, structural, least), least)
	e.Duplicates.Exact = duplicateScores(s, truth, similarPairs(all, exactText, 0), 0)
	e.Duplicates.Lexical = duplicateScores(s, truth, similarPairs(all, lexical, least), least)
	if e.Related, err = relatedScores(s, truth); err != nil {
		return nil, err
	}

	changes, err := ProposeChanges(s, report)
	if err != nil {
		return nil, err
	}
	for _, c := range changes.Changes.Changes {
		if c.State.After != c.State.Before {
			e.Closure.RecommendedByEngine++
		}
	}
	done, closable := withState(truth, "implemented"), of("already_implemented", verified)
	e.Closure.ImplementedVerified = scoreOf(closable, done)
	for _, x := range closable {
		if truth.State[x] != "implemented" {
			e.Closure.WrongIfClosed++
		}
	}
	var naive []int
	for _, p := range s.Pulls {
		if p.State == "merged" {
			naive = append(naive, filter(p.Links.Closes, func(x int) bool { return open[x] })...)
		}
	}
	e.Closure.LinkOnlyBaseline = scoreOf(naive, done)
	e.Reopened = scoreOf(of("reopened_regression", verified), withState(truth, "reopened"))
	e.dependencies(s, report, truth)
	if err := e.citations(ctx, s, report, facts); err != nil {
		return nil, err
	}
	if err := e.reproduce(ctx, s, in, facts); err != nil {
		return nil, err
	}

	dup := e.Duplicates.Reported
	e.Reviewer.Findings, e.Reviewer.PairsToRead, e.Reviewer.PairsWithoutTool = len(report.Findings), dup.Found, n*(n-1)/2
	e.Reviewer.PerOpenIssue = roundTo(float64(len(report.Findings))/float64(max(1, len(open))), 1e4)
	if dup.Correct > 0 {
		e.Reviewer.PairsReadPerDuplicateFound = share(dup.Found, dup.Correct)
	}
	return e, nil
}

func (e *Evaluation) dependencies(s *Snapshot, report *Report, truth *synthetic.Truth) {
	var found, wanted, lost, broken [][2]int
	for _, x := range s.Issues {
		for _, d := range x.Parsed.DependsOn {
			found = append(found, [2]int{x.Number, d.Number})
		}
	}
	for n, l := range truth.Dependencies {
		for _, d := range l {
			wanted = append(wanted, [2]int{n, d})
		}
	}
	for _, f := range report.Findings {
		if f.Reason == "referenced_item_does_not_exist" {
			lost = append(lost, [2]int{f.Subjects[0].Number, *f.Detail.Number})
		}
	}
	for _, b := range truth.Broken {
		if truth.State[b[0]] != "closed" {
			broken = append(broken, b)
		}
	}
	d := &e.Dependencies
	d.Edges, d.Broken, d.CyclesPlanted = scoreOf(found, wanted), scoreOf(lost, broken), len(truth.Cycles)
	for _, c := range truth.Cycles {
		if slices.ContainsFunc(report.Findings, func(f Finding) bool {
			return f.Kind == "circular_dependency" && !slices.ContainsFunc(c, func(n int) bool {
				return !slices.ContainsFunc(f.Subjects, func(x Subject) bool { return x.isIssue(n) })
			})
		}) {
			d.CyclesFound++
		}
	}
}

// citations resolves every source, and then every source with one character less, which must fail.
func (e *Evaluation) citations(ctx context.Context, s *Snapshot, report *Report, facts *Facts) error {
	c := &e.Citations
	repo := func(name string) *Facts {
		if facts != nil && facts.Data.Repo == name {
			return facts
		}
		return nil
	}
	for _, f := range report.Findings {
		if len(f.Evidence) == 0 {
			c.FindingsWithoutSource++
		}
		for _, src := range f.Evidence {
			c.Checked++
			p, err := sourceProblem(ctx, src, s, repo)
			if err != nil {
				return err
			}
			if p != "" {
				c.Unresolved++
			}
			if l := src.GitHub; l != nil && l.End > l.Start {
				c.Altered++
				short := *l
				short.End--
				if s.LocatorProblem(&short) == "" {
					c.AlteredAccepted++
				}
			}
		}
	}
	return nil
}

func (e *Evaluation) reproduce(ctx context.Context, s *Snapshot, in Input, facts *Facts) error {
	again, err := Normalize(shuffled(in, 7))
	if err != nil {
		return err
	}
	second, err := Reconcile(ctx, again, facts, ReconcileOptions{At: s.ObservedAt})
	if err != nil {
		return err
	}
	digests := [2]string{}
	for i, x := range []*Snapshot{s, again} {
		items, external := BacklogItems(x)
		p, err := Schedule(items, ScheduleOptions{External: external})
		if err != nil {
			return err
		}
		digests[i] = p.Digest
	}
	r := &e.Reproducible
	r.Backlog, r.Report, r.Plan = s.ContentDigest() == again.ContentDigest(), second.Digest == e.Digest, digests[0] == digests[1]
	return nil
}
