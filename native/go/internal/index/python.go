package index

import (
	"slices"
	"strings"
)

// Facts of Python from syntax trees. They depend on the text only. Nothing is evaluated or imported. Where a name leads is
// decided in link_python.go.
//
// A name follows the rules of Python: whatever a function binds anywhere in its body is local to all of it, and a class
// body hides its names from its methods. A call on a value, such as "x.save()" or "table[key]()", is counted and never guessed.

var pythonBuiltins = setOf(`ArithmeticError AssertionError AttributeError BaseException BaseExceptionGroup BlockingIOError BrokenPipeError BufferError BytesWarning ChildProcessError ConnectionAbortedError ConnectionError ConnectionRefusedError ConnectionResetError DeprecationWarning EOFError Ellipsis EncodingWarning EnvironmentError Exception ExceptionGroup False FileExistsError FileNotFoundError FloatingPointError FutureWarning GeneratorExit IOError ImportError ImportWarning IndentationError IndexError InterruptedError IsADirectoryError KeyError KeyboardInterrupt LookupError MemoryError ModuleNotFoundError NameError None NotADirectoryError NotImplemented NotImplementedError OSError OverflowError PendingDeprecationWarning PermissionError ProcessLookupError PythonFinalizationError RecursionError ReferenceError ResourceWarning RuntimeError RuntimeWarning StopAsyncIteration StopIteration SyntaxError SyntaxWarning SystemError SystemExit TabError TimeoutError True TypeError UnboundLocalError UnicodeDecodeError UnicodeEncodeError UnicodeError UnicodeTranslateError UnicodeWarning UserWarning ValueError Warning ZeroDivisionError
	__build_class__ __debug__ __import__ abs aiter all anext any ascii bin bool breakpoint bytearray bytes callable chr classmethod compile complex copyright credits delattr dict dir divmod enumerate eval exec exit filter float format frozenset getattr globals hasattr hash help hex id input int isinstance issubclass iter len license list locals map max memoryview min next object oct open ord pow print property quit range repr reversed round set setattr slice sorted staticmethod str sum super tuple type vars zip
	__name__ __file__ __doc__ __package__ __spec__ __path__ __loader__ __builtins__ __annotations__ reveal_type`)

var comprehensions = setOf("list_comprehension set_comprehension dictionary_comprehension generator_expression")

// inFunctions stands between a function and a name that it imports, as in the qualified names of Python.
const inFunctions = ".<locals>."

// pyBinding says how a scope binds a name.
type pyBinding uint8

const (
	pyValue  pyBinding = iota + 1 // anything that only a run can tell
	pyDef                         // a function or class that is defined here
	pyImport                      // an import, and nothing else
)

type pyScope struct {
	up      *pyScope
	class   string // the symbol of the class whose body this is
	self    string // the first parameter of a method, which stands for the class selfOf
	selfOf  string
	names   map[string]pyBinding
	globals set
	outer   set    // names of a "nonlocal" statement
	symbol  string // the symbol around a function, for the names of its imports
}

func newScope(up *pyScope, symbol string) *pyScope {
	return &pyScope{up: up, names: map[string]pyBinding{}, globals: set{}, outer: set{}, symbol: symbol}
}

type pyReader struct {
	*reader
	module    *pyScope
	callables set                   // functions, classes and methods
	modules   map[*pyScope][]string // what plain imports bind, with the whole path
}

func pythonFacts(text string, f *Facts) {
	tree, _ := Parse(text, "python")
	root := tree.Root()
	f.Module = "python"
	r := &pyReader{reader: newReader(f), callables: set{}, modules: map[*pyScope][]string{}}
	r.symbols(root, "")
	r.exported(root)
	r.ready()
	r.module = newScope(nil, "")
	r.collect(root, r.module)
	r.children(root, r.module)
	f.Errors = syntaxErrors(root)
	mentionsIn(root, f)
	f.sort()
}

// mentionsIn finds paths in comments and strings.
func mentionsIn(root Syn, f *Facts) {
	for n := range root.All() {
		basis := ""
		switch n.Kind() {
		case "comment", "line_comment", "block_comment":
			basis = "comment"
		case "string_content":
			basis = "literal"
		default:
			continue
		}
		for _, m := range mentionFacts(n.Text(), basis) {
			m.Span.Start += n.Start()
			m.Span.End += n.Start()
			f.Paths = append(f.Paths, m)
		}
	}
}

// symbols finds the definitions at module level and in classes, also below "if" and "try".
func (r *pyReader) symbols(n Syn, prefix string) {
	for _, x := range namedOf(n) {
		switch x.Kind() {
		case "decorated_definition":
			r.definition(x.Field("definition"), x, prefix)
		case "function_definition", "class_definition":
			r.definition(x, x, prefix)
		case "expression_statement":
			for _, a := range namedOf(x) {
				for ; a.Kind() == "assignment" && prefix == ""; a = a.Field("right") {
					r.variables(a.Field("left"), x)
				}
			}
		case "type_alias_statement":
			if name := childOf(x.Field("left"), "identifier"); name.OK() && prefix == "" {
				r.symbol(Symbol{Name: name.Text(), Kind: "type"}, x)
			}
		case "if_statement", "elif_clause", "else_clause", "try_statement", "except_clause", "finally_clause", "with_statement", "block":
			r.symbols(x, prefix)
		}
	}
}

func (r *pyReader) variables(target, statement Syn) {
	switch target.Kind() {
	case "identifier":
		// A second value for one name is no second definition.
		if name := target.Text(); !slices.ContainsFunc(r.f.Symbols, func(s Symbol) bool { return s.Name == name && s.Kind == "variable" }) {
			r.symbol(Symbol{Name: name, Kind: "variable"}, statement)
		}
	case "pattern_list", "tuple_pattern", "list_pattern":
		for _, x := range namedOf(target) {
			r.variables(x, statement)
		}
	}
}

func decorators(outer Syn) (names []string) {
	for _, d := range namedOf(outer) {
		if d.Kind() == "decorator" {
			names = append(names, strings.TrimSpace(strings.TrimPrefix(d.Text(), "@")))
		}
	}
	return names
}

func (r *pyReader) definition(n, outer Syn, prefix string) {
	name := n.Field("name").Text()
	if name == "" {
		return
	}
	s := Symbol{Name: prefix + name, Kind: "function"}
	if n.Kind() == "class_definition" {
		s.Kind = "class"
		r.callables.add(s.Name)
		r.symbol(s, outer)
		r.symbols(n.Field("body"), s.Name+".")
		return
	}
	if prefix != "" {
		s.Kind = "method"
	}
	if outer != n {
		for _, d := range decorators(outer) {
			// These repeat a name for one definition, so they are no second one.
			if d == "overload" || strings.HasSuffix(d, ".overload") {
				s.Kind = "overload"
			} else if d == name+".setter" || d == name+".deleter" || d == name+".getter" {
				s.Kind = "accessor"
			}
		}
	}
	r.callables.add(s.Name)
	r.symbol(s, outer)
	if r.f.Role == "test" && isPythonTest(prefix, name) {
		r.f.Tests = append(r.f.Tests, TestCase{Title: s.Name, Span: spanOf(outer)})
	}
}

func isPythonTest(prefix, name string) bool {
	return strings.HasPrefix(name, "test") && (prefix == "" || strings.Contains(prefix, "Test") && strings.Count(prefix, ".") == 1)
}

// exported follows "__all__" when it is a plain list, and otherwise the leading underscore.
func (r *pyReader) exported(root Syn) {
	var all set
	for _, x := range namedOf(root) {
		a := childOf(x, "assignment")
		if x.Kind() != "expression_statement" || a.Field("left").Text() != "__all__" {
			continue
		}
		all = set{}
		for _, s := range namedOf(a.Field("right")) {
			if s.Kind() == "string" {
				all.add(childOf(s, "string_content").Text())
			}
		}
	}
	for i := range r.f.Symbols {
		s := &r.f.Symbols[i]
		s.Exported = true
		for k, part := range strings.Split(s.Name, ".") {
			switch {
			case k == 0 && all != nil:
				s.Exported = all.has(part)
			case strings.HasPrefix(part, "_") && (k == 0 || !strings.HasSuffix(part, "__")):
				s.Exported = false
			}
		}
	}
}

// bind adds a name to a scope. A name with two kinds of binding is a value: only a run can tell which one it has.
func (s *pyScope) bind(name string, how pyBinding) {
	if name == "" {
		return
	}
	if old, seen := s.names[name]; seen && old != how {
		how = pyValue
	}
	s.names[name] = how
}

// collect finds what the statements of one scope bind. It does not enter other scopes.
func (r *pyReader) collect(n Syn, s *pyScope) {
	r.bindings(n, s, false)
	for name := range s.globals {
		delete(s.names, name)
	}
	for name := range s.outer {
		delete(s.names, name)
	}
}

func (r *pyReader) bindings(n Syn, s *pyScope, walrusOnly bool) {
	for c := range n.NamedChildren() {
		kind := c.Kind()
		if walrusOnly && kind != "named_expression" {
			if kind != "lambda" {
				r.bindings(c, s, true)
			}
			continue
		}
		switch kind {
		case "function_definition", "class_definition":
			s.bind(c.Field("name").Text(), pyDef)
			continue
		case "lambda":
			continue
		case "global_statement", "nonlocal_statement":
			names := s.globals
			if kind == "nonlocal_statement" {
				names = s.outer
			}
			for _, v := range namedOf(c) {
				names.add(v.Text())
			}
			continue
		case "import_statement", "import_from_statement", "future_import_statement":
			for _, b := range importedNames(c) {
				if b.Local == "*" {
					continue
				}
				if b.Imported == "*" {
					head, _, _ := strings.Cut(b.Local, ".")
					r.modules[s] = append(r.modules[s], b.Local)
					s.bind(head, pyImport)
				} else {
					s.bind(b.Local, pyImport)
				}
			}
			continue
		case "assignment", "augmented_assignment", "for_statement", "type_alias_statement":
			s.targets(c.Field("left"), s.up == nil && (kind == "assignment" || kind == "type_alias_statement"))
		case "named_expression":
			s.bind(c.Field("name").Text(), pyValue)
		case "as_pattern":
			s.targets(c.Field("alias"), false)
			if c.Parent().Kind() == "case_pattern" { // "case P() as x" has no field for x
				if list := namedOf(c); len(list) > 1 {
					s.targets(list[len(list)-1], false)
				}
			}
		case "case_pattern":
			if d := firstOf(namedOf(c)); d.Kind() == "dotted_name" && d.Text() != "_" && !strings.Contains(d.Text(), ".") {
				s.bind(d.Text(), pyValue)
			}
		case "keyword_pattern":
			for i, d := range namedOf(c) {
				if i > 0 && d.Kind() == "dotted_name" && !strings.Contains(d.Text(), ".") {
					s.bind(d.Text(), pyValue)
				}
			}
		case "splat_pattern":
			s.bind(childOf(c, "identifier").Text(), pyValue)
		}
		r.bindings(c, s, comprehensions.has(kind))
	}
}

// targets binds the names on the left of an assignment. "definition" is true for module level, where they are symbols.
func (s *pyScope) targets(n Syn, definition bool) {
	switch n.Kind() {
	case "identifier":
		how := pyValue
		if definition {
			how = pyDef
		}
		s.bind(n.Text(), how)
	case "attribute", "subscript", "":
	default:
		for _, x := range namedOf(n) {
			s.targets(x, definition)
		}
	}
}

// importedNames are the names that one statement binds. A plain "import a.b" binds "a" in Python. Here it keeps the whole
// path, because "a.b.f()" says which module it means.
func importedNames(n Syn) []Binding {
	var out []Binding
	from := n.Kind() != "import_statement"
	module := n.Field("module_name")
	for _, x := range namedOf(n) {
		b := Binding{Imported: "*"}
		switch {
		case from && x == module:
			continue
		case x.Kind() == "wildcard_import":
			b.Local = "*"
		case x.Kind() == "aliased_import":
			b.Local = x.Field("alias").Text()
			if from {
				b.Imported = dottedText(x.Field("name"))
			}
		case x.Kind() == "dotted_name":
			b.Local = dottedText(x)
			if from {
				b.Imported = b.Local
			}
		default:
			continue
		}
		out = append(out, b)
	}
	return out
}

// dottedText is a dotted name without the spaces and line ends that Python allows in it.
func dottedText(n Syn) string {
	if n.Kind() == "identifier" {
		return n.Text()
	}
	var parts []string
	for _, x := range namedOf(n) {
		if x.Kind() == "identifier" {
			parts = append(parts, x.Text())
		}
	}
	return strings.Join(parts, ".")
}

func (r *pyReader) importStatement(n Syn, s *pyScope) {
	prefix := ""
	if s != r.module {
		prefix = s.symbol + inFunctions
	}
	add := func(spec string, at Syn, list []Binding) {
		for i := range list {
			list[i].Local = prefix + list[i].Local
		}
		r.f.Imports = append(r.f.Imports, Import{Kind: "static", Bindings: list, Span: spanOf(at), Specifier: &spec})
	}
	names := importedNames(n)
	switch n.Kind() {
	case "future_import_statement": // it changes the compiler and brings no name
		return
	case "import_from_statement":
		m := n.Field("module_name")
		spec := dottedText(m)
		if m.Kind() == "relative_import" {
			spec = strings.Join(strings.Fields(childOf(m, "import_prefix").Text()), "") + dottedText(childOf(m, "dotted_name"))
		}
		if spec != "" && len(names) > 0 {
			add(spec, n, names)
		}
	default:
		i := 0
		for _, x := range namedOf(n) {
			name := x
			if x.Kind() == "aliased_import" {
				name = x.Field("name")
			} else if x.Kind() != "dotted_name" {
				continue
			}
			add(dottedText(name), x, names[i:i+1])
			i++
		}
	}
}

// pyName is what a name stands for at one place.
type pyName struct {
	how    pyBinding // 0 for a name that nothing binds
	scope  *pyScope
	global bool
}

func (r *pyReader) find(name string, s *pyScope) pyName {
	for at := s; at != nil; at = at.up {
		if at.class != "" && at != s { // the names of a class body are not visible in its methods
			continue
		}
		if at.globals.has(name) {
			at = r.module
		}
		if how, ok := at.names[name]; ok {
			return pyName{how, at, at == r.module}
		}
	}
	return pyName{}
}

// chain is "a.b.c" as its parts, or nil when anything but names is in it.
func chain(n Syn) []string {
	var parts []string
	for ; n.Kind() == "attribute"; n = n.Field("object") {
		parts = append(parts, n.Field("attribute").Text())
	}
	if n.Kind() != "identifier" {
		return nil
	}
	parts = append(parts, n.Text())
	slices.Reverse(parts)
	return parts
}

// importOf splits a chain into the import that it starts with and the rest. ok is false when no import fits.
func (r *pyReader) importOf(parts []string, x pyName) (head, rest string, ok bool) {
	head = parts[0]
	whole := strings.Join(parts, ".")
	list := r.modules[x.scope]
	single := true
	best := ""
	for _, d := range list {
		if first, _, _ := strings.Cut(d, "."); first == parts[0] {
			single = false
			if (whole == d || strings.HasPrefix(whole, d+".")) && len(d) > len(best) {
				best = d
			}
		}
	}
	if best != "" {
		head = best
	} else if !single {
		return "", "", false // "import a.b" and then "a.c": what loads a.c is not in this statement
	}
	rest = strings.TrimPrefix(strings.TrimPrefix(whole, head), ".")
	if !x.global {
		head = x.scope.symbol + inFunctions + head
	}
	return head, rest, true
}

// callee is what a chain of names stands for, as the parts of a call. No parts and known false: only a run can tell.
func (r *pyReader) callee(parts []string, s *pyScope) (callee []string, status string, known bool) {
	x := r.find(parts[0], s)
	switch {
	case x.how == 0 && pythonBuiltins.has(parts[0]):
		return nil, "", !(len(parts) > 1 || slices.Contains([]string{"eval", "exec"}, parts[0]))
	case x.how == 0 && len(parts) == 1:
		return parts, "undeclared", true
	case x.how == pyImport:
		if head, rest, ok := r.importOf(parts, x); !ok {
			return nil, "", false
		} else if rest != "" {
			return []string{head, rest}, "known", true
		} else {
			return []string{head}, "known", true
		}
	case x.how != 0 && x.scope.self == parts[0] && x.scope.selfOf != "" && len(parts) == 2:
		if r.callables.has(x.scope.selfOf + "." + parts[1]) {
			return []string{x.scope.selfOf, parts[1]}, "known", true
		}
		return nil, "", false // it can come from a base class or from a value
	case x.how == pyDef && x.global:
		name := strings.Join(parts, ".")
		if len(parts) == 1 {
			return parts, "known", true
		} else if r.callables.has(name) {
			return []string{parts[0], strings.Join(parts[1:], ".")}, "known", true
		}
	case x.how == pyDef && len(parts) == 1:
		return nil, "", true // a function inside this one, which is part of the same symbol
	case x.how == pyValue && x.global && len(parts) == 1 && r.names.has(parts[0]):
		return parts, "known", true // the linker sees both definitions and says that it is ambiguous
	}
	return nil, "", false
}

func (r *pyReader) children(n Syn, s *pyScope) {
	for c := range n.NamedChildren() {
		r.walk(c, s)
	}
}

func (r *pyReader) function(n Syn, s *pyScope) {
	params, body := n.Field("parameters"), n.Field("body")
	for _, p := range namedOf(params) {
		r.walk(p.Field("type"), s)
		r.walk(p.Field("value"), s)
	}
	r.walk(n.Field("return_type"), s)
	in := newScope(s, Text(r.enclosing(n.Start())))
	if body.Kind() == "block" {
		r.collect(body, in)
	}
	first := true
	for _, p := range namedOf(params) {
		name := p
		if q := p.Field("name"); q.OK() {
			name = q
		} else if !p.Is("identifier") {
			name = childOf(p, "identifier")
			if splat := firstOf(namedOf(p)); !name.OK() && splat.OK() {
				name = childOf(splat, "identifier") // "*args: T"
			}
		}
		if first && p.Is("identifier", "typed_parameter") && s.class != "" && n.Kind() == "function_definition" {
			if !slices.Contains(decorators(n.Parent()), "staticmethod") && in.names[name.Text()] == 0 {
				in.self, in.selfOf = name.Text(), s.class
			}
		}
		first = false
		in.bind(name.Text(), pyValue)
	}
	r.walk(body, in)
}

func (r *pyReader) walk(n Syn, s *pyScope) {
	switch n.Kind() {
	case "", "comment", "global_statement", "nonlocal_statement", "import_prefix":
	case "import_statement", "import_from_statement", "future_import_statement":
		r.importStatement(n, s)
	case "function_definition", "lambda":
		r.function(n, s)
	case "class_definition":
		r.walk(n.Field("superclasses"), s)
		in := newScope(s, Text(r.enclosing(n.Start())))
		in.class = "."
		// Only a class that is a symbol has methods that a call can name.
		if name := n.Field("name").Text(); s == r.module {
			in.class = name
		} else if s.class != "" && s.class != "." {
			in.class = s.class + "." + name
		}
		if !r.callables.has(in.class) {
			in.class = "."
		}
		r.collect(n.Field("body"), in)
		r.children(n.Field("body"), in)
	case "keyword_argument":
		r.walk(n.Field("value"), s)
	case "call":
		r.callExpression(n, s)
	case "attribute":
		if parts := chain(n); parts != nil {
			r.reference(parts, n, s)
		} else {
			r.walk(n.Field("object"), s)
		}
	case "identifier":
		r.reference([]string{n.Text()}, n, s)
	default:
		if comprehensions.has(n.Kind()) {
			in := newScope(s, "")
			for _, c := range namedOf(n) {
				if c.Kind() == "for_in_clause" {
					in.targets(c.Field("left"), false)
				}
			}
			s = in
		}
		r.children(n, s)
	}
}

func (r *pyReader) callExpression(n Syn, s *pyScope) {
	f := n.Field("function")
	if parts := chain(f); parts == nil {
		r.f.valueCall(f.Field("attribute").Text())
		r.walk(f, s)
	} else if !r.dynamicImport(n, parts, s) {
		callee, status, known := r.callee(parts, s)
		if !known {
			if len(parts) == 1 {
				r.f.valueCall("")
			} else {
				r.f.valueCall(parts[len(parts)-1])
			}
			r.reference(parts, f, s)
		} else if callee != nil {
			r.call(n, status, callee...)
		}
	}
	r.walk(n.Field("arguments"), s)
}

// dynamicImport reads "importlib.import_module(...)" and "__import__(...)". A computed name leaves a gap.
func (r *pyReader) dynamicImport(n Syn, parts []string, s *pyScope) bool {
	name := strings.Join(parts, ".")
	if x := r.find(parts[0], s); name == "__import__" && x.how != 0 || name != "__import__" && (x.how != pyImport || name != "importlib.import_module" && name != "import_module") {
		return false
	}
	args := namedOf(n.Field("arguments"))
	x := Import{Kind: "dynamic", Bindings: []Binding{}, Span: spanOf(n)}
	if len(args) > 0 && args[0].Kind() == "string" {
		body := namedOf(args[0])
		if len(body) == 3 && body[1].Kind() == "string_content" && len(namedOf(body[1])) == 0 {
			if v := body[1].Text(); len(args) == 1 || !strings.HasPrefix(v, ".") {
				x.Specifier = &v
			}
		}
	}
	r.f.Imports = append(r.f.Imports, x)
	return true
}

// reference notes that a name of this file is read. An imported name has its import edge already.
func (r *pyReader) reference(parts []string, n Syn, s *pyScope) {
	x := r.find(parts[0], s)
	if x.how == 0 || !x.global || x.how == pyImport || !r.names.has(parts[0]) {
		return
	}
	name := parts[0]
	if len(parts) > 1 && r.callables.has(name+"."+parts[1]) {
		name += "." + parts[1]
	}
	r.useName(name, n)
}
