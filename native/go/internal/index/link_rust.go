package index

import (
	"cmp"
	"path"
	"slices"
	"strings"
)

// rustModule is a file or an inline module in it, whose prefix is "tests." for example.
type rustModule struct{ file, prefix string }

// rustName is the import that binds a name in a module.
type rustName struct{ file, name string } // the name has the prefix of its module

type rustGlob struct {
	in rustModule
	at int
}

// rustModules is the module tree of all crates, made from Cargo.toml and the "mod" declarations.
type rustModules struct {
	root     map[string]string            // the crate root of a file
	crowd    map[string]bool              // files that belong to more than one crate
	many     map[string]bool              // files that more than one module declares
	parent   map[string]rustModule        // the module that declares a file
	children map[rustModule]string        // the file of "mod name;", where the prefix ends with the name
	crates   map[string][]string          // library roots by the name of the crate
	kinds    map[string]map[string]string // the kind of each symbol
	inline   map[string][]Symbol          // inline modules of a file
	binds    map[rustName][]int
	globs    map[string][]rustGlob
	failed   map[rustModule]string // why a declared module has no file
}

func (l *linker) prepareRust(p string) {
	f, names, kinds := l.facts[p], map[string]int{}, map[string]string{}
	for _, s := range f.Symbols {
		names[s.Name]++
		kinds[s.Name] = s.Kind
	}
	l.symbols[p] = names
	if l.rust.kinds == nil {
		l.rust = rustModules{root: map[string]string{}, many: map[string]bool{}, crowd: map[string]bool{}, parent: map[string]rustModule{}, children: map[rustModule]string{}, crates: map[string][]string{},
			kinds: map[string]map[string]string{}, inline: map[string][]Symbol{}, binds: map[rustName][]int{}, globs: map[string][]rustGlob{}, failed: map[rustModule]string{}}
	}
	l.rust.kinds[p] = kinds
	for _, s := range f.Symbols {
		if s.Kind == "module" {
			l.rust.inline[p] = append(l.rust.inline[p], s)
		}
	}
	for i := range f.Imports {
		x := &f.Imports[i]
		m := l.moduleAt(p, x.Span)
		b := x.Bindings[0]
		switch {
		case x.Kind == "mod" || x.Kind == "path":
		case b.Imported == "*":
			l.rust.globs[p] = append(l.rust.globs[p], rustGlob{m, i})
		case b.Local != "" && b.Local != "_":
			local := b.Local
			if !strings.Contains(local, inFunctions) {
				local = m.prefix + local
			}
			key := rustName{p, local}
			l.rust.binds[key] = append(l.rust.binds[key], i)
		}
	}
}

// moduleAt is the module around a place in a file.
func (l *linker) moduleAt(p string, at Span) rustModule {
	m := rustModule{file: p}
	for _, s := range l.rust.inline[p] {
		if s.Span.Start <= at.Start && at.End <= s.Span.End && len(s.Name) >= len(m.prefix) {
			m.prefix = s.Name + "."
		}
	}
	return m
}

func (l *linker) isRust(p string) bool { return l.facts[p] != nil && l.facts[p].Language == "rust" }

// rustTree follows the "mod" declarations from the root of every crate. What no root reaches belongs to no crate.
func (l *linker) rustTree() {
	if l.rust.kinds == nil {
		return
	}
	var roots []string
	root := func(p string) bool {
		if !l.isRust(p) {
			return false
		}
		if !slices.Contains(roots, p) {
			roots = append(roots, p)
		}
		return true
	}
	var packages []string
	for _, p := range l.paths {
		if c := l.facts[p].Crate; c != nil {
			dir := path.Dir(p)
			packages = append(packages, dir)
			if lib := join(dir, path.Clean(c.Library)); root(lib) {
				l.rust.crates[c.Name] = append(l.rust.crates[c.Name], lib)
			}
			for _, r := range c.Roots {
				root(join(dir, path.Clean(r)))
			}
		}
	}
	for _, p := range l.paths {
		if !l.isRust(p) {
			continue
		}
		for _, dir := range packages {
			rel, inside := strings.CutPrefix(p, dir+"/")
			if dir == "." {
				rel, inside = p, true
			}
			if !inside {
				continue
			}
			parts := strings.Split(rel, "/")
			target := parts[0] == "tests" || parts[0] == "examples" || parts[0] == "benches"
			if parts[0] == "src" && len(parts) > 2 && parts[1] == "bin" {
				target, parts = true, parts[1:]
			}
			if rel == "src/main.rs" || rel == "build.rs" || target && (len(parts) == 2 || len(parts) == 3 && parts[2] == "main.rs") {
				root(p)
			}
		}
	}
	for _, r := range roots {
		l.rust.root[r] = r
	}
	for queue := slices.Clone(roots); len(queue) > 0; queue = queue[1:] {
		p := queue[0]
		for i := range l.facts[p].Imports {
			x := &l.facts[p].Imports[i]
			if x.Kind != "mod" {
				continue
			}
			m, name := l.moduleAt(p, x.Span), x.Bindings[0].Local
			child := rustModule{p, m.prefix + name + "."}
			file, why := l.moduleFile(p, m.prefix, *x.Specifier)
			if file == "" {
				l.rust.failed[child] = why
				continue
			}
			l.rust.children[child] = file
			if old, seen := l.rust.root[file]; seen {
				l.rust.many[file] = l.rust.many[file] || l.rust.parent[file] != m
				l.rust.crowd[file] = l.rust.crowd[file] || old != l.rust.root[p]
				continue
			}
			l.rust.root[file], l.rust.parent[file] = l.rust.root[p], m
			queue = append(queue, file)
		}
	}
	// What stands below a file of two crates belongs to both as well.
	for changed := true; changed; {
		changed = false
		for _, p := range l.paths {
			if up, ok := l.rust.parent[p]; ok && !l.rust.crowd[p] && l.rust.crowd[up.file] {
				l.rust.crowd[p], changed = true, true
			}
		}
	}
}

// moduleFile is the file of "mod name;" in a file, by the rules of the compiler. spec starts with "./" when an attribute names the file.
func (l *linker) moduleFile(p, prefix, spec string) (file, why string) {
	dir := path.Dir(p)
	if named, ok := strings.CutPrefix(spec, "./"); ok && prefix == "" {
		named = path.Join(dir, named)
		if l.isRust(named) {
			return named, ""
		}
		return "", l.missingModule(named)
	} else if ok {
		return "", "unsupported-specifier"
	}
	if path.Base(p) != "mod.rs" && l.rust.root[p] != p {
		dir = strings.TrimSuffix(p, ".rs")
	}
	dir = path.Join(dir, strings.ReplaceAll(strings.TrimSuffix(prefix, "."), ".", "/"))
	flat, nested := path.Join(dir, spec+".rs"), path.Join(dir, spec, "mod.rs")
	switch {
	case l.isRust(flat) && l.isRust(nested):
		return "", "ambiguous-import"
	case l.isRust(flat):
		return flat, ""
	case l.isRust(nested):
		return nested, ""
	}
	return "", l.missingModule(flat, nested)
}

func (l *linker) missingModule(files ...string) string {
	for _, p := range files {
		if why, ok := l.excluded[p]; ok {
			return "excluded-" + why
		}
	}
	return "not-found"
}

// rustDefinition is where a path leads: a symbol, a module, something outside of the repository, or a reason.
type rustDefinition struct {
	module   *rustModule
	path     string
	symbol   string
	external bool
	reason   string
	imported bool // through a use declaration
}

func (d rustDefinition) same(o rustDefinition) bool {
	if d.module != nil && o.module != nil {
		return *d.module == *o.module
	}
	return d.module == nil && o.module == nil && d.path == o.path && d.symbol == o.symbol && d.external == o.external
}

func (d rustDefinition) found() bool { return d.module != nil || d.path != "" || d.external }

type rustVisit struct {
	m    rustModule
	name string
	want rustWant
}

// rustWant is the kind of thing that a name has to stand for at its place. A module, a type and a function can share a name.
type rustWant uint8

const (
	anyItem  rustWant = iota
	callable          // the name that is called
	macro             // the name before "!"
	space             // a name before "::"
)

// notCallable are the kinds that no call can mean, and notSpace those that nothing can follow.
var notCallable, notSpace = []string{"trait", "enum", "type", "union"}, []string{"function", "const", "static", "macro", "method"}

// rustPath follows a path from a module. want is for its last name.
func (l *linker) rustPath(m rustModule, p string, want rustWant, seen map[rustVisit]bool) rustDefinition {
	parts := strings.Split(p, "::")
	at := rustDefinition{module: &m}
	i := 0
	for ; i < len(parts) && (parts[i] == "crate" || parts[i] == "self" || parts[i] == "super"); i++ {
		switch parts[i] {
		case "crate":
			root := l.rust.root[at.module.file]
			if root == "" {
				return rustDefinition{reason: "module-in-no-crate"}
			} else if l.rust.crowd[at.module.file] {
				return rustDefinition{reason: "module-in-many-places"}
			}
			at.module = &rustModule{file: root}
		case "super":
			up, why := l.rustParent(*at.module)
			if why != "" {
				return rustDefinition{reason: why}
			}
			at.module = &up
		}
	}
	for first := i; i < len(parts); i++ {
		if at.module == nil {
			return l.rustMember(at, parts[i:])
		}
		imported := at.imported
		here := want
		if i < len(parts)-1 {
			here = space
		}
		next := l.rustItem(*at.module, parts[i], here, seen)
		if !next.found() && next.reason == "" {
			next = rustDefinition{reason: "no-such-export"}
			if i == first && first == 0 {
				next = l.rustCrate(parts[i])
			}
		}
		if !next.found() || next.external {
			return next
		}
		at = next
		at.imported = at.imported || imported
	}
	return at
}

func (l *linker) rustParent(m rustModule) (rustModule, string) {
	if m.prefix != "" {
		outer := strings.TrimSuffix(m.prefix, ".")
		return rustModule{m.file, outer[:strings.LastIndex(outer, ".")+1]}, ""
	}
	switch up, ok := l.rust.parent[m.file]; {
	case l.rust.many[m.file]:
		return m, "module-in-many-places"
	case ok:
		return up, ""
	case l.rust.root[m.file] == "":
		return m, "module-in-no-crate"
	}
	return m, "outside-repository"
}

// rustCrate is the library of this repository with a name. Any other first name is a crate from outside, or a name of the prelude.
func (l *linker) rustCrate(name string) rustDefinition {
	switch list := l.rust.crates[name]; len(list) {
	case 0:
		return rustDefinition{external: true}
	case 1:
		return rustDefinition{module: &rustModule{file: list[0]}, imported: true}
	}
	return rustDefinition{reason: "ambiguous-import"}
}

// rustMember is the rest of a path behind a type.
func (l *linker) rustMember(t rustDefinition, rest []string) rustDefinition {
	kind := l.rust.kinds[t.path][t.symbol]
	switch n := l.symbols[t.path][t.symbol+"."+rest[0]]; {
	case len(rest) > 1:
		return rustDefinition{reason: "member-of-value"}
	case n == 1:
		t.symbol += "." + rest[0]
		return t
	case n > 1:
		return rustDefinition{reason: "duplicate-symbol"}
	case kind == "enum" && rest[0] != "" && rest[0][0] >= 'A' && rest[0][0] <= 'Z':
		return t // a variant belongs to its enum
	}
	return rustDefinition{reason: "no-such-member"} // a derived one, one of a trait, or one behind an alias
}

// rustItem finds a name in a module: what it defines, what it imports, and then what its glob imports bring.
func (l *linker) rustItem(m rustModule, name string, want rustWant, seen map[rustVisit]bool) rustDefinition {
	key := rustVisit{m, name, want}
	if seen[key] {
		return rustDefinition{reason: "export-cycle"}
	}
	seen[key] = true
	defer delete(seen, key)
	var hits []rustDefinition
	why := ""
	fits := func(d rustDefinition) bool {
		switch kind := l.rust.kinds[d.path][d.symbol]; want {
		case callable:
			return d.module == nil && !slices.Contains(notCallable, kind) && kind != "macro"
		case macro:
			return d.external || kind == "macro"
		case space:
			return !slices.Contains(notSpace, kind)
		}
		return true
	}
	add := func(d rustDefinition) {
		if d.found() {
			if (want == space || want == macro) && !fits(d) {
				return
			}
			if !slices.ContainsFunc(hits, d.same) {
				hits = append(hits, d)
			}
		} else if d.reason != "" {
			why = d.reason
		}
	}
	full := m.prefix + name
	if inside := strings.Contains(name, inFunctions); inside {
		full = name
	}
	child := rustModule{m.file, full + "."}
	if f, ok := l.rust.children[child]; ok {
		add(rustDefinition{module: &rustModule{file: f}})
	} else if reason, ok := l.rust.failed[child]; ok {
		why = reason
	}
	if n := l.symbols[m.file][full+"!"]; n == 1 && (want == macro || want == anyItem) {
		add(rustDefinition{path: m.file, symbol: full + "!"})
	}
	switch n := l.symbols[m.file][full]; {
	case want == macro:
	case n == 1 && l.rust.kinds[m.file][full] == "module":
		add(rustDefinition{module: &child})
	case n == 1:
		add(rustDefinition{path: m.file, symbol: full})
	case n > 1:
		return rustDefinition{reason: "duplicate-symbol"}
	}
	for _, i := range l.rust.binds[rustName{m.file, full}] {
		x := &l.facts[m.file].Imports[i]
		in := l.moduleAt(m.file, x.Span)
		d := l.rustPath(in, *x.Specifier, want, seen)
		if !d.found() && want != anyItem && l.rustPath(in, *x.Specifier, anyItem, seen).found() {
			continue // the import brings the name for something else, such as a function
		}
		d.imported = true
		add(d)
	}
	if want == callable && slices.ContainsFunc(hits, func(d rustDefinition) bool { return d.path == m.file && fits(d) && !d.imported }) {
		// The compiler allows no second function of the name, so a crate from outside gave a macro or a type.
		hits = slices.DeleteFunc(hits, func(d rustDefinition) bool { return d.external })
	}
	if len(hits) > 1 {
		if best := slices.DeleteFunc(slices.Clone(hits), func(d rustDefinition) bool { return !fits(d) }); len(best) > 0 {
			hits = best
		}
	}
	if len(hits) == 0 && why == "" && !strings.Contains(name, inFunctions) {
		for _, g := range l.rust.globs[m.file] {
			if g.in != m {
				continue
			}
			x := &l.facts[m.file].Imports[g.at]
			from := l.rustPath(m, *x.Specifier, space, seen)
			if from.module == nil || *from.module == m {
				continue
			}
			d := l.rustItem(*from.module, name, want, seen)
			d.imported = true
			add(d)
		}
	}
	switch len(hits) {
	case 0:
		return rustDefinition{reason: why}
	case 1:
		return hits[0]
	}
	return rustDefinition{reason: "ambiguous-import"}
}

func (l *linker) bindRust(p string) {
	for i := range l.facts[p].Imports {
		x := &l.facts[p].Imports[i]
		m := l.moduleAt(p, x.Span)
		if x.Kind == "mod" {
			child := rustModule{p, m.prefix + x.Bindings[0].Local + "."}
			if f, ok := l.rust.children[child]; ok {
				l.edge(Edge{Type: "imports", From: file(p), To: file(f), Basis: "import_static", Span: x.Span})
			} else {
				l.gap("imports", file(p), x.Specifier, cmp.Or(l.rust.failed[child], "module-in-no-crate"), x.Span)
			}
			continue
		}
		found := []rustDefinition{l.rustPath(m, *x.Specifier, anyItem, map[rustVisit]bool{})}
		if found[0].reason == "ambiguous-import" { // one declaration brings a module and a function of the same name
			a, b := l.rustPath(m, *x.Specifier, callable, map[rustVisit]bool{}), l.rustPath(m, *x.Specifier, space, map[rustVisit]bool{})
			if a.found() && b.found() {
				found = []rustDefinition{a, b}
			}
		}
		basis := "import_static"
		if head, _, _ := strings.Cut(*x.Specifier, "::"); head != "crate" && head != "self" && head != "super" {
			basis = "import_probed"
		}
		for _, d := range found {
			to := d.path
			if d.module != nil {
				to = d.module.file
			}
			switch {
			case d.external || to == p:
			case to == "":
				// The compiler finds more names than this index: derived ones, those of macros, and trait members.
				l.gap("imports", file(p), x.Specifier, cmp.Or(d.reason, "no-such-export"), x.Span)
			default:
				l.edge(Edge{Type: "imports", From: file(p), To: file(to), Basis: basis, Span: x.Span})
				if d.path != "" {
					l.edge(Edge{Type: "imports", From: file(p), To: symbolIn(d.path, &d.symbol), Basis: basis, Span: x.Span})
				} else if d.module.prefix != "" {
					name := strings.TrimSuffix(d.module.prefix, ".")
					l.edge(Edge{Type: "imports", From: file(p), To: symbolIn(to, &name), Basis: basis, Span: x.Span})
				}
			}
		}
	}
}

func (l *linker) lookupRust(p string, c *Call) definition {
	name := c.Callee[0]
	name, isMacro := strings.CutSuffix(name, "!")
	m, want := l.moduleAt(p, c.Span), callable
	if isMacro {
		want = macro
	}
	d := l.rustPath(m, name, want, map[rustVisit]bool{})
	// A macro is also visible in the modules below the one that defines it.
	for up, why := m, ""; isMacro && !strings.Contains(name, "::") && d.path == "" && why == ""; {
		if up, why = l.rustParent(up); why == "" && l.symbols[up.file][up.prefix+name+"!"] == 1 {
			d = rustDefinition{path: up.file, symbol: up.prefix + name + "!"}
		}
	}
	switch {
	case d.external && isMacro:
		return definition{reason: "macro-not-expanded"}
	case d.external && !strings.Contains(name, "::") && !strings.Contains(name, inFunctions) && l.rust.crates[name] == nil && len(l.rust.binds[rustName{p, m.prefix + name}]) == 0:
		return definition{reason: "undeclared-name"}
	case d.external:
		return definition{outside: true}
	case d.module != nil:
		return definition{reason: "export-is-not-a-symbol"}
	case d.path == "" && isMacro:
		return definition{reason: "macro-not-expanded"}
	case d.path == "":
		return definition{reason: cmp.Or(d.reason, "undeclared-name")}
	}
	basis := "call_local"
	if d.imported || d.path != p {
		basis = "call_import"
	}
	if kind := l.rust.kinds[d.path][d.symbol]; kind == "method" || kind == "enum" {
		basis = "call_member"
	}
	return definition{path: d.path, symbol: &d.symbol, basis: basis}
}

// inlineTest tells whether an edge is a call from a test function to code outside of its own module.
func (l *linker) inlineTest(e *Edge) bool {
	if e.Type != "calls" || !l.isRust(e.From.Path) || e.From.Symbol == nil || e.To.Symbol == nil {
		return false
	}
	name := *e.From.Symbol
	if !slices.ContainsFunc(l.facts[e.From.Path].Tests, func(t TestCase) bool { return t.Title == name }) {
		return false
	}
	prefix := name[:strings.LastIndex(name, ".")+1]
	return e.To.Path != e.From.Path || prefix == "" || !strings.HasPrefix(*e.To.Symbol, prefix)
}
