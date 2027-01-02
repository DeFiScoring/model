package index

import (
	"bytes"
	"context"
	json "encoding/json/v2"
	"math"
	"slices"
	"strings"

	"golang.org/x/text/encoding/unicode"

	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// RequireRevision refuses an answer from an index of another revision.
func RequireRevision(x *Index, commit string) error {
	if x.Commit != commit {
		return wire.Fail(wire.Drift, "index_revision_mismatch", "index is at "+x.Commit[:min(12, len(x.Commit))])
	}
	return nil
}

// FindSymbols lists the definitions of a name, also as the last part of a member. More than one means that the caller must choose: this function never does.
func FindSymbols(x *Index, name string) []SymbolAt {
	out := []SymbolAt{}
	for _, s := range x.Symbols {
		if s.Name == name || strings.HasSuffix(s.Name, "."+name) {
			out = append(out, s)
		}
	}
	return out
}

// Key names a node: PATH#SYMBOL, or its canonical JSON for a route and a table.
func (n Node) Key() string {
	if n.Path != "" {
		return n.Path + "#" + Text(n.Symbol)
	}
	b, err := n.append(nil)
	if err != nil {
		return "\x00"
	}
	return string(b)
}

// ImpactOptions limits an answer. MaxDepth 0 is no limit.
type ImpactOptions struct {
	MinConfidence float64
	MaxDepth      int
}

// DefaultImpact is the usual limit of an answer.
var DefaultImpact = ImpactOptions{MinConfidence: 0.3}

// Step says which edge led to a node.
type Step struct {
	Basis string `json:"basis"`
	From  string `json:"from"`
	Type  string `json:"type"`
}

// Reached is a node that a change can affect. Confidence is the product along the best path.
type Reached struct {
	Confidence float64 `json:"confidence"`
	Depth      int     `json:"depth"`
	Node       Node    `json:"node"`
	Via        *Step   `json:"via"`
}

// Affected is a file that a change can affect.
type Affected struct {
	Confidence float64 `json:"confidence"`
	Path       string  `json:"path"`
}

// AffectedRoute is a route that a change can affect.
type AffectedRoute struct {
	Confidence float64 `json:"confidence"`
	Route
}

// AffectedTable is a table that a change can affect.
type AffectedTable struct {
	Confidence float64 `json:"confidence"`
	Schema     string  `json:"schema"`
	Table      string  `json:"table"`
}

// ImpactReport is what a change can affect. Cut counts the steps that the depth left out, and CutConfidence those that
// the confidence left out. Unresolved counts the references that this answer cannot see, and PossibleCalls the calls that
// may lead here, but on a value that only running or compiling the code shows. Without such a call the JSON has no
// possible_calls and is what the first implementation wrote. An empty answer proves nothing.
type ImpactReport struct {
	Commit        string          `json:"commit"`
	Cut           int             `json:"cut"`
	CutConfidence int             `json:"cut_confidence"`
	Docs          []Affected      `json:"docs"`
	PossibleCalls []PossibleCalls `json:"possible_calls,omitempty"`
	Reached       []Reached       `json:"reached"`
	Routes        []AffectedRoute `json:"routes"`
	Sources       []Affected      `json:"sources"`
	Start         []string        `json:"start"`
	Tables        []AffectedTable `json:"tables"`
	Tests         []Affected      `json:"tests"`
	Unresolved    int             `json:"unresolved"`
}

// PossibleCalls counts the unresolved calls of a member that has the name of a start or of a reached symbol, in files of
// the same language. Most are calls of something else with this name.
type PossibleCalls struct {
	Calls int    `json:"calls"`
	Files int    `json:"files"`
	Name  string `json:"name"`
}

type step struct {
	edge *Edge
	node Node
}

// Impact says what a change to files (PATH) or symbols (PATH#SYMBOL) can affect. A symbol follows only edges to that
// symbol. A file follows its own edges and those of all its symbols.
func Impact(x *Index, starts []string, o ImpactOptions) (*ImpactReport, error) {
	back := map[string][]step{}
	tests := map[string]bool{} // a Rust test beside the code that it tests is a test in a source file
	add := func(to Node, e *Edge, node Node) { k := to.Key(); back[k] = append(back[k], step{e, node}) }
	for i := range x.Edges {
		e := &x.Edges[i]
		if e.Type == "tested-by" {
			add(e.From, e, e.To)
			tests[e.To.Key()] = true
			continue
		}
		add(e.To, e, e.From)
		// The code that serves a route or creates a table affects whoever uses it.
		if e.Type == "implements-route" || e.Type == "migrates" {
			add(e.From, e, e.To)
		}
	}
	symbols := map[string][]*string{}
	for i := range x.Symbols {
		s := &x.Symbols[i]
		symbols[s.Path] = append(symbols[s.Path], &s.Name)
	}

	type pending struct {
		key   string
		route *Reached
	}
	best, queue := map[string]*Reached{}, []pending{}
	deep, weak := map[string]bool{}, map[string]bool{}
	visit := func(n Node, confidence float64, depth int, via *Step) {
		k := n.Key()
		old := best[k]
		tooDeep := o.MaxDepth > 0 && depth > o.MaxDepth
		if old == nil && confidence < o.MinConfidence {
			weak[k] = true
		} else if old == nil && tooDeep {
			deep[k] = true
		}
		if confidence < o.MinConfidence || tooDeep || confidence <= 0 || old != nil && old.Confidence >= confidence {
			return
		}
		route := &Reached{Node: n, Confidence: confidence, Depth: depth, Via: via}
		best[k] = route
		queue = append(queue, pending{k, route})
	}
	scope, names := map[string]bool{}, map[string]bool{}
	for _, t := range starts {
		path, symbol, _ := strings.Cut(t, "#")
		symbol, _, _ = strings.Cut(symbol, "#")
		if _, ok := x.Files[path]; !ok {
			return nil, wire.Fail(wire.Usage, "path_not_indexed")
		}
		scope[path] = true
		if symbol != "" {
			i := slices.IndexFunc(symbols[path], func(s *string) bool { return *s == symbol })
			if i < 0 {
				return nil, wire.Fail(wire.Usage, "symbol_not_indexed")
			}
			names[symbol] = true
			visit(symbolIn(path, symbols[path][i]), 1, 0, nil)
			continue
		}
		visit(file(path), 1, 0, nil)
		for _, s := range symbols[path] {
			visit(symbolIn(path, s), 1, 0, nil)
		}
	}
	for ; len(queue) > 0; queue = queue[1:] {
		k, cur := queue[0].key, queue[0].route
		preferred := best[k]
		if o.MaxDepth == 0 {
			cur = preferred
		} else if preferred != cur && preferred.Depth <= cur.Depth {
			continue
		}
		// In a bounded walk, a stronger route with more hops cannot replace a shorter
		// route in the queue. Expanding in depth order keeps both opportunities.
		for _, s := range back[k] {
			visit(s.node, round4(cur.Confidence*s.edge.Confidence), cur.Depth+1, &Step{Type: s.edge.Type, Basis: s.edge.Basis, From: k})
		}
	}

	r := &ImpactReport{Commit: x.Commit, Start: slices.Clone(starts), Reached: []Reached{}, Routes: []AffectedRoute{}, Tables: []AffectedTable{}}
	var keys []string
	for k, b := range best {
		if b.Depth > 0 {
			keys = append(keys, k)
		}
	}
	slices.SortFunc(keys, func(a, b string) int {
		if x, y := best[a].Confidence, best[b].Confidence; x > y {
			return -1
		} else if x < y {
			return 1
		}
		return wire.Compare(a, b)
	})
	for _, k := range keys {
		b := *best[k]
		r.Reached = append(r.Reached, b)
		if b.Node.Route != nil {
			r.Routes = append(r.Routes, AffectedRoute{b.Confidence, *b.Node.Route})
		} else if b.Node.Path == "" {
			r.Tables = append(r.Tables, AffectedTable{b.Confidence, b.Node.Schema, b.Node.Table})
		}
	}
	missing := func(m map[string]bool) (n int) {
		for k := range m {
			if best[k] == nil {
				n++
			}
		}
		return n
	}
	r.Cut, r.CutConfidence = missing(deep), missing(weak)
	r.Tests = r.files(func(n Node) bool { return x.Files[n.Path].Role == "test" || tests[n.Key()] })
	r.Sources = r.files(func(n Node) bool { return x.Files[n.Path].Role == "source" && !scope[n.Path] })
	hasRole := func(role OrNull) func(Node) bool { return func(n Node) bool { return x.Files[n.Path].Role == role } }
	r.Docs = append(r.files(hasRole("doc")), r.files(hasRole("decision"))...)
	for _, g := range x.Unresolved {
		if scope[g.From.Path] || g.Target != nil && names[*g.Target] {
			r.Unresolved++
		}
	}
	r.PossibleCalls = possibleCalls(x, best)
	return r, nil
}

func family(language OrNull) OrNull {
	if language == "typescript" || language == "tsx" {
		return "javascript"
	}
	return language
}

func possibleCalls(x *Index, reached map[string]*Reached) []PossibleCalls {
	type member struct {
		language OrNull
		name     string
	}
	wanted, found := map[member]bool{}, map[string]*PossibleCalls{}
	for _, b := range reached {
		if n := b.Node; n.Path != "" && Text(n.Symbol) != "" {
			wanted[member{family(x.Files[n.Path].Language), lastName(*n.Symbol)}] = true
		}
	}
	perFile := map[string]Counts{}
	count := func(path, name string, n int) {
		if !wanted[member{family(x.Files[path].Language), name}] {
			return
		}
		if perFile[path] == nil {
			perFile[path] = Counts{}
		}
		perFile[path][name] += n
	}
	for path := range x.Files {
		for name, n := range x.Files[path].MemberCalls {
			count(path, name, n)
		}
	}
	// "S::run()" where S has no such function can be the one of a trait.
	for _, g := range x.Unresolved {
		if g.Type == "calls" && g.Reason == "no-such-member" && g.Target != nil {
			count(g.From.Path, lastName(*g.Target), g.Count)
		}
	}
	for _, names := range perFile {
		for name, n := range names {
			if found[name] == nil {
				found[name] = &PossibleCalls{Name: name}
			}
			found[name].Calls += n
			found[name].Files++
		}
	}
	out := []PossibleCalls{}
	for _, name := range sortedKeys(found) {
		out = append(out, *found[name])
	}
	return out
}

func round4(x float64) float64 { return math.Floor(float64(x*1e4)+0.5) / 1e4 }

// files lists the files of some reached nodes, the strongest first.
func (r *ImpactReport) files(which func(Node) bool) []Affected {
	out, seen := []Affected{}, map[string]bool{}
	for _, b := range r.Reached {
		p := b.Node.Path
		if p == "" || seen[p] || !which(b.Node) {
			continue
		}
		seen[p] = true
		out = append(out, Affected{b.Confidence, p})
	}
	return out
}

// Citation is a dsi.citation.v1 of kind "git".
type Citation struct {
	Blob       string `json:"blob"`
	Commit     string `json:"commit"`
	EndByte    int    `json:"end_byte"`
	EndLine    int    `json:"end_line"`
	Kind       string `json:"kind"`
	Path       string `json:"path"`
	Repo       string `json:"repo"`
	Schema     string `json:"schema"`
	SpanSHA256 string `json:"span_sha256"`
	StartByte  int    `json:"start_byte"`
	StartLine  int    `json:"start_line"`
}

func lineOf(data []byte, at int) int { return bytes.Count(data[:at], []byte{'\n'}) + 1 }

func readBlob(ctx context.Context, repo gitread.Repo, oid string) ([]byte, error) {
	blobs, err := repo.ReadBlobs(ctx, []string{oid})
	return blobs[oid], err
}

// Cite cites the bytes from start up to end of an indexed file.
func Cite(ctx context.Context, repo gitread.Repo, x *Index, path string, start, end int) (*Citation, error) {
	f, ok := x.Files[path]
	if !ok {
		return nil, wire.Fail(wire.Usage, "path_not_indexed")
	}
	data, err := readBlob(ctx, repo, f.Blob)
	if err != nil {
		return nil, err
	}
	if start < 0 || end > len(data) || end <= start {
		return nil, wire.Fail(wire.Usage, "bad_range")
	}
	c := &Citation{
		Schema: "dsi.citation.v1", Kind: "git", Repo: x.Repo, Commit: x.Commit, Path: path, Blob: f.Blob,
		StartLine: lineOf(data, start), EndLine: lineOf(data, end-1), StartByte: start, EndByte: end, SpanSHA256: wire.SHA256Hex(data[start:end]),
	}
	if err := wire.AssertContract("citation", c); err != nil {
		return nil, err
	}
	return c, nil
}

// Resolution is the cited text, or the reason of a refusal.
type Resolution struct {
	OK     bool   `json:"ok"`
	Reason string `json:"reason,omitzero"`
	Text   string `json:"text,omitzero"`
}

// ResolveCitation reads a citation again from the repository alone. The error is for a value that is no citation, and for a repository that cannot be read.
func ResolveCitation(ctx context.Context, repo gitread.Repo, name string, citation any) (Resolution, error) {
	no := func(why string) (Resolution, error) { return Resolution{Reason: why}, nil }
	if err := wire.AssertContract("citation", citation); err != nil {
		return Resolution{}, err
	}
	c, ok := citation.(*Citation)
	if !ok {
		b, err := wire.Canonical(citation)
		if err != nil {
			return Resolution{}, err
		}
		var kind struct {
			Kind string `json:"kind"`
		}
		if err := json.Unmarshal(b, &kind); err != nil || kind.Kind != "git" {
			return no("not_a_git_citation")
		}
		c = &Citation{}
		if err := wire.Decode(b, c); err != nil {
			return Resolution{}, wire.Fail(wire.Usage, "invalid_citation")
		}
	}
	if c.Repo != name {
		return no("other_repository")
	}
	commit, err := repo.ResolveCommit(ctx, c.Commit)
	if err != nil {
		return Resolution{}, err
	}
	tree, err := repo.ListTree(ctx, commit)
	if err != nil {
		return Resolution{}, err
	}
	i := slices.IndexFunc(tree, func(e gitread.Entry) bool { return e.Path == c.Path })
	if i < 0 || tree[i].Mode == "120000" || tree[i].OID != c.Blob {
		return no("blob_mismatch")
	}
	data, err := readBlob(ctx, repo, c.Blob)
	if err != nil {
		return Resolution{}, err
	}
	if c.StartByte < 0 || c.EndByte > len(data) || c.EndByte <= c.StartByte || wire.SHA256Hex(data[c.StartByte:c.EndByte]) != c.SpanSHA256 {
		return no("span_mismatch")
	}
	if lineOf(data, c.StartByte) != c.StartLine || lineOf(data, c.EndByte-1) != c.EndLine {
		return no("line_mismatch")
	}
	text, err := unicode.UTF8.NewDecoder().Bytes(data[c.StartByte:c.EndByte]) // a span can cut a character
	if err != nil {
		return Resolution{}, wire.Fail(wire.Internal, "citation_not_text")
	}
	return Resolution{OK: true, Text: string(text)}, nil
}
