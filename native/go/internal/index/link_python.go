package index

import (
	"cmp"
	"maps"
	"path"
	"slices"
	"strings"
)

// pythonStandard are the top-level modules of the standard library of Python 3.13, without the private ones.
var pythonStandard = setOf(`__future__ __main__ abc antigravity argparse array ast asyncio atexit base64 bdb binascii bisect builtins bz2 cProfile calendar cmath cmd code codecs codeop collections colorsys compileall concurrent configparser contextlib contextvars copy copyreg csv ctypes curses dataclasses datetime dbm decimal difflib dis doctest email encodings ensurepip enum errno faulthandler fcntl filecmp fileinput fnmatch fractions ftplib functools gc genericpath getopt getpass gettext glob graphlib grp gzip hashlib heapq hmac html http idlelib imaplib importlib inspect io ipaddress itertools json keyword linecache locale logging lzma mailbox marshal math mimetypes mmap modulefinder msvcrt multiprocessing netrc nt ntpath nturl2path numbers opcode operator optparse os pathlib pdb pickle pickletools pkgutil platform plistlib poplib posix posixpath pprint profile pstats pty pwd py_compile pyclbr pydoc pydoc_data pyexpat queue quopri random re readline reprlib resource rlcompleter runpy sched secrets select selectors shelve shlex shutil signal site smtplib socket socketserver sqlite3 sre_compile sre_constants sre_parse ssl stat statistics string stringprep struct subprocess symtable sys sysconfig syslog tabnanny tarfile tempfile termios textwrap this threading time timeit tkinter token tokenize tomllib trace traceback tracemalloc tty turtle turtledemo types typing unicodedata unittest urllib uuid venv warnings wave weakref webbrowser winreg winsound wsgiref xml xmlrpc zipapp zipfile zipimport zlib zoneinfo`)

// pythonModules is what the paths of the Python files say. No environment is looked at.
type pythonModules struct {
	dirs  map[string]bool     // directories with a Python file at any depth
	heads map[string][]string // directories that hold a top-level module or package, by its name
	gone  map[string]string   // directories where every Python file is excluded, with the first reason
}

func (l *linker) isPython(p string) bool { return l.facts[p] != nil && l.facts[p].Language == "python" }

func (l *linker) pythonTree() {
	l.python = pythonModules{dirs: map[string]bool{}, heads: map[string][]string{}, gone: map[string]string{}}
	head := func(dir, name string) {
		if !l.isPython(join(dir, "__init__.py")) && !slices.Contains(l.python.heads[name], dir) {
			l.python.heads[name] = append(l.python.heads[name], dir)
		}
	}
	for _, p := range l.paths {
		if !l.isPython(p) {
			continue
		}
		dir := path.Dir(p)
		head(dir, strings.TrimSuffix(path.Base(p), ".py"))
		for d := dir; d != "." && !l.python.dirs[d]; d = path.Dir(d) {
			l.python.dirs[d] = true
			head(path.Dir(d), path.Base(d))
		}
	}
	for _, p := range slices.Sorted(maps.Keys(l.excluded)) {
		for d := path.Dir(p); strings.HasSuffix(p, ".py") && d != "." && !l.python.dirs[d] && l.python.gone[d] == ""; d = path.Dir(d) {
			l.python.gone[d] = l.excluded[p]
		}
	}
}

func join(dir, name string) string {
	if dir == "." || dir == "" {
		return name
	}
	return dir + "/" + name
}

// pythonModule is the file or the directory of a dotted name below a directory. ok is false when there is none, and then the reason
// tells about an excluded file.
func (l *linker) pythonModule(dir, dotted string) (t target, ok bool) {
	base := dir
	if dotted != "" {
		base = join(dir, strings.ReplaceAll(dotted, ".", "/"))
	}
	files := []string{base + "/__init__.py", base + ".py"} // a package comes before a module
	if dotted == "" {
		files = []string{join(base, "__init__.py")}
	}
	for _, p := range files {
		if l.isPython(p) {
			return target{path: p}, true
		}
	}
	if l.python.dirs[base] || dotted == "" {
		return target{dir: base}, true
	}
	for _, p := range files {
		if why, found := l.excluded[p]; found {
			return target{reason: "excluded-" + why}, false
		}
	}
	if why := l.python.gone[base]; why != "" {
		return target{reason: "excluded-" + why}, false
	}
	return target{}, false
}

// resolvePython finds the module of an import. A relative one is exact. An absolute one depends on where Python is started, which
// no file says. It resolves when exactly one directory around the file, or "src" in it, has the package.
func (l *linker) resolvePython(from string, spec *string) target {
	if spec == nil {
		return target{reason: "computed-specifier"}
	}
	if name := strings.TrimLeft(*spec, "."); name != *spec {
		dir := path.Dir(from)
		for range len(*spec) - len(name) - 1 {
			if dir == "." {
				return target{reason: "outside-repository"}
			}
			dir = path.Dir(dir)
		}
		if t, ok := l.pythonModule(dir, name); ok {
			return t
		} else if t.reason != "" {
			return t
		}
		return target{reason: "not-found"}
	}
	head, _, _ := strings.Cut(*spec, ".")
	var regular, plain []string // directories where the first name is a package or module, and where it is a mere directory
	why := ""
	for dir := path.Dir(from); ; dir = path.Dir(dir) {
		if !l.isPython(join(dir, "__init__.py")) { // inside a package only a relative import finds a neighbour
			for _, d := range []string{dir, join(dir, "src")} {
				switch t, ok := l.pythonModule(d, head); {
				case ok && t.path != "":
					regular = append(regular, d)
				case ok:
					plain = append(plain, d)
				default:
					why = cmp.Or(why, t.reason)
				}
			}
		} else if t, ok := l.pythonModule(dir, head); ok && t.path != "" && dir == path.Dir(from) {
			why = "not-on-a-known-path" // only a start of this very file would find it
		}
		if dir == "." {
			break
		}
	}
	places := regular
	if len(places) == 0 { // a package anywhere on the path comes before a directory without __init__.py
		places = plain
	}
	standard := pythonStandard.has(head)
	var hits []target
	missing := ""
	for _, d := range places {
		if t, ok := l.pythonModule(d, *spec); ok {
			t.probed = true
			hits = append(hits, t)
		} else {
			missing = cmp.Or(t.reason, missing, "not-found")
		}
	}
	switch {
	case standard && len(regular) == 0:
		return target{external: true}
	case standard || len(hits) > 1 || len(hits) == 1 && len(regular) > 1:
		return target{reason: "ambiguous-import"}
	case len(hits) == 1:
		return hits[0]
	case len(regular) > 0 || strings.HasPrefix(missing, "excluded-"):
		return target{reason: missing}
	case why != "":
		return target{reason: why}
	}
	for _, dir := range l.python.heads[head] {
		if t, ok := l.pythonModule(dir, *spec); ok && t.path != "" {
			return target{reason: "not-on-a-known-path"} // it is in this repository, but nothing says that this file can reach it
		}
	}
	return target{external: true}
}

// memberOf is a name in the target of an import: something in its file, or a module below it.
func (l *linker) memberOf(t target, name string, seen map[[2]string]bool) definition {
	if t.path != "" {
		return l.follow(t.path, name, seen)
	}
	return l.submodule(t.dir, name)
}

func (l *linker) submodule(dir, name string) definition {
	if strings.Contains(name, ".") {
		return definition{reason: "no-such-export"}
	}
	switch t, ok := l.pythonModule(dir, name); {
	case ok && t.path != "":
		return definition{path: t.path}
	case ok:
		return definition{reason: "namespace-package"}
	case t.reason != "":
		return definition{reason: t.reason}
	}
	return definition{reason: "no-such-export"}
}

// bindingsOf are the imports in a file that bind a name.
func (l *linker) bindingsOf(p, name string) (list []importedName) {
	for _, at := range l.namesAt[p][name] {
		x := &l.facts[p].Imports[at[0]]
		list = append(list, importedName{l.targets[p][at[0]], x.Bindings[at[1]].Imported})
	}
	return slices.CompactFunc(list, func(a, b importedName) bool { return a == b })
}

type importedName struct {
	target target
	name   string
}

// followPython finds a name of a module: a definition, an imported name, a module of the package, or a name that a star import brings.
func (l *linker) followPython(p, name string, seen map[[2]string]bool) definition {
	bound := l.bindingsOf(p, name)
	n := l.symbols[p][name]
	switch {
	case n > 0 && len(bound) > 0 || len(bound) > 1:
		return definition{reason: "ambiguous-import"}
	case n > 1:
		return definition{reason: "duplicate-symbol"}
	case n == 1:
		return definition{path: p, symbol: &name}
	case len(bound) == 1:
		b := bound[0]
		switch {
		case b.target.external:
			return definition{reason: "external"}
		case b.target.reason != "":
			return definition{reason: b.target.reason}
		case b.name != "*":
			return l.memberOf(b.target, b.name, seen)
		case b.target.path == "":
			return definition{reason: "namespace-package"}
		}
		return definition{path: b.target.path}
	}
	if head, rest, more := strings.Cut(name, "."); more { // "Class.method" or "module.name" of an imported thing
		d := l.followPython(p, head, seen)
		switch {
		case d.path == "":
			return d
		case d.symbol == nil:
			return l.follow(d.path, rest, seen)
		case l.symbols[d.path][*d.symbol+"."+rest] == 1:
			member := *d.symbol + "." + rest
			return definition{path: d.path, symbol: &member}
		}
		return definition{reason: "member-of-value"}
	}
	if path.Base(p) == "__init__.py" {
		if d := l.submodule(path.Dir(p), name); d.reason != "no-such-export" {
			return d
		}
	}
	if d := l.star(p, name, seen); d.path != "" || d.reason != "" {
		return d
	}
	if strings.HasPrefix(name, "__") && strings.HasSuffix(name, "__") {
		return definition{path: p} // such as __file__
	}
	return definition{reason: "no-such-export"}
}

// star looks through the star imports of a module. The zero definition means that none of them has the name.
func (l *linker) star(p, name string, seen map[[2]string]bool) definition {
	var hits []definition
	outside := false
	for i := range l.facts[p].Imports {
		x, t := &l.facts[p].Imports[i], l.targets[p][i]
		if len(x.Bindings) != 1 || x.Bindings[0].Local != "*" || strings.HasPrefix(name, "_") {
			continue
		}
		if t.path == "" {
			outside = true
			continue
		}
		if d := l.follow(t.path, name, seen); d.path != "" && !slices.ContainsFunc(hits, func(h definition) bool { return sameDefinition(h, d) }) {
			hits = append(hits, d)
		}
	}
	switch {
	case len(hits) > 1:
		return definition{reason: "ambiguous-import"}
	case len(hits) == 1:
		return hits[0]
	case outside:
		return definition{reason: "star-import-from-outside"}
	}
	return definition{}
}

func (l *linker) bindPython(p string) {
	for i := range l.facts[p].Imports {
		x, t := &l.facts[p].Imports[i], l.targets[p][i]
		if t.external || t.reason != "" {
			continue
		}
		basis := "import_static"
		if x.Kind == "dynamic" {
			basis = "import_dynamic"
		} else if t.probed {
			basis = "import_probed"
		}
		if t.path != "" && t.path != p {
			l.edge(Edge{Type: "imports", From: file(p), To: file(t.path), Basis: basis, Span: x.Span})
		}
		for _, b := range x.Bindings {
			if b.Imported == "*" {
				continue
			}
			d := l.memberOf(t, b.Imported, map[[2]string]bool{})
			switch {
			case d.path == p:
			case d.path != "":
				l.edge(Edge{Type: "imports", From: file(p), To: symbolIn(d.path, d.symbol), Basis: basis, Span: x.Span})
			case d.reason != "external":
				to := *x.Specifier + "." + b.Imported
				l.gap("imports", file(p), &to, d.reason, x.Span)
			}
		}
	}
}

func (l *linker) lookupPython(p string, callee []string) definition {
	head, name := callee[0], strings.Join(callee, ".")
	seen := map[[2]string]bool{}
	bound := l.bindingsOf(p, head)
	if len(bound) == 0 {
		switch n := l.symbols[p][name]; {
		case n == 1 && len(callee) == 1:
			return definition{path: p, symbol: &name, basis: "call_local"}
		case n == 1:
			return definition{path: p, symbol: &name, basis: "call_member"}
		case n > 1:
			return definition{reason: "duplicate-symbol"}
		}
		if len(callee) == 1 {
			if d := l.star(p, name, seen); d.path != "" && d.symbol != nil {
				d.basis = "call_import"
				return d
			} else if d.reason != "" {
				return definition{reason: d.reason}
			}
		}
		return definition{reason: "undeclared-name"}
	}
	if len(bound) > 1 || l.symbols[p][head] > 0 {
		return definition{reason: "ambiguous-import"}
	}
	b := bound[0]
	if b.target.external || b.target.reason != "" {
		return definition{outside: true} // the import has the gap already
	}
	want, basis := b.name, "call_import"
	if len(callee) > 1 {
		basis = "call_member"
		if want == "*" {
			want = callee[1]
		} else {
			want += "." + callee[1]
		}
	}
	if want == "*" {
		return definition{reason: "export-is-not-a-symbol"}
	}
	d := l.memberOf(b.target, want, seen)
	if d.path == "" && b.target.path == "" && len(callee) > 1 { // "from package import module" and then "module.name()"
		module, rest, _ := strings.Cut(want, ".")
		if m := l.submodule(b.target.dir, module); m.path != "" {
			d = l.follow(m.path, rest, seen)
		}
	}
	switch {
	case d.reason == "external":
		return definition{outside: true}
	case d.path == "":
		return definition{reason: d.reason}
	case d.symbol == nil:
		return definition{reason: "export-is-not-a-symbol"}
	}
	d.basis = basis
	return d
}
