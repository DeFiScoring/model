package planning

import (
	"cmp"
	"context"
	"slices"
	"strconv"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// SpecSchema names a feature specification.
const SpecSchema = "dsi.feature-spec.v1"

// Sections are the parts of every specification, in the order of the document.
var Sections = []string{"business_objective", "technical_objective", "evidence_and_limits", "affected_users", "alternatives", "reusable_components", "files_and_symbols", "database_impact", "api_impact", "dependencies", "sequence", "effort", "security", "performance", "tests", "regression_tests", "acceptance_criteria", "ownership", "rollout", "rollback", "reversibility", "documentation", "decisions"}

// ReadOnly tells whether DSI may not write to a repository. Work items for it are proposals for the people who own it.
func ReadOnly(repo string) bool { return strings.ToLower(repo) == "defiscoring/website" }

// Statement is one sentence of a specification with its basis: cited with sources, a rule, or unknown.
type Statement struct {
	Text    string   `json:"text"`
	Basis   string   `json:"basis"`
	Sources []Source `json:"sources"`
	Quoted  bool     `json:"quoted,omitzero"`
	Commit  string   `json:"commit,omitzero"`
}

func byRule(text string) Statement { return Statement{Text: text, Basis: "rule", Sources: []Source{}} }
func notKnown(text string) Statement {
	return Statement{Text: text, Basis: unknown, Sources: []Source{}}
}

func cited(text string, sources ...*Source) Statement {
	s := Statement{Text: text, Basis: "cited", Sources: []Source{}}
	for _, x := range sources {
		if x != nil {
			s.Sources = append(s.Sources, *x)
		}
	}
	if len(s.Sources) == 0 {
		return notKnown(text + " The source could not be cited.")
	}
	return s
}

func quoted(s Statement) Statement { s.Quoted = true; return s }

// Request is what somebody wants to have planned. A target is a path, or path#symbol.
type Request struct {
	Title   *string  `json:"title,omitzero"`
	Kind    *string  `json:"kind,omitzero"`
	Issue   *int     `json:"issue,omitzero"`
	Targets []string `json:"targets"`
}

// Blocker is a finding that a person must resolve before work starts.
type Blocker struct {
	Finding *string `json:"finding"`
	Kind    string  `json:"kind"`
	Status  string  `json:"status"`
	Reason  string  `json:"reason"`
}

// Revision is a repository at one commit.
type Revision struct {
	Repo   string `json:"repo"`
	Commit string `json:"commit"`
}

// SpecInputs name everything that a specification depends on.
type SpecInputs struct {
	Backlog    *string `json:"backlog"`
	Repository *string `json:"repository"`
	Report     *string `json:"report"`
	Rules      string  `json:"rules"`
}

// Spec is a specification for review. Status is not_reconciled, needs_review_first or ready_for_review, never approved.
type Spec struct {
	Schema     string                 `json:"schema"`
	Title      string                 `json:"title"`
	Kind       string                 `json:"kind"`
	Workflow   string                 `json:"workflow"`
	Risk       string                 `json:"risk"`
	Request    Request                `json:"request"`
	Issue      *int                   `json:"issue"`
	Repository *Revision              `json:"repository"`
	Inputs     SpecInputs             `json:"inputs"`
	Status     string                 `json:"status"`
	Blockers   []Blocker              `json:"blockers"`
	Writable   bool                   `json:"writable"`
	Sections   map[string][]Statement `json:"sections"`
	Plan       Plan                   `json:"plan"`
	Unknowns   int                    `json:"unknowns"`
}

// BuiltSpec is a specification with its digest.
type BuiltSpec struct {
	Spec   Spec   `json:"spec"`
	Digest string `json:"digest"`
}

// SpecContext is the evidence for a specification. Each part can be nil. All are pinned, so the same request gives the same bytes.
type SpecContext struct {
	Snapshot *Snapshot
	Facts    *Facts
	Report   *Report
}

// specWriter fills the sections. It writes no claim of its own: each statement has a source, a rule or "unknown".
type specWriter struct {
	ctx      context.Context
	err      error
	out      map[string][]Statement
	s        *Snapshot
	f        *Facts
	issue    *Issue
	kind     string
	w        Workflow
	text     string
	targets  []string
	files    []string // the files of the targets, in their order
	near     *Impact
	changed  []string // existing files under the targets
	isChange map[string]bool
	routes   []RouteFact
	tables   []TableFact
	docs     []string
}

func (w *specWriter) put(section string, l ...Statement) {
	w.out[section] = append(w.out[section], l...)
}

// cite keeps the first error, so that the sections stay readable. The specification fails as a whole then.
func (w *specWriter) cite(path string, span *Span) *Source {
	if w.err != nil {
		return nil
	}
	var s *Source
	s, w.err = w.f.Cite(w.ctx, path, span)
	return s
}

func (w *specWriter) citeBytes(path string, span ByteSpan) *Source {
	if w.err != nil {
		return nil
	}
	var s *Source
	s, w.err = w.f.CiteBytes(w.ctx, path, span)
	return s
}

func (w *specWriter) from(start, end int) *Source { return w.s.LocateIssue(w.issue, Span{start, end}) }

// flat is a quote on one line of at most 600 characters.
func flat(s string) string { return cutUnits(trim(squeeze(s)), 600) }

func underscores(s string) string { return strings.ReplaceAll(s, "_", " ") }

func routeName(r RouteFact) string {
	if r.Route.Method == nil {
		return trim(" " + r.Route.Path)
	}
	return trim(*r.Route.Method + " " + r.Route.Path)
}

func (w *specWriter) more(section string, all, shown int, what string) {
	if all > shown {
		w.put(section, notKnown(itoa(all-shown)+" more "+what+" are in reach and are not listed here.."))
	}
}

// BuildSpec builds a specification from evidence and fixed rules.
func BuildSpec(ctx context.Context, request Request, c SpecContext) (*BuiltSpec, error) {
	w := &specWriter{ctx: ctx, out: map[string][]Statement{}, s: c.Snapshot, f: c.Facts, isChange: map[string]bool{}}
	backlog := ""
	if c.Snapshot != nil {
		backlog = c.Snapshot.ContentDigest()
	}
	if c.Report != nil && c.Report.Inputs.Backlog != backlog {
		return nil, wire.Fail(wire.Drift, "report_of_another_backlog")
	}
	if request.Issue != nil {
		if c.Snapshot != nil {
			w.issue = c.Snapshot.issue(*request.Issue)
		}
		if w.issue == nil {
			return nil, wire.Fail(wire.Unavailable, "issue_not_in_snapshot")
		}
	}
	w.targets = sortedUnique(request.Targets)
	request.Targets = w.targets
	if slices.ContainsFunc(w.targets, func(t string) bool { return !IsPath(fileOf(t)) }) {
		return nil, wire.Fail(wire.Usage, "bad_target")
	}
	var title *string
	if w.issue != nil {
		title = &w.issue.Title
		w.text = cutUnits(w.issue.Body, 2000)
	}
	if request.Title != nil {
		title = request.Title
	}
	if title != nil {
		w.text = *title + "\n" + w.text
	} else {
		w.text = "\n" + w.text
	}
	if err := w.chooseKind(request.Kind); err != nil {
		return nil, err
	}
	w.lookAround()
	w.objectives(request.Title)
	w.evidence()
	w.interfaces()
	w.components()
	w.dependencies()
	plan, err := w.work()
	if err != nil {
		return nil, err
	}
	w.release(plan)
	if w.err != nil {
		return nil, w.err
	}
	if title == nil {
		return nil, wire.Fail(wire.Usage, "title_required")
	}

	spec := Spec{Schema: SpecSchema, Title: *title, Kind: w.kind, Workflow: w.w.Label, Risk: w.w.Risk, Request: request, Inputs: SpecInputs{Rules: rulesDigest}, Status: "not_reconciled", Blockers: w.blockers(c.Report), Sections: w.out, Plan: *plan}
	target := ""
	if c.Snapshot != nil {
		spec.Inputs.Backlog, target = &backlog, c.Snapshot.Repo
	}
	if w.f != nil {
		spec.Repository = &Revision{w.f.Data.Repo, w.f.Data.Commit}
		spec.Inputs.Repository, target = &w.f.Digest, w.f.Data.Repo
	}
	spec.Writable = target != "" && !ReadOnly(target)
	if c.Report != nil {
		d, err := wire.Digest(c.Report)
		if err != nil {
			return nil, wire.Fail(wire.Failed, "report_not_canonical")
		}
		spec.Inputs.Report = &d
	}
	if w.issue != nil {
		spec.Issue = &w.issue.Number
		if c.Report != nil && len(spec.Blockers) > 0 {
			spec.Status = "needs_review_first"
		} else if c.Report != nil {
			spec.Status = "ready_for_review"
		}
	}
	for _, l := range w.out {
		for _, x := range l {
			if x.Basis == unknown {
				spec.Unknowns++
			}
		}
	}
	d, err := wire.Digest(spec)
	if err != nil {
		return nil, wire.Fail(wire.Failed, "specification_not_canonical")
	}
	return &BuiltSpec{spec, d}, nil
}

// chooseKind takes the kind of the request, or the one workflow that fits best. It never guesses between two.
func (w *specWriter) chooseKind(asked *string) (err error) {
	fits := Classify(w.targets, w.text)
	switch {
	case asked != nil:
		w.kind = *asked
	case len(fits) == 1 || len(fits) > 1 && (fits[0].Paths > fits[1].Paths || fits[0].Words > fits[1].Words):
		w.kind = fits[0].Kind
	case len(fits) == 0:
		return wire.Fail(wire.Abstained, "no_workflow_fits")
	default:
		var names []string
		for _, f := range first(fits, 4) {
			names = append(names, f.Kind)
		}
		return wire.Fail(wire.Abstained, "several_workflows_fit", strings.Join(names, ", "))
	}
	w.w, err = workflow(w.kind)
	return err
}

// lookAround finds the files, routes and tables near the change.
func (w *specWriter) lookAround() {
	w.files = unique(filesOf(w.scopedTargets()), func(f string) string { return f })
	if w.f == nil {
		return
	}
	for _, f := range w.files {
		w.changed = append(w.changed, w.f.Under(f)...)
	}
	w.isChange = setOf(w.changed)
	w.near = Reach(w.f, w.changed)
	hit := setOf(w.changed)
	if w.near != nil {
		for _, x := range w.near.Sources {
			hit[x.Path] = true
		}
	}
	w.routes = unique(filter(w.f.Data.Routes, func(r RouteFact) bool { return hit[r.Handler.Path] || hit[r.Source] }), func(r RouteFact) string {
		method := "null"
		if r.Route.Method != nil {
			method = *r.Route.Method
		}
		return method + " " + r.Route.Path + " " + r.Handler.Path
	})
	w.tables = filter(w.f.Data.Tables, func(t TableFact) bool {
		return slices.ContainsFunc(t.Migrations, func(m string) bool { return w.isChange[m] })
	})
	for _, d := range w.f.Data.Documents {
		if w.namesChange(d) {
			w.docs = append(w.docs, d.Path)
		}
	}
}

func (w *specWriter) targetSymbols(path, name string) []Symbol {
	return filter(w.f.symbols(name), func(s Symbol) bool { return s.Path == path })
}

// Only an operator's explicit and unambiguous native symbol target can narrow a proposed work scope.
func (w *specWriter) scopedTargets() []string {
	return filter(w.targets, func(target string) bool {
		path, name, hasSymbol := strings.Cut(target, "#")
		return !nativeSource.Test(path) || !hasSymbol || w.f != nil && name != "" && len(w.targetSymbols(path, name)) == 1
	})
}

func (w *specWriter) namesChange(d Document) bool {
	return slices.ContainsFunc(d.Paths, func(p DocumentPath) bool { return slices.Contains(w.files, p.Path) })
}

func (w *specWriter) objectives(title *string) {
	const section = "technical_objective"
	w.put("business_objective", notKnown("Nobody has recorded which user or business result this change must reach, or how to measure it."))
	if w.issue == nil {
		name := "none"
		if title != nil {
			name = strings.ReplaceAll(*title, "`", "'")
		}
		w.put(section, notKnown("The request states only a title: \""+name+"\"."))
		return
	}
	if o := w.issue.Parsed.Objective; o != nil {
		if q := flat(unitSlice(w.issue.Body, o.Start, o.End)); q != "" {
			w.put(section, quoted(cited(q, w.from(o.Start, o.End))))
			return
		}
	}
	w.put(section, quoted(cited(w.issue.Title, w.s.LocateTitle(w.issue))))
}

const noFiles = "The request names no file, so nothing here was compared with code."

func (w *specWriter) evidence() {
	const section = "evidence_and_limits"
	if w.f == nil {
		w.put(section, notKnown("No repository revision was supplied, so nothing here was compared with code."))
	} else {
		for _, f := range w.files {
			if under := w.f.Under(f); len(under) > 0 {
				w.put(section, cited(Code(f)+" exists at the pinned revision.", w.cite(under[0], nil)))
			} else if to := w.f.renamed(f, ""); to != "" {
				w.put(section, notKnown(Code(f)+" does not exist at the pinned revision. It is now "+Code(to)+"."))
			} else {
				w.put(section, notKnown(Code(f)+" does not exist at the pinned revision. It may be new, or the name may be wrong."))
			}
		}
		for _, d := range first(filter(w.f.Data.Debt, func(d Debt) bool { return w.isChange[d.Path] }), 10) {
			w.put(section, cited(Code(d.Path)+" has a "+strings.Replace(d.Kind, "_", " ", 1)+" mark.", w.cite(d.Path, &d.Span)))
		}
		if w.f.Data.Edges == nil {
			w.put(section, notKnown("No code index was supplied, so callers, routes, tables and tests are not known."))
		}
	}
	if w.s != nil {
		for _, g := range w.s.Gaps {
			w.put(section, notKnown("The backlog snapshot has a gap: "+underscores(g)+"."))
		}
	}
	if len(w.out[section]) == 0 {
		w.put(section, notKnown(noFiles))
	}
}

// interfaces describes users, routes and tables.
func (w *specWriter) interfaces() {
	for _, r := range first(w.routes, 10) {
		w.put("affected_users", cited("Clients of "+Code(routeName(r))+" can see a change.", w.citeBytes(r.Source, r.Span)))
	}
	w.put("affected_users", notKnown("The number of affected users is not known. No usage data was read."))
	for _, a := range w.w.Alternatives {
		w.put("alternatives", byRule(a.Option+". Choose this when: "+strings.ToLower(a.When[:1])+a.When[1:]+"."))
	}
	w.put("alternatives", byRule("Do nothing. Choose this when the evidence does not show a problem."))

	for _, t := range w.tables {
		var sources []*Source
		for _, m := range first(filter(t.Migrations, func(m string) bool { return w.isChange[m] }), 3) {
			sources = append(sources, w.cite(m, nil))
		}
		w.put("database_impact", cited("The change touches a migration of table "+Code(t.Name)+".", sources...))
	}
	if len(w.tables) == 0 && w.near != nil && !slices.Contains(w.w.Impact, "database") {
		w.put("database_impact", notKnown("The changed files define no table. Queries inside them were not compared."))
	} else if len(w.tables) == 0 {
		w.put("database_impact", notKnown("The affected tables, rows and readers are not known."))
	}
	for _, r := range first(w.routes, 15) {
		w.put("api_impact", cited(Code(routeName(r))+" is served by "+Code(r.Handler.Path)+".", w.citeBytes(r.Source, r.Span)))
	}
	if len(w.routes) == 0 && w.near != nil {
		w.put("api_impact", notKnown("No route was found in reach of the change. The index can miss a computed route."))
	} else if len(w.routes) == 0 {
		w.put("api_impact", notKnown("The affected routes are not known."))
	}
	w.more("api_impact", len(w.routes), 15, "routes")
}

// components lists what exists already and what the change touches.
func (w *specWriter) components() {
	const reuse, section = "reusable_components", "files_and_symbols"
	if w.f != nil && w.f.Data.Symbols != nil {
		want := setOf(words(w.text))
		type similar struct {
			Symbol
			common int
		}
		var found []similar
		for _, s := range w.f.Data.Symbols {
			if w.isChange[s.Path] || w.f.Data.Files[s.Path].Role != "source" {
				continue
			}
			n := 0
			for x := range setOf(words(s.Name)) {
				if want[x] {
					n++
				}
			}
			if n >= 2 {
				found = append(found, similar{s, n})
			}
		}
		slices.SortStableFunc(found, func(a, b similar) int {
			return cmp.Or(cmp.Compare(b.common, a.common), wire.Compare(a.Path+a.Name, b.Path+b.Name))
		})
		for _, s := range first(found, 5) {
			w.put(reuse, cited(Code(s.Name)+" in "+Code(s.Path)+" has a similar name. Whether it fits was not checked.", w.citeBytes(s.Path, s.Span)))
		}
		if len(found) == 0 {
			w.put(reuse, notKnown("No symbol with a similar name was found. That does not prove there is none."))
		}
	} else {
		w.put(reuse, notKnown("Existing components were not searched, because no code index was supplied."))
	}

	for _, t := range w.targets {
		parts := strings.Split(t, "#")
		path, symbol := parts[0], ""
		if len(parts) > 1 {
			symbol = parts[1]
		}
		var under []string
		if w.f != nil {
			under = w.f.Under(path)
		}
		if len(under) == 0 {
			w.put(section, notKnown(Code(t)+" was requested and not found."))
			continue
		}
		if symbol == "" {
			w.put(section, cited("Change "+Code(t)+".", w.cite(under[0], nil)))
			continue
		}
		all := w.targetSymbols(path, symbol)
		switch len(all) {
		case 1:
			w.put(section, cited("Change "+Code(t)+".", w.citeBytes(path, all[0].Span)))
		case 0:
			w.put(section, notKnown(Code(symbol)+" was not found in "+Code(path)+"."))
		default:
			w.put(section, notKnown(Code(symbol)+" has multiple indexed definitions in "+Code(path)+"."))
		}
	}
	if w.near != nil {
		for _, x := range first(w.near.Sources, 15) {
			w.put(section, cited("Check "+Code(x.Path)+". It depends on the change, with index confidence "+number(x.Confidence)+".", w.cite(x.Path, nil)))
		}
		w.more(section, len(w.near.Sources), 15, "source files")
	}
	if len(w.targets) == 0 {
		w.issueComponents(section)
		w.put(section, notKnown("The request names no file."))
	}
}

// issueComponents provides navigation evidence only. Issue text does not select edit targets or dependency edges.
func (w *specWriter) issueComponents(section string) {
	if w.f == nil || w.issue == nil {
		return
	}
	seen := map[string]bool{}
	add := func(key string, s Statement) {
		if !seen[key] && len(seen) < 12 {
			seen[key] = true
			w.put(section, s)
		}
	}
	for _, m := range w.issue.Parsed.Mentions {
		if f, known := w.f.Data.Files[m.Path]; known && nativeSource.Test(m.Path) && (f.Role == "source" || f.Role == "test") {
			add(m.Path, cited("The issue names "+Code(m.Path)+" as a component to inspect.", w.from(m.Start, m.End), w.cite(m.Path, nil)))
		}
	}
	for _, m := range w.issue.Parsed.Symbols {
		all := w.f.symbols(m.Name)
		if !slices.ContainsFunc(all, func(s Symbol) bool { return nativeSource.Test(s.Path) }) {
			continue
		}
		if len(all) != 1 {
			add(m.Name, notKnown("The issue names "+Code(m.Name)+", which has multiple indexed definitions."))
			continue
		}
		s := all[0]
		add(m.Name, cited("The issue names "+Code(m.Name)+" in "+Code(s.Path)+" as a component to inspect.", w.from(m.Start, m.End), w.citeBytes(s.Path, s.Span)))
	}
}

// number writes a number as the first implementation did.
func number(f float64) string {
	s, err := wire.FormatNumber(f)
	if err != nil {
		return "?"
	}
	return s
}

func (w *specWriter) dependencies() {
	const section = "dependencies"
	if w.issue != nil {
		for _, d := range w.issue.Parsed.DependsOn {
			state := "not in the snapshot"
			if t := w.s.issue(d.Number); t != nil {
				state = t.State
			} else if p := w.s.pull(d.Number); p != nil {
				state = p.State
			}
			w.put(section, cited("Depends on item "+itoa(d.Number)+", which is "+state+".", w.from(d.Start, d.End)))
		}
		if !w.issue.Parsed.DependenciesStated {
			w.put(section, notKnown("The issue does not state its dependencies."))
		}
	}
	if w.kind == "dependency_upgrade" && w.f != nil {
		said := setOf(words(w.text))
		for _, d := range w.f.Data.Dependencies {
			if slices.ContainsFunc(words(d.Name), func(x string) bool { return !said[x] }) {
				continue
			}
			var at *Source
			if d.Span != nil {
				at = w.cite(d.Path, d.Span)
			}
			w.put(section, cited(Code(d.Name)+" is at "+Code(d.Range)+" in "+Code(d.Path)+".", at))
		}
	}
	if len(w.out[section]) == 0 {
		w.put(section, notKnown("No dependency was stated or found."))
	}
}

// work gives the steps, their effort and the checks.
func (w *specWriter) work() (*Plan, error) {
	var near []Reached
	if w.near != nil {
		near = w.near.Tests
	}
	tests := make([]string, 0, len(near))
	for _, x := range near {
		tests = append(tests, x.Path)
	}
	if w.issue != nil {
		for _, p := range w.issue.Parsed.OwnedPaths {
			if testDirectory.Test(p.Path) {
				tests = append(tests, p.Path)
			}
		}
	}
	items, err := Decompose(w.kind, w.scopedTargets(), tests, w.docs, strings.ReplaceAll(w.kind, "_", "-"))
	if err != nil {
		return nil, err
	}
	planned, err := Schedule(items, ScheduleOptions{MaxWriters: 1})
	if err != nil {
		return nil, err
	}
	for _, x := range items {
		text := x.ID + ": " + x.Title + "."
		if len(x.Deps) > 0 {
			text += " After " + strings.Join(x.Deps, ", ") + "."
		}
		if x.Write == nil {
			text += " Its files are not known yet."
		}
		w.put("sequence", byRule(text))
	}
	h, reach := planned.Plan.Hours, "The reach of the change is not known, so the high value can be too low."
	if w.near != nil {
		reach = "The change reaches " + itoa(len(w.near.Sources)) + " source files and " + itoa(len(near)) + " tests."
	}
	w.put("effort", byRule(number(h.WorkLow)+" to "+number(h.WorkHigh)+" hours, most likely "+number(h.WorkLikely)+". These are starting values from a rule table, not measurements."), notKnown("No finished task of this kind was compared. "+reach))
	w.rules("security", w.w.Security)
	w.rules("performance", w.w.Performance)
	w.put("performance", notKnown("No current measurement was supplied."))
	w.rules("tests", w.w.Tests)
	for _, x := range first(near, 15) {
		w.put("tests", cited("Run "+Code(x.Path)+".", w.cite(x.Path, nil)))
	}
	w.more("tests", len(near), 15, "tests")
	if len(near) == 0 && w.near != nil {
		w.put("tests", notKnown("The index links no test to the changed files."))
	} else if len(near) == 0 {
		w.put("tests", notKnown("The tests that cover the change are not known."))
	}
	w.rules("regression_tests", w.w.Regression)
	w.pastDefects()

	const criteria = "acceptance_criteria"
	if w.issue != nil {
		for _, c := range w.issue.Parsed.Criteria {
			w.put(criteria, quoted(cited(c.Text, w.from(c.Start, c.End))))
		}
	}
	if w.issue == nil || len(w.issue.Parsed.Criteria) == 0 {
		w.put(criteria, notKnown("No acceptance criteria are recorded. A person must write them before work starts."))
	}
	w.put(criteria, byRule("The new test fails on the base revision and passes on the change."), byRule("A person who is not the author reviews the change."))
	return &planned.Plan, nil
}

func (w *specWriter) rules(section string, l []string) {
	for _, x := range l {
		w.put(section, byRule(x))
	}
}

func (w *specWriter) pastDefects() {
	if w.f == nil {
		return
	}
	n := 0
	for _, d := range w.f.Data.Defects {
		c := w.f.Data.Commits[w.f.position[d.SHA]]
		if n == 5 || !slices.ContainsFunc(c.Files, func(f CommitFile) bool { return w.isChange[f.Path] }) {
			continue
		}
		n++
		s := notKnown("An earlier commit " + d.SHA[:12] + " repaired these files (" + underscores(strings.Join(d.Classes, ", ")) + "). Check that a test covers it.")
		s.Commit = d.SHA
		w.put("regression_tests", s)
	}
}

// release describes who owns the change, how it goes out, and how it comes back.
func (w *specWriter) release(plan *Plan) {
	if w.issue != nil {
		for _, o := range w.issue.Parsed.OwnedPaths {
			w.put("ownership", cited("The issue claims "+Code(o.Path)+".", w.from(o.Start, o.End)))
		}
	}
	w.put("ownership", notKnown("Nobody has recorded which person answers for this change after it is released."))
	w.put("rollout", byRule("A person merges and deploys. Nothing here can do that."))
	if len(plan.Items) > 1 {
		ids := make([]string, len(plan.Items))
		for i, x := range plan.Items {
			ids[i] = x.ID
		}
		w.put("rollout", byRule("Release in this order: "+strings.Join(ids, ", ")+". Check each step before the next one."))
	}
	w.put("rollout", notKnown("Nobody has recorded when this is released, for whom first, or which sign would stop it."))
	w.rules("rollback", w.w.Rollback)
	back := "Reverting the commit undoes the code. Data, cache entries and messages that it already wrote stay."
	if w.kind == "d1_migration" || len(w.tables) > 0 {
		back = "This changes stored data. Reverting the code does not undo a migration that ran, and rows written since then stay."
	}
	w.put("reversibility", byRule(back), notKnown("Nobody has tried the way back."))
	w.rules("documentation", w.w.Documentation)
	for _, p := range first(w.docs, 10) {
		w.put("documentation", cited("Check "+Code(p)+", which names a changed file.", w.cite(p, nil)))
	}
	for _, d := range w.w.Decisions {
		w.put("decisions", notKnown(d))
	}
	if w.f == nil {
		return
	}
	for _, d := range w.f.Data.Documents {
		if !slices.Contains(w.f.Data.Decisions, d.Path) || !w.namesChange(d) {
			continue
		}
		old := ""
		if d.SupersededBy != nil {
			old = " and it is superseded"
		}
		w.put("decisions", cited(Code(d.Path)+" is a decision about these files"+old+". Confirm that it still applies.", w.cite(d.Path, nil)))
	}
}

// These concern every subject. In the other findings the first subject has the problem, and the rest explain it.
var mutual = setOf([]string{"duplicate_issue", "circular_dependency", "multiple_writers", "conflicting_ownership"})
var stops = setOf([]string{"circular_dependency", "blocked_issue", "existing_pull_request", "multiple_writers", "conflicting_ownership", "duplicate_issue", "already_implemented", "missing_acceptance_criteria", "missing_ownership", "stale_plan", "missing_dependency", "missing_dependency_information", "reopened_regression", "partially_implemented", "overlapping_implementation", "milestone_order"})

func (w *specWriter) blockers(report *Report) []Blocker {
	out := []Blocker{}
	if w.issue == nil {
		return out
	}
	if report != nil {
		for _, f := range report.Findings {
			mine := func(s Subject) bool { return s.isIssue(w.issue.Number) }
			if stops[f.Kind] && (mine(f.Subjects[0]) || mutual[f.Kind] && slices.ContainsFunc(f.Subjects, mine)) {
				out = append(out, Blocker{&f.ID, f.Kind, f.Status, f.Reason})
			}
		}
	}
	if w.issue.State == "closed" {
		out = append(out, Blocker{nil, "closed_issue", verified, "issue_is_closed"})
	}
	return out
}

// quotes tells whether a quoted statement is the text at its source.
func quotes(text string, src Source, s *Snapshot) bool {
	if src.GitHub == nil || s == nil {
		return false
	}
	field, _, known := s.field(src.GitHub)
	return known && flat(unitSlice(field, src.GitHub.Start, src.GitHub.End)) == flat(text)
}

// SpecProblems checks that every section is filled and that every cited statement resolves. An empty list means that the
// specification can be read, not that it is right. references are the facts of other repositories.
func SpecProblems(ctx context.Context, spec *Spec, s *Snapshot, facts *Facts, references []*Facts) ([]string, error) {
	out, repos := []string{}, map[string]*Facts{}
	if spec == nil || spec.Schema != SpecSchema {
		return []string{"bad_schema"}, nil
	}
	if facts != nil {
		repos[facts.Data.Repo] = facts
	}
	for _, f := range references {
		repos[f.Data.Repo] = f
	}
	for _, section := range Sections {
		if len(spec.Sections[section]) == 0 {
			out = append(out, section+":empty")
		}
		for i, x := range spec.Sections[section] {
			bad := func(what string) { out = append(out, section+"."+strconv.Itoa(i)+":"+what) }
			switch {
			case !slices.Contains([]string{"cited", "rule", unknown}, x.Basis) || x.Text == "":
				bad("bad_statement")
			case x.Basis == "cited" && len(x.Sources) == 0:
				bad("no_source")
			case x.Basis != "cited" && len(x.Sources) > 0:
				bad("unexpected_source")
			default:
				for _, src := range x.Sources {
					p, err := sourceProblem(ctx, src, s, func(repo string) *Facts { return repos[repo] })
					if err != nil {
						return nil, err
					}
					if p != "" {
						bad(p)
					} else if x.Quoted && !quotes(x.Text, src, s) {
						bad("quote_differs_from_source")
					}
				}
			}
		}
	}
	slices.SortFunc(out, wire.Compare)
	return out, nil
}

// Budget bounds one task.
type Budget struct {
	MaxSteps        int64 `json:"max_steps"`
	MaxWallMS       int64 `json:"max_wall_ms"`
	MaxTokens       int64 `json:"max_tokens"`
	MaxFiles        int64 `json:"max_files"`
	MaxChangedLines int64 `json:"max_changed_lines"`
}

// TaskScope holds the paths that a task may read and write.
type TaskScope struct {
	Read    []string `json:"read"`
	Write   []string `json:"write"`
	Exclude []string `json:"exclude"`
}

// TaskTarget is the repository and base commit of a task.
type TaskTarget struct {
	Repo    string `json:"repo"`
	BaseSHA string `json:"base_sha"`
}

// ProposedTask is a shared Task (dsi.task.v1) in the state "proposed". It has no lease, and planning cannot give it one.
type ProposedTask struct {
	Schema          string     `json:"schema"`
	ID              string     `json:"id"`
	Parent          *string    `json:"parent"`
	Title           string     `json:"title"`
	Goal            string     `json:"goal"`
	Profile         string     `json:"profile"`
	Mode            string     `json:"mode"`
	State           string     `json:"state"`
	Target          TaskTarget `json:"target"`
	Scope           TaskScope  `json:"scope"`
	DependsOn       []string   `json:"depends_on"`
	EvidenceIDs     []string   `json:"evidence_ids"`
	MissingEvidence []string   `json:"missing_evidence"`
	Budget          Budget     `json:"budget"`
	Lease           *string    `json:"lease"`
	Checkpoint      *string    `json:"checkpoint"`
	TerminalReason  *string    `json:"terminal_reason"`
	CreatedAt       string     `json:"created_at"`
	UpdatedAt       string     `json:"updated_at"`
}

// TaskOptions complete a work item to a task. ProfileFor comes from the orchestrator (#16). Prefix "" means "task.plan".
type TaskOptions struct {
	Repo       string
	BaseSHA    string
	Read       []string
	Budget     Budget
	ProfileFor func(work, mode string) (string, error)
	At         string
	Prefix     string
}

// ProposeTask makes a shared Task for one item. It is a proposal only: a person must accept it.
func ProposeTask(x WorkItem, o TaskOptions) (*ProposedTask, error) {
	if o.Prefix == "" {
		o.Prefix = "task.plan"
	}
	id := func(s string) string { return strings.ReplaceAll(o.Prefix+"."+s, "_", "-") }
	mode, write, missing, locked := "read-only", []string{}, []string{}, ReadOnly(o.Repo)
	if !locked && len(x.Write) > 0 {
		mode, write = "write", x.Write
	}
	if locked && x.Write.writes() {
		missing = append(missing, "repository_is_read_only")
	}
	if x.Write == nil {
		missing = append(missing, "write_scope_unknown")
	}
	profile, err := o.ProfileFor(x.Work, mode)
	if err != nil {
		return nil, err
	}
	t := &ProposedTask{
		Schema: "dsi.task.v1", ID: id(x.ID), Title: x.Title, Goal: x.Title + ". This is a proposal: a person must accept it first.", Profile: profile, Mode: mode, State: "proposed",
		Target: TaskTarget{o.Repo, o.BaseSHA}, Scope: TaskScope{o.Read, write, []string{}}, DependsOn: []string{}, EvidenceIDs: []string{}, MissingEvidence: missing, Budget: o.Budget, CreatedAt: o.At, UpdatedAt: o.At,
	}
	for _, d := range x.Deps {
		t.DependsOn = append(t.DependsOn, id(d))
	}
	return t, wire.AssertContract("task", t)
}
