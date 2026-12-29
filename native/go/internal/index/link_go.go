package index

import (
	"go/ast"
	"path"
	"strings"
)

type goPackage struct {
	dir, name string
}

type goDecl struct {
	file   string
	symbol Symbol
}

type goPackages struct {
	files      map[goPackage][]string
	ordinary   map[string]map[string]bool // non-test package clauses in a directory
	byImport   map[string][]goPackage
	paths      map[string]string
	roots      map[string]string // directory -> literal module directive
	incomplete map[string]bool
	decls      map[goPackage]map[string][]goDecl
	bindings   map[string]map[string][]goPackage
	dot        map[string]bool
}

func goTestFile(p string) bool { return strings.HasSuffix(p, "_test.go") }

func (l *linker) goTree() {
	g := goPackages{
		files: map[goPackage][]string{}, ordinary: map[string]map[string]bool{}, byImport: map[string][]goPackage{}, paths: map[string]string{},
		roots: map[string]string{}, incomplete: map[string]bool{}, decls: map[goPackage]map[string][]goDecl{},
		bindings: map[string]map[string][]goPackage{}, dot: map[string]bool{},
	}
	for _, p := range l.paths {
		f, dir := l.facts[p], path.Dir(p)
		if path.Base(p) == "go.mod" {
			// An unreadable or unselected nested manifest is a boundary, even when it supplies no identity.
			g.roots[dir] = string(f.Module)
		}
		if f.Language == "go" && f.Go == nil {
			g.incomplete[dir] = true
		}
	}
	for p, why := range l.excluded {
		if path.Base(p) == "go.mod" {
			g.roots[path.Dir(p)] = ""
		}
		// An excluded file is never opened. A missing buildable file can invalidate uniqueness in its package.
		if strings.HasSuffix(p, ".go") && (why == "oversize" || why == "binary" || why == "not-utf8" || why == "symlink" || why == "generated") {
			g.incomplete[path.Dir(p)] = true
		}
	}
	for _, p := range l.paths {
		f := l.facts[p]
		if f.Go == nil {
			continue
		}
		key := goPackage{path.Dir(p), f.Go.Package}
		g.paths[p] = g.importPath(key.dir)
		if len(g.files[key]) == 0 {
			g.decls[key] = map[string][]goDecl{}
		}
		g.files[key] = append(g.files[key], p)
		if !goTestFile(p) {
			if g.ordinary[key.dir] == nil {
				g.ordinary[key.dir] = map[string]bool{}
			}
			if !g.ordinary[key.dir][key.name] && g.paths[p] != "" {
				g.byImport[g.paths[p]] = append(g.byImport[g.paths[p]], key)
			}
			g.ordinary[key.dir][key.name] = true
		}
		for _, s := range f.Symbols {
			g.decls[key][s.Name] = append(g.decls[key][s.Name], goDecl{p, s})
		}
	}
	l.goLang = g
}

func (g *goPackages) importPath(dir string) string {
	root, mod := g.module(dir)
	if mod == "" || root == dir {
		return mod
	}
	suffix := dir
	if root != "." {
		suffix = strings.TrimPrefix(dir, root+"/")
	}
	return mod + "/" + suffix
}

func (g *goPackages) module(dir string) (string, string) {
	for root := dir; ; root = path.Dir(root) {
		if mod, ok := g.roots[root]; ok {
			return root, mod
		}
		if root == "." {
			return "", ""
		}
	}
}

func (g *goPackages) imported(from, spec string) (goPackage, string) {
	root, mod := g.module(path.Dir(from))
	if mod == "" {
		return goPackage{}, "go-module-unverified"
	}
	if spec != mod && !strings.HasPrefix(spec, mod+"/") {
		return goPackage{}, "go-external-package"
	}
	if i := strings.LastIndex(spec+"/", "/internal/"); i >= 0 {
		parent := spec[:i]
		if at := g.paths[from]; at != parent && !strings.HasPrefix(at, parent+"/") {
			return goPackage{}, "go-internal-package"
		}
	}
	var p []goPackage
	for _, candidate := range g.byImport[spec] {
		if scope, _ := g.module(candidate.dir); scope == root {
			p = append(p, candidate)
		}
	}
	switch len(p) {
	case 0:
		return goPackage{}, "go-package-missing"
	case 1:
		if g.incomplete[p[0].dir] {
			return goPackage{}, "go-package-incomplete"
		}
		return p[0], ""
	default:
		return goPackage{}, "go-ambiguous-package"
	}
}

func (l *linker) bindGo(p string) {
	f, g := l.facts[p], &l.goLang
	if f.Go == nil {
		return
	}
	g.bindings[p] = map[string][]goPackage{}
	for _, im := range f.Imports {
		if len(im.Bindings) == 1 && im.Bindings[0].Local == "." {
			g.dot[p] = true
		}
		if f.Go.Conditional {
			l.gap("imports", file(p), im.Specifier, "go-build-dependent", im.Span)
			continue
		}
		k, reason := g.imported(p, Text(im.Specifier))
		if reason == "" && k.dir == path.Dir(p) && k.name == f.Go.Package {
			reason = "go-import-cycle"
		}
		if reason != "" {
			l.gap("imports", file(p), im.Specifier, reason, im.Span)
			continue
		}
		local := k.name
		if len(im.Bindings) > 0 {
			local = im.Bindings[0].Local
		}
		if local != "_" && local != "." {
			g.bindings[p][local] = append(g.bindings[p][local], k)
		}
		dependent := false
		for _, other := range g.files[k] {
			if goTestFile(other) {
				continue
			}
			if l.facts[other].Go.Conditional {
				dependent = true
				continue
			}
			l.edge(Edge{Type: "imports", From: file(p), To: file(other), Basis: "import_static", Span: im.Span})
		}
		if dependent {
			l.gap("imports", file(p), im.Specifier, "go-build-dependent", im.Span)
		}
	}
}

func (l *linker) linkGoUse(p string, u *Use) {
	f := l.facts[p]
	if f.Go.Conditional {
		l.gap("uses", symbolIn(p, u.From), &u.Name, "go-build-dependent", u.Span)
		return
	}
	d, reason := l.goDefinition(p, goPackage{path.Dir(p), f.Go.Package}, u.Name, true)
	if reason != "" {
		l.gap("uses", symbolIn(p, u.From), &u.Name, reason, u.Span)
		return
	}
	l.edge(Edge{Type: "uses", From: symbolIn(p, u.From), To: symbolIn(d.file, &u.Name), Basis: "use_local", Span: u.Span})
}

func (l *linker) goImportAlias(p, alias string) (goPackage, string) {
	keys := l.goLang.bindings[p][alias]
	switch len(keys) {
	case 0:
		return goPackage{}, "go-unknown-package-alias"
	case 1:
		return keys[0], ""
	default:
		return goPackage{}, "go-ambiguous-import"
	}
}

func (l *linker) goDefinition(p string, key goPackage, name string, local bool) (goDecl, string) {
	if l.goLang.incomplete[key.dir] {
		return goDecl{}, "go-package-incomplete"
	}
	if len(l.goLang.ordinary[key.dir]) > 1 {
		return goDecl{}, "go-ambiguous-package"
	}
	if !local && !ast.IsExported(name[strings.LastIndexByte(name, '.')+1:]) {
		return goDecl{}, "go-unexported-symbol"
	}
	allowTests := local && goTestFile(p)
	var one goDecl
	for _, d := range l.goLang.decls[key][name] {
		if !allowTests && goTestFile(d.file) {
			continue
		}
		if l.facts[d.file].Go.Conditional {
			return goDecl{}, "go-build-dependent"
		}
		if one.file != "" {
			return goDecl{}, "go-ambiguous-symbol"
		}
		one = d
	}
	if one.file == "" {
		return goDecl{}, "go-symbol-not-found"
	}
	return one, ""
}

func (l *linker) lookupGo(p string, c *Call) definition {
	f := l.facts[p]
	if f.Go.Conditional {
		return definition{reason: "go-build-dependent"}
	}
	callee, local := c.Callee, goPackage{path.Dir(p), f.Go.Package}
	key, name, imported, reason := local, "", false, ""
	var owner string
	switch c.Status {
	case goName:
		name = callee[0]
		if l.goLang.dot[p] {
			return definition{reason: "go-dot-import"}
		}
		if name == "init" {
			return definition{reason: "go-init-function"}
		}
	case goSelector:
		imported = true
		key, reason = l.goImportAlias(p, callee[0])
		name = callee[1]
	case goReceiver:
		if len(callee) == 3 {
			imported = true
			key, reason = l.goImportAlias(p, callee[0])
			callee = callee[1:]
		}
		owner, name = callee[0], strings.Join(callee, ".")
	default:
		return definition{reason: c.Status}
	}
	if reason != "" {
		return definition{reason: reason}
	}
	if owner != "" {
		t, reason := l.goDefinition(p, key, owner, !imported)
		switch {
		case reason != "":
			return definition{reason: reason}
		case t.symbol.Kind == "interface":
			return definition{reason: "go-interface-dispatch"}
		case t.symbol.Kind != "type":
			return definition{reason: "go-unknown-receiver"}
		}
	}
	d, reason := l.goDefinition(p, key, name, !imported)
	if reason != "" {
		return definition{reason: reason}
	}
	basis := "call_local"
	if c.Status == goReceiver && d.symbol.Kind == "method" {
		basis = "call_member"
	} else if d.symbol.Kind != "function" {
		return definition{reason: "go-nonfunction-call"}
	} else if imported {
		basis = "call_import"
	}
	return definition{path: d.file, symbol: &name, basis: basis}
}
