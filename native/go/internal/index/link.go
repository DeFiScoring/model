package index

import (
	"cmp"
	"path"
	"slices"
	"strconv"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Confidence is the fixed rank of each basis, so that a consumer can set a threshold. These are no measured probabilities.
var Confidence = map[string]float64{
	"import_static": 1, "import_dynamic": 0.95, "import_probed": 0.9,
	"call_local": 0.95, "call_import": 0.95, "call_member": 0.85, "use_local": 0.9,
	"route_table": 0.9, "route_condition": 0.9, "route_handler": 0.7, "route_fetch": 0.9, "route_literal": 0.6, "route_prefix": 0.3,
	"table_query": 0.95, "table_partial_query": 0.8, "table_many_schemas": 0.5,
	"test_call": 0.9, "test_import": 0.7, "test_path": 0.5,
	"path_command": 0.9, "path_literal": 0.6, "path_text": 0.6, "path_comment": 0.5,
}

var (
	extensions   = []string{".mjs", ".js", ".cjs", ".ts", ".tsx", ".jsx", ".mts", ".cts", ".json"}
	typeScriptOf = map[string][]string{".js": {".ts", ".tsx"}, ".mjs": {".mts"}, ".cjs": {".cts"}, ".jsx": {".tsx"}}
)

// normal joins and cleans a path as Node does: a "/" at the end stays.
func normal(dir, rel string) string {
	p := path.Clean(dir + "/" + rel)
	if strings.HasSuffix(rel, "/") {
		p += "/"
	}
	return p
}

// target is where an import leads: a path of the repository, a package outside of it, or a reason.
type target struct {
	path     string
	external bool
	reason   string
	probed   bool
	dir      string // a Python package without a file
}

func (l *linker) resolveSpecifier(from string, spec *string) target {
	if spec == nil {
		return target{reason: "computed-specifier"}
	}
	s := *spec
	if s != "." && s != ".." && !strings.HasPrefix(s, "./") && !strings.HasPrefix(s, "../") {
		if s != "" && (isWordByte(s[0]) || s[0] == '@') {
			return target{external: true}
		}
		return target{reason: "unsupported-specifier"}
	}
	base := normal(path.Dir(from), withoutQuery(s))
	if base == ".." || strings.HasPrefix(base, "../") {
		return target{reason: "outside-repository"}
	}
	list := []string{base}
	ext := path.Ext(strings.TrimSuffix(base, "/"))
	if ext == path.Base(base) {
		ext = "" // ".js" is a name without an extension
	}
	for _, e := range typeScriptOf[ext] {
		list = append(list, base[:len(base)-len(ext)]+e)
	}
	for _, e := range extensions {
		list = append(list, base+e)
	}
	for _, e := range extensions {
		list = append(list, base+"/index"+e)
	}
	for _, p := range list {
		if l.facts[p] != nil {
			return target{path: p, probed: p != base}
		}
	}
	for _, p := range list {
		if why, ok := l.excluded[p]; ok {
			return target{reason: "excluded-" + why}
		}
	}
	return target{reason: "not-found"}
}

// withoutQuery drops "?query" or "#part" when it runs to the end on one line.
func withoutQuery(s string) string {
	from := strings.LastIndexAny(s, "\n\r\u2028\u2029") + 1
	if i := strings.IndexAny(s[from:], "?#"); i >= 0 {
		return s[:from+i]
	}
	return s
}

// resolveMention finds a path written in text, relative to the repository root or to the file that mentions it. It is "" when there is none.
func (l *linker) resolveMention(from, value string) string {
	if clean := strings.TrimPrefix(value, "./"); !strings.HasPrefix(value, "../") && l.facts[clean] != nil {
		return clean
	}
	if rel := normal(path.Dir(from), value); l.facts[rel] != nil {
		return rel
	}
	return ""
}

// missing is the reason why a named file is not there.
func (l *linker) missing(from, value string) string {
	for _, p := range []string{strings.TrimPrefix(value, "./"), normal(path.Dir(from), value)} {
		if why, ok := l.excluded[p]; ok {
			return "excluded-" + why
		}
	}
	return "no-such-file"
}

// Graph is the joined part of an index.
type Graph struct {
	Edges      []Edge
	Unresolved []Gap
	Routes     []Route
	Tables     []Table
	OnValues   map[string]Counts // for each file the calls that turned out to be on a value, by the name of the member
	GoPaths    map[string]string
}

// definition is what a name refers to: a symbol, a whole file, or a reason. outside marks a package.
type definition struct {
	path    string
	symbol  *string
	basis   string
	reason  string
	outside bool
}

type importBinding struct {
	definition
	module    string // the file that the import names
	namespace bool
}

// linker joins facts. It works in one goroutine, because the first edge at a place decides which span is kept.
type linker struct {
	facts    FactsByPath
	excluded map[string]string
	paths    []string

	edges    []Edge
	edgeKeys []string
	edgeAt   map[string]int
	gaps     []Gap
	gapKeys  []string
	gapAt    map[string]int
	err      error
	onValues map[string]Counts

	targets  map[string][]target
	symbols  map[string]map[string]int      // definitions of a name in a file
	exports  map[string]map[string]int      // position of the first export with a name
	local    map[string]map[string]*Binding // what an import binds, for exports
	importAt map[string]map[string]int
	bindings map[string]map[string]importBinding
	namesAt  map[string]map[string][][2]int // every import and binding of a name in a Python file
	resolved map[[2]string]definition
	buf      []byte
	python   pythonModules
	rust     rustModules
	goLang   goPackages
}

// Link joins the facts of files into one graph. It depends on the facts and the path list only. What cannot be resolved
// is kept with a reason. excluded maps a path to its reason and can be nil. Files with Unreadable facts are left out.
func Link(facts FactsByPath, excluded map[string]string) (*Graph, error) {
	l := &linker{facts: FactsByPath{}, excluded: excluded, onValues: map[string]Counts{}, edgeAt: map[string]int{}, gapAt: map[string]int{}, targets: map[string][]target{},
		symbols: map[string]map[string]int{}, exports: map[string]map[string]int{}, local: map[string]map[string]*Binding{}, importAt: map[string]map[string]int{},
		bindings: map[string]map[string]importBinding{}, namesAt: map[string]map[string][][2]int{}, resolved: map[[2]string]definition{}}
	for p, f := range facts {
		if f != nil && f.Unreadable == "" {
			l.facts[p] = f
		}
	}
	l.paths = sortedKeys(l.facts)
	l.pythonTree()
	for _, p := range l.paths {
		l.prepare(p)
	}
	l.rustTree()
	l.goTree()
	for _, p := range l.paths {
		l.bind(p)
	}
	l.linkCalls()
	l.linkUses()
	tables := l.linkTables()
	routes, routeKeys := l.linkRoutes()
	l.linkMentions()
	l.linkTests()
	if l.err != nil {
		return nil, wire.Fail(wire.Internal, "index_not_canonical")
	}
	return &Graph{Edges: ordered(l.edgeKeys, l.edges), Unresolved: ordered(l.gapKeys, l.gaps), Routes: ordered(routeKeys, routes), Tables: tables, OnValues: l.onValues, GoPaths: l.goLang.paths}, nil
}

// ordered sorts values by their keys. Without a character above U+FFFF the order of bytes is the order of UTF-16 units, and it is faster.
func ordered[T any](keys []string, values []T) []T {
	order, compare := make([]int, len(keys)), strings.Compare
	for i := range order {
		order[i] = i
		if strings.ContainsFunc(keys[i], func(r rune) bool { return r > 0xffff }) {
			compare = wire.Compare
		}
	}
	slices.SortStableFunc(order, func(a, b int) int { return compare(keys[a], keys[b]) })
	out := make([]T, len(order))
	for i, k := range order {
		out[i] = values[k]
	}
	return out
}

// json appends names and values to the key of an edge or a gap. The key is the canonical JSON without count and span.
func (l *linker) json(name string, text *string) {
	var err error
	l.buf = append(l.buf, name...)
	if l.buf, err = appendOptional(l.buf, text); err != nil {
		l.err = err
	}
}

func (l *linker) node(name string, n Node) {
	var err error
	l.buf = append(l.buf, name...)
	if l.buf, err = n.append(l.buf); err != nil {
		l.err = err
	}
}

func (l *linker) edge(e Edge) {
	e.Confidence, e.Count = Confidence[e.Basis], 1
	if e.Source == "" {
		e.Source = e.From.Path
	}
	l.buf = l.buf[:0]
	l.json(`{"basis":`, &e.Basis)
	l.buf = append(l.buf, `,"confidence":`...)
	l.buf = strconv.AppendFloat(l.buf, e.Confidence, 'f', -1, 64)
	l.node(`,"from":`, e.From)
	l.json(`,"source":`, &e.Source)
	l.node(`,"to":`, e.To)
	l.json(`,"type":`, &e.Type)
	if i, ok := l.edgeAt[string(l.buf)]; ok {
		merge(&l.edges[i].Count, &l.edges[i].Span, e.Span)
		return
	}
	key := string(l.buf)
	l.edgeAt[key] = len(l.edges)
	l.edges, l.edgeKeys = append(l.edges, e), append(l.edgeKeys, key)
}

func (l *linker) gap(kind string, from Node, to *string, reason string, span Span) {
	l.buf = l.buf[:0]
	l.node(`{"from":`, from)
	l.json(`,"reason":`, &reason)
	l.json(`,"target":`, to)
	l.json(`,"type":`, &kind)
	if i, ok := l.gapAt[string(l.buf)]; ok {
		merge(&l.gaps[i].Count, &l.gaps[i].Span, span)
		return
	}
	key := string(l.buf)
	l.gapAt[key] = len(l.gaps)
	l.gaps, l.gapKeys = append(l.gaps, Gap{Type: kind, From: from, Target: to, Reason: reason, Span: span, Count: 1}), append(l.gapKeys, key)
}

func merge(count *int, span *Span, s Span) {
	*count++
	if s.Start < span.Start {
		*span = s
	}
}

func file(p string) Node { return Node{Path: p} }

func symbolIn(p string, s *string) Node { return Node{Path: p, Symbol: s} }

// prepare resolves the imports of a file and makes its names easy to find.
func (l *linker) prepare(p string) {
	f := l.facts[p]
	if f.Language == "rust" {
		l.prepareRust(p)
		return
	}
	targets := make([]target, len(f.Imports))
	resolve := l.resolveSpecifier
	if f.Language == "python" {
		resolve = l.resolvePython
	}
	bound, at := map[string]*Binding{}, map[string]int{}
	for i := range f.Imports {
		x := &f.Imports[i]
		targets[i] = resolve(p, x.Specifier)
		if targets[i].reason != "" {
			l.gap("imports", file(p), x.Specifier, targets[i].reason, x.Span)
		}
		for k := range x.Bindings {
			b := &x.Bindings[k]
			if _, seen := bound[b.Local]; !seen {
				bound[b.Local], at[b.Local] = b, i
			}
			if f.Language == "python" && b.Local != "*" {
				if l.namesAt[p] == nil {
					l.namesAt[p] = map[string][][2]int{}
				}
				l.namesAt[p][b.Local] = append(l.namesAt[p][b.Local], [2]int{i, k})
			}
		}
	}
	names, exports := map[string]int{}, map[string]int{}
	for _, s := range f.Symbols {
		if s.Kind != "overload" && s.Kind != "accessor" { // more words about one definition
			names[s.Name]++
		}
	}
	for i, x := range f.Exports {
		if _, seen := exports[x.Name]; !seen {
			exports[x.Name] = i
		}
	}
	l.targets[p], l.local[p], l.importAt[p], l.symbols[p], l.exports[p] = targets, bound, at, names, exports
}

// export follows a name through re-exports. Two different star targets are ambiguous.
func (l *linker) export(p, name string) definition {
	key := [2]string{p, name}
	d, ok := l.resolved[key]
	if !ok {
		d = l.follow(p, name, map[[2]string]bool{})
		l.resolved[key] = d
	}
	return d
}

func (l *linker) follow(p, name string, seen map[[2]string]bool) definition {
	if key := [2]string{p, name}; seen[key] {
		return definition{reason: "export-cycle"}
	} else {
		seen[key] = true
	}
	f := l.facts[p]
	if f.Language == "python" {
		return l.followPython(p, name, seen)
	}
	through := func(i int, imported string) definition {
		t := l.targets[p][i]
		switch {
		case t.external:
			return definition{reason: "external"}
		case t.path == "":
			return definition{reason: t.reason}
		case imported == "*":
			return definition{path: t.path}
		}
		return l.follow(t.path, imported, seen)
	}
	if i, ok := l.exports[p][name]; ok {
		x := &f.Exports[i]
		if x.From != nil {
			return through(*x.From, Text(x.Imported))
		}
		if Text(x.Local) == "" {
			return definition{path: p}
		}
		if b := l.local[p][*x.Local]; b != nil {
			return through(l.importAt[p][*x.Local], b.Imported)
		}
		switch l.symbols[p][*x.Local] {
		case 0:
			return definition{path: p}
		case 1:
			return definition{path: p, symbol: x.Local}
		}
		return definition{reason: "duplicate-symbol"}
	}
	if name == "default" {
		if f.Module == "cjs" || f.Module == "" {
			return definition{path: p}
		}
	} else if _, stars := l.exports[p]["*"]; stars {
		var hits []definition
		for i := range f.Exports {
			if x := &f.Exports[i]; x.Name == "*" && x.From != nil {
				d := through(*x.From, name)
				if d.path != "" && !slices.ContainsFunc(hits, func(h definition) bool { return sameDefinition(h, d) }) {
					hits = append(hits, d)
				}
			}
		}
		if len(hits) == 1 {
			return hits[0]
		} else if len(hits) > 1 {
			return definition{reason: "ambiguous-export"}
		}
	}
	if f.Module == "script" {
		return definition{reason: "not-a-module"}
	}
	return definition{reason: "no-such-export"}
}

func sameDefinition(a, b definition) bool {
	return a.path == b.path && (a.symbol == nil) == (b.symbol == nil) && Text(a.symbol) == Text(b.symbol)
}

func (l *linker) bind(p string) {
	switch l.facts[p].Language {
	case "python":
		l.bindPython(p)
		return
	case "rust":
		l.bindRust(p)
		return
	case "go":
		l.bindGo(p)
		return
	}
	names := map[string]importBinding{}
	l.bindings[p] = names
	for i := range l.facts[p].Imports {
		x, t := &l.facts[p].Imports[i], l.targets[p][i]
		if t.path == "" {
			for _, b := range x.Bindings {
				names[b.Local] = importBinding{definition: definition{outside: true}}
			}
			continue
		}
		basis := "import_static"
		if t.probed {
			basis = "import_probed"
		} else if x.Kind == "dynamic" {
			basis = "import_dynamic"
		}
		l.edge(Edge{Type: "imports", From: file(p), To: file(t.path), Basis: basis, Span: x.Span})
		for _, b := range x.Bindings {
			d := definition{path: t.path}
			if b.Imported != "*" {
				d = l.export(t.path, b.Imported)
			}
			if d.symbol != nil && *d.symbol != "" {
				l.edge(Edge{Type: "imports", From: file(p), To: symbolIn(d.path, d.symbol), Basis: basis, Span: x.Span})
			} else if d.path == "" && d.reason != "external" {
				to := t.path + "#" + b.Imported
				l.gap("imports", file(p), &to, d.reason, x.Span)
			}
			names[b.Local] = importBinding{d, t.path, b.Imported == "*"}
		}
	}
}

// lookup finds the definition that a name refers to in a file.
func (l *linker) lookup(p string, callee []string) definition {
	head, prop := callee[0], ""
	if len(callee) > 1 {
		prop = callee[1]
	}
	name := head
	if prop != "" {
		name = head + "." + prop
	}
	if b, ok := l.bindings[p][head]; ok {
		switch {
		case b.outside:
			return definition{outside: true}
		case prop == "" || b.namespace:
			d, basis := b.definition, "call_import"
			if prop != "" {
				d, basis = l.export(b.module, prop), "call_member"
			}
			if Text(d.symbol) != "" {
				d.basis = basis
				return d
			}
			return definition{reason: cmp.Or(d.reason, "export-is-not-a-symbol")}
		case b.path != "" && b.symbol != nil && l.symbols[b.path][*b.symbol+"."+prop] > 0:
			member := *b.symbol + "." + prop
			return definition{path: b.path, symbol: &member, basis: "call_member"}
		}
		return definition{reason: "member-of-value"}
	}
	switch n := l.symbols[p][name]; {
	case n > 1:
		return definition{reason: "duplicate-symbol"}
	case n == 1 && prop == "":
		return definition{path: p, symbol: &name, basis: "call_local"}
	case n == 1:
		return definition{path: p, symbol: &name, basis: "call_member"}
	case prop != "":
		return definition{reason: "member-of-value"}
	}
	return definition{reason: "undeclared-name"}
}

func (l *linker) linkCalls() {
	for _, p := range l.paths {
		for i := range l.facts[p].Calls {
			c := &l.facts[p].Calls[i]
			var d definition
			switch l.facts[p].Language {
			case "python":
				d = l.lookupPython(p, c.Callee)
			case "rust":
				d = l.lookupRust(p, c)
			case "go":
				d = l.lookupGo(p, c)
			default:
				d = l.lookup(p, c.Callee)
			}
			if d.path != "" {
				l.edge(Edge{Type: "calls", From: symbolIn(p, c.From), To: symbolIn(d.path, d.symbol), Basis: d.basis, Span: c.Span})
			} else if d.reason == "member-of-value" {
				if l.onValues[p] == nil {
					l.onValues[p] = Counts{}
				}
				l.onValues[p][lastName(c.Callee[len(c.Callee)-1])] += c.Count
			} else if d.reason != "" {
				name := strings.Join(c.Callee, ".")
				var target *string
				if name != "" {
					target = &name
				}
				l.gap("calls", symbolIn(p, c.From), target, d.reason, c.Span)
			}
		}
	}
}

// linkUses joins names that are read or passed instead of called. Only names of the same file count: an imported name already has its import edge.
func (l *linker) linkUses() {
	for _, p := range l.paths {
		for i := range l.facts[p].Uses {
			u := &l.facts[p].Uses[i]
			if l.facts[p].Go != nil {
				l.linkGoUse(p, u)
				continue
			}
			if n := l.symbols[p][u.Name]; n == 1 {
				l.edge(Edge{Type: "uses", From: symbolIn(p, u.From), To: symbolIn(p, &u.Name), Basis: "use_local", Span: u.Span})
			} else if n > 1 {
				l.gap("uses", symbolIn(p, u.From), &u.Name, "duplicate-symbol", u.Span)
			}
		}
	}
}

// linkTables reads the migrations. A migration directory is one schema. Fixtures never define product tables.
func (l *linker) linkTables() []Table {
	var tables []*Table
	at := map[string]int{}
	put := func(key string, t *Table) {
		if i, ok := at[key]; ok {
			tables[i] = t
			return
		}
		at[key] = len(tables)
		tables = append(tables, t)
	}
	for _, p := range l.paths {
		if l.facts[p].Role != "migration" {
			continue
		}
		dir := path.Dir(p)
		for _, c := range l.facts[p].Schema {
			if c.Op == "unreadable" {
				l.gap("migrates", file(p), nil, "unreadable-statement", c.Span)
				continue
			}
			key := dir + "\x00" + *c.Table
			if _, ok := at[key]; !ok {
				put(key, &Table{Name: *c.Table, Schema: dir})
			}
			t := tables[at[key]]
			migrates := func(name string) {
				l.edge(Edge{Type: "migrates", From: file(p), To: Node{Table: name, Schema: dir}, Basis: "table_query", Span: c.Span})
			}
			switch {
			case c.Op == "create" || c.Op == "create-view":
				t.Live = true
				t.DefinedBy = append(t.DefinedBy, p)
			case c.Op == "drop":
				t.Live = false
			case c.Op == "rename" && Text(c.To) != "":
				next := &Table{Name: *c.To, Schema: dir, Live: t.Live}
				key := dir + "\x00" + *c.To
				if i, ok := at[key]; ok {
					next.DefinedBy = slices.Clone(tables[i].DefinedBy)
				}
				next.DefinedBy = append(append(next.DefinedBy, t.DefinedBy...), p)
				put(key, next)
				t.Live = false
				migrates(*c.To)
			}
			migrates(*c.Table)
		}
	}
	byName := map[string][]*Table{}
	for _, t := range tables {
		if len(t.DefinedBy) > 0 {
			byName[t.Name] = append(byName[t.Name], t)
		}
	}
	for _, p := range l.paths {
		for i := range l.facts[p].Queries {
			l.linkQuery(p, &l.facts[p].Queries[i], byName)
		}
	}
	keys, out := make([]string, len(tables)), make([]Table, len(tables))
	for key, i := range at {
		keys[i], out[i] = key, *tables[i]
		once := []string{}
		for _, p := range out[i].DefinedBy {
			if !slices.Contains(once, p) {
				once = append(once, p)
			}
		}
		out[i].DefinedBy = once
	}
	return ordered(keys, out)
}

func (l *linker) linkQuery(p string, q *Query, byName map[string][]*Table) {
	from := symbolIn(p, q.From)
	if q.ComputedTable {
		l.gap("reads-table", from, nil, "computed-table", q.Span)
	}
	for i := range q.Tables {
		use := &q.Tables[i]
		kind := "reads-table"
		if use.Mode == "write" {
			kind = "writes-table"
		}
		all := byName[use.Table]
		live := slices.DeleteFunc(slices.Clone(all), func(t *Table) bool { return !t.Live })
		basis := "table_query"
		switch {
		case len(all) == 0:
			l.gap(kind, from, &use.Table, "table-undefined", q.Span)
		case len(live) == 0:
			l.gap(kind, from, &use.Table, "table-dropped", q.Span)
		case len(live) > 1:
			basis = "table_many_schemas"
		case q.Partial:
			basis = "table_partial_query"
		}
		for _, t := range live {
			l.edge(Edge{Type: kind, From: from, To: Node{Table: use.Table, Schema: t.Schema}, Basis: basis, Span: q.Span})
		}
	}
}

func segments(p string) []string { return strings.Split(strings.TrimRight(p, "/"), "/") }

type routeInfo struct {
	route    *Route
	segments []string
	length   int
	handled  bool
}

func (r *routeInfo) matches(ref string, parts []string) bool {
	if r.route.Match == "prefix" {
		return strings.HasPrefix(ref+"/", r.route.Path)
	}
	if len(parts) != len(r.segments) {
		return false
	}
	for i, s := range r.segments {
		if s != parts[i] && s != "{}" && parts[i] != "{}" {
			return false
		}
	}
	return true
}

func (l *linker) linkRoutes() ([]Route, []string) {
	var all []*routeInfo
	var keys []string
	at := map[string]*routeInfo{}
	for _, p := range l.paths {
		if l.facts[p].Role != "source" {
			continue
		}
		for i := range l.facts[p].Routes {
			f := &l.facts[p].Routes[i]
			route := &Route{Match: f.Match, Method: f.Method, Path: f.Path}
			b, err := Node{Route: route}.append(nil)
			if err != nil {
				l.err = err
			}
			key := string(b)
			r := at[key]
			if r == nil {
				r = &routeInfo{route: route, segments: segments(route.Path), length: units(route.Path)}
				at[key], all, keys = r, append(all, r), append(keys, key)
			}
			basis, handler := "route_condition", "route_handler"
			if f.Basis == "table" {
				basis, handler = "route_table", "route_table"
			}
			l.edge(Edge{Type: "implements-route", From: symbolIn(p, f.From), To: Node{Route: r.route}, Basis: basis, Span: f.Span})
			for k := range f.Handlers {
				r.handled = true
				if d := l.lookup(p, f.Handlers[k:k+1]); d.path != "" {
					l.edge(Edge{Type: "implements-route", From: symbolIn(d.path, d.symbol), To: Node{Route: r.route}, Basis: handler, Span: f.Span, Source: p})
				} else if d.reason != "" {
					l.gap("implements-route", symbolIn(p, f.From), &f.Handlers[k], d.reason, f.Span)
				}
			}
		}
	}
	for _, p := range l.paths {
		for i := range l.facts[p].RouteRefs {
			l.linkRouteRef(p, &l.facts[p].RouteRefs[i], all)
		}
	}
	routes := make([]Route, len(all))
	for i, r := range all {
		routes[i] = *r.route
	}
	return routes, keys
}

func (l *linker) linkRouteRef(p string, ref *RouteRef, all []*routeInfo) {
	from, parts := symbolIn(p, ref.From), segments(ref.Path)
	basis := "route_literal"
	if ref.InFetch {
		basis = "route_fetch"
	}
	edge := func(r *routeInfo, basis string) {
		l.edge(Edge{Type: "references-route", From: from, To: Node{Route: r.route}, Basis: basis, Span: ref.Span})
	}
	var strict, exact, prefix []*routeInfo
	longest := 0
	for _, r := range all {
		switch {
		case !r.matches(ref.Path, parts):
		case r.route.Match != "prefix":
			strict = append(strict, r)
			if r.route.Path == ref.Path {
				exact = append(exact, r)
			}
		default:
			if r.length > longest {
				longest, prefix = r.length, nil
			}
			if r.length == longest {
				prefix = append(prefix, r)
			}
		}
	}
	if len(strict) > 0 {
		if len(exact) > 0 {
			strict = exact
		}
		for _, r := range strict {
			edge(r, basis)
		}
		return
	}
	// Only a prefix matches. It is a real target when it has a handler and nothing more specific is declared under it.
	served := false
	for _, r := range prefix {
		if r.handled && !slices.ContainsFunc(all, func(o *routeInfo) bool {
			return o.route.Path != r.route.Path && strings.HasPrefix(o.route.Path, r.route.Path)
		}) {
			served = true
			edge(r, basis)
		} else {
			edge(r, "route_prefix")
		}
	}
	if served {
		return
	}
	reason := "no-such-route"
	if len(all) == 0 {
		reason = "no-routes-indexed"
	} else if len(prefix) > 0 {
		reason = "only-a-broad-prefix"
	}
	l.gap("references-route", from, &ref.Path, reason, ref.Span)
}

// linkMentions joins paths in text, workflow commands and npm scripts.
func (l *linker) linkMentions() {
	scripts := map[string]*Script{}
	if f := l.facts["package.json"]; f != nil {
		for i := range f.Scripts {
			scripts[f.Scripts[i].Name] = &f.Scripts[i]
		}
	}
	for _, p := range l.paths {
		f := l.facts[p]
		for i := range f.Paths {
			m := &f.Paths[i]
			to, kind := l.resolveMention(p, m.Value), "cites"
			if m.Basis == "command" {
				kind = "runs"
			}
			// A command or a decision record that names a missing file is broken. Other prose, comments and strings name many things that are not files.
			if to == "" && (kind == "runs" || f.Role == "decision") {
				l.gap(kind, file(p), &m.Value, l.missing(p, m.Value), m.Span)
			} else if to != "" && to != p {
				l.edge(Edge{Type: kind, From: file(p), To: file(to), Basis: "path_" + m.Basis, Span: m.Span})
			}
		}
		for _, r := range f.NpmRuns {
			s := scripts[r.Script]
			if s == nil {
				name := "npm run " + r.Script
				l.gap("runs", file(p), &name, "no-such-script", r.Span)
				continue
			}
			for i := range s.Paths {
				if to := l.resolveMention("package.json", s.Paths[i]); to != "" {
					l.edge(Edge{Type: "runs", From: file(p), To: file(to), Basis: "path_command", Span: r.Span})
				} else {
					l.gap("runs", file(p), &s.Paths[i], l.missing("package.json", s.Paths[i]), r.Span)
				}
			}
		}
	}
}

// linkTests derives "tested-by" from the edges of test files, reversed.
func (l *linker) linkTests() {
	for _, e := range slices.Clone(l.edges) {
		if f := l.facts[e.From.Path]; f != nil && f.Role != "test" && l.inlineTest(&e) {
			// A Rust test can stand in the file that it tests, so here the test itself is named.
			l.edge(Edge{Type: "tested-by", From: e.To, To: e.From, Basis: "test_call", Span: e.Span, Source: e.Source})
			continue
		} else if f == nil || f.Role != "test" || e.To.Path == "" {
			continue
		}
		if role := l.facts[e.To.Path].Role; role == "test" || role == "test-support" || role == "fixture" {
			continue
		}
		basis := ""
		switch {
		case e.Type == "calls":
			basis = "test_call"
		case e.Type == "imports":
			basis = "test_import"
		case e.Type == "cites" && e.Basis == "path_literal":
			basis = "test_path"
		default:
			continue
		}
		to := file(e.From.Path)
		if e.Type == "calls" && l.facts[e.From.Path].Go != nil && e.From.Symbol != nil {
			for _, testcase := range l.facts[e.From.Path].Tests {
				if testcase.Title == *e.From.Symbol {
					to = e.From
					break
				}
			}
		}
		l.edge(Edge{Type: "tested-by", From: e.To, To: to, Basis: basis, Span: e.Span, Source: e.Source})
	}
}
