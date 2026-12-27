package planning

import (
	"cmp"
	"slices"

	"github.com/DeFiScoring/model/native/go/internal/jsre"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Past defects are classified by fixed rules over commit subjects and paths. A class is a search aid, not a diagnosis.

var defectForm = jsre.Compile(`^(?:fix|hotfix|revert)\b|\b(?:fix(?:es|ed)?|bug|regression|crash|broken|incorrect|wrong|revert(?:s|ed)?|hotfix)\b`, "i")

// defectClass matches a subject, or a commit whose files all match.
type defectClass struct {
	name    string
	subject *jsre.RE
	every   *jsre.RE
	some    *jsre.RE
}

var defectClasses = []defectClass{
	{name: "reverted_change", subject: jsre.Compile(`^revert\b|\brevert(?:s|ed)\b`, "i")},
	{name: "test_or_ci", every: jsre.Compile(`(?:^|/)tests?/|\.(?:test|spec)\.|^\.github/`, "")},
	{name: "documentation", every: jsre.Compile(`\.md$`, "")},
	{name: "schema_or_migration", some: jsre.Compile(`(?:^|/)migrations/`, ""), subject: jsre.Compile(`\bmigrat|\bschema\b`, "i")},
	{name: "time_or_expiry", subject: jsre.Compile(`\b(?:time ?zone|expir\w*|clock|dates?|stale|ttl)\b`, "i")},
	{name: "numeric", subject: jsre.Compile(`\b(?:rounding|precision|overflow|decimals?|nan|arithmetic|units?)\b`, "i")},
	{name: "concurrency", subject: jsre.Compile(`\b(?:race|deadlock|concurren\w*|lock(?:ing)?|lease)\b`, "i")},
	{name: "security", subject: jsre.Compile(`\b(?:security|xss|injection|csrf|auth\w*|permission|secret)\b`, "i")},
	{name: "dependency", every: jsre.Compile(`(?:^|/)package(?:-lock)?\.json$`, "")},
	{name: "unavailable_provider", subject: jsre.Compile(`\b(?:timeout|rate.?limit|retry|upstream|provider|unavailable)\b`, "i")},
}

func (c defectClass) matches(subject string, files []CommitFile) bool {
	if c.subject != nil && c.subject.Test(subject) {
		return true
	}
	if c.some != nil && slices.ContainsFunc(files, func(f CommitFile) bool { return c.some.Test(shadow(f.Path)) }) {
		return true
	}
	return c.every != nil && len(files) > 0 && !slices.ContainsFunc(files, func(f CommitFile) bool { return !c.every.Test(shadow(f.Path)) })
}

// classifyDefect gives the classes of a commit that repaired something, or nil.
func classifyDefect(subject string, files []CommitFile) []string {
	subject = shadow(subject)
	if !defectForm.Test(subject) {
		return nil
	}
	classes := []string{}
	for _, c := range defectClasses {
		if c.matches(subject, files) {
			classes = append(classes, c.name)
		}
	}
	if len(classes) == 0 {
		return []string{"unclassified"}
	}
	return classes
}

// Hotspot is a file that was repaired several times.
type Hotspot struct {
	Path    string   `json:"path"`
	Repairs int      `json:"repairs"`
	Classes []string `json:"classes"`
	Commits []string `json:"commits"`
}

// hotspots are the files repaired most often, with the classes of those repairs. Few repairs are not evidence of quality.
func hotspots(f *Facts, least, limit int) []Hotspot {
	defects := map[string][]string{}
	for _, d := range f.Data.Defects {
		defects[d.SHA] = d.Classes
	}
	by := map[string]*Hotspot{}
	for _, c := range f.Data.Commits {
		classes, ok := defects[c.SHA]
		if !ok {
			continue
		}
		for _, x := range c.Files {
			path := x.Path
			if _, here := f.Data.Files[path]; !here {
				path = f.renamed(path, "")
			}
			if role := f.Data.Files[path].Role; path == "" || role != "source" && role != "migration" {
				continue
			}
			h := by[path]
			if h == nil {
				h = &Hotspot{Path: path}
				by[path] = h
			}
			h.Repairs++
			h.Commits = append(h.Commits, c.SHA)
			h.Classes = append(h.Classes, classes...)
		}
	}
	out := []Hotspot{}
	for _, h := range by {
		if h.Repairs >= least {
			h.Classes, h.Commits = sortedUnique(h.Classes), h.Commits[:min(10, len(h.Commits))]
			out = append(out, *h)
		}
	}
	slices.SortFunc(out, func(a, b Hotspot) int { return cmp.Or(cmp.Compare(b.Repairs, a.Repairs), wire.Compare(a.Path, b.Path)) })
	return out[:min(limit, len(out))]
}
