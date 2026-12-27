package planning

import (
	json "encoding/json/v2"
	"slices"
)

// Kinds are the kinds of evidence that planning knows.
var Kinds = []string{"requirement", "issue", "pull", "commit", "symbol", "file", "document", "decision", "api_contract", "db_schema", "dependency", "test", "ci", "debt", "defect"}

// CatalogSpan is a span in characters or, from the code index, in bytes.
type CatalogSpan struct {
	Start int    `json:"start"`
	End   int    `json:"end"`
	Unit  string `json:"unit"`
}

// CatalogSource is a locator, a commit, or a file at the revision.
type CatalogSource struct {
	*Locator
	Place *CatalogPlace
}

// CatalogPlace is a commit, or a file at a commit.
type CatalogPlace struct {
	Kind   string       `json:"kind"`
	Repo   string       `json:"repo"`
	Commit string       `json:"commit"`
	Path   string       `json:"path,omitzero"`
	Blob   string       `json:"blob,omitzero"`
	Span   *CatalogSpan `json:"span,omitzero"`
}

// MarshalJSON writes the source that is set.
func (s CatalogSource) MarshalJSON() ([]byte, error) {
	if s.Locator != nil {
		return json.Marshal(s.Locator)
	}
	return json.Marshal(s.Place)
}

// CatalogRecord is one record with its source. A member that does not belong to its kind is left out.
type CatalogRecord struct {
	ID          string         `json:"id"`
	Revision    *string        `json:"revision"`
	At          *string        `json:"at"`
	Source      *CatalogSource `json:"source"`
	State       string         `json:"state,omitzero"`
	MergeCommit *Null[string]  `json:"merge_commit,omitzero"`
	Title       *string        `json:"title,omitzero"`
	Role        string         `json:"role,omitzero"`
	Range       *string        `json:"range,omitzero"`
	Dev         *bool          `json:"dev,omitzero"`
	Classes     []string       `json:"classes,omitzero"`
	Handler     string         `json:"handler,omitzero"`
	Migrations  []string       `json:"migrations,omitzero"`
}

// Catalog lists the records of one kind. Known is false when nobody could look or when pages are missing. It then still
// holds what was read.
type Catalog struct {
	Known   bool            `json:"known"`
	Reason  *string         `json:"reason"`
	Records []CatalogRecord `json:"records"`
}

// BuildCatalog is one view of everything that planning knows, by kind. A kind without evidence is unknown, never an empty list.
func BuildCatalog(s *Snapshot, f *Facts) map[string]Catalog {
	out := map[string]Catalog{}
	missing := func(reason string, kinds ...string) {
		for _, k := range kinds {
			out[k] = Catalog{false, &reason, []CatalogRecord{}}
		}
	}
	set := func(kind string, complete bool, gap string, l []CatalogRecord) {
		c := Catalog{Known: complete, Records: append([]CatalogRecord{}, l...)}
		if !complete {
			c.Reason = &gap
		}
		out[kind] = c
	}
	var l []CatalogRecord
	for _, r := range Requirements(s, f) {
		at := r.Source.GitHub
		l = append(l, CatalogRecord{ID: r.ID, Revision: &at.FieldSHA256, At: at.UpdatedAt, Source: &CatalogSource{Locator: at}, State: r.State})
	}
	set("requirement", s.Complete.Issues, "issues_incomplete", l)
	l = nil
	for i := range s.Issues {
		x := &s.Issues[i]
		l = append(l, CatalogRecord{ID: "issue." + itoa(x.Number), Revision: &x.BodySHA256, At: x.UpdatedAt, Source: &CatalogSource{Locator: s.LocateTitle(x).GitHub}, State: x.State})
	}
	set("issue", s.Complete.Issues, "issues_incomplete", l)
	l = nil
	for i := range s.Pulls {
		x := &s.Pulls[i]
		l = append(l, CatalogRecord{ID: "pull." + itoa(x.Number), Revision: x.HeadSHA, At: x.UpdatedAt, Source: &CatalogSource{Locator: s.locatePull(x, false).GitHub}, State: x.State, MergeCommit: &Null[string]{x.MergeCommitSHA}})
	}
	set("pull", s.Complete.Pulls, "pulls_incomplete", l)
	l = nil
	for i := range s.Checks {
		x := &s.Checks[i]
		l = append(l, CatalogRecord{ID: x.SHA + ":" + x.Name, Revision: &x.SHA, At: x.ObservedAt, State: x.Conclusion})
	}
	set("ci", len(l) > 0, "no_checks_supplied", l)
	if f == nil {
		missing("repository_not_supplied", "commit", "file", "test", "document", "decision", "dependency", "debt", "defect", "symbol", "api_contract", "db_schema")
		return out
	}
	f.catalog(set, missing)
	return out
}

func (f *Facts) catalog(set func(string, bool, string, []CatalogRecord), missing func(string, ...string)) {
	d := &f.Data
	at := func(path string, span *CatalogSpan) *CatalogSource {
		return &CatalogSource{Place: &CatalogPlace{"git", d.Repo, d.Commit, path, d.Files[path].Blob, span}}
	}
	commit := func(sha string) *CatalogSource {
		return &CatalogSource{Place: &CatalogPlace{Kind: "commit", Repo: d.Repo, Commit: sha}}
	}
	var l []CatalogRecord
	for i := range d.Commits {
		c := &d.Commits[i]
		l = append(l, CatalogRecord{ID: c.SHA, Revision: &c.SHA, At: &c.At, Source: commit(c.SHA), Title: &c.Subject})
	}
	set("commit", true, "", l)
	// Whole-number file names came first in the first implementation, and the records keep that order.
	paths := slices.Clone(f.paths)
	slices.SortStableFunc(paths, numberFirst)
	roles := map[string][]CatalogRecord{}
	for _, p := range paths {
		r := CatalogRecord{ID: p, Revision: &d.Commit, Source: at(p, nil), Role: d.Files[p].Role}
		roles[""], roles[r.Role] = append(roles[""], r), append(roles[r.Role], r)
	}
	set("file", true, "", roles[""])
	set("test", true, "", roles["test"])
	set("document", true, "", roles["doc"])
	set("decision", true, "", roles["decision"])
	l = nil
	for i := range d.Dependencies {
		x := &d.Dependencies[i]
		var span *CatalogSpan
		if x.Span != nil {
			span = &CatalogSpan{x.Span.Start, x.Span.End, "character"}
		}
		l = append(l, CatalogRecord{ID: x.Path + "#" + x.Name, Revision: &d.Commit, Source: at(x.Path, span), Range: &x.Range, Dev: &x.Dev})
	}
	set("dependency", true, "", l)
	l = nil
	for _, x := range d.Debt {
		l = append(l, CatalogRecord{ID: x.Path + ":" + itoa(x.Span.Start), Revision: &d.Commit, Source: at(x.Path, &CatalogSpan{x.Span.Start, x.Span.End, "character"}), State: x.Kind})
	}
	set("debt", true, "", l)
	l = nil
	for i := range d.Defects {
		x := &d.Defects[i]
		l = append(l, CatalogRecord{ID: x.SHA, Revision: &x.SHA, At: &x.At, Source: commit(x.SHA), Classes: x.Classes})
	}
	set("defect", true, "", l)
	if d.Symbols == nil {
		missing("code_index_not_supplied", "symbol", "api_contract", "db_schema")
		return
	}
	l = nil
	for _, s := range d.Symbols {
		l = append(l, CatalogRecord{ID: s.Path + "#" + s.Name, Revision: &d.Commit, Source: at(s.Path, &CatalogSpan{s.Span.Start, s.Span.End, "byte"})})
	}
	set("symbol", true, "", l)
	l = nil
	for _, r := range d.Routes {
		method := "ANY"
		if r.Route.Method != nil {
			method = *r.Route.Method
		}
		l = append(l, CatalogRecord{ID: method + " " + r.Route.Path, Revision: &d.Commit, Source: at(r.Source, &CatalogSpan{r.Span.Start, r.Span.End, "byte"}), Handler: r.Handler.Path})
	}
	set("api_contract", true, "", l)
	l = nil
	for _, t := range d.Tables {
		l = append(l, CatalogRecord{ID: t.Schema + "." + t.Name, Revision: &d.Commit, Source: at(t.Migrations[len(t.Migrations)-1], nil), Migrations: t.Migrations})
	}
	set("db_schema", true, "", l)
}
