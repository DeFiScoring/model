package index

import (
	"bytes"
	"cmp"
	"embed"
	"io/fs"
	"sort"
	"strings"
	"unicode/utf8"

	"github.com/DeFiScoring/model/native/go/internal/evalpath"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// The digest of the extractor covers the code that shapes an index, so a changed rule can never use facts of an older one.
//
//go:embed syntax.go js.go python.go rust.go golang.go link_python.go link_rust.go link_go.go text.go facts.go sql.go link.go build.go policy.go types.go
var sources embed.FS

// Extractor names this program and the rules for evaluation material. An index of another extractor or with other rules is refused.
var Extractor = func() ExtractorInfo {
	x := ExtractorInfo{Evaluation: evalpath.Digest(), Name: "dsi-index", Version: "5", JS: ParserInfo{Name: "dsi-tree-sitter", Version: ParserVersion}}
	parts := []any{x.JS.Name, x.JS.Version, x.Evaluation}
	files, err := fs.Glob(sources, "*.go")
	if err != nil {
		panic(err)
	}
	for _, f := range files { // sorted by name
		b, err := sources.ReadFile(f)
		if err != nil {
			panic(err)
		}
		parts = append(parts, f, wire.SHA256Hex(b))
	}
	x.Digest = wire.MustDigest(parts)
	return x
}()

// ExtractFacts reads one file. The result depends on the path, the language of the policy and the bytes only.
func ExtractFacts(path, language string, data []byte) *Facts {
	if bytes.IndexByte(data, 0) >= 0 {
		return &Facts{Unreadable: "binary"}
	}
	if !utf8.Valid(data) {
		return &Facts{Unreadable: "not-utf8"}
	}
	text := string(data)
	f := &Facts{Language: language, Role: RoleOf(path)}
	switch language {
	case "javascript", "typescript", "tsx":
		javaScript(text, language, f)
	case "sql":
		f.Schema = migrationFacts(text)
	case "markdown":
		markdown(text, f)
	case "python":
		pythonFacts(text, f)
	case "rust":
		rustFacts(text, f)
	case "go":
		goFacts(path, data, f)
	case "go-mod":
		goManifest(text, f)
	case "cargo":
		cargoFacts(text, f)
	default:
		commands(text, language, f)
	}
	f.finish(text)
	return f
}

// finish adds the lines to every span, and copies every string, so that a small name does not keep a whole file in memory.
func (f *Facts) finish(text string) {
	lines := []int{0}
	for i := 0; ; i++ {
		n := strings.IndexByte(text[i:], '\n')
		if n < 0 {
			break
		}
		i += n
		lines = append(lines, i+1)
	}
	lineAt := func(at int) int { return sort.SearchInts(lines, at+1) }
	place := func(s *Span) {
		s.Line, s.EndLine = lineAt(s.Start), lineAt(max(s.Start, s.End-1))
	}
	copies := map[string]*string{}
	optional := func(s **string) {
		if *s == nil {
			return
		}
		c := copies[**s]
		if c == nil {
			v := strings.Clone(**s)
			c = &v
			copies[v] = c
		}
		*s = c
	}
	keep := func(s *string) {
		p := s
		optional(&p)
		*s = *p
	}
	for i := range f.Symbols {
		place(&f.Symbols[i].Span)
		keep(&f.Symbols[i].Name)
	}
	for i := range f.Imports {
		x := &f.Imports[i]
		place(&x.Span)
		optional(&x.Specifier)
		for k := range x.Bindings {
			keep(&x.Bindings[k].Imported)
			keep(&x.Bindings[k].Local)
		}
	}
	for i := range f.Exports {
		x := &f.Exports[i]
		keep(&x.Name)
		optional(&x.Local)
		optional(&x.Imported)
	}
	for i := range f.Calls {
		x := &f.Calls[i]
		place(&x.Span)
		optional(&x.From)
		for k := range x.Callee {
			keep(&x.Callee[k])
		}
	}
	for i := range f.Uses {
		place(&f.Uses[i].Span)
		optional(&f.Uses[i].From)
		keep(&f.Uses[i].Name)
	}
	for i := range f.Routes {
		x := &f.Routes[i]
		place(&x.Span)
		optional(&x.From)
		optional(&x.Method)
		keep(&x.Path)
		for k := range x.Handlers {
			keep(&x.Handlers[k])
		}
	}
	for i := range f.RouteRefs {
		place(&f.RouteRefs[i].Span)
		optional(&f.RouteRefs[i].From)
		keep(&f.RouteRefs[i].Path)
	}
	for i := range f.Queries {
		x := &f.Queries[i]
		place(&x.Span)
		optional(&x.From)
		for k := range x.Tables {
			keep(&x.Tables[k].Table)
		}
	}
	for i := range f.Paths {
		place(&f.Paths[i].Span)
		keep(&f.Paths[i].Value)
	}
	for i := range f.Tests {
		place(&f.Tests[i].Span)
		keep(&f.Tests[i].Title)
	}
	for i := range f.Schema {
		place(&f.Schema[i].Span)
		optional(&f.Schema[i].Table)
		optional(&f.Schema[i].To)
	}
	for i := range f.NpmRuns {
		place(&f.NpmRuns[i].Span)
		keep(&f.NpmRuns[i].Script)
	}
	for i := range f.Scripts {
		keep(&f.Scripts[i].Name)
		for k := range f.Scripts[i].Paths {
			keep(&f.Scripts[i].Paths[k])
		}
	}
	if c := f.Crate; c != nil {
		keep(&c.Library)
		keep(&c.Name)
		for i := range c.Roots {
			keep(&c.Roots[i])
		}
	}
	for i := range f.Errors {
		place(&f.Errors[i].Span)
	}
}

func compareSpans(a, b Span) int {
	return cmp.Or(cmp.Compare(a.Start, b.Start), cmp.Compare(a.End, b.End))
}
