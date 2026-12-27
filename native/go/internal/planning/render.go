package planning

import (
	"fmt"
	"regexp"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// This file writes Markdown for people. All text from GitHub or documents is quoted and made inert, so that it cannot mention,
// link or close anything.

func titled(s string) string {
	s = underscores(s)
	if s == "" {
		return s
	}
	return upperFirst(s)
}

func upperFirst(s string) string { return strings.ToUpper(s[:1]) + s[1:] }

func where(r Source) string {
	if l := r.GitHub; l != nil {
		s := l.Type + " " + itoa(l.Number) + ", " + l.Field
		if l.End > 0 {
			s += " characters " + itoa(l.Start) + " to " + itoa(l.End)
		}
		return s
	}
	c := r.Git
	return Safe(c.Path) + ":" + itoa(c.StartLine) + "-" + itoa(c.EndLine) + " at " + c.Commit[:12]
}

func subjectText(s Subject) string {
	if s.Type == "file" {
		return Safe(s.Path)
	}
	return s.Type + " " + itoa(s.Number)
}

func join[T any](l []T, sep string, f func(T) string) string {
	out := make([]string, len(l))
	for i, x := range l {
		out[i] = f(x)
	}
	return strings.Join(out, sep)
}

// inert makes one of our own sentences safe. They use code marks around names, and those names can come from a repository.
func inert(s string) string {
	parts := strings.Split(squeeze(s), "`")
	if len(parts)%2 == 0 {
		return Safe(s) // a mark without its partner would shift all others
	}
	for i, p := range parts {
		if i%2 == 1 {
			parts[i] = "`" + p + "`"
			continue
		}
		out := Safe(p)
		if i > 0 && strings.HasPrefix(p, " ") {
			out = " " + out
		}
		if i < len(parts)-1 && len(p) > 1 && strings.HasSuffix(p, " ") {
			out += " "
		}
		parts[i] = out
	}
	return strings.Join(parts, "")
}

// lines collects the lines of a document.
type lines []string

func (l *lines) add(s ...string) { *l = append(*l, s...) }

func (l lines) text() string { return strings.Join(l, "\n") }

// Markdown writes the specification for a reader.
func (b *BuiltSpec) Markdown() string {
	spec, refs, seen := &b.Spec, []Source{}, map[string]int{}
	tag := func(r Source) string {
		k := wire.MustDigest(r)
		if seen[k] == 0 {
			refs = append(refs, r)
			seen[k] = len(refs)
		}
		return "[S" + itoa(seen[k]) + "]"
	}
	status := titled(spec.Status)
	out := lines{"# " + Safe(spec.Title), "", "Proposal only. Nothing was published, assigned or approved. Status: " + status + ".", ""}
	head := fmt.Sprintf("Workflow: %s. Risk: %s. Unknowns: %d.", spec.Workflow, spec.Risk, spec.Unknowns)
	if r := spec.Repository; r != nil {
		head += " Revision: " + r.Repo + " at " + r.Commit + "."
	}
	if !spec.Writable {
		head += " This repository is read-only for DSI, so its owners must do the work."
	}
	out.add(head, "")
	if len(spec.Blockers) > 0 {
		out.add("## Resolve first", "")
		for _, x := range spec.Blockers {
			out.add("- " + titled(x.Kind) + " (" + x.Status + "): " + underscores(x.Reason))
		}
		out.add("")
	}
	for _, s := range Sections {
		out.add("## "+titled(s), "")
		for _, x := range spec.Sections[s] {
			switch {
			case x.Basis == unknown:
				out.add("- **Unknown.** " + inert(x.Text))
			case x.Basis == "rule":
				out.add("- " + inert(x.Text) + " _(rule)_")
			case x.Quoted:
				out.add("- \"" + Safe(x.Text) + "\" " + join(x.Sources, " ", tag))
			default:
				out.add("- " + inert(x.Text) + " " + join(x.Sources, " ", tag))
			}
		}
		out.add("")
	}
	out.add("## Sources", "")
	for i, r := range refs {
		out.add("- S" + itoa(i+1) + ": " + where(r))
	}
	if len(refs) == 0 {
		out.add("None.")
	}
	out.add("", "Digest: "+b.Digest, "")
	return out.text()
}

// Markdown writes the report for a reader.
func (r *Reconciled) Markdown() string {
	report := &r.Report
	out := lines{"# Backlog report for " + Safe(report.Repo), "", itoa(len(report.Findings)) + " findings. A person decides on each one. Nothing was closed, assigned or changed.", ""}
	if len(report.Gaps) > 0 {
		out.add("Missing evidence: "+join(report.Gaps, ", ", underscores)+".", "")
	}
	out.add("| Finding | Verified | Probable | Unknown |", "|---|---|---|---|")
	for _, k := range sortedKeys(report.Counts) {
		c := report.Counts[k]
		out.add(fmt.Sprintf("| %s | %d | %d | %d |", titled(k), c.Verified, c.Probable, c.Unknown))
	}
	out.add("")
	// The findings are sorted by kind.
	for i, f := range report.Findings {
		if i == 0 || report.Findings[i-1].Kind != f.Kind {
			if i > 0 {
				out.add("")
			}
			out.add("## "+titled(f.Kind), "")
		}
		s := "- **" + titled(f.Status) + "**: " + join(f.Subjects, ", ", subjectText) + ". " + titled(f.Reason) + "."
		if len(f.Evidence) > 0 {
			s += " Source: " + join(first(f.Evidence, 3), "; ", where) + "."
		}
		out.add(s)
	}
	if len(report.Findings) > 0 {
		out.add("")
	}
	out.add("Digest: "+r.Digest, "")
	return out.text()
}

// Markdown writes the plan for a reader.
func (p *Planned) Markdown() string {
	plan, h, titles := &p.Plan, &p.Plan.Hours, map[string]string{}
	for _, x := range plan.Items {
		titles[x.ID] = x.Title
	}
	head := "Longest path: " + number(h.PathLow) + " to " + number(h.PathHigh) + " hours, most likely " + number(h.PathLikely) + ". With " + itoa(plan.MaxWriters) + " writers: about " + number(h.WithWriterLimitLikely) + " hours. The estimates are not validated"
	if h.WithoutEstimate > 0 {
		head += ", and " + itoa(h.WithoutEstimate) + " items have none"
	}
	path := strings.Join(plan.CriticalPath, ", ")
	if path == "" {
		path = "none"
	}
	out := lines{"# Work plan", "", head + ".", "", "Critical path: " + path + ".", "", "## Order", ""}
	for _, g := range plan.Groups {
		out.add("- From hour " + number(g.Start) + ": " + join(g.Items, "; ", func(id string) string { return id + " (" + Safe(titles[id]) + ")" }))
	}
	out.add("", "## Held", "")
	for _, x := range plan.Items {
		if x.SlackLikely != nil {
			continue
		}
		s := "- " + x.ID + ": " + underscores(x.Readiness)
		if len(x.WaitsFor) > 0 {
			s += " (" + strings.Join(x.WaitsFor, ", ") + ")"
		}
		out.add(s)
	}
	out.add("", "## File conflicts", "")
	for _, c := range plan.Conflicts {
		out.add("- " + c.A + " and " + c.B + ": " + join(c.Paths, ", ", Safe))
	}
	out.add("", "Digest: "+p.Digest, "")
	return out.text()
}

var backticks = regexp.MustCompile("`+")

// fence is a code block whose marks are longer than any run of the same marks inside it.
func fence(s, kind string) []string {
	n := 3
	for _, m := range backticks.FindAllString(s, -1) {
		n = max(n, len(m)+1)
	}
	mark := strings.Repeat("`", n)
	return []string{mark + kind, strings.TrimSuffix(s, "\n"), mark}
}

// Markdown writes the proposed changes for a reader.
func (p *Proposed) Markdown() string {
	c := &p.Changes
	out := lines{"# Proposed backlog changes for " + Safe(c.Repo), "", "Not published and not approved. No issue is closed or assigned.", ""}
	for _, x := range c.Changes {
		out.add("## Issue "+itoa(x.Issue), "")
		for _, r := range x.Rationale {
			source := "unknown"
			if len(r.Evidence) > 0 {
				source = join(first(r.Evidence, 2), "; ", where)
			}
			out.add("- " + titled(r.Kind) + " (" + r.Status + "), " + underscores(r.Reason) + ": " + join(r.Subjects, ", ", subjectText) + ". Source: " + source)
		}
		for _, q := range x.Question {
			out.add("- Question: " + q)
		}
		out.add("")
		out.add(fence(x.Diff, "diff")...)
		out.add("")
		if len(x.Append) > 0 {
			out.add("The issue text was changed when it was read, so only an addition is proposed:", "")
			out.add(fence(strings.Join(x.Append, "\n"), "")...)
			out.add("")
		}
	}
	if len(c.Milestones) > 0 {
		out.add("## Milestones", "")
		for _, m := range c.Milestones {
			out.add("- " + m.Proposal)
		}
		out.add("")
	}
	out.add("Digest: "+p.Digest, "")
	return out.text()
}
