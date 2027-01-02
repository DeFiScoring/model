package planning

import (
	"context"
	json "encoding/json/v2"
	"regexp"
	"slices"
	"strconv"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

const day = 86_400_000

// Ownership is the ownership file of a repository with the digest of its exact content.
type Ownership struct {
	wire.Ownership
	Digest string
}

// ReadOwnership reads and checks an ownership file.
func ReadOwnership(data []byte) (*Ownership, error) {
	v, err := wire.Parse(data)
	if err != nil {
		return nil, wire.Fail(wire.Usage, "unreadable_input")
	}
	bad := wire.Fail(wire.Usage, "bad_ownership")
	out := &Ownership{}
	if json.Unmarshal(data, &out.Ownership) != nil {
		return nil, bad
	}
	if err := out.Check(); err != nil {
		return nil, err
	}
	for _, p := range out.Paths {
		if p.Issue < 1 { // no issue has this number, so the entry would look like a path without an owner
			return nil, bad
		}
	}
	if out.Digest, err = wire.Digest(v); err != nil {
		return nil, bad
	}
	return out, nil
}

// ReconcileOptions are the other inputs of a report. At is the time to compare activity with; "" is the time of the snapshot.
// References are the facts of other repositories that issues cite.
type ReconcileOptions struct {
	At         string
	Ownership  *Ownership
	Limits     *Limits
	References []*Facts

	ofItself bool // report what an issue says about itself, as the first implementation did. Only its recorded cases set this.
}

// Requirements are the acceptance criteria of all issues, compared with the names at the revision. facts can be nil.
func Requirements(s *Snapshot, facts *Facts) []Requirement {
	lists := make([][]Requirement, len(s.Issues))
	_ = each(len(s.Issues), func(i int) error {
		x := &s.Issues[i]
		for k, c := range x.Parsed.Criteria {
			r := Requirement{ID: "req." + itoa(x.Number) + "." + itoa(k+1), Issue: x.Number, Checked: c.Checked, Source: s.LocateIssue(x, Span{c.Start, c.End}), Anchors: []Anchor{}, State: unknown}
			for _, m := range x.Parsed.Mentions {
				if m.Start >= c.Start && m.End <= c.End {
					r.Anchors = append(r.Anchors, Anchor{"path", m.Path})
				}
			}
			for _, m := range x.Parsed.Symbols {
				if m.Start >= c.Start && m.End <= c.End {
					r.Anchors = append(r.Anchors, Anchor{"symbol", m.Name})
				}
			}
			r.compare(facts)
			lists[i] = append(lists[i], r)
		}
		return nil
	})
	return append([]Requirement{}, slices.Concat(lists...)...)
}

func (r *Requirement) compare(facts *Facts) {
	if len(r.Anchors) == 0 {
		r.Reason = ptr("names_no_file_or_symbol")
		return
	}
	if facts == nil {
		r.Reason = ptr("repository_not_supplied")
		return
	}
	n := 0
	for _, a := range r.Anchors {
		switch {
		case a.Type == "path":
			if len(facts.Under(a.Value)) > 0 {
				n++
			}
		case facts.Data.Symbols == nil:
			r.Reason = ptr("code_index_not_supplied")
			return
		case len(facts.bySymbol[a.Value]) > 0:
			n++
		}
	}
	switch n {
	case len(r.Anchors):
		r.State = "named_parts_exist"
	case 0:
		r.State = "no_named_part_exists"
	default:
		r.State = "some_named_parts_exist"
	}
}

type serving struct {
	pull   *Pull
	closes bool
}

// reconciler holds what the steps of one comparison share. Each step adds its findings.
type reconciler struct {
	findings
	s         *Snapshot
	facts     *Facts
	owners    *Ownership
	limits    Limits
	at        int64
	known     map[string]*Facts // by lower-case name of the repository
	open      []*Issue
	openPulls []*Pull
	serving   map[int][]serving
	needs     map[int][]*Requirement
	ofItself  bool
}

func (r *reconciler) here(x *Issue, start, end int) *Source {
	return r.s.LocateIssue(x, Span{start, end})
}
func (r *reconciler) mention(x *Issue, m Mention) *Source { return r.here(x, m.Start, m.End) }
func (r *reconciler) title(x *Issue) *Source              { return r.s.LocateTitle(x) }
func (r *reconciler) pullTitle(p *Pull) *Source           { return r.s.locatePull(p, false) }
func (r *reconciler) pullBody(p *Pull) *Source            { return r.s.locatePull(p, true) }

// Reconcile compares the backlog with itself, with pull requests and with one repository revision. facts can be nil.
// It writes nothing: every finding goes to a person.
func Reconcile(ctx context.Context, s *Snapshot, facts *Facts, o ReconcileOptions) (*Reconciled, error) {
	if facts != nil && facts.Data.Repo != s.Repo {
		facts = nil
	}
	if o.At == "" {
		o.At = s.ObservedAt
	}
	at, ok := wire.UTCMillis(o.At)
	if !ok {
		return nil, wire.Fail(wire.Usage, "bad_time")
	}
	r := &reconciler{s: s, facts: facts, owners: o.Ownership, limits: DefaultLimits, at: at, known: map[string]*Facts{}, serving: map[int][]serving{}, needs: map[int][]*Requirement{}, ofItself: o.ofItself}
	if o.Limits != nil {
		r.limits = *o.Limits
	}
	for _, f := range o.References {
		r.known[strings.ToLower(f.Data.Repo)] = f
	}
	if facts != nil {
		r.known[strings.ToLower(facts.Data.Repo)] = facts
	}
	for i := range s.Issues {
		if s.Issues[i].State == "open" {
			r.open = append(r.open, &s.Issues[i])
		}
	}
	for i := range s.Pulls {
		p := &s.Pulls[i]
		if p.State == "open" {
			r.openPulls = append(r.openPulls, p)
		}
		for _, l := range []struct {
			numbers []int
			closes  bool
		}{{p.Links.Closes, true}, {p.Links.Refs, false}} {
			for _, n := range l.numbers {
				r.serving[n] = append(r.serving[n], serving{p, l.closes})
			}
		}
	}
	requirements := Requirements(s, facts)
	for i := range requirements {
		x := &requirements[i]
		r.needs[x.Issue] = append(r.needs[x.Issue], x)
	}

	r.duplicates()
	r.dependencies()
	r.writers()
	r.pullRequests()
	for _, x := range r.open {
		if err := r.implementation(ctx, x); err != nil {
			return nil, err
		}
	}
	r.statements()
	if err := r.citedFiles(ctx); err != nil {
		return nil, err
	}
	r.oldPulls()
	if facts != nil {
		found, err := documentFindings(ctx, facts)
		if err != nil {
			return nil, err
		}
		r.findings = append(r.findings, found...)
	}
	if ctx.Err() != nil {
		return nil, wire.Fail(wire.Unavailable, "cancelled")
	}

	report := Report{Schema: ReportSchema, Repo: s.Repo, Inputs: Inputs{ReadAt: o.At, Backlog: s.ContentDigest(), References: []string{}, Limits: r.limits}, Findings: r.sorted(), Counts: map[string]Count{}, Requirements: requirements, Gaps: s.Gaps}
	if facts != nil {
		report.Revision, report.Inputs.Repository = &facts.Data.Commit, &facts.Digest
		report.Gaps = sortedUnique(slices.Concat(s.Gaps, facts.Data.Gaps))
	} else {
		report.Gaps = sortedUnique(append(slices.Clone(s.Gaps), "repository_not_supplied"))
	}
	for _, f := range o.References {
		report.Inputs.References = append(report.Inputs.References, f.Digest)
	}
	slices.SortFunc(report.Inputs.References, wire.Compare)
	if o.Ownership != nil {
		report.Inputs.Ownership = &o.Ownership.Digest
	}
	for _, f := range report.Findings {
		c := report.Counts[f.Kind]
		switch f.Status {
		case verified:
			c.Verified++
		case probable:
			c.Probable++
		default:
			c.Unknown++
		}
		report.Counts[f.Kind] = c
	}
	d, err := wire.Digest(report)
	if err != nil {
		return nil, wire.Fail(wire.Failed, "report_not_canonical")
	}
	return &Reconciled{report, d}, nil
}

func (r *reconciler) duplicates() {
	paired := map[[2]int]bool{}
	pair := func(a, b int, status, reason string, detail Detail) {
		k := [2]int{min(a, b), max(a, b)}
		if a == b || paired[k] {
			return
		}
		paired[k] = true
		x, y := r.s.issue(k[0]), r.s.issue(k[1])
		if x.State != "open" && y.State != "open" {
			return
		}
		r.add("duplicate_issue", status, reason, []Subject{onIssue(x.Number), onIssue(y.Number)}, []*Source{r.title(x), r.title(y)}, detail)
	}
	readable := filter(issuePointers(r.s.Issues), func(x *Issue) bool { return x.Title != "" })
	whole := filter(readable, func(x *Issue) bool { return !x.Truncated && (len(x.Body) >= 40 && unitLen(x.Body) >= 40) })
	for _, p := range similarPairs(whole, exactText, 0) {
		pair(p.A, p.B, verified, "same_text_after_normalization", Detail{Score: ptr(1.0)})
	}
	for i := range r.s.Issues {
		x := &r.s.Issues[i]
		for _, y := range x.Parsed.Relations {
			if y.Kind != "duplicate_of" || y.Number == x.Number && !r.ofItself {
				continue
			}
			if r.s.issue(y.Number) != nil {
				pair(x.Number, y.Number, probable, "stated_by_an_author", Detail{})
			} else if x.State == "open" {
				r.add("duplicate_issue", unknown, "referenced_item_not_in_snapshot", []Subject{onIssue(x.Number)}, []*Source{r.here(x, y.Start, y.End)}, Detail{Number: &y.Number})
			}
		}
	}
	for _, p := range similarPairs(readable, structural, r.limits.Duplicate) {
		pair(p.A, p.B, probable, "similar_text_and_names", Detail{Score: &p.Score})
	}
}

var milestoneForm = regexp.MustCompile(`^M(\d+)`)

func milestoneOf(x *Issue) string {
	name := x.Milestone
	if name == nil {
		name = x.Parsed.MilestoneTag
	}
	if name == nil {
		return ""
	}
	if m := milestoneForm.FindStringSubmatch(*name); m != nil {
		return m[1]
	}
	return ""
}

func later(a, b string) bool {
	x, _ := strconv.ParseFloat(a, 64)
	y, _ := strconv.ParseFloat(b, 64)
	return x > y
}

func (r *reconciler) dependencies() {
	nodes := make([]node[int], len(r.open))
	for i, x := range r.open {
		nodes[i].id = x.Number
		for _, d := range x.Parsed.DependsOn {
			nodes[i].deps = append(nodes[i].deps, d.Number)
		}
	}
	for _, group := range cycles(nodes, byIssue) {
		var subjects []Subject
		var evidence []*Source
		for _, n := range group {
			subjects = append(subjects, onIssue(n))
			x := r.s.issue(n)
			for _, d := range x.Parsed.DependsOn {
				if slices.Contains(group, d.Number) {
					evidence = append(evidence, r.mention(x, d))
				}
			}
		}
		r.add("circular_dependency", verified, "each_issue_waits_for_another", subjects, evidence, Detail{})
	}
	for _, x := range r.open {
		var waiting []Mention
		for _, d := range x.Parsed.DependsOn {
			if r.dependency(x, d) {
				waiting = append(waiting, d)
			}
		}
		if len(waiting) > 0 {
			subjects, evidence := []Subject{onIssue(x.Number)}, []*Source{}
			for _, d := range waiting {
				if r.s.issue(d.Number) != nil {
					subjects = append(subjects, onIssue(d.Number))
				} else {
					subjects = append(subjects, onPull(d.Number))
				}
				evidence = append(evidence, r.mention(x, d))
			}
			r.add("blocked_issue", verified, "open_dependency", subjects, evidence, Detail{})
		}
		// A cut or unreadable text can hide what is looked for here, so nothing is called missing then.
		absent := func(kind, reason string, unclear bool) {
			status := verified
			if x.Truncated {
				status, reason = unknown, "issue_text_truncated"
			} else if unclear {
				status, reason = unknown, "statement_could_not_be_read"
			}
			r.add(kind, status, reason, []Subject{onIssue(x.Number)}, []*Source{r.title(x)}, Detail{})
		}
		p := &x.Parsed
		if !p.DependenciesStated || p.DependenciesUnclear {
			absent("missing_dependency_information", "no_dependency_statement", p.DependenciesUnclear)
		}
		if len(p.Criteria) == 0 {
			absent("missing_acceptance_criteria", "no_criteria_list", p.CriteriaUnclear)
		}
		if len(p.OwnedPaths) == 0 || p.OwnershipUnclear {
			absent("missing_ownership", "no_owned_path_named", p.OwnershipUnclear)
		}
		if r.owners == nil {
			continue
		}
		for _, o := range p.OwnedPaths {
			evidence := []*Source{r.here(x, o.Start, o.End)}
			if owner := r.owners.OwnerOf(o.Path); owner == 0 {
				r.add("missing_ownership", verified, "path_not_in_ownership_file", []Subject{onIssue(x.Number), onFile(o.Path)}, evidence, Detail{})
			} else if owner != x.Number {
				r.add("conflicting_ownership", verified, "path_registered_to_another_issue", []Subject{onIssue(x.Number), onIssue(owner), onFile(o.Path)}, evidence, Detail{})
			}
		}
	}
}

// dependency checks one stated dependency and tells whether the issue still waits for it.
func (r *reconciler) dependency(x *Issue, d Mention) (waits bool) {
	t, p := r.s.issue(d.Number), r.s.pull(d.Number)
	missing := func(status, reason string, detail Detail, subjects ...Subject) {
		r.add("missing_dependency", status, reason, append([]Subject{onIssue(x.Number)}, subjects...), []*Source{r.mention(x, d)}, detail)
	}
	switch {
	case t != nil && t.State == "open", t == nil && p != nil && p.State == "open":
		waits = true
	case t == nil && p != nil && p.State == "closed":
		missing(verified, "depends_on_unmerged_closed_pull_request", Detail{}, onPull(d.Number))
	case t == nil && p == nil && r.s.Complete.Issues && r.s.Complete.Pulls:
		missing(verified, "referenced_item_does_not_exist", Detail{Number: &d.Number})
	case t == nil && p == nil:
		missing(unknown, "referenced_item_not_in_snapshot", Detail{Number: &d.Number})
	case t != nil && t.StateReason != nil && *t.StateReason == "not_planned":
		missing(verified, "dependency_was_closed_as_not_planned", Detail{}, onIssue(d.Number))
	}
	if t == nil || t.State != "open" {
		return waits
	}
	if from, to := milestoneOf(x), milestoneOf(t); from != "" && to != "" && later(to, from) {
		r.add("milestone_order", verified, "depends_on_a_later_milestone", []Subject{onIssue(x.Number), onIssue(d.Number)}, []*Source{r.mention(x, d), r.title(x), r.title(t)}, Detail{Milestone: "M" + from, DependencyMilestone: "M" + to})
	}
	return waits
}

// writers finds two that change the same files. A shared path between a pull request and the issue it serves is not a conflict.
func (r *reconciler) writers() {
	// The longest registered prefix owns a file, so a registered area inside another one is not a collision.
	separate := func(x int, a string, y int, b string) bool {
		return r.owners != nil && a != b && r.owners.OwnerOf(a) == x && r.owners.OwnerOf(b) == y
	}
	paths := make([][]string, len(r.open))
	for i, x := range r.open {
		for _, o := range x.Parsed.OwnedPaths {
			paths[i] = append(paths[i], o.Path)
		}
	}
	for _, pair := range overlappingPairs(paths) {
		x, y := r.open[pair[0]], r.open[pair[1]]
		for _, a := range x.Parsed.OwnedPaths {
			for _, b := range y.Parsed.OwnedPaths {
				if !overlaps(a.Path, b.Path) || separate(x.Number, a.Path, y.Number, b.Path) {
					continue
				}
				path := a.Path
				if len(b.Path) > len(path) {
					path = b.Path
				}
				r.add("multiple_writers", verified, "issues_claim_overlapping_paths", []Subject{onIssue(x.Number), onIssue(y.Number), onFile(path)}, []*Source{r.here(x, a.Start, a.End), r.here(y, b.Start, b.End)}, Detail{})
			}
		}
	}

	byPath := map[string][]int{}
	for i, p := range r.openPulls {
		for _, f := range p.Paths {
			appendUnique(byPath, f.Path, i)
			if f.Previous != nil && *f.Previous != "" {
				appendUnique(byPath, *f.Previous, i)
			}
		}
	}
	shared := map[[2]int][]string{}
	for path, l := range byPath {
		slices.Sort(l)
		for i, a := range l {
			for _, b := range l[i+1:] {
				shared[[2]int{a, b}] = append(shared[[2]int{a, b}], path)
			}
		}
	}
	keys := make([][2]int, 0, len(shared))
	for k := range shared {
		keys = append(keys, k)
	}
	slices.SortFunc(keys, func(a, b [2]int) int { return slices.Compare(a[:], b[:]) })
	stacked := func(a, b *Pull) bool {
		return a.BaseRef != nil && b.HeadRef != nil && *a.BaseRef == *b.HeadRef && b.Head == "same_repository"
	}
	for _, k := range keys {
		p, q, l := r.openPulls[k[0]], r.openPulls[k[1]], shared[k]
		if stacked(p, q) || stacked(q, p) {
			continue
		}
		slices.SortFunc(l, wire.Compare)
		r.add("multiple_writers", verified, "open_pull_requests_change_the_same_files", []Subject{onPull(p.Number), onPull(q.Number)}, []*Source{r.pullTitle(p), r.pullTitle(q)}, Detail{Paths: ptr(first(l, 50)), Count: ptr(len(l))})
	}
	for _, p := range r.openPulls {
		if !p.PathsComplete {
			r.add("multiple_writers", unknown, "changed_files_incomplete", []Subject{onPull(p.Number)}, []*Source{r.pullTitle(p)}, Detail{})
		}
	}
}

// pullRequests finds open pull requests that already serve an issue.
func (r *reconciler) pullRequests() {
	var entries []scopeEntry
	for i, p := range r.openPulls {
		for _, f := range p.Paths {
			entries = append(entries, scopeEntry{i, f.Path})
		}
	}
	changed := newScopeIndex(entries)
	for _, x := range r.open {
		live, owned := map[*Pull]bool{}, x.Parsed.OwnedPaths
		heads, evidence := []Subject{onIssue(x.Number)}, []*Source{}
		for _, y := range r.serving[x.Number] {
			if y.pull.State != "open" {
				continue
			}
			live[y.pull] = true
			reason := "open_pull_request_refers_to_the_issue"
			if y.closes {
				reason = "open_pull_request_says_it_closes_the_issue"
				heads, evidence = append(heads, onPull(y.pull.Number)), append(evidence, r.pullBody(y.pull))
			}
			r.add("existing_pull_request", verified, reason, []Subject{onIssue(x.Number), onPull(y.pull.Number)}, []*Source{r.pullBody(y.pull)}, Detail{Head: y.pull.Head})
		}
		if len(evidence) > 1 {
			r.add("overlapping_implementation", verified, "several_open_pull_requests_close_one_issue", heads, evidence, Detail{})
		}
		var touching []int
		for _, o := range owned {
			touching = append(touching, changed.inside(o.Path)...)
		}
		slices.Sort(touching)
		for _, i := range slices.Compact(touching) {
			p := r.openPulls[i]
			if live[p] {
				continue
			}
			var hit []string
			var scope *PathMention
			for _, f := range p.Paths {
				if at := slices.IndexFunc(owned, func(o PathMention) bool { return Covers(o.Path, f.Path) }); at >= 0 {
					if scope == nil {
						scope = &owned[at]
					}
					hit = append(hit, f.Path)
				}
			}
			if scope != nil {
				r.add("existing_pull_request", probable, "unlinked_pull_request_changes_owned_paths", []Subject{onIssue(x.Number), onPull(p.Number)}, []*Source{r.pullTitle(p), r.here(x, scope.Start, scope.End)}, Detail{Paths: ptr(first(hit, 50))})
			}
		}
		if len(live) == 0 && !r.s.Complete.Pulls {
			r.add("existing_pull_request", unknown, "pull_request_list_incomplete", []Subject{onIssue(x.Number)}, []*Source{r.title(x)}, Detail{})
		}
	}
}

// implementation says what merged work and existing names tell about one open issue.
func (r *reconciler) implementation(ctx context.Context, x *Issue) error {
	subjects, fixes, evidence := []Subject{onIssue(x.Number)}, []Subject{onIssue(x.Number)}, []*Source{}
	var closed []*Pull
	var last *string
	var undatedFix bool
	for _, y := range r.serving[x.Number] {
		p := y.pull
		if p.State != "merged" {
			continue
		}
		subjects, evidence = append(subjects, onPull(p.Number)), append(evidence, r.pullBody(p))
		if y.closes {
			closed, fixes = append(closed, p), append(fixes, onPull(p.Number))
			if p.MergedAt == nil {
				undatedFix = true
			} else if last == nil || wire.Compare(*p.MergedAt, *last) > 0 {
				last = p.MergedAt
			}
		}
	}
	// A merge after the last change of the issue came after the reopening, so it can be the repair.
	if x.StateReason != nil && *x.StateReason == "reopened" && (last == nil || x.UpdatedAt == nil || wire.Compare(*x.UpdatedAt, *last) >= 0) {
		status, reason := probable, "reopened_without_a_linked_merge"
		switch {
		case len(closed) == 0:
		case undatedFix || x.UpdatedAt == nil || *x.UpdatedAt == *last:
			status, reason = unknown, "reopen_order_not_proven"
		default:
			status, reason = verified, "reopened_after_a_merged_fix"
		}
		r.add("reopened_regression", status, reason, fixes, append([]*Source{r.title(x)}, evidence...), Detail{LastMerge: &Null[string]{last}})
		return nil
	}
	needs := r.needs[x.Number]
	if len(closed) > 0 {
		kind, status, reason, detail, err := r.merged(ctx, x, closed, needs)
		if err != nil {
			return err
		}
		r.add(kind, status, reason, subjects, evidence, detail)
		return nil
	}
	r.namedNowhere(x, needs)
	if len(evidence) > 0 {
		r.add("partially_implemented", probable, "related_pull_requests_were_merged", subjects, evidence, Detail{})
		return nil
	}
	if r.facts == nil {
		return nil
	}
	named := 0
	var exist, some []*Source
	for _, n := range needs {
		if len(n.Anchors) == 0 {
			continue
		}
		named++
		switch n.State {
		case unknown:
			return nil
		case "named_parts_exist":
			exist, some = append(exist, n.Source), append(some, n.Source)
		case "some_named_parts_exist":
			some = append(some, n.Source)
		}
	}
	if named > 0 && len(exist) == len(needs) {
		r.add("already_implemented", probable, "every_criterion_names_existing_code", []Subject{onIssue(x.Number)}, exist, Detail{})
	} else if len(some) > 0 {
		r.add("partially_implemented", probable, "some_criteria_name_existing_code", []Subject{onIssue(x.Number)}, some, Detail{Existing: ptr(len(some)), Criteria: ptr(len(needs))})
	}
	return nil
}

// merged judges an issue whose closing pull requests were merged. Only full evidence gives a verified "already implemented".
func (r *reconciler) merged(ctx context.Context, x *Issue, closed []*Pull, needs []*Requirement) (kind, status, reason string, detail Detail, err error) {
	const done, partial = "already_implemented", "partially_implemented"
	f := r.facts
	if f == nil {
		return done, unknown, "repository_not_supplied", detail, nil
	}
	missing, outside, cut, gone, undone := false, false, false, []string{}, []string{}
	for _, p := range closed {
		if p.MergeCommitSHA == nil {
			missing = true
		} else {
			inside, err := f.contains(ctx, *p.MergeCommitSHA)
			if err != nil {
				return "", "", "", detail, err
			}
			missing, outside = missing || inside == nil, outside || inside != nil && !*inside
			cut = cut || !f.covered(*p.MergeCommitSHA)
			if by := f.revertOf(*p.MergeCommitSHA, p.Number); by != "" {
				undone = append(undone, by)
			}
		}
		for _, y := range p.Paths {
			if (y.Status == nil || *y.Status != "removed") && !f.Exists(y.Path) && f.renamed(y.Path, "") == "" {
				gone = append(gone, y.Path)
			}
		}
	}
	openBoxes, unchecked := false, len(needs) == 0
	for _, n := range needs {
		openBoxes, unchecked = openBoxes || n.Checked != nil && !*n.Checked, unchecked || n.Checked == nil
	}
	switch {
	case missing:
		return done, unknown, "merge_commit_not_available", detail, nil
	case outside:
		return partial, probable, "merge_is_not_in_this_revision", detail, nil
	case len(undone) > 0:
		return partial, verified, "merge_was_reverted", Detail{RevertedBy: &undone}, nil
	case len(gone) > 0:
		return partial, probable, "merged_files_are_gone", Detail{Missing: ptr(first(gone, 20))}, nil
	case openBoxes:
		return partial, probable, "unchecked_criteria_remain", Detail{Missing: &gone}, nil
	case x.Truncated:
		return done, unknown, "issue_text_truncated", detail, nil
	case cut:
		return done, unknown, "history_truncated_so_a_revert_can_be_missing", detail, nil
	case unchecked:
		// Without a checked list there is nothing that says the work is complete.
		return done, probable, "merged_without_checked_criteria", detail, nil
	}
	return done, verified, "closing_pull_request_is_in_this_revision", detail, nil
}

// namedNowhere reports criteria that name nothing at this revision. New work names parts that do not exist yet, and old text
// names parts that were renamed. Only a person can tell.
func (r *reconciler) namedNowhere(x *Issue, needs []*Requirement) {
	var evidence []*Source
	var names []string
	renamed := map[string]string{}
	for _, n := range needs {
		if n.State != "no_named_part_exists" {
			continue
		}
		evidence = append(evidence, n.Source)
		for _, a := range n.Anchors {
			names = append(names, a.Value)
			if a.Type == "path" {
				if to := r.facts.renamed(a.Value, ""); to != "" {
					renamed[a.Value] = to
				}
			}
		}
	}
	if len(evidence) > 0 {
		r.add("missing_named_part", unknown, "criterion_names_nothing_at_this_revision", []Subject{onIssue(x.Number)}, evidence, Detail{Names: ptr(first(sortedUnique(names), 20)), Renamed: &renamed})
	}
}

// statements reports what authors say about two issues.
func (r *reconciler) statements() {
	for _, x := range r.open {
		for _, y := range x.Parsed.Relations {
			if y.Number == x.Number && !r.ofItself { // no issue is replaced by itself
				continue
			}
			t, evidence := r.s.issue(y.Number), []*Source{r.here(x, y.Start, y.End)}
			say := func(kind, reason string) {
				status := probable
				if t == nil {
					status, reason = unknown, "referenced_item_not_in_snapshot"
				}
				r.add(kind, status, reason, []Subject{onIssue(x.Number), onIssue(y.Number)}, evidence, Detail{})
			}
			switch {
			case y.Kind == "regression_of":
				say("reopened_regression", "stated_by_an_author")
			case y.Kind == "superseded_by":
				say("stale_plan", "author_says_it_is_superseded")
			case y.Kind == "supersedes" && t != nil && t.State == "open":
				r.add("stale_plan", probable, "author_says_it_is_superseded", []Subject{onIssue(t.Number), onIssue(x.Number)}, evidence, Detail{})
			}
		}
	}
}

// citedFiles compares links to files at an exact commit with the current revision.
func (r *reconciler) citedFiles(ctx context.Context) error {
	for _, x := range r.open {
		for _, c := range x.Parsed.Cited {
			f := r.known[strings.ToLower(c.Repo)]
			if f == nil || c.Commit == f.Data.Commit {
				continue
			}
			here := r.here(x, c.Start, c.End)
			stale := func(status, reason string, detail Detail, more ...*Source) {
				r.add("stale_plan", status, reason, []Subject{onIssue(x.Number), onFile(c.Path)}, append([]*Source{here}, more...), detail)
			}
			// Whether such a file exists is not for this report to say.
			notRead := func() {
				r.add("stale_plan", unknown, "cited_path_is_not_read_by_planning", []Subject{onIssue(x.Number)}, []*Source{here}, Detail{})
			}
			if Excluded(c.Path) {
				notRead()
				continue
			}
			if strings.HasSuffix(c.Path, "/") || len(f.Under(c.Path+"/")) > 0 {
				stale(unknown, "cited_path_is_a_directory", Detail{})
				continue
			}
			then, err := f.blobAt(ctx, c.Commit, c.Path)
			if err != nil {
				return err
			}
			now, read := f.Data.Files[c.Path]
			switch {
			case !then.known:
				stale(unknown, "cited_commit_not_available", Detail{})
			case then.blob == "":
				stale(verified, "cited_path_never_existed_there", Detail{})
			case !read && f.Exists(c.Path), f.held[then.blob]:
				notRead()
			case then.blob != now.Blob:
				detail, reason, path := Detail{CitedCommit: c.Commit}, "cited_file_changed", c.Path
				if !read {
					reason, path = "cited_file_was_removed", f.renamed(c.Path, c.Commit)
					if path != "" {
						reason, detail.RenamedTo = "cited_file_was_renamed", path
					}
				}
				var cite *Source
				if path != "" {
					if cite, err = f.Cite(ctx, path, nil); err != nil {
						return err
					}
				}
				stale(verified, reason, detail, cite)
			}
		}
	}
	return nil
}

func (r *reconciler) oldPulls() {
	for _, p := range r.openPulls {
		if p.Head == "deleted" {
			r.add("stale_plan", verified, "head_branch_was_deleted", []Subject{onPull(p.Number)}, []*Source{r.pullTitle(p)}, Detail{})
		}
		if p.UpdatedAt == nil {
			continue
		}
		updated, _ := wire.UTCMillis(*p.UpdatedAt)
		if age := r.at - updated; float64(age) > r.limits.StalePullDays*day {
			r.add("stale_plan", probable, "pull_request_without_activity", []Subject{onPull(p.Number)}, []*Source{r.pullTitle(p)}, Detail{Days: ptr(int(age / day))})
		}
	}
}
