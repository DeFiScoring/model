package index

import (
	"cmp"
	"regexp"
	"slices"
	"strings"
	"unicode/utf16"
	"unicode/utf8"

	"github.com/DeFiScoring/model/native/go/internal/jsre"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Facts of JavaScript and TypeScript from syntax trees. They depend on the text only. Nothing is evaluated, imported or
// resolved here. That happens in link.go.

type set map[string]struct{}

func setOf(words string) set {
	s := set{}
	for _, w := range strings.Fields(words) {
		s[w] = struct{}{}
	}
	return s
}

func (s set) has(k string) bool { _, ok := s[k]; return ok }
func (s set) add(k string)      { s[k] = struct{}{} }

var functions = setOf("function_declaration generator_function_declaration function_expression generator_function arrow_function method_definition")

var globals = setOf(`Array ArrayBuffer Atomics BigInt BigInt64Array Boolean DataView Date Error EvalError Float32Array Float64Array Function Infinity Int16Array Int32Array Int8Array Intl JSON Map Math NaN Number Object Promise Proxy RangeError ReferenceError Reflect RegExp Set SharedArrayBuffer String Symbol SyntaxError TypeError URIError Uint16Array Uint32Array Uint8Array Uint8ClampedArray WeakMap WeakRef WeakSet AggregateError FinalizationRegistry decodeURI decodeURIComponent encodeURI encodeURIComponent escape eval isFinite isNaN parseFloat parseInt unescape undefined globalThis
	AbortController AbortSignal Blob BroadcastChannel Buffer Event EventTarget File FormData Headers IntersectionObserver MessageChannel MutationObserver Option Image Audio PerformanceObserver Request ResizeObserver Response TextDecoder TextEncoder URL URLSearchParams WebSocket Worker XMLHttpRequest DOMParser CustomEvent KeyboardEvent MouseEvent ReadableStream WritableStream TransformStream CompressionStream DecompressionStream HTMLRewriter WebSocketPair
	alert atob btoa cancelAnimationFrame clearImmediate clearInterval clearTimeout confirm console crypto document fetch getComputedStyle history localStorage location matchMedia navigator performance process prompt queueMicrotask requestAnimationFrame requestIdleCallback require sessionStorage setImmediate setInterval setTimeout structuredClone window self super import`)

// namedOf are the named children without comments.
func namedOf(n Syn) []Syn {
	var out []Syn
	for c := range n.NamedChildren() {
		if c.Kind() != "comment" {
			out = append(out, c)
		}
	}
	return out
}

func firstOf(list []Syn) Syn {
	if len(list) == 0 {
		return Syn{}
	}
	return list[0]
}

func childOf(n Syn, kind string) Syn {
	for c := range n.NamedChildren() {
		if c.Kind() == kind {
			return c
		}
	}
	return Syn{}
}

func hasToken(n Syn, kind string) bool {
	for c := range n.Children() {
		if c.Kind() == kind {
			return true
		}
	}
	return false
}

// inside drops the quotes.
func inside(s string) string {
	if len(s) < 2 {
		return ""
	}
	_, last := utf8.DecodeLastRuneInString(s)
	return s[1:max(1, len(s)-last)]
}

// Literal is the value of a string, or of a template without substitutions. ok is false for anything else.
func Literal(n Syn) (value string, ok bool) {
	switch n.Kind() {
	case "string":
	case "template_string":
		if childOf(n, "template_substitution").OK() {
			return "", false
		}
	default:
		return "", false
	}
	return decode(inside(n.Text())), true
}

func literalOrText(n Syn) string {
	if v, ok := Literal(n); ok {
		return v
	}
	return n.Text()
}

// decode reads the escapes that can occur in a path, a route or a query. An invalid code point stays as written.
// It counts UTF-16 units, because two escapes can stand for one character.
func decode(raw string) string {
	if !strings.Contains(raw, `\`) {
		return raw
	}
	in := utf16.Encode([]rune(raw))
	slice := func(a, b int) []uint16 { // as in ECMAScript: an end below 0 counts from the back
		if b < 0 {
			b += len(in)
		}
		b = min(max(b, 0), len(in))
		return in[min(a, b):b]
	}
	out := make([]uint16, 0, len(in))
	for i := 0; i < len(in); i++ {
		if in[i] != '\\' {
			out = append(out, in[i])
			continue
		}
		i++
		if i >= len(in) {
			break
		}
		c, end := in[i], i
		var digits []uint16
		switch {
		case c == 'x':
			digits, end = slice(i+1, i+3), i+2
		case c == 'u' && i+1 < len(in) && in[i+1] == '{':
			if end = slices.Index(in[i:], '}'); end >= 0 {
				end += i
			}
			digits = slice(i+2, end)
		case c == 'u':
			digits, end = slice(i+1, i+5), i+4
		}
		if len(digits) > 0 {
			if point, ok := hexValue(digits); ok && point > 0xffff {
				a, b := utf16.EncodeRune(point)
				out = append(out, uint16(a), uint16(b))
			} else if ok {
				out = append(out, uint16(point))
			} else {
				out = append(out, slice(i-1, end+1)...)
			}
			i = max(i, end)
			continue
		}
		switch c {
		case 'n':
			c = '\n'
		case 't':
			c = '\t'
		case 'r':
			c = '\r'
		case '\n':
			continue
		}
		out = append(out, c)
	}
	return string(utf16.Decode(out))
}

func hexValue(digits []uint16) (rune, bool) {
	var n rune
	for _, d := range digits {
		var v rune
		switch {
		case d >= '0' && d <= '9':
			v = rune(d - '0')
		case d|0x20 >= 'a' && d|0x20 <= 'f' && d < 0x80:
			v = rune(d|0x20-'a') + 10
		default:
			return 0, false
		}
		if n = n<<4 | v; n > 0x10ffff {
			n = 0x7ffffff // stays too large
		}
	}
	return n, n <= 0x10ffff
}

func isPlus(n Syn) bool {
	return n.Kind() == "binary_expression" && n.Field("operator").Kind() == "+"
}

// flatten is the text of a string, template or + chain with hole for each unknown part. ok is false when no part is text.
func flatten(n Syn) (string, bool) {
	switch {
	case n.Kind() == "parenthesized_expression":
		if list := namedOf(n); len(list) == 1 {
			return flatten(list[0])
		}
	case n.Kind() == "string":
		return Literal(n)
	case n.Kind() == "template_string":
		var b strings.Builder
		text, at := n.Text(), 1
		for c := range n.NamedChildren() {
			if c.Kind() == "template_substitution" {
				b.WriteString(text[at : c.Start()-n.Start()])
				b.WriteString(hole)
				at = c.End() - n.Start()
			}
		}
		_, last := utf8.DecodeLastRuneInString(text)
		b.WriteString(text[at:max(at, len(text)-last)])
		return decode(b.String()), true
	case isPlus(n):
		a, okA := flatten(n.Field("left"))
		b, okB := flatten(n.Field("right"))
		if !okA && !okB {
			return "", false
		}
		if !okA {
			a = hole
		}
		if !okB {
			b = hole
		}
		return a + b, true
	}
	return "", false
}

type bound struct {
	name string
	node Syn
}

// boundNames lists the names that a pattern introduces.
func boundNames(p Syn) []bound {
	switch p.Kind() {
	case "identifier", "shorthand_property_identifier_pattern":
		return []bound{{p.Text(), p}}
	case "pair_pattern":
		return boundNames(p.Field("value"))
	case "assignment_pattern", "object_assignment_pattern":
		return boundNames(p.Field("left"))
	case "required_parameter", "optional_parameter":
		return boundNames(p.Field("pattern"))
	case "object_pattern", "array_pattern", "rest_pattern", "formal_parameters":
		var out []bound
		for c := range p.NamedChildren() {
			out = append(out, boundNames(c)...)
		}
		return out
	}
	return nil
}

func (s set) bind(p Syn) {
	for _, b := range boundNames(p) {
		s.add(b.name)
	}
}

// localNames are the names a function introduces: parameters, and everything declared in its body outside nested functions.
func localNames(fn Syn) set {
	names := set{}
	if p := fn.Field("parameters"); p.OK() {
		names.bind(p)
	} else {
		names.bind(fn.Field("parameter"))
	}
	if name := fn.Field("name"); name.OK() && fn.Kind() == "function_expression" {
		names.add(name.Text())
	}
	var walk func(Syn)
	walk = func(n Syn) {
		switch k := n.Kind(); {
		case k == "variable_declarator":
			names.bind(n.Field("name"))
		case k == "catch_clause":
			names.bind(n.Field("parameter"))
		case k == "for_in_statement" && n.Field("kind").OK():
			names.bind(n.Field("left"))
		case k == "class_declaration":
			if c := n.Field("name"); c.OK() {
				names.add(c.Text())
			}
		case functions.has(k):
			if strings.HasSuffix(k, "declaration") {
				names.add(n.Field("name").Text())
			}
			return
		}
		for c := range n.NamedChildren() {
			walk(c)
		}
	}
	walk(fn.Field("body"))
	return names
}

var (
	routeRegex  = jsre.Compile(`^\/\^((?:\\\/|\\[.-]|[\w-]|\((?:\?:)?(?:\\.|\[(?:\\.|[^\]])*\]|[^()[\]])*\)|\[(?:\\.|[^\]])*\][+*])+)(\\\/\?)?\$\/[a-z]*$`, "")
	routeGroup  = jsre.Compile(`\((?:\?:)?(?:\\.|\[(?:\\.|[^\]])*\]|[^()[\]])*\)|\[(?:\\.|[^\]])*\][+*]`, "")
	routeEscape = jsre.Compile(`\\(.)`, "")
	routeMethod = jsre.Compile(`\bmethod\s*===?\s*["'](\w+)["']|["'](\w+)["']\s*===?\s*[\w.]*\bmethod\b`, "")
	commonName  = regexp.MustCompile(`^(?:module\.exports|exports)(?:\.([\w$]+))?$`)
	plainName   = regexp.MustCompile(`^[\w$]+$`)
	routeStart  = regexp.MustCompile(`^/(?:api|v\d+|internal|admin|webhooks?|health|onchain)(?:[/?]|$)`)
	pathName    = regexp.MustCompile(`(?:^|\.)(?:pathname|path|p|route)$`)
	fetchName   = regexp.MustCompile(`(?:^|\.)fetch$`)
	colonName   = regexp.MustCompile(`:\w+`)
	routeHole   = regexp.MustCompile(`\{[^}]*\}`)
)

// routeOfRegex turns /^\/v2\/x\/([^/]+)$/ into /v2/x/{}. It is "" when the expression is less simple.
func routeOfRegex(text string) string {
	m := routeRegex.Find(text)
	if m == nil {
		return ""
	}
	return routeEscape.Replace(routeGroup.ReplaceString(m.Groups[1].Text, "{}"), func(x jsre.Match) string { return x.Groups[1].Text })
}

func cleanRoute(s string) string {
	if i := strings.IndexAny(s, "?#"); i >= 0 {
		s = s[:i]
	}
	return routeHole.ReplaceAllLiteralString(strings.ReplaceAll(s, hole, "{}"), "{}")
}

type reader struct {
	f        *Facts
	imported set
	topLevel set
	commonJS bool

	order    []Symbol // by start, the wider one first
	reach    []int    // the largest end up to each place in order
	names    set      // of every symbol
	wrapped  []Span   // symbols inside a function around the whole file
	starts   map[int]bool
	calls    map[string]int
	uses     set
	declared map[int32]bool
	consumed map[int32]bool
	textual  map[int32]bool
}

func spanOf(n Syn) Span { return Span{Start: n.Start(), End: n.End()} }

func (r *reader) symbol(s Symbol, n Syn) {
	s.Span = spanOf(n)
	r.f.Symbols = append(r.f.Symbols, s)
	if !strings.Contains(s.Name, ".") {
		r.topLevel.add(s.Name)
	}
}

func (r *reader) addImport(kind string, spec Syn, n Syn, bindings []Binding, typeOnly bool) int {
	x := Import{Kind: kind, Bindings: bindings, Span: spanOf(n), TypeOnly: typeOnly}
	if v, ok := Literal(spec); ok {
		x.Specifier = &v
	}
	r.f.Imports = append(r.f.Imports, x)
	for _, b := range bindings {
		if b.Local != "" {
			r.imported.add(b.Local)
		}
	}
	return len(r.f.Imports) - 1
}

func (r *reader) export(name, local string) {
	r.f.Exports = append(r.f.Exports, Export{Name: name, Local: &local})
}

func (r *reader) reexport(name, imported string, from int) {
	r.f.Exports = append(r.f.Exports, Export{Name: name, Imported: &imported, From: &from})
}

func requireCall(n Syn) bool {
	return n.Kind() == "call_expression" && n.Field("function").Text() == "require"
}

func (r *reader) classMembers(class Syn, name string) {
	body := class.Field("body")
	if !body.OK() {
		body = class
	}
	for _, m := range namedOf(body) {
		key := m.Field("name")
		if !key.OK() {
			key = m.Field("property")
		}
		if !key.OK() || key.Kind() == "computed_property_name" {
			continue
		}
		if m.Is("method_definition", "abstract_method_signature", "method_signature") || functions.has(m.Field("value").Kind()) {
			r.symbol(Symbol{Name: name + "." + literalOrText(key), Kind: "method"}, m)
		}
	}
}

// declaration adds what a statement declares and returns the names. ok is false when it is no declaration. outer is the node with the word "export".
func (r *reader) declaration(n, outer Syn, scope string) (names []string, ok bool) {
	switch k := n.Kind(); k {
	case "function_declaration", "generator_function_declaration", "function_signature":
		name := n.Field("name").Text()
		r.symbol(Symbol{Name: name, Kind: "function", Scope: scope}, outer)
		return []string{name}, true
	case "class_declaration", "abstract_class_declaration", "class":
		name := n.Field("name").Text()
		if name == "" {
			return nil, true
		}
		r.symbol(Symbol{Name: name, Kind: "class", Scope: scope}, outer)
		r.classMembers(n, name)
		return []string{name}, true
	case "interface_declaration", "type_alias_declaration", "enum_declaration":
		name, only := n.Field("name").Text(), k != "enum_declaration"
		kind, _, _ := strings.Cut(k, "_")
		r.symbol(Symbol{Name: name, Kind: kind, Scope: scope, TypeOnly: &only}, outer)
		return []string{name}, true
	case "ambient_declaration":
		for _, c := range namedOf(n) {
			more, _ := r.declaration(c, outer, scope)
			names = append(names, more...)
		}
		return names, true
	case "lexical_declaration", "variable_declaration":
		list := slices.DeleteFunc(namedOf(n), func(c Syn) bool { return c.Kind() != "variable_declarator" })
		for _, d := range list {
			value, target := d.Field("value"), d.Field("name")
			if requireCall(value) {
				r.addImport("require", firstOf(namedOf(value.Field("arguments"))), value, requireBindings(target), false)
				r.commonJS = true
				continue
			}
			kind, at := "variable", d
			if functions.has(value.Kind()) {
				kind = "function"
			} else if value.Kind() == "class" {
				kind = "class"
			}
			if len(list) == 1 {
				at = outer
			}
			for _, b := range boundNames(target) {
				r.symbol(Symbol{Name: b.name, Kind: kind, Scope: scope}, at)
				names = append(names, b.name)
				if kind == "class" {
					r.classMembers(value, b.name)
				}
			}
		}
		return names, true
	}
	return nil, false
}

func requireBindings(target Syn) []Binding {
	out := []Binding{}
	if target.Kind() == "identifier" {
		return append(out, Binding{Imported: "default", Local: target.Text()})
	}
	for _, c := range namedOf(target) {
		pattern, key := c, ""
		if c.Kind() == "pair_pattern" {
			pattern, key = c.Field("value"), c.Field("key").Text()
		}
		names := boundNames(pattern)
		if len(names) == 0 {
			continue
		}
		b := Binding{Imported: key, Local: names[0].name}
		if c.Kind() != "pair_pattern" {
			b.Imported = b.Local
		}
		if b.Imported != "" && b.Local != "" {
			out = append(out, b)
		}
	}
	return out
}

// clause reads the names of { a as b }.
func clause(n Syn) [][2]string {
	var out [][2]string
	for _, c := range namedOf(n) {
		if c.Is("import_specifier", "export_specifier") {
			name := literalOrText(c.Field("name"))
			alias := name
			if a := c.Field("alias"); a.OK() {
				alias = literalOrText(a)
			}
			out = append(out, [2]string{name, alias})
		}
	}
	return out
}

func (r *reader) statement(n Syn, scope string) {
	switch n.Kind() {
	case "import_statement":
		r.importStatement(n)
		return
	case "export_statement":
		r.exportStatement(n)
		return
	}
	if _, ok := r.declaration(n, n, scope); ok || n.Kind() != "expression_statement" {
		return
	}
	x := firstOf(namedOf(n))
	if x.Kind() == "assignment_expression" {
		r.assignment(x)
	}
	// (function () { … })(), (() => { … })(), !function () { … }(), and UMD wrappers.
	if w := wrapper(x); w.OK() && scope == "" {
		for _, c := range namedOf(w.Field("body")) {
			r.statement(c, "iife")
		}
	}
}

func (r *reader) importStatement(n Syn) {
	r.f.Module = "esm"
	if req := childOf(n, "import_require_clause"); req.OK() {
		r.addImport("require", req.Field("source"), n, []Binding{{"default", firstOf(namedOf(req)).Text()}}, false)
		return
	}
	bindings := []Binding{}
	for c := range childOf(n, "import_clause").NamedChildren() {
		switch c.Kind() {
		case "identifier":
			bindings = append(bindings, Binding{"default", c.Text()})
		case "namespace_import":
			bindings = append(bindings, Binding{"*", firstOf(namedOf(c)).Text()})
		case "named_imports":
			for _, p := range clause(c) {
				bindings = append(bindings, Binding{p[0], p[1]})
			}
		}
	}
	r.addImport("static", n.Field("source"), n, bindings, hasToken(n, "type"))
}

func (r *reader) exportStatement(n Syn) {
	r.f.Module = "esm"
	list, isDefault := childOf(n, "export_clause"), hasToken(n, "default")
	if source := n.Field("source"); source.OK() {
		at := r.addImport("reexport", source, n, []Binding{}, false)
		if ns := childOf(n, "namespace_export"); ns.OK() {
			r.reexport(literalOrText(firstOf(namedOf(ns))), "*", at)
		} else if list.OK() {
			for _, p := range clause(list) {
				r.reexport(p[1], p[0], at)
			}
		} else {
			r.reexport("*", "*", at)
		}
		return
	}
	if list.OK() {
		for _, p := range clause(list) {
			r.export(p[1], p[0])
		}
		return
	}
	if d := n.Field("declaration"); d.OK() {
		names, _ := r.declaration(d, n, "")
		switch {
		case !isDefault:
			for _, name := range names {
				r.export(name, name)
			}
		case len(names) > 0:
			r.export("default", names[0])
		default:
			r.export("default", "default")
			r.symbol(Symbol{Name: "default", Kind: "default"}, n)
		}
		return
	}
	value := n.Field("value")
	if value.Kind() == "identifier" {
		r.export("default", value.Text())
		return
	}
	name, isClass := value.Field("name").Text(), value.Kind() == "class"
	switch {
	case name != "" && isClass:
		r.symbol(Symbol{Name: name, Kind: "class"}, n)
		r.classMembers(value, name)
	case name != "" && functions.has(value.Kind()):
		r.symbol(Symbol{Name: name, Kind: "function"}, n)
	default:
		r.symbol(Symbol{Name: "default", Kind: "default"}, n)
	}
	if name == "" || !r.topLevel.has(name) {
		name = "default"
	}
	r.export("default", name)
}

// wrapper is the function of an expression that defines and calls one at once.
func wrapper(x Syn) Syn {
	for x.Is("parenthesized_expression", "unary_expression") {
		x = firstOf(namedOf(x))
	}
	if x.Kind() != "call_expression" {
		return Syn{}
	}
	f := x.Field("function")
	if f.Kind() == "member_expression" {
		if p := f.Field("property").Text(); p == "call" || p == "apply" {
			f = f.Field("object")
		}
	}
	for f.Kind() == "parenthesized_expression" {
		f = firstOf(namedOf(f))
	}
	if !functions.has(f.Kind()) || f.Field("body").Kind() != "statement_block" {
		return Syn{}
	}
	return f
}

// assignment reads module.exports = … and exports.name = ….
func (r *reader) assignment(x Syn) {
	left, right := x.Field("left").Text(), x.Field("right")
	m := commonName.FindStringSubmatch(left)
	if m == nil || left == "exports" {
		return
	}
	r.commonJS = true
	add := func(name string, value Syn) {
		if value.Is("identifier", "shorthand_property_identifier") {
			r.export(name, value.Text())
		} else {
			r.f.Exports = append(r.f.Exports, Export{Name: name})
		}
	}
	if m[1] != "" {
		add(m[1], right)
		return
	}
	add("default", right)
	if right.Kind() != "object" {
		return
	}
	for _, p := range namedOf(right) {
		switch p.Kind() {
		case "shorthand_property_identifier":
			add(p.Text(), p)
		case "pair":
			add(literalOrText(p.Field("key")), p.Field("value"))
		case "method_definition":
			add(p.Field("name").Text(), Syn{})
		}
	}
}

// enclosing is the name of the smallest symbol around a place, or nil.
func (r *reader) enclosing(at int) *string {
	i, _ := slices.BinarySearchFunc(r.order, at+1, func(s Symbol, at int) int { return cmp.Compare(s.Span.Start, at) })
	best := -1
	// Spans are nested or apart, so the last one that starts before the place and still covers it is the smallest.
	for i--; i >= 0 && r.reach[i] > at; i-- {
		if s := r.order[i].Span; best >= 0 && s != r.order[best].Span {
			break
		} else if at < s.End {
			best = i
		}
	}
	if best < 0 {
		return nil
	}
	return &r.order[best].Name
}

func same(a *string, b string) bool { return a != nil && *a == b }

func optionalKey(s *string) string {
	if s == nil {
		return "-"
	}
	return "+" + *s
}

func (r *reader) call(n Syn, status string, callee ...string) {
	from := r.enclosing(n.Start())
	key := strings.Join(append([]string{optionalKey(from), status}, callee...), "\x00")
	if i, ok := r.calls[key]; ok {
		r.f.Calls[i].Count++
		return
	}
	r.calls[key] = len(r.f.Calls)
	r.f.Calls = append(r.f.Calls, Call{Callee: callee, Count: 1, From: from, Span: spanOf(n), Status: status})
}

// use notes a module-level name that is read, passed on or named as a type. Without it a changed constant would seem to affect nothing.
func (r *reader) use(n Syn) { r.useName(n.Text(), n) }

func (r *reader) useName(name string, n Syn) {
	from := r.enclosing(n.Start())
	if same(from, name) || from != nil && strings.HasPrefix(*from, name+".") {
		return
	}
	if key := optionalKey(from) + "\x00" + name; !r.uses.has(key) {
		r.uses.add(key)
		r.f.Uses = append(r.f.Uses, Use{From: from, Name: name, Span: spanOf(n)})
	}
}

// condition reads the HTTP method and the handlers that apply to a path condition from the expression around it.
func (r *reader) condition(n Syn) (method *string, handlers []string) {
	handlers = []string{}
	top := n
	for ; top.Parent().OK(); top = top.Parent() {
		up := top.Parent()
		if up.Kind() == "parenthesized_expression" {
			continue
		}
		op := ""
		if up.Kind() == "binary_expression" {
			op = up.Field("operator").Kind()
		}
		if op != "&&" && op != "||" {
			break
		}
		if op == "&&" {
			other := up.Field("left")
			if other == top {
				other = up.Field("right")
			}
			text := other.Text()
			if !strings.Contains(text, "method") || strings.Contains(text, "||") {
				continue
			}
			if m := routeMethod.Find(text); m != nil {
				found := upper(m.Groups[1].Text + m.Groups[2].Text)
				method = &found
			}
		}
	}
	// The branch this condition guards names the handler.
	up := top.Parent()
	if up.Kind() != "if_statement" || up.Field("condition") != top {
		return method, handlers
	}
	var collect func(Syn)
	collect = func(c Syn) {
		if f := c.Field("function"); c.Kind() == "call_expression" && f.Kind() == "identifier" {
			if name := f.Text(); (r.imported.has(name) || r.topLevel.has(name)) && !slices.Contains(handlers, name) {
				handlers = append(handlers, name)
			}
		}
		if !functions.has(c.Kind()) {
			for x := range c.NamedChildren() {
				collect(x)
			}
		}
	}
	collect(up.Field("consequence"))
	return method, handlers
}

func (r *reader) route(match, path string, n Syn) {
	method, handlers := r.condition(n)
	r.f.Routes = append(r.f.Routes, RouteFact{Basis: "condition", From: r.enclosing(n.Start()), Handlers: handlers, Match: match, Method: method, Path: cleanRoute(path), Span: spanOf(n)})
}

// scopes are the local names of the functions around a place, the innermost first.
type scopes struct {
	names set
	outer *scopes
}

func (s *scopes) has(name string) bool {
	for ; s != nil; s = s.outer {
		if s.names.has(name) {
			return true
		}
	}
	return false
}

func (r *reader) known(name string) bool { return r.imported.has(name) || r.topLevel.has(name) }

func (r *reader) walk(n Syn, sc *scopes) {
	inner, kind := sc, n.Kind()
	if functions.has(kind) {
		wraps := sc == nil && slices.ContainsFunc(r.wrapped, func(s Span) bool { return s.Start > n.Start() && s.End <= n.End() })
		if wraps {
			names := set{}
			names.bind(n.Field("parameters"))
			inner = &scopes{names, sc}
		} else {
			inner = &scopes{localNames(n), sc}
		}
	}
	switch kind {
	case "call_expression":
		r.callExpression(n, n.Field("function"), sc)
	case "new_expression":
		r.callExpression(n, n.Field("constructor"), sc)
	case "binary_expression":
		if op := n.Field("operator").Kind(); op == "===" || op == "==" {
			for _, side := range [][2]string{{"left", "right"}, {"right", "left"}} {
				b := n.Field(side[1])
				if v, _ := Literal(b); strings.HasPrefix(v, "/") && pathName.MatchString(n.Field(side[0]).Text()) {
					r.route("exact", v, n)
					r.consumed[b.i] = true
				}
			}
		}
	case "object":
		r.object(n)
	case "comment":
		for _, m := range mentions(n.Text()) {
			at := n.Start() + m.at
			r.f.Paths = append(r.f.Paths, Mention{Basis: "comment", Value: m.value, Span: Span{Start: at, End: at + len(m.value)}})
		}
	case "variable_declarator":
		for _, b := range boundNames(n.Field("name")) {
			r.declared[b.node.i] = true
		}
	case "function_declaration", "generator_function_declaration", "function_signature", "class_declaration", "abstract_class_declaration", "interface_declaration", "type_alias_declaration", "enum_declaration":
		if name := n.Field("name"); name.OK() {
			r.declared[name.i] = true
		}
	case "identifier", "shorthand_property_identifier", "type_identifier":
		if text := n.Text(); !r.declared[n.i] && r.topLevel.has(text) && !r.imported.has(text) && !n.Parent().Is("export_statement", "export_specifier") && !sc.has(text) {
			r.use(n)
		}
		return
	}
	if kind == "string" || kind == "template_string" || isPlus(n) {
		r.text(n)
	}
	for c := range n.NamedChildren() {
		r.walk(c, inner)
	}
}

// hasText tells whether flatten finds a text. It remembers the answer, because a long + chain asks for each of its parts.
func (r *reader) hasText(n Syn) bool {
	switch {
	case n.Is("string", "template_string"):
		return true
	case n.Kind() == "parenthesized_expression":
		list := namedOf(n)
		return len(list) == 1 && r.hasText(list[0])
	case !isPlus(n):
		return false
	}
	known, seen := r.textual[n.i]
	if !seen {
		known = r.hasText(n.Field("left")) || r.hasText(n.Field("right"))
		r.textual[n.i] = known
	}
	return known
}

// text reads a string that may be a query, a route or a path.
func (r *reader) text(n Syn) {
	up := n.Parent()
	if r.consumed[n.i] || isPlus(up) && r.hasText(up) || !r.hasText(n) {
		return
	}
	value, _ := flatten(n)
	if q := queryTables(value); q != nil {
		q.Partial, q.From, q.Span = strings.Contains(value, hole), r.enclosing(n.Start()), spanOf(n)
		r.f.Queries = append(r.f.Queries, *q)
		return
	}
	if hasSpace(value) {
		return
	}
	if routeStart.MatchString(value) {
		inFetch := up.Kind() == "arguments" && fetchName.MatchString(up.Parent().Field("function").Text())
		r.f.RouteRefs = append(r.f.RouteRefs, RouteRef{From: r.enclosing(n.Start()), InFetch: inFetch, Path: cleanRoute(value), Span: spanOf(n)})
		return
	}
	if len(value) >= 400 && units(value) >= 400 || up.Is("import_statement", "export_statement") {
		return
	}
	for _, m := range mentions(value) {
		if m.at == 0 {
			r.f.Paths = append(r.f.Paths, Mention{Basis: "literal", Value: m.value, Span: spanOf(n)})
		}
	}
}

func (r *reader) callExpression(n, f Syn, sc *scopes) {
	if !f.OK() {
		return
	}
	var first Syn
	if args := n.Field("arguments"); args.Kind() == "arguments" {
		first = firstOf(namedOf(args))
	}
	value, isText := Literal(first)
	switch name := f.Text(); f.Kind() {
	case "import":
		if first.OK() {
			r.consumed[first.i] = true
		}
		if !r.starts[n.Start()] {
			r.addImport("dynamic", first, n, []Binding{}, false)
		}
	case "identifier":
		r.declared[f.i] = true
		if name == "require" {
			if first.OK() {
				r.consumed[first.i] = true
			}
			if !sc.has(name) {
				if !r.starts[n.Start()] {
					r.addImport("require", first, n, []Binding{}, false)
					r.commonJS = true
				}
				return
			}
		}
		if sc.has(name) {
			return
		}
		if r.known(name) {
			r.call(n, "known", name)
		} else if !globals.has(name) {
			r.call(n, "undeclared", name)
		}
		if value != "" && isText && (name == "test" || name == "it" || name == "check" || name == "describe") {
			r.f.Tests = append(r.f.Tests, TestCase{Title: cut(value, 300), Span: spanOf(n)})
		}
	case "member_expression":
		r.member(n, f, first, sc)
	}
}

func (r *reader) member(n, f, first Syn, sc *scopes) {
	object, prop := f.Field("object"), f.Field("property").Text()
	name := object.Text()
	switch {
	case object.Kind() == "this":
		owner, _, _ := strings.Cut(Text(r.enclosing(n.Start())), ".")
		if owner != "" && r.names.has(owner+"."+prop) {
			r.call(n, "known", owner, prop)
		} else {
			r.f.valueCall(prop)
		}
	case object.Kind() == "identifier" && !sc.has(name) && r.known(name):
		r.call(n, "known", name, prop)
	case object.Kind() != "identifier" || sc.has(name) || !globals.has(name):
		r.f.valueCall(prop)
	}
	// path.startsWith("/api/x/")
	if value, _ := Literal(first); prop == "startsWith" && strings.HasPrefix(value, "/") && pathName.MatchString(name) {
		r.route("prefix", value, n)
		r.consumed[first.i] = true
	}
	var re Syn
	if object.Kind() == "regex" && first.OK() && (prop == "exec" || prop == "test") && pathName.MatchString(first.Text()) {
		re = object
	} else if prop == "match" && first.Kind() == "regex" && pathName.MatchString(name) {
		re = first
	}
	if re.OK() {
		if route := routeOfRegex(re.Text()); route != "" {
			r.route("template", route, n)
		}
	}
}

// object reads a row of a route table. { method, path } handed to a function is a request. Only a handler makes it a route there.
func (r *reader) object(n Syn) {
	pairs := map[string]Syn{}
	for _, c := range namedOf(n) {
		if c.Kind() == "pair" {
			pairs[literalOrText(c.Field("key"))] = c.Field("value")
		}
	}
	var at Syn
	for _, k := range []string{"path", "pattern", "route"} {
		if at = pairs[k]; at.OK() {
			break
		}
	}
	value, _ := Literal(at)
	handler, method := pairs["handler"], pairs["method"]
	if !strings.HasPrefix(value, "/") || !handler.OK() && (!method.OK() || n.Parent().Kind() == "arguments") {
		return
	}
	x := RouteFact{Basis: "table", From: r.enclosing(n.Start()), Handlers: []string{}, Match: "exact", Path: cleanRoute(colonName.ReplaceAllLiteralString(value, "{}")), Span: spanOf(n)}
	if strings.Contains(value, "{") || colonName.MatchString(value) {
		x.Match = "template"
	}
	if v, ok := Literal(method); ok {
		v = upper(v)
		x.Method = &v
	}
	if handler.OK() {
		if name := literalOrText(handler); plainName.MatchString(name) {
			x.Handlers = append(x.Handlers, name)
		}
	}
	r.f.Routes = append(r.f.Routes, x)
	r.consumed[at.i] = true
}

func syntaxErrors(root Syn) []SyntaxError {
	out := []SyntaxError{}
	var find func(Syn)
	find = func(n Syn) {
		switch {
		case !n.HasError() && !n.Missing() || len(out) == 20:
		case n.Missing():
			out = append(out, SyntaxError{Code: "missing-token", Span: spanOf(n)})
		case n.Kind() == "ERROR":
			out = append(out, SyntaxError{Code: "syntax-error", Span: spanOf(n)})
		default:
			for c := range n.Children() {
				find(c)
			}
		}
	}
	if root.HasError() {
		find(root)
	}
	return out
}

// quoted compares names as JSON texts, because the order of two symbols at one place once came from their JSON.
func quoted(s string) string {
	b, _ := wire.AppendString(nil, s)
	return string(b)
}

func newReader(f *Facts) *reader {
	return &reader{f: f, imported: set{}, topLevel: set{}, names: set{}, starts: map[int]bool{}, calls: map[string]int{}, uses: set{}, declared: map[int32]bool{}, consumed: map[int32]bool{}, textual: map[int32]bool{}}
}

// ready makes the symbols easy to find by place and by name. No symbol is added after it.
func (r *reader) ready() {
	r.order = slices.Clone(r.f.Symbols)
	slices.SortStableFunc(r.order, func(a, b Symbol) int {
		return cmp.Or(cmp.Compare(a.Span.Start, b.Span.Start), cmp.Compare(b.Span.End, a.Span.End))
	})
	end := 0
	for _, s := range r.order {
		end = max(end, s.Span.End)
		r.reach = append(r.reach, end)
		r.names.add(s.Name)
		if s.Scope == "iife" {
			r.wrapped = append(r.wrapped, s.Span)
		}
	}
}

func javaScript(text, language string, f *Facts) {
	tree, _ := Parse(text, language)
	root := tree.Root()
	f.Module = "script"
	r := newReader(f)

	// Pass 1: module-level structure. A function that wraps the whole file is module level too.
	for _, n := range namedOf(root) {
		r.statement(n, "")
	}

	// Pass 2: everything inside, with lexical scopes.
	r.ready()
	for _, i := range f.Imports {
		r.starts[i.Span.Start] = true
	}
	r.walk(root, nil)
	f.Errors = syntaxErrors(root)

	local := set{}
	for _, x := range f.Exports {
		if x.Local != nil {
			local.add(*x.Local)
		}
	}
	for i := range f.Symbols {
		f.Symbols[i].Exported = local.has(f.Symbols[i].Name) && f.Symbols[i].Name != ""
	}
	if f.Module != "esm" && r.commonJS {
		f.Module = "cjs"
	}
	f.sort()
}

// sort puts every list in the order of the text. Imports are named by position, so exports move with them.
func (f *Facts) sort() {
	order := make([]int, len(f.Imports))
	for i := range order {
		order[i] = i
	}
	slices.SortStableFunc(order, func(a, b int) int { return compareSpans(f.Imports[a].Span, f.Imports[b].Span) })
	moved, imports := make([]int, len(order)), make([]Import, len(order))
	for now, old := range order {
		moved[old], imports[now] = now, f.Imports[old]
	}
	f.Imports = imports
	for i := range f.Exports {
		if from := f.Exports[i].From; from != nil {
			*from = moved[*from]
		}
	}
	// Only symbols can share a place, as the names of one pattern do.
	slices.SortStableFunc(f.Symbols, func(a, b Symbol) int {
		return cmp.Or(compareSpans(a.Span, b.Span), wire.Compare(quoted(a.Name), quoted(b.Name)))
	})
	slices.SortStableFunc(f.Calls, func(a, b Call) int { return compareSpans(a.Span, b.Span) })
	slices.SortStableFunc(f.Routes, func(a, b RouteFact) int { return compareSpans(a.Span, b.Span) })
	slices.SortStableFunc(f.RouteRefs, func(a, b RouteRef) int { return compareSpans(a.Span, b.Span) })
	slices.SortStableFunc(f.Queries, func(a, b Query) int { return compareSpans(a.Span, b.Span) })
	slices.SortStableFunc(f.Paths, func(a, b Mention) int { return compareSpans(a.Span, b.Span) })
	slices.SortStableFunc(f.Tests, func(a, b TestCase) int { return compareSpans(a.Span, b.Span) })
}
