// Package index maps one repository at one commit: files, symbols, edges between them, and references that did not
// resolve. It reads Git objects only. It never checks out, imports or runs the indexed code, and it never guesses.
package index

import (
	"encoding/json/jsontext"
	json "encoding/json/v2"
	"slices"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// The members of every stored struct stand in the order of their JSON names. Their JSON text is then already the
// canonical form, so a digest needs no second pass over a large index. A test compares both forms.

// OrNull is a text where "" stands for null.
type OrNull string

// MarshalJSONTo writes null for "".
func (s OrNull) MarshalJSONTo(e *jsontext.Encoder) error {
	if s == "" {
		return e.WriteToken(jsontext.Null)
	}
	return e.WriteToken(jsontext.String(string(s)))
}

// Text is the value of an optional text, or "".
func Text(s *string) string {
	if s == nil {
		return ""
	}
	return *s
}

// Span is a range of bytes with its first and last line, counted from 1.
type Span struct {
	End     int `json:"end"`
	EndLine int `json:"end_line"`
	Line    int `json:"line"`
	Start   int `json:"start"`
}

// Symbol is a definition at module level, a class member or a heading.
type Symbol struct {
	Exported bool   `json:"exported"`
	Kind     string `json:"kind"`
	Name     string `json:"name"`
	Scope    string `json:"scope,omitzero"`
	Span     Span   `json:"span"`
	TypeOnly *bool  `json:"type_only,omitzero"`
}

// Binding is one name that an import introduces.
type Binding struct {
	Imported string `json:"imported"`
	Local    string `json:"local"`
}

// Import is one import, re-export or require. Specifier is nil when the path is computed.
type Import struct {
	Bindings  []Binding `json:"bindings"`
	Kind      string    `json:"kind"`
	Span      Span      `json:"span"`
	Specifier *string   `json:"specifier"`
	TypeOnly  bool      `json:"type_only,omitzero"`
}

// Export is one exported name. A re-export has From, the position in Imports, and Imported. Any other has Local, or nil for a value without a name.
type Export struct {
	From     *int    `json:"from,omitzero"`
	Imported *string `json:"imported,omitzero"`
	Local    *string `json:"local,omitzero"`
	Name     string  `json:"name"`
}

// MarshalJSONTo keeps "local": null for an exported value without a name.
func (x Export) MarshalJSONTo(e *jsontext.Encoder) error {
	if x.From == nil && x.Local == nil {
		return json.MarshalEncode(e, struct {
			Local *string `json:"local"`
			Name  string  `json:"name"`
		}{nil, x.Name})
	}
	type plain Export
	return json.MarshalEncode(e, plain(x))
}

// Call is a call by name. Callee has one or two parts. Status is "known" or "undeclared". From is nil at module level.
type Call struct {
	Callee []string `json:"callee"`
	Count  int      `json:"count"`
	From   *string  `json:"from"`
	Span   Span     `json:"span"`
	Status string   `json:"status"`
}

// Use is a module-level name that is read, passed on or named as a type without a call.
type Use struct {
	From *string `json:"from"`
	Name string  `json:"name"`
	Span Span    `json:"span"`
}

// RouteFact is a place that defines a route.
type RouteFact struct {
	Basis    string   `json:"basis"`
	From     *string  `json:"from"`
	Handlers []string `json:"handlers"`
	Match    string   `json:"match"`
	Method   *string  `json:"method"`
	Path     string   `json:"path"`
	Span     Span     `json:"span"`
}

// RouteRef is a text that names a route.
type RouteRef struct {
	From    *string `json:"from"`
	InFetch bool    `json:"in_fetch"`
	Path    string  `json:"path"`
	Span    Span    `json:"span"`
}

// TableUse is a table that a query reads or writes. Mode is "read" or "write".
type TableUse struct {
	Mode  string `json:"mode"`
	Table string `json:"table"`
}

// Query is a text with SQL.
type Query struct {
	ComputedTable bool       `json:"computed_table"`
	From          *string    `json:"from"`
	Partial       bool       `json:"partial"`
	Span          Span       `json:"span"`
	Tables        []TableUse `json:"tables"`
}

// Mention is a file path written in a text. Basis is "text", "comment", "literal" or "command".
type Mention struct {
	Basis string `json:"basis"`
	Span  Span   `json:"span"`
	Value string `json:"value"`
}

// TestCase is a test with a literal title.
type TestCase struct {
	Span  Span   `json:"span"`
	Title string `json:"title"`
}

// SchemaChange is what one statement of a migration does. Table is nil when Op is "unreadable". To is for "rename" only.
type SchemaChange struct {
	Op    string  `json:"op"`
	Span  Span    `json:"span"`
	Table *string `json:"table"`
	To    *string `json:"to,omitzero"`
}

// MarshalJSONTo keeps "to": null for a rename to an unreadable name.
func (c SchemaChange) MarshalJSONTo(e *jsontext.Encoder) error {
	if c.Op == "rename" {
		return json.MarshalEncode(e, struct {
			Op    string  `json:"op"`
			Span  Span    `json:"span"`
			Table *string `json:"table"`
			To    *string `json:"to"`
		}(c))
	}
	type plain SchemaChange
	return json.MarshalEncode(e, plain(c))
}

// NpmRun is an npm script that a workflow starts.
type NpmRun struct {
	Script string `json:"script"`
	Span   Span   `json:"span"`
}

// Script is a script of a package manifest with the paths in it. Its text is not kept.
type Script struct {
	Name  string   `json:"name"`
	Paths []string `json:"paths"`
}

// SyntaxError is a place that the parser did not understand.
type SyntaxError struct {
	Code string `json:"code"`
	Span Span   `json:"span"`
}

// Facts is what one file says, read from its path and bytes alone. When Unreadable is set, it is the only member.
type Facts struct {
	Calls                 []Call         `json:"calls"`
	Crate                 *Crate         `json:"crate,omitzero"`
	Errors                []SyntaxError  `json:"errors"`
	Exports               []Export       `json:"exports"`
	Go                    *GoFile        `json:"go,omitzero"`
	Imports               []Import       `json:"imports"`
	Language              string         `json:"language"`
	MemberCalls           Counts         `json:"member_calls,omitempty"` // the unresolved calls that name a member, by that name
	Module                OrNull         `json:"module"`
	NpmRuns               []NpmRun       `json:"npm_runs"`
	Paths                 []Mention      `json:"paths"`
	Queries               []Query        `json:"queries"`
	Role                  string         `json:"role"`
	RouteRefs             []RouteRef     `json:"route_refs"`
	Routes                []RouteFact    `json:"routes"`
	Schema                []SchemaChange `json:"schema"`
	Scripts               []Script       `json:"scripts,omitzero"`
	Symbols               []Symbol       `json:"symbols"`
	Tests                 []TestCase     `json:"tests"`
	Unreadable            string         `json:"unreadable,omitzero"`
	UnresolvedMemberCalls int            `json:"unresolved_member_calls"`
	Uses                  []Use          `json:"uses"`
}

// GoFile is file-local metadata, independent of the directory and module chosen during linking.
type GoFile struct {
	Package     string `json:"package"`
	Conditional bool   `json:"conditional,omitzero"`
}

// MarshalJSONTo writes only the reason for a file that cannot be read.
func (f *Facts) MarshalJSONTo(e *jsontext.Encoder) error {
	if f.Unreadable != "" {
		return json.MarshalEncode(e, struct {
			Unreadable string `json:"unreadable"`
		}{f.Unreadable})
	}
	type plain Facts
	return json.MarshalEncode(e, (*plain)(f))
}

// FactsByPath holds the facts of every parsed file.
type FactsByPath map[string]*Facts

// MarshalJSONTo writes the files in the order of their paths.
func (m FactsByPath) MarshalJSONTo(e *jsontext.Encoder) error { return marshalMap(e, m) }

// Route is a route pattern. Method is nil when the code does not say which. Match is "exact", "template" or "prefix".
type Route struct {
	Match  string  `json:"match"`
	Method *string `json:"method"`
	Path   string  `json:"path"`
}

// Node is one end of an edge: a file or a symbol in it, a route, or a table with the directory of its migrations.
// Symbol is nil for the file itself.
type Node struct {
	Path   string  `json:"path,omitzero"`
	Route  *Route  `json:"route,omitzero"`
	Schema string  `json:"schema,omitzero"`
	Symbol *string `json:"symbol,omitzero"`
	Table  string  `json:"table,omitzero"`
}

// MarshalJSONTo writes the members of the kind of the node only.
func (n Node) MarshalJSONTo(e *jsontext.Encoder) error {
	b, err := n.append(nil)
	if err != nil {
		return err
	}
	return e.WriteValue(b)
}

func appendText(dst []byte, s string) ([]byte, error) { return wire.AppendString(dst, s) }

func appendOptional(dst []byte, s *string) ([]byte, error) {
	if s == nil {
		return append(dst, "null"...), nil
	}
	return appendText(dst, *s)
}

// append writes the canonical JSON of the node.
func (n Node) append(b []byte) ([]byte, error) {
	var err error
	step := func(name string, s *string) {
		if err == nil {
			b, err = appendOptional(append(b, name...), s)
		}
	}
	switch {
	case n.Route != nil:
		step(`{"route":{"match":`, &n.Route.Match)
		step(`,"method":`, n.Route.Method)
		step(`,"path":`, &n.Route.Path)
		b = append(b, '}')
	case n.Path != "":
		step(`{"path":`, &n.Path)
		step(`,"symbol":`, n.Symbol)
	default:
		step(`{"schema":`, &n.Schema)
		step(`,"table":`, &n.Table)
	}
	return append(b, '}'), err
}

// Edge is a resolved relation. Source is the file that holds the span. Confidence is a fixed rank for the basis, not a measured probability.
type Edge struct {
	Basis      string  `json:"basis"`
	Confidence float64 `json:"confidence"`
	Count      int     `json:"count"`
	From       Node    `json:"from"`
	Source     string  `json:"source"`
	Span       Span    `json:"span"`
	To         Node    `json:"to"`
	Type       string  `json:"type"`
}

// Gap is a reference that did not resolve, with the reason. Target is nil when nothing readable was named.
type Gap struct {
	Count  int     `json:"count"`
	From   Node    `json:"from"`
	Reason string  `json:"reason"`
	Span   Span    `json:"span"`
	Target *string `json:"target"`
	Type   string  `json:"type"`
}

// Table is what the migrations of one directory say about a table.
type Table struct {
	DefinedBy []string `json:"defined_by"`
	Live      bool     `json:"live"`
	Name      string   `json:"name"`
	Schema    string   `json:"schema"`
}

// Counts holds a number for each name.
type Counts map[string]int

// MarshalJSONTo writes the numbers in the order of the names.
func (m Counts) MarshalJSONTo(e *jsontext.Encoder) error { return marshalMap(e, m) }

// lastName is the member in a.b.name and a::b::name.
func lastName(s string) string { return s[strings.LastIndexAny(s, ".:")+1:] }

// valueCall counts a call that only running or compiling the code can resolve. name is "" when the call names no member.
func (f *Facts) valueCall(name string) {
	f.UnresolvedMemberCalls++
	if name == "" {
		return
	}
	if f.MemberCalls == nil {
		f.MemberCalls = Counts{}
	}
	f.MemberCalls[strings.Clone(name)]++
}

// File is one indexed file. Tests counts its tests. The calls on values are those of its facts and those that only the
// other files show to be on a value.
type File struct {
	Blob                  string        `json:"blob"`
	Bytes                 int64         `json:"bytes"`
	Errors                []SyntaxError `json:"errors"`
	Go                    *GoFile       `json:"go,omitzero"`
	Language              OrNull        `json:"language"`
	MemberCalls           Counts        `json:"member_calls,omitempty"`
	Module                OrNull        `json:"module"`
	Role                  OrNull        `json:"role"`
	Tests                 int           `json:"tests"`
	UnresolvedMemberCalls int           `json:"unresolved_member_calls"`
}

// Files holds every indexed file by path.
type Files map[string]File

// MarshalJSONTo writes the files in the order of their paths.
func (m Files) MarshalJSONTo(e *jsontext.Encoder) error { return marshalMap(e, m) }

// Excluded is a file that is not indexed. Only its path and the reason are known.
type Excluded struct {
	Path   string `json:"path"`
	Reason string `json:"reason"`
}

// SymbolAt is a symbol with its file.
type SymbolAt struct {
	Exported bool   `json:"exported"`
	Kind     string `json:"kind"`
	Name     string `json:"name"`
	Path     string `json:"path"`
	Span     Span   `json:"span"`
}

// ParserInfo names the parser and the versions of its grammars.
type ParserInfo struct {
	Name    string `json:"name"`
	Version string `json:"version"`
}

// ExtractorInfo names the program that made an index. Its digest covers the rules.
type ExtractorInfo struct {
	Digest     string     `json:"digest"`
	Evaluation string     `json:"evaluation"` // the digest of the rules in internal/evalpath
	JS         ParserInfo `json:"js"`
	Name       string     `json:"name"`
	Version    string     `json:"version"`
}

// Index is dsi.code-index.v1.
type Index struct {
	Commit       string        `json:"commit"`
	Edges        []Edge        `json:"edges"`
	Excluded     []Excluded    `json:"excluded"`
	Extractor    ExtractorInfo `json:"extractor"`
	Files        Files         `json:"files"`
	PolicyDigest string        `json:"policy_digest"`
	Repo         string        `json:"repo"`
	Routes       []Route       `json:"routes"`
	Schema       string        `json:"schema"`
	Symbols      []SymbolAt    `json:"symbols"`
	Tables       []Table       `json:"tables"`
	Unresolved   []Gap         `json:"unresolved"`
}

// Stats says how much work a build did.
type Stats struct {
	Files  int `json:"files"`
	Parsed int `json:"parsed"`
	Reused int `json:"reused"`
}

// Delta says what an update changed. Invalidated lists each file that reaches a change through any edge, old or new.
// It is no list of stale impact answers: a lost edge also changes the answer about the file that it pointed to.
type Delta struct {
	Changed     []string `json:"changed"`
	From        string   `json:"from"`
	Invalidated []string `json:"invalidated"`
	Removed     []string `json:"removed"`
	To          string   `json:"to"`
}

// Built is an index with the facts that the next update can use again. Treat it as read-only. An update checks both digests.
type Built struct {
	Index       *Index
	Digest      string
	Facts       FactsByPath
	FactsDigest string
	Stats       Stats
	Delta       *Delta // only after an update
}

func sortedKeys[V any](m map[string]V) []string {
	keys := make([]string, 0, len(m))
	for k := range m {
		keys = append(keys, k)
	}
	slices.SortFunc(keys, wire.Compare)
	return keys
}

func marshalMap[V any](e *jsontext.Encoder, m map[string]V) error {
	if err := e.WriteToken(jsontext.BeginObject); err != nil {
		return err
	}
	for _, k := range sortedKeys(m) {
		if err := e.WriteToken(jsontext.String(k)); err != nil {
			return err
		}
		if err := json.MarshalEncode(e, m[k]); err != nil {
			return err
		}
	}
	return e.WriteToken(jsontext.EndObject)
}
