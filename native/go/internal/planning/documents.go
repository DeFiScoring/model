package planning

import (
	"context"
	"slices"
	"strings"
)

// documentReview looks for contradictions, broken references and superseded decisions inside one revision.
type documentReview struct {
	findings
	ctx context.Context
	f   *Facts
	err error
}

// cite keeps the first error, so that each rule stays readable. The review fails as a whole then.
func (r *documentReview) cite(path string, span Span) *Source {
	if r.err != nil {
		return nil
	}
	var s *Source
	s, r.err = r.f.Cite(r.ctx, path, &span)
	return s
}

func documentFindings(ctx context.Context, f *Facts) ([]Finding, error) {
	r := &documentReview{ctx: ctx, f: f}
	r.superseded()
	r.lostFiles()
	defined := map[string][]Constant{}
	for _, c := range f.Data.Constants {
		defined[c.Name] = append(defined[c.Name], c)
	}
	r.values(defined)
	r.lostSymbols(defined)
	return r.findings, r.err
}

func (r *documentReview) superseded() {
	const kind = "superseded_decision"
	docs := r.f.Data.Documents
	named := map[string][]int{} // the documents that name a path
	for i, d := range docs {
		for _, p := range d.Paths {
			appendLast(named, p.Path, i)
		}
	}
	for _, d := range docs {
		if r.f.Data.Files[d.Path].Role != "decision" || d.SupersededBy == nil && (d.Status == nil || *d.Status != "superseded") {
			continue
		}
		if d.SupersededBy != nil && d.Status != nil && *d.Status != "superseded" && *d.Status != "deprecated" {
			r.add(kind, verified, "status_does_not_say_superseded", []Subject{onFile(d.Path)}, []*Source{r.cite(d.Path, *d.SupersededSpan)}, Detail{Status: &Null[string]{d.Status}})
		}
		for _, i := range named[d.Path] {
			u := docs[i]
			if u.Path == d.Path || d.SupersededBy != nil && u.Path == *d.SupersededBy {
				continue
			}
			at := slices.IndexFunc(u.Paths, func(p DocumentPath) bool { return p.Path == d.Path })
			evidence := []*Source{r.cite(u.Path, u.Paths[at].Span)}
			if d.SupersededSpan != nil {
				evidence = append(evidence, r.cite(d.Path, *d.SupersededSpan))
			}
			r.add(kind, verified, "document_cites_a_superseded_decision", []Subject{onFile(u.Path), onFile(d.Path)}, evidence, Detail{})
		}
	}
}

func appendLast(m map[string][]int, k string, i int) {
	if l := m[k]; len(l) == 0 || l[len(l)-1] != i {
		m[k] = append(l, i)
	}
}

func (r *documentReview) lostFiles() {
	f, root := r.f, map[string]bool{}
	for p := range f.Data.Files {
		head, _, _ := strings.Cut(p, "/")
		root[head] = true
	}
	for _, d := range f.Data.Documents {
		if aboutThePast.MatchString(d.Path) { // these describe the past on purpose
			continue
		}
		seen := map[string]bool{}
		for _, p := range d.Paths {
			head, _, nested := strings.Cut(p.Path, "/")
			if seen[p.Path] || !p.Link && (!root[head] || !nested) || Excluded(p.Path) || f.Exists(noSlash(p.Path)) || len(f.Under(noSlash(p.Path))) > 0 {
				continue
			}
			seen[p.Path] = true
			// A name in code marks that history never had can belong to another repository or to a plan. A relative link cannot.
			to, status, reason, detail := f.renamed(p.Path, ""), verified, "cited_file_was_removed", Detail{}
			switch {
			case to != "":
				reason, detail.RenamedTo = "cited_file_was_renamed", to
			case f.left(p.Path):
			case p.Link:
				status, reason = probable, "linked_file_does_not_exist"
			default:
				status, reason = unknown, "named_path_is_not_in_this_repository"
			}
			r.add("stale_document", status, reason, []Subject{onFile(d.Path), onFile(p.Path)}, []*Source{r.cite(d.Path, p.Span)}, detail)
		}
	}
}

// values compares the values that documents state with the constants in the code.
func (r *documentReview) values(defined map[string][]Constant) {
	type said struct {
		path string
		DocumentValue
	}
	by := map[string][]said{}
	for _, d := range r.f.Data.Documents {
		if r.f.Data.Files[d.Path].Role == "decision" {
			continue
		}
		for _, v := range d.Values {
			by[v.Name] = append(by[v.Name], said{d.Path, v})
		}
	}
	const kind = "contradictory_documentation"
	for _, name := range sortedKeys(by) {
		code := defined[name]
		if len(code) == 1 {
			c := code[0]
			for _, v := range by[name] {
				if isComparable(c.Value) && v.Value != c.Value {
					r.add(kind, verified, "document_and_code_state_different_values", []Subject{onFile(v.path), onFile(c.Path)}, []*Source{r.cite(v.path, v.Span), r.cite(c.Path, c.Span)}, Detail{Name: name})
				}
			}
			continue
		}
		// Without one definition nobody can say which side is right, or whether both mean the same thing.
		// Field names recur in unrelated tables, so only constants with a number are compared.
		if !upperName.MatchString(name) {
			continue
		}
		numeric := filter(by[name], func(v said) bool { return plainNumber.MatchString(v.Value) })
		at := slices.IndexFunc(numeric, func(v said) bool { return v.Value != numeric[0].Value && v.path != numeric[0].path })
		if at < 0 {
			continue
		}
		reason := "documents_state_different_values"
		if len(code) > 0 {
			reason = "name_has_several_definitions"
		}
		a, b := numeric[0], numeric[at]
		r.add(kind, unknown, reason, []Subject{onFile(a.path), onFile(b.path)}, []*Source{r.cite(a.path, a.Span), r.cite(b.path, b.Span)}, Detail{Name: name})
	}
}

// lostSymbols makes one finding for each document: a name can belong to another tool, so this is only a place to look.
func (r *documentReview) lostSymbols(defined map[string][]Constant) {
	if r.f.Data.Symbols == nil {
		return
	}
	for _, d := range r.f.Data.Documents {
		if !slices.ContainsFunc(d.Paths, func(p DocumentPath) bool { return r.f.Data.Files[p.Path].Role == "source" }) {
			continue
		}
		var evidence []*Source
		names := []string{}
		for _, n := range unique(d.Names, func(n DocumentName) string { return n.Name }) {
			if len(n.Name) <= 8 || len(r.f.bySymbol[n.Name]) > 0 || len(defined[n.Name]) > 0 || !mixedCase.MatchString(n.Name) {
				continue
			}
			names = append(names, n.Name)
			if len(evidence) < 3 {
				evidence = append(evidence, r.cite(d.Path, n.Span))
			}
		}
		if len(names) > 0 {
			r.add("stale_document", unknown, "named_symbols_not_found_in_index", []Subject{onFile(d.Path)}, evidence, Detail{Count: ptr(len(names)), Names: ptr(first(names, 20))})
		}
	}
}
