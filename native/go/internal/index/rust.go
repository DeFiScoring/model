package index

import (
	"slices"
	"strings"
)

// Facts of Rust from syntax trees. They depend on the text only. No macro is expanded. Where a path leads is decided in
// link_rust.go, which knows the module tree.
//
// A symbol in "mod tests { ... }" is "tests.name", a method is "Type.name", and a macro is "name!". A path in a fact keeps
// its "::". A call on a value, such as "x.save()", needs the type of x. It is counted and never guessed.

// rustPrelude are the names that need no import.
var rustPrelude = setOf(`Some None Ok Err Box Vec String Option Result Self drop Default Clone Copy Send Sync Sized Drop Fn FnMut FnOnce Iterator IntoIterator Extend DoubleEndedIterator ExactSizeIterator
	ToString ToOwned AsRef AsMut From Into TryFrom TryInto FromIterator PartialEq Eq PartialOrd Ord Debug Hash Unpin Future IntoFuture size_of align_of size_of_val align_of_val
	bool char str u8 u16 u32 u64 u128 usize i8 i16 i32 i64 i128 isize f32 f64`)

// Macros of the standard library. The arguments of the first group are expressions, so calls in them are read.
var (
	rustExpressionMacros = setOf(`assert assert_eq assert_ne debug_assert debug_assert_eq debug_assert_ne dbg eprint eprintln format format_args panic print println todo unimplemented unreachable vec write writeln`)
	rustOtherMacros      = setOf(`cfg column compile_error concat env file include include_bytes include_str line matches module_path option_env stringify thread_local`)
)

type rsBinding uint8

const (
	rsValue rsBinding = iota + 1 // a variable or a type parameter
	rsItem                       // an item inside a function
	rsUse                        // a use declaration inside a function
)

type rsScope struct {
	up       *rsScope
	names    map[string]rsBinding
	function bool // inside a function, where a use declaration binds for this block only
}

func newRsScope() *rsScope { return &rsScope{names: map[string]rsBinding{}} }

func (s *rsScope) find(name string) rsBinding {
	for ; s != nil; s = s.up {
		if how, ok := s.names[name]; ok {
			return how
		}
	}
	return 0
}

func (s *rsScope) in() *rsScope {
	return &rsScope{up: s, names: map[string]rsBinding{}, function: s.function}
}

func (s *rsScope) bind(name string, how rsBinding) {
	if name != "" {
		s.names[name] = how
	}
}

type rsReader struct {
	*reader
	paths set
}

// rsPlace is the inline module, as "tests.", and the type of the implementation around a piece of code.
type rsPlace struct{ prefix, self string }

func rustFacts(text string, f *Facts) {
	tree, _ := Parse(text, "rust")
	root := tree.Root()
	f.Module = "rust"
	r := &rsReader{reader: newReader(f), paths: set{}}
	r.items(root, rsPlace{}, false)
	r.ready()
	r.code(root, rsPlace{}, newRsScope())
	f.Errors = syntaxErrors(root)
	mentionsIn(root, f)
	f.sort()
}

var rustKinds = map[string]string{
	"function_item": "function", "function_signature_item": "function", "struct_item": "struct", "enum_item": "enum", "union_item": "union", "trait_item": "trait",
	"type_item": "type", "associated_type": "type", "const_item": "const", "static_item": "static", "macro_definition": "macro", "mod_item": "module",
}

func isPublic(n Syn) bool { return childOf(n, "visibility_modifier").OK() }

// items finds the definitions of a file or an inline module.
func (r *rsReader) items(n Syn, at rsPlace, test bool) {
	for _, x := range namedOf(n) {
		kind := rustKinds[x.Kind()]
		name := x.Field("name").Text()
		switch {
		case x.Kind() == "foreign_mod_item":
			r.items(x.Field("body"), at, false)
		case x.Kind() == "impl_item":
			if self := implType(x); self != "" {
				r.members(x.Field("body"), at.prefix+self, x.Field("trait").OK())
			}
		case kind == "" || name == "":
		case kind == "module":
			if body := x.Field("body"); body.OK() {
				r.symbol(Symbol{Name: at.prefix + name, Kind: kind, Exported: isPublic(x)}, x)
				r.items(body, rsPlace{prefix: at.prefix + name + "."}, test)
			}
		case kind == "macro":
			r.symbol(Symbol{Name: at.prefix + name + "!", Kind: kind, Exported: slices.Contains(attributes(x), "macro_export")}, x)
		default:
			r.symbol(Symbol{Name: at.prefix + name, Kind: kind, Exported: isPublic(x)}, x)
			if kind == "trait" {
				r.members(x.Field("body"), at.prefix+name, isPublic(x))
			}
			if kind == "function" && slices.ContainsFunc(attributes(x), func(a string) bool { return a == "test" || strings.HasSuffix(a, "::test") }) {
				r.f.Tests = append(r.f.Tests, TestCase{Title: at.prefix + name, Span: spanOf(x)})
			}
		}
	}
}

func (r *rsReader) members(body Syn, owner string, public bool) {
	for _, x := range namedOf(body) {
		kind, name := rustKinds[x.Kind()], x.Field("name").Text()
		if kind == "" || name == "" {
			continue
		}
		if kind == "function" {
			kind = "method"
		}
		r.symbol(Symbol{Name: owner + "." + name, Kind: kind, Exported: public || isPublic(x)}, x)
	}
}

// attributes are the paths of the attributes above an item.
func attributes(n Syn) (names []string) {
	list := namedOf(n.Parent())
	i := slices.Index(list, n)
	for i--; i >= 0 && list[i].Is("attribute_item", "line_comment", "block_comment"); i-- {
		if a := childOf(list[i], "attribute"); a.OK() {
			names = append(names, firstOf(namedOf(a)).Text())
		}
	}
	return names
}

// implType is the name of the type that an implementation is for, or "" when it is no named type of this module, such as a type parameter.
func implType(n Syn) string {
	t := n.Field("type")
	if t.Kind() == "generic_type" {
		t = t.Field("type")
	}
	if t.Kind() != "type_identifier" || typeParameters(n)[t.Text()] {
		return ""
	}
	return t.Text()
}

func typeParameters(n Syn) map[string]bool {
	out := map[string]bool{}
	for _, p := range namedOf(n.Field("type_parameters")) {
		if name := p.Field("name"); name.OK() {
			out[name.Text()] = true
		} else if p.Kind() == "type_identifier" {
			out[p.Text()] = true
		}
	}
	return out
}

// pathOf is a path without its type arguments, or "" when it is no plain path, such as "<T as Trait>::name".
func pathOf(n Syn) string {
	switch n.Kind() {
	case "identifier", "type_identifier", "self", "super", "crate":
		return n.Text()
	case "generic_type", "generic_type_with_turbofish":
		return pathOf(n.Field("type"))
	case "generic_function":
		return pathOf(n.Field("function"))
	case "scoped_identifier", "scoped_type_identifier":
		path, name := n.Field("path"), n.Field("name").Text()
		if !path.OK() { // "::name" starts at the crates
			return name
		}
		if p := pathOf(path); p != "" {
			return p + "::" + name
		}
	}
	return ""
}

// full puts a path into the place where it stands. known is false when only the compiler can tell where it leads.
func (r *rsReader) full(path string, start int, at rsPlace, s *rsScope) (out string, known bool) {
	head, rest, more := strings.Cut(path, "::")
	if head == "Self" {
		if at.self == "" {
			return "", false
		}
		head = at.self
	} else if how := s.find(head); how == rsUse {
		head = r.local(head, start)
	} else if how != 0 {
		return "", false
	}
	if more {
		head += "::" + rest
	}
	return head, true
}

// local is a name that a use declaration inside a function binds. Two in one function that differ make it ambiguous.
func (r *reader) local(name string, at int) string { return Text(r.enclosing(at)) + inFunctions + name }

// uses reads one use declaration as one import for each name.
func (r *rsReader) uses(n Syn, base, kind string, s *rsScope) {
	join := func(p string) string {
		if base == "" || p == "" {
			return base + p
		}
		return base + "::" + p
	}
	add := func(path, imported, local string, at Syn) {
		if path == "" {
			return
		}
		if s.function {
			if imported != "*" {
				s.bind(local, rsUse)
			}
			local = r.local(local, at.Start())
		}
		r.f.Imports = append(r.f.Imports, Import{Kind: kind, Bindings: []Binding{{Imported: imported, Local: local}}, Span: spanOf(at), Specifier: &path})
	}
	last := func(p string) string { return p[strings.LastIndex(p, ":")+1:] }
	switch n.Kind() {
	case "use_list":
		for _, x := range namedOf(n) {
			if x.Kind() == "self" {
				add(base, last(base), last(base), x)
			} else {
				r.uses(x, base, kind, s)
			}
		}
	case "scoped_use_list":
		r.uses(n.Field("list"), join(pathOf(n.Field("path"))), kind, s)
	case "use_wildcard":
		add(join(pathOf(firstOf(namedOf(n)))), "*", "*", n)
	case "use_as_clause":
		path := join(pathOf(n.Field("path")))
		if strings.HasSuffix(path, "::self") {
			path = strings.TrimSuffix(path, "::self")
		}
		add(path, last(path), n.Field("alias").Text(), n)
	default:
		if p := pathOf(n); p != "" {
			path := join(p)
			add(path, last(path), last(path), n)
		}
	}
}

func (r *rsReader) module(n Syn) {
	name := n.Field("name").Text()
	file := name
	list := namedOf(n.Parent())
	for i := slices.Index(list, n) - 1; i >= 0 && list[i].Is("attribute_item", "line_comment", "block_comment"); i-- {
		if a := childOf(list[i], "attribute"); firstOf(namedOf(a)).Text() == "path" {
			if v := a.Field("value"); v.Kind() == "string_literal" {
				file = "./" + childOf(v, "string_content").Text()
			}
		}
	}
	r.f.Imports = append(r.f.Imports, Import{Kind: "mod", Bindings: []Binding{{Imported: "*", Local: name}}, Span: spanOf(n), Specifier: &file})
}

// code walks everything that is not a definition itself.
func (r *rsReader) code(n Syn, at rsPlace, s *rsScope) {
	for c := range n.NamedChildren() {
		r.walk(c, at, s)
	}
}

func (r *rsReader) walk(n Syn, at rsPlace, s *rsScope) {
	switch n.Kind() {
	case "", "line_comment", "block_comment", "attribute_item", "inner_attribute_item", "macro_definition", "visibility_modifier", "lifetime", "label", "extern_crate_declaration":
	case "use_declaration":
		kind := "use"
		if isPublic(n) {
			kind = "reexport"
		}
		r.uses(n.Field("argument"), "", kind, s)
	case "mod_item":
		if body := n.Field("body"); body.OK() {
			r.code(body, rsPlace{prefix: at.prefix + n.Field("name").Text() + "."}, newRsScope())
		} else {
			r.module(n)
		}
	case "impl_item", "trait_item":
		in := s.in()
		for name := range typeParameters(n) {
			in.bind(name, rsValue)
		}
		self := n.Field("name").Text()
		if n.Kind() == "impl_item" {
			self = implType(n)
			r.walk(n.Field("trait"), at, in)
			r.walk(n.Field("type"), at, in)
		}
		at.self = self
		r.walk(n.Field("type_parameters"), at, in)
		r.code(n.Field("body"), at, in)
	case "function_item", "function_signature_item":
		in := s.items()
		for name := range typeParameters(n) {
			in.bind(name, rsValue)
		}
		for _, p := range namedOf(n.Field("parameters")) {
			r.walk(p.Field("type"), at, in)
		}
		for _, p := range namedOf(n.Field("parameters")) {
			r.pattern(p.Field("pattern"), at, in)
		}
		r.walk(n.Field("type_parameters"), at, in)
		r.walk(n.Field("return_type"), at, in)
		r.walk(childOf(n, "where_clause"), at, in)
		r.walk(n.Field("body"), at, in)
	case "struct_item", "enum_item", "union_item", "type_item", "associated_type", "const_item", "static_item":
		in := s.in()
		for name := range typeParameters(n) {
			in.bind(name, rsValue)
		}
		name := n.Field("name")
		for c := range n.NamedChildren() {
			if c != name {
				r.walk(c, at, in)
			}
		}
	case "enum_variant", "field_declaration", "type_parameter", "field_initializer", "shorthand_field_initializer", "const_parameter":
		name := n.Field("name")
		if n.Kind() == "field_initializer" {
			name = n.Field("field")
		}
		for c := range n.NamedChildren() {
			if c != name {
				r.walk(c, at, s)
			}
		}
	case "block":
		r.block(n, at, s.in())
	case "let_declaration":
		r.walk(n.Field("type"), at, s)
		r.walk(n.Field("value"), at, s)
		r.walk(n.Field("alternative"), at, s)
		r.pattern(n.Field("pattern"), at, s)
	case "let_condition":
		r.walk(n.Field("value"), at, s)
		r.pattern(n.Field("pattern"), at, s)
	case "if_expression", "while_expression":
		in := s.in()
		r.walk(n.Field("condition"), at, in)
		r.walk(n.Field("consequence"), at, in)
		r.walk(n.Field("body"), at, in)
		r.walk(n.Field("alternative"), at, s)
	case "for_expression":
		r.walk(n.Field("value"), at, s)
		in := s.in()
		r.pattern(n.Field("pattern"), at, in)
		r.walk(n.Field("body"), at, in)
	case "match_arm":
		in := s.in()
		p := n.Field("pattern")
		condition := p.Field("condition")
		for c := range p.NamedChildren() {
			if c != condition {
				r.pattern(c, at, in)
			}
		}
		r.walk(condition, at, in)
		r.walk(n.Field("value"), at, in)
	case "closure_expression":
		in := s.in()
		for _, p := range namedOf(n.Field("parameters")) {
			if p.Kind() == "parameter" {
				r.walk(p.Field("type"), at, in)
				p = p.Field("pattern")
			}
			r.pattern(p, at, in)
		}
		r.walk(n.Field("return_type"), at, in)
		r.walk(n.Field("body"), at, in)
	case "call_expression":
		r.callExpression(n, at, s)
	case "macro_invocation":
		r.macro(pathOf(n.Field("macro")), childOf(n, "token_tree"), n, at, s)
	case "generic_function":
		r.walk(n.Field("function"), at, s)
		r.walk(n.Field("type_arguments"), at, s)
	case "identifier", "type_identifier", "scoped_identifier", "scoped_type_identifier":
		r.reference(n, at, s)
	default:
		r.code(n, at, s)
	}
}

// items is the scope of a function in another one: it sees the items around it, but not the variables.
func (s *rsScope) items() *rsScope {
	in := newRsScope()
	in.function = true
	for up := s; up != nil; up = up.up {
		for name, how := range up.names {
			if _, seen := in.names[name]; !seen && how != rsValue {
				in.names[name] = how
			}
		}
	}
	return in
}

func (r *rsReader) block(n Syn, at rsPlace, s *rsScope) {
	for _, x := range namedOf(n) { // an item is visible in the whole block
		if x.Kind() == "macro_definition" {
			s.bind(x.Field("name").Text()+"!", rsItem)
		} else if rustKinds[x.Kind()] != "" {
			s.bind(x.Field("name").Text(), rsItem)
		} else if x.Kind() == "use_declaration" {
			r.walk(x, at, s)
		}
	}
	for c := range n.NamedChildren() {
		if c.Kind() != "use_declaration" {
			r.walk(c, at, s)
		}
	}
}

// pattern binds the variables of a pattern. By convention a name with a capital letter is a constant or a variant.
func (r *rsReader) pattern(n Syn, at rsPlace, s *rsScope) {
	switch n.Kind() {
	case "":
	case "identifier", "shorthand_field_identifier":
		if name := n.Text(); name != "" && (name[0] < 'A' || name[0] > 'Z') {
			s.bind(name, rsValue)
		} else {
			r.reference(n, at, s)
		}
	case "type_identifier", "scoped_identifier", "scoped_type_identifier":
		r.reference(n, at, s)
	case "field_pattern":
		if p := n.Field("pattern"); p.OK() {
			r.pattern(p, at, s)
		} else {
			r.pattern(n.Field("name"), at, s)
		}
	case "macro_invocation", "const_block":
		r.walk(n, at, s)
	default:
		for c := range n.NamedChildren() {
			r.pattern(c, at, s)
		}
	}
}

func (r *rsReader) callExpression(n Syn, at rsPlace, s *rsScope) {
	f := n.Field("function")
	if f.Kind() == "generic_function" {
		r.walk(f.Field("type_arguments"), at, s)
		f = f.Field("function")
	}
	if f.Kind() == "field_expression" {
		r.methodCall(f.Field("value").Text(), f.Field("field").Text(), n, at)
		r.walk(f.Field("value"), at, s)
	} else {
		if path := pathOf(f); path == "" || !r.pathCall(path, n, at, s) {
			name := ""
			if f.Is("scoped_identifier") {
				name = f.Field("name").Text()
			}
			r.f.valueCall(name)
			if path == "" {
				r.walk(f, at, s)
			}
		}
		if f.Is("scoped_identifier") {
			r.arguments(f, at, s)
		}
	}
	r.walk(n.Field("arguments"), at, s)
}

// arguments walks the type arguments inside a path.
func (r *rsReader) arguments(n Syn, at rsPlace, s *rsScope) {
	for p := n.Field("path"); p.OK(); p = p.Field("path") {
		if p.Is("generic_type", "generic_type_with_turbofish") {
			r.walk(p.Field("type_arguments"), at, s)
			p = p.Field("type")
		}
	}
}

// pathCall notes the call of a path. It is false when only the compiler can tell what is called.
func (r *rsReader) pathCall(path string, n Syn, at rsPlace, s *rsScope) bool {
	if !strings.Contains(path, "::") && s.find(path) == rsItem {
		return true // a function inside this one, which is part of the same symbol
	}
	full, known := r.full(path, n.Start(), at, s)
	if !known {
		return false
	}
	if !strings.Contains(full, "::") && rustPrelude.has(full) && !r.names.has(at.prefix+full) {
		return true
	}
	r.call(n, "known", full)
	return true
}

func (r *rsReader) methodCall(value, name string, n Syn, at rsPlace) {
	if value == "self" && at.self != "" && r.names.has(at.prefix+at.self+"."+name) {
		r.call(n, "known", at.self+"::"+name)
	} else {
		r.f.valueCall(name)
	}
}

func (r *rsReader) macro(path string, tokens, n Syn, at rsPlace, s *rsScope) {
	name := path[strings.LastIndex(path, ":")+1:]
	std := name == path || strings.HasPrefix(path, "std::") || strings.HasPrefix(path, "core::")
	switch {
	case path == "" || s.find(name+"!") != 0:
	case std && rustExpressionMacros.has(name) && !r.names.has(at.prefix+name+"!"):
		r.tokens(tokens, at, s)
	case std && rustOtherMacros.has(name) && !r.names.has(at.prefix+name+"!"):
	default:
		if name == "json" { // the values of serde_json::json!() are expressions
			r.tokens(tokens, at, s)
		}
		if full, known := r.full(path, n.Start(), at, s); known {
			r.call(n, "macro", full+"!") // what it makes is not known
		}
	}
}

// tokens finds calls in the arguments of a macro, which the grammar leaves as a list of tokens.
func (r *rsReader) tokens(n Syn, at rsPlace, s *rsScope) {
	list := slices.Collect(n.Children())
	for i := 0; i < len(list); i++ {
		x := list[i]
		if x.Kind() == "token_tree" {
			r.tokens(x, at, s)
			continue
		}
		if !x.Is("identifier", "self", "super", "crate") {
			continue
		}
		typed := i > 0 && list[i-1].Text() == "::" // "<T>::name" and "::name"
		first, path := i, x.Text()
		for i+2 < len(list) && list[i+1].Text() == "::" && list[i+2].Is("identifier", "super") {
			i += 2
			path += "::" + list[i].Text()
		}
		var after, further Syn
		if i+1 < len(list) {
			after = list[i+1]
		}
		if i+2 < len(list) {
			further = list[i+2]
		}
		member := first > 0 && list[first-1].Text() == "."
		opens := after.Kind() == "token_tree" && strings.HasPrefix(after.Text(), "(")
		switch {
		case typed && opens:
			r.f.valueCall(lastName(path))
		case typed:
		case after.Text() == "!" && further.Kind() == "token_tree" && !member:
			r.macro(path, further, x, at, s)
			i += 2
		case member && opens:
			value := ""
			if first == 2 || first > 2 && list[first-3].Text() != "." {
				value = list[first-2].Text()
			}
			r.methodCall(value, path, x, at)
		case member || path == "self":
		case opens:
			if !r.pathCall(path, x, at, s) {
				name := ""
				if strings.Contains(path, "::") {
					name = lastName(path)
				}
				r.f.valueCall(name)
			}
		default:
			r.refer(path, x, at, s)
		}
	}
}

// reference notes a path that is read or named as a type.
func (r *rsReader) reference(n Syn, at rsPlace, s *rsScope) {
	if path := pathOf(n); path != "" {
		r.refer(path, n, at, s)
	} else {
		r.code(n, at, s)
	}
	if n.Is("scoped_identifier", "scoped_type_identifier") {
		r.arguments(n, at, s)
	}
}

func (r *rsReader) refer(path string, n Syn, at rsPlace, s *rsScope) {
	full, known := r.full(path, n.Start(), at, s)
	if !known {
		return
	}
	head, rest, more := strings.Cut(full, "::")
	if r.names.has(at.prefix + head) {
		name := at.prefix + head
		if member, _, _ := strings.Cut(rest, "::"); more && r.names.has(name+"."+member) {
			name += "." + member
		}
		r.useName(name, n)
		return
	}
	// A path that needs no use declaration is a dependency all the same.
	if key := at.prefix + full; more && head != "std" && head != "core" && head != "alloc" && !r.paths.has(key) {
		r.paths.add(key)
		r.f.Imports = append(r.f.Imports, Import{Kind: "path", Bindings: []Binding{{Imported: full[strings.LastIndex(full, ":")+1:], Local: ""}}, Span: spanOf(n), Specifier: &full})
	}
}

// Crate is what a Cargo manifest says about its own targets. The name of the library is the one in paths, with "_".
type Crate struct {
	Library string   `json:"library"`
	Name    string   `json:"name"`
	Roots   []string `json:"roots"`
}

// cargoFacts reads the few lines of a manifest that the module tree needs. It is no reader for TOML: a value over several lines is not found.
func cargoFacts(text string, f *Facts) {
	section, c := "", Crate{Roots: []string{}}
	library := ""
	at := 0
	for line := range strings.SplitAfterSeq(text, "\n") {
		start := at
		at += len(line)
		line = strings.TrimSpace(line)
		if strings.HasPrefix(line, "[") {
			section = strings.Trim(line, "[] \t")
			continue
		}
		key, value, ok := strings.Cut(line, "=")
		value = strings.TrimSpace(value)
		if !ok || len(value) < 2 || value[0] != '"' {
			continue
		}
		value, _, ok = strings.Cut(value[1:], `"`)
		if !ok {
			continue
		}
		switch key = strings.TrimSpace(key); {
		case section == "package" && key == "name":
			c.Name = value
			f.Symbols = append(f.Symbols, Symbol{Name: value, Kind: "crate", Exported: true, Span: Span{Start: start, End: start + len(line)}})
		case section == "lib" && key == "name":
			library = value
		case key == "path" && slices.Contains([]string{"lib", "bin", "test", "example", "bench"}, section):
			c.Roots = append(c.Roots, value)
			if section == "lib" {
				c.Library = value
			}
		}
	}
	if c.Name == "" {
		return
	}
	if library == "" {
		library = strings.ReplaceAll(c.Name, "-", "_")
	}
	if c.Library == "" {
		c.Library = "src/lib.rs"
	}
	c.Name = library
	f.Crate = &c
}
