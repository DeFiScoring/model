package planning

import (
	"fmt"
	"math"
	"slices"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// ChangesSchema names proposed backlog changes.
const ChangesSchema = "dsi.backlog-changes.v1"

const reviewLabel = "needs-review"

// Rationale is one finding behind a proposed change.
type Rationale struct {
	Finding  string    `json:"finding"`
	Kind     string    `json:"kind"`
	Status   string    `json:"status"`
	Reason   string    `json:"reason"`
	Subjects []Subject `json:"subjects"`
	Evidence []Source  `json:"evidence"`
}

// StateChange is the state of an issue before and after. Both are always equal: planning never closes or opens anything.
type StateChange struct {
	Before string `json:"before"`
	After  string `json:"after"`
}

// IssueChange is a proposal for one issue as a local diff.
type IssueChange struct {
	Issue        int         `json:"issue"`
	BeforeDigest string      `json:"before_digest"`
	State        StateChange `json:"state"`
	Assigned     string      `json:"assigned"`
	Rationale    []Rationale `json:"rationale"`
	Diff         string      `json:"diff"`
	Body         string      `json:"body"`
	Append       []string    `json:"append"`
	Question     []string    `json:"question"`
}

// MilestoneChange is a proposal for two issues in the wrong order.
type MilestoneChange struct {
	Finding             string   `json:"finding"`
	Issue               int      `json:"issue"`
	Dependency          int      `json:"dependency"`
	Current             string   `json:"current"`
	DependencyMilestone string   `json:"dependency_milestone"`
	Proposal            string   `json:"proposal"`
	Evidence            []Source `json:"evidence"`
}

// ChangesInputs name what the proposals depend on.
type ChangesInputs struct {
	Backlog string `json:"backlog"`
	Report  string `json:"report"`
}

// Changes are proposals for a person. Publish and Approved are always false, and no function here could publish one.
type Changes struct {
	Schema     string            `json:"schema"`
	Repo       string            `json:"repo"`
	Inputs     ChangesInputs     `json:"inputs"`
	Publish    bool              `json:"publish"`
	Approved   bool              `json:"approved"`
	Changes    []IssueChange     `json:"changes"`
	Milestones []MilestoneChange `json:"milestones"`
}

// Proposed is a set of changes with its digest.
type Proposed struct {
	Changes Changes `json:"changes"`
	Digest  string  `json:"digest"`
}

// missingText is what an issue with a verified gap should get. A person must fill it in.
func missingText(f *Finding) []string {
	switch {
	case f.Status != verified:
	case f.Kind == "missing_acceptance_criteria":
		return []string{"", "## Acceptance criteria", "", "- [ ] UNKNOWN: a person must state a testable result."}
	case f.Kind == "missing_dependency_information":
		return []string{"", "**Depends on** · UNKNOWN: name the issues, or write none."}
	case f.Kind == "missing_ownership" && f.Reason == "no_owned_path_named":
		return []string{"", "Owned paths · UNKNOWN: name the directory and its owner."}
	}
	return nil
}

// members is how many subjects have the problem: every member of a cycle or a collision, and elsewhere the first one.
func members(kind string) int {
	switch kind {
	case "duplicate_issue":
		return 2
	case "circular_dependency", "multiple_writers":
		return math.MaxInt
	}
	return 1
}

var questions = map[string]string{
	"duplicate_issue": "Are these the same work? If so, which one stays?", "already_implemented": "Does the merged work meet every criterion?", "partially_implemented": "What remains, and is it still wanted?", "circular_dependency": "Which dependency can be removed?",
	"multiple_writers": "Who writes first, or how is the path divided?", "conflicting_ownership": "Which issue owns the path?", "stale_plan": "Does the plan still hold at the current revision?", "reopened_regression": "Which test would have caught this?", "missing_dependency": "What replaces the missing item?", "milestone_order": "Which milestone is right?",
}

// face holds the reviewed fields of an issue as lines, so that a change to any of them shows up in one diff.
func face(milestone *string, labels []string, body string) []string {
	m, l := "none", strings.Join(labels, ", ")
	if milestone != nil {
		m = *milestone
	}
	if l == "" {
		l = "none"
	}
	return append([]string{"milestone: " + m, "labels: " + l, ""}, strings.Split(body, "\n")...)
}

// ProposeChanges turns findings into proposed issue and milestone changes. Only verified gaps change text. Everything else
// asks for a review and names the reason.
func ProposeChanges(s *Snapshot, report *Report) (*Proposed, error) {
	by := map[int][]*Finding{}
	for i := range report.Findings {
		f := &report.Findings[i]
		// These say nothing against the issue itself.
		if f.Kind == "blocked_issue" || f.Kind == "existing_pull_request" || f.Kind == "missing_named_part" {
			continue
		}
		for _, x := range first(filter(f.Subjects, func(x Subject) bool { return x.Type == "issue" }), members(f.Kind)) {
			by[x.Number] = append(by[x.Number], f)
		}
	}
	issues := filter(issuePointers(s.Issues), func(x *Issue) bool { return by[x.Number] != nil })
	out := Changes{Schema: ChangesSchema, Repo: s.Repo, Inputs: ChangesInputs{Backlog: s.ContentDigest()}, Changes: make([]IssueChange, len(issues)), Milestones: []MilestoneChange{}}
	_ = each(len(issues), func(i int) error { out.Changes[i] = changeOf(issues[i], by[issues[i].Number]); return nil })
	for _, f := range report.Findings {
		if f.Kind != "milestone_order" {
			continue
		}
		a, b, d := f.Subjects[0].Number, f.Subjects[1].Number, f.Detail
		out.Milestones = append(out.Milestones, MilestoneChange{f.ID, a, b, d.Milestone, d.DependencyMilestone, fmt.Sprintf("Move issue %d to %s or later, or move issue %d to %s or earlier.", a, d.DependencyMilestone, b, d.Milestone), f.Evidence})
	}
	var err error
	if out.Inputs.Report, err = wire.Digest(report); err != nil {
		return nil, wire.Fail(wire.Failed, "report_not_canonical")
	}
	d, err := wire.Digest(out)
	if err != nil {
		return nil, wire.Fail(wire.Failed, "changes_not_canonical")
	}
	return &Proposed{out, d}, nil
}

func changeOf(x *Issue, found []*Finding) IssueChange {
	c := IssueChange{
		Issue: x.Number, State: StateChange{x.State, x.State}, Assigned: "unchanged", Rationale: []Rationale{}, Body: "in_diff", Append: []string{}, Question: []string{},
		BeforeDigest: wire.MustDigest(struct {
			Milestone    *string  `json:"milestone"`
			Labels       []string `json:"labels"`
			SourceSHA256 string   `json:"source_sha256"`
		}{x.Milestone, x.Labels, x.SourceSHA256}),
	}
	extra := []string{}
	for _, f := range found {
		c.Rationale = append(c.Rationale, Rationale{f.ID, f.Kind, f.Status, f.Reason, f.Subjects, f.Evidence})
		extra = append(extra, missingText(f)...)
		if q := questions[f.Kind]; q != "" && !slices.Contains(c.Question, q) {
			c.Question = append(c.Question, q)
		}
	}
	before, after, labels := x.Body, x.Body, sortedUnique(append(slices.Clone(x.Labels), reviewLabel))
	if x.Altered || x.Truncated {
		// The text here is not the text on GitHub when something was removed from it. A diff of it would not apply.
		c.Body, c.Append, before, after = "not_exact_so_append_only", extra, "", ""
	} else if len(extra) > 0 {
		after = strings.TrimRight(x.Body, "\n") + "\n" + strings.Join(extra, "\n")
	}
	c.Diff = unified("issue-"+itoa(x.Number), face(x.Milestone, x.Labels, before), face(x.Milestone, labels, after))
	return c
}

type part struct{ a, b [2]int }

// parts are the runs of unequal lines. The changes here are one header line and an added tail, so a simple search is enough.
func partsOf(a, b []string) []part {
	i := 0
	for i < len(a) && i < len(b) && a[i] == b[i] {
		i++
	}
	var out []part
	for j := i; i < len(a) || j < len(b); {
		if i < len(a) && j < len(b) && a[i] == b[j] {
			i++
			j++
			continue
		}
		from := [2]int{i, j}
		i, j = nextEqual(a, b, i, j)
		for i > from[0] && j > from[1] && a[i-1] == b[j-1] {
			i--
			j--
		}
		out = append(out, part{[2]int{from[0], i}, [2]int{from[1], j}})
	}
	return out
}

// nextEqual finds the next equal line on both sides, nearest first. An empty line does not count.
func nextEqual(a, b []string, i, j int) (int, int) {
	for d := 1; d <= len(a)-i+len(b)-j; d++ {
		for p := max(0, d-(len(b)-1-j)); p <= d && i+p < len(a); p++ {
			if a[i+p] != "" && a[i+p] == b[j+d-p] {
				return i + p, j + d - p
			}
		}
	}
	return len(a), len(b)
}

// unified writes a unified diff with three lines of context. It is empty when nothing differs.
func unified(name string, a, b []string) string {
	const context = 3
	all := partsOf(a, b)
	if len(all) == 0 {
		return ""
	}
	var hunks [][]part
	for _, p := range all {
		if n := len(hunks) - 1; n >= 0 && p.a[0]-hunks[n][len(hunks[n])-1].a[1] <= 2*context {
			hunks[n] = append(hunks[n], p)
		} else {
			hunks = append(hunks, []part{p})
		}
	}
	var out strings.Builder
	out.WriteString("--- a/" + name + "\n+++ b/" + name + "\n")
	for _, h := range hunks {
		from, to, shift := max(0, h[0].a[0]-context), min(len(a), h[len(h)-1].a[1]+context), h[0].b[0]-h[0].a[0]
		var lines strings.Builder
		at, na, nb := from, 0, 0
		line := func(mark byte, s string) {
			lines.WriteByte(mark)
			lines.WriteString(s)
			lines.WriteByte('\n')
			if mark != '+' {
				na++
			}
			if mark != '-' {
				nb++
			}
		}
		for _, p := range h {
			for ; at < p.a[0]; at++ {
				line(' ', a[at])
			}
			for ; at < p.a[1]; at++ {
				line('-', a[at])
			}
			for q := p.b[0]; q < p.b[1]; q++ {
				line('+', b[q])
			}
		}
		for ; at < to; at++ {
			line(' ', a[at])
		}
		first := func(at, n int) int {
			if n > 0 {
				return at + 1
			}
			return at
		}
		_, _ = fmt.Fprintf(&out, "@@ -%d,%d +%d,%d @@\n%s", first(from, na), na, first(from+shift, nb), nb, lines.String())
	}
	return out.String()
}
