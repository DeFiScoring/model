package index

import (
	"go/ast"
	"go/parser"
	"go/scanner"
	gotoken "go/token"
	"path"
	"slices"
	"strconv"
	"strings"
	"unicode"
	"unicode/utf8"
)

const (
	goName     = "go-name"
	goSelector = "go-selector"
	goReceiver = "go-receiver"
)

// goManifest reads only a literal module directive. No dependency, replacement or workspace configuration is loaded.
func goManifest(text string, f *Facts) {
	for line := range strings.SplitSeq(text, "\n") {
		line, _, _ = strings.Cut(line, "//")
		words := strings.Fields(line)
		if len(words) == 0 || words[0] != "module" {
			continue
		}
		if len(words) != 2 || f.Module != "" {
			f.Module = ""
			return
		}
		name := words[1]
		if strings.HasPrefix(name, `"`) || strings.HasPrefix(name, "`") {
			name, _ = strconv.Unquote(name)
		}
		host, _, _ := strings.Cut(name, "/")
		badChar := strings.ContainsFunc(name, func(r rune) bool {
			return !(r >= 'a' && r <= 'z' || r >= 'A' && r <= 'Z' || r >= '0' && r <= '9' || strings.ContainsRune("/._-~", r))
		})
		if !strings.Contains(host, ".") || badChar || !safePath(name) || path.Clean(name) != name || path.IsAbs(name) {
			return
		}
		f.Module = OrNull(strings.Clone(name))
	}
}

// goFacts extracts from pinned bytes. Go's lexical object resolution is file-local, so nil objects are retained for
// the package linker. It uses no importer or type checker and does not consult the toolchain environment.
func goFacts(name string, data []byte, f *Facts) {
	if len(data) > 1<<20 {
		f.Unreadable = "oversize"
		return
	}
	files := gotoken.NewFileSet()
	parsed, err := parser.ParseFile(files, name, data, parser.ParseComments)
	if parsed != nil && ast.IsGenerated(parsed) {
		f.Unreadable = "generated"
		return
	}
	if err != nil {
		at := 0
		if list, ok := err.(scanner.ErrorList); ok && len(list) > 0 {
			at = min(max(list[0].Pos.Offset, 0), len(data))
		}
		f.Errors = []SyntaxError{{Code: "go-parse-error", Span: Span{Start: at, End: at}}}
		return
	}
	if !goTreeBounded(parsed) {
		f.Errors = []SyntaxError{{Code: "go-tree-limit", Span: Span{}}}
		return
	}
	span := func(n ast.Node) Span {
		file := files.File(n.Pos())
		// Offset ignores //line directives. The object behind a citation contains physical bytes.
		return Span{Start: file.Offset(n.Pos()), End: file.Offset(n.End())}
	}
	f.Go = &GoFile{Package: parsed.Name.Name, Conditional: goConditional(name, parsed)}
	for _, spec := range parsed.Imports {
		name, err := strconv.Unquote(spec.Path.Value)
		if err != nil {
			continue
		}
		if name == "C" {
			f.Go.Conditional = true
		}
		bindings := []Binding{}
		if spec.Name != nil {
			bindings = append(bindings, Binding{Imported: "*", Local: spec.Name.Name})
		}
		f.Imports = append(f.Imports, Import{Kind: "go-import", Specifier: &name, Bindings: bindings, Span: span(spec)})
	}
	for _, decl := range parsed.Decls {
		goDeclarations(decl, span, f)
		if _, ok := decl.(*ast.FuncDecl); !ok {
			goCalls(decl, nil, parsed.Scope, span, f)
			continue
		}
		d := decl.(*ast.FuncDecl)
		if d.Body == nil {
			continue
		}
		name, ok := goFuncName(d)
		if ok {
			goCalls(d.Body, &name, parsed.Scope, span, f)
		}
	}
}

func goTreeBounded(f *ast.File) bool {
	const limit = 32_000
	n := 0
	ast.Inspect(f, func(node ast.Node) bool {
		if node != nil {
			n++
		}
		return n <= limit
	})
	return n <= limit
}

func goConditional(name string, f *ast.File) bool {
	if goFilenameConditional(name) {
		return true
	}
	for _, group := range f.Comments {
		if group.Pos() >= f.Package {
			break
		}
		for _, c := range group.List {
			if strings.HasPrefix(c.Text, "//go:build") || strings.HasPrefix(strings.TrimSpace(strings.TrimPrefix(c.Text, "//")), "+build") {
				return true
			}
		}
	}
	return false
}

func goFilenameConditional(name string) bool {
	base := path.Base(name)
	if strings.HasPrefix(base, ".") || strings.HasPrefix(base, "_") {
		return true
	}
	stem := strings.TrimSuffix(strings.TrimSuffix(base, ".go"), "_test")
	at := strings.LastIndexByte(stem, '_')
	// These are GOOS/GOARCH filename constraints, independent of the host running the indexer.
	targets := []string{"aix", "android", "darwin", "dragonfly", "freebsd", "hurd", "illumos", "ios", "js", "linux", "netbsd", "openbsd", "plan9", "solaris",
		"wasip1", "windows", "zos", "386", "amd64", "arm", "arm64", "loong64", "mips", "mipsle", "mips64", "mips64le", "ppc64", "ppc64le", "riscv64", "s390x", "wasm"}
	return at >= 0 && slices.Contains(targets, stem[at+1:])
}

func goFuncName(d *ast.FuncDecl) (string, bool) {
	if d.Recv == nil {
		return d.Name.Name, true
	}
	if len(d.Recv.List) != 1 {
		return "", false
	}
	expr := goIndirect(d.Recv.List[0].Type)
	switch index := expr.(type) {
	case *ast.IndexExpr:
		expr = index.X
	case *ast.IndexListExpr:
		expr = index.X
	}
	id, ok := expr.(*ast.Ident)
	if !ok {
		return "", false
	}
	return id.Name + "." + d.Name.Name, true
}

func goDeclarations(decl ast.Decl, span func(ast.Node) Span, f *Facts) {
	add := func(name, kind string, visible bool, node ast.Node) {
		if name != "_" {
			f.Symbols = append(f.Symbols, Symbol{Name: name, Kind: kind, Exported: visible, Span: span(node)})
		}
	}
	switch d := decl.(type) {
	case *ast.FuncDecl:
		name, ok := goFuncName(d)
		if !ok {
			return
		}
		kind := "function"
		if d.Recv != nil {
			kind = "method"
		}
		add(name, kind, d.Name.IsExported(), d)
		if kind == "method" {
			owner, _, _ := strings.Cut(name, ".")
			f.Uses = append(f.Uses, Use{From: &name, Name: owner, Span: span(d.Recv)})
		}
		if d.Recv == nil && f.Role == "test" && goTestName(name) && goTestSignature(d, f.Imports) {
			f.Tests = append(f.Tests, TestCase{Title: name, Span: span(d)})
		}
	case *ast.GenDecl:
		for _, spec := range d.Specs {
			switch s := spec.(type) {
			case *ast.TypeSpec:
				kind := "type"
				if s.Assign.IsValid() {
					kind = "type-alias"
				} else if _, ok := s.Type.(*ast.InterfaceType); ok {
					kind = "interface"
				}
				add(s.Name.Name, kind, s.Name.IsExported(), s)
			case *ast.ValueSpec:
				for _, name := range s.Names {
					add(name.Name, d.Tok.String(), name.IsExported(), s)
				}
			}
		}
	}
}

func goTestName(name string) bool {
	if !strings.HasPrefix(name, "Test") {
		return false
	}
	r, _ := utf8.DecodeRuneInString(strings.TrimPrefix(name, "Test"))
	return !unicode.IsLower(r)
}

func goTestSignature(d *ast.FuncDecl, imports []Import) bool {
	if d.Type.Results != nil || d.Type.TypeParams != nil || d.Type.Params.NumFields() != 1 {
		return false
	}
	ptr, ok := d.Type.Params.List[0].Type.(*ast.StarExpr)
	if !ok {
		return false
	}
	sel, ok := ptr.X.(*ast.SelectorExpr)
	if !ok || sel.Sel.Name != "T" {
		return false
	}
	id, ok := sel.X.(*ast.Ident)
	if !ok || id.Obj != nil {
		return false
	}
	for _, x := range imports {
		if Text(x.Specifier) == "testing" && (len(x.Bindings) == 0 && id.Name == "testing" || len(x.Bindings) == 1 && x.Bindings[0].Local == id.Name) {
			return true
		}
	}
	return false
}

func goCalls(root ast.Node, from *string, scope *ast.Scope, span func(ast.Node) Span, f *Facts) {
	ast.Inspect(root, func(n ast.Node) bool {
		call, ok := n.(*ast.CallExpr)
		if !ok {
			return true
		}
		callee, status := goCallee(call.Fun, scope)
		f.Calls = append(f.Calls, Call{Callee: callee, Status: status, From: from, Count: 1, Span: span(call)})
		return true
	})
}

func goCallee(expr ast.Expr, scope *ast.Scope) ([]string, string) {
	switch x := ast.Unparen(expr).(type) {
	case *ast.Ident:
		if x.Obj == nil {
			return []string{x.Name}, goName
		}
		if _, ok := x.Obj.Decl.(*ast.FuncDecl); ok {
			return []string{x.Name}, goName
		}
		return []string{x.Name}, "go-value-call"
	case *ast.SelectorExpr:
		if id, ok := ast.Unparen(x.X).(*ast.Ident); ok && id.Obj == nil {
			return []string{id.Name, x.Sel.Name}, goSelector
		}
		t := goValueType(x.X)
		switch tip := goIndirect(t).(type) {
		case *ast.Ident:
			if tip.Obj == nil || scope.Lookup(tip.Name) == tip.Obj {
				return []string{tip.Name, x.Sel.Name}, goReceiver
			}
		case *ast.SelectorExpr:
			if id, ok := tip.X.(*ast.Ident); ok && id.Obj == nil {
				return []string{id.Name, tip.Sel.Name, x.Sel.Name}, goReceiver
			}
		case *ast.InterfaceType:
			return []string{x.Sel.Name}, "go-interface-dispatch"
		}
		return []string{x.Sel.Name}, "go-unknown-receiver"
	default:
		return nil, "go-computed-call"
	}
}

func goIndirect(expr ast.Expr) ast.Expr {
	if ptr, ok := ast.Unparen(expr).(*ast.StarExpr); ok {
		return ast.Unparen(ptr.X)
	}
	return ast.Unparen(expr)
}

// goValueType recognizes a declared type or a composite literal assigned when a variable was introduced.
// A variable's static type cannot change after that declaration. Arbitrary return values and inference are left open.
func goValueType(expr ast.Expr) ast.Expr {
	switch x := ast.Unparen(expr).(type) {
	case *ast.Ident:
		if x.Obj == nil || x.Obj.Kind != ast.Var {
			return nil
		}
		switch decl := x.Obj.Decl.(type) {
		case *ast.Field:
			return decl.Type
		case *ast.ValueSpec:
			if decl.Type != nil {
				return decl.Type
			}
			if len(decl.Names) == len(decl.Values) {
				for i, n := range decl.Names {
					if n.Name == x.Name {
						return goLiteralType(decl.Values[i])
					}
				}
			}
		case *ast.AssignStmt:
			if decl.Tok == gotoken.DEFINE && len(decl.Lhs) == len(decl.Rhs) {
				for i, n := range decl.Lhs {
					if id, ok := n.(*ast.Ident); ok && id.Name == x.Name {
						return goLiteralType(decl.Rhs[i])
					}
				}
			}
		}
	}
	return nil
}

func goLiteralType(expr ast.Expr) ast.Expr {
	expr = ast.Unparen(expr)
	if ptr, ok := expr.(*ast.UnaryExpr); ok && ptr.Op == gotoken.AND {
		expr = ast.Unparen(ptr.X)
	}
	if lit, ok := expr.(*ast.CompositeLit); ok {
		return lit.Type
	}
	return nil
}
