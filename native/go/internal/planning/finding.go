package planning

import (
	"cmp"
	json "encoding/json/v2"
	"regexp"
	"slices"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// ReportSchema names a backlog report.
const ReportSchema = "dsi.backlog-report.v1"

// A status tells how well a finding is supported. verified: each stated fact was checked exactly. probable: a comparison or a
// statement by an author. unknown: evidence is missing.
const (
	verified = "verified"
	probable = "probable"
	unknown  = "unknown"
)

// Limits are the numbers behind probable findings.
type Limits struct {
	Duplicate     float64 `json:"duplicate"`
	StalePullDays float64 `json:"stale_pull_days"`
}

// DefaultLimits were chosen on the development half of the synthetic backlog. See docs/planning/README.md.
var DefaultLimits = Limits{Duplicate: 0.48, StalePullDays: 30}

// Subject is what a finding is about: an issue or a pull request with its number, or a file with its path.
type Subject struct {
	Type   string `json:"type"`
	Number int    `json:"number,omitzero"`
	Path   string `json:"path,omitzero"`
}

// MarshalJSON writes the number also when it is 0, because a text can name an issue 0.
func (s Subject) MarshalJSON() ([]byte, error) {
	if s.Type == "file" {
		return json.Marshal(struct {
			Type string `json:"type"`
			Path string `json:"path"`
		}{s.Type, s.Path})
	}
	return json.Marshal(struct {
		Type   string `json:"type"`
		Number int    `json:"number"`
	}{s.Type, s.Number})
}

func onIssue(n int) Subject          { return Subject{Type: "issue", Number: n} }
func onPull(n int) Subject           { return Subject{Type: "pull", Number: n} }
func onFile(path string) Subject     { return Subject{Type: "file", Path: path} }
func ptr[T any](v T) *T              { return &v }
func (s Subject) isIssue(n int) bool { return s.Type == "issue" && s.Number == n }

// Null is a value that is written also when there is none, as null.
type Null[T any] struct{ Value *T }

// MarshalJSON writes the value or null.
func (n Null[T]) MarshalJSON() ([]byte, error) { return wire.Canonical(n.Value) }

// Detail holds the facts of one finding. A member that does not belong to its reason is left out.
type Detail struct {
	Score               *float64           `json:"score,omitzero"`
	Number              *int               `json:"number,omitzero"`
	Milestone           string             `json:"milestone,omitzero"`
	DependencyMilestone string             `json:"dependency_milestone,omitzero"`
	Paths               *[]string          `json:"paths,omitzero"`
	Count               *int               `json:"count,omitzero"`
	Head                string             `json:"head,omitzero"`
	LastMerge           *Null[string]      `json:"last_merge,omitzero"`
	RevertedBy          *[]string          `json:"reverted_by,omitzero"`
	Missing             *[]string          `json:"missing,omitzero"`
	Names               *[]string          `json:"names,omitzero"`
	Renamed             *map[string]string `json:"renamed,omitzero"`
	Existing            *int               `json:"existing,omitzero"`
	Criteria            *int               `json:"criteria,omitzero"`
	CitedCommit         string             `json:"cited_commit,omitzero"`
	RenamedTo           string             `json:"renamed_to,omitzero"`
	Days                *int               `json:"days,omitzero"`
	Status              *Null[string]      `json:"status,omitzero"`
	Name                string             `json:"name,omitzero"`
}

// Finding is one result for a person. It is never an action.
type Finding struct {
	ID       string    `json:"id"`
	Kind     string    `json:"kind"`
	Status   string    `json:"status"`
	Reason   string    `json:"reason"`
	Subjects []Subject `json:"subjects"`
	Evidence []Source  `json:"evidence"`
	Detail   Detail    `json:"detail"`
	Route    string    `json:"route"`
}

// name gives the finding an ID that stays the same while the same problem lasts.
func (f *Finding) name() {
	var id [3]any
	if f.Detail.Number != nil {
		id[0] = *f.Detail.Number
	}
	if f.Detail.Name != "" {
		id[1] = f.Detail.Name
	}
	if f.Detail.CitedCommit != "" {
		id[2] = f.Detail.CitedCommit
	}
	f.ID = "finding." + wire.MustDigest(struct {
		Kind     string    `json:"kind"`
		Reason   string    `json:"reason"`
		Subjects []Subject `json:"subjects"`
		Detail   [3]any    `json:"detail"`
	}{f.Kind, f.Reason, f.Subjects, id})[:16]
}

type findings []Finding

func (l *findings) add(kind, status, reason string, subjects []Subject, evidence []*Source, detail Detail) {
	f := Finding{Kind: kind, Status: status, Reason: reason, Subjects: subjects, Evidence: []Source{}, Detail: detail, Route: "human_review"}
	for _, e := range evidence {
		if e != nil {
			f.Evidence = append(f.Evidence, *e)
		}
	}
	*l = append(*l, f)
}

// sorted removes repeats and sorts by kind, first number and ID.
func (l findings) sorted() []Finding {
	_ = each(len(l), func(i int) error { l[i].name(); return nil })
	out := unique(l, func(f Finding) string { return f.ID })
	slices.SortStableFunc(out, func(a, b Finding) int {
		return cmp.Or(wire.Compare(a.Kind, b.Kind), cmp.Compare(a.Subjects[0].Number, b.Subjects[0].Number), wire.Compare(a.ID, b.ID))
	})
	return out
}

// Count is the number of findings of one kind by status.
type Count struct {
	Verified int `json:"verified"`
	Probable int `json:"probable"`
	Unknown  int `json:"unknown"`
}

// Anchor is a file or symbol that a criterion names.
type Anchor struct {
	Type  string `json:"type"`
	Value string `json:"value"`
}

// Requirement is one acceptance criterion of an issue. Its state is about names in the text, not about behavior.
type Requirement struct {
	ID      string   `json:"id"`
	Issue   int      `json:"issue"`
	Checked *bool    `json:"checked"`
	Source  *Source  `json:"source"`
	Anchors []Anchor `json:"anchors"`
	State   string   `json:"state"`
	Reason  *string  `json:"reason"`
}

// Inputs name everything that a report depends on.
type Inputs struct {
	ReadAt     string   `json:"read_at"`
	Backlog    string   `json:"backlog"`
	Repository *string  `json:"repository"`
	References []string `json:"references"`
	Ownership  *string  `json:"ownership"`
	Limits     Limits   `json:"limits"`
}

// Report holds the findings about one backlog and one revision.
type Report struct {
	Schema       string           `json:"schema"`
	Repo         string           `json:"repo"`
	Revision     *string          `json:"revision"`
	Inputs       Inputs           `json:"inputs"`
	Findings     []Finding        `json:"findings"`
	Counts       map[string]Count `json:"counts"`
	Requirements []Requirement    `json:"requirements"`
	Gaps         []string         `json:"gaps"`
}

// Reconciled is a report with its digest.
type Reconciled struct {
	Report Report `json:"report"`
	Digest string `json:"digest"`
}

func appendUnique[K comparable](m map[K][]int, k K, v int) {
	if !slices.Contains(m[k], v) {
		m[k] = append(m[k], v)
	}
}

func first[T any](l []T, n int) []T { return l[:min(n, len(l))] }

func filter[T any](l []T, keep func(T) bool) []T {
	var out []T
	for _, x := range l {
		if keep(x) {
			out = append(out, x)
		}
	}
	return out
}

var upperName = regexp.MustCompile(`^[A-Z][A-Z0-9]*(?:_[A-Z0-9]+)+$`)
var plainNumber = regexp.MustCompile(`^-?\d+(?:\.\d+)?$`)
var mixedCase = regexp.MustCompile(`[a-z][A-Z]`)
var aboutThePast = regexp.MustCompile(`(?i)(?:^|/)(?:_?changelogs?|archives?|history)/|changelog`)

func noSlash(path string) string { return strings.TrimSuffix(path, "/") }
