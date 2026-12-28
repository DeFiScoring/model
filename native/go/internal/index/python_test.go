package index

import (
	"slices"
	"strings"
	"testing"
)

func factsOf(t *testing.T, path, language, text string) *Facts {
	t.Helper()
	return ExtractFacts(path, language, []byte(text))
}

// symbolsOf lists "kind name", with "-" before a name that is not public. Every range has to hold the name.
func symbolsOf(t *testing.T, f *Facts, text string) []string {
	t.Helper()
	var out []string
	for _, s := range f.Symbols {
		last := strings.TrimSuffix(s.Name[strings.LastIndex(s.Name, ".")+1:], "!")
		if got := text[s.Span.Start:s.Span.End]; !strings.Contains(got, last) {
			t.Errorf("the range of %s is %q", s.Name, got)
		}
		if line := 1 + strings.Count(text[:s.Span.Start], "\n"); line != s.Span.Line {
			t.Errorf("line of %s: got %d, want %d", s.Name, s.Span.Line, line)
		}
		mark := ""
		if !s.Exported {
			mark = "-"
		}
		out = append(out, s.Kind+" "+mark+s.Name)
	}
	slices.Sort(out)
	return out
}

func callsOf(f *Facts) []string {
	var out []string
	for _, c := range f.Calls {
		from := ""
		if c.From != nil {
			from = *c.From
		}
		out = append(out, from+" > "+strings.Join(c.Callee, "|"))
	}
	slices.Sort(out)
	return out
}

func importsOf(f *Facts) []string {
	var out []string
	for _, i := range f.Imports {
		spec := "?"
		if i.Specifier != nil {
			spec = *i.Specifier
		}
		var names []string
		for _, b := range i.Bindings {
			names = append(names, b.Imported+" as "+b.Local)
		}
		out = append(out, i.Kind+" "+spec+": "+strings.Join(names, ", "))
	}
	slices.Sort(out)
	return out
}

func sorted(list ...string) []string { slices.Sort(list); return list }

func TestPythonDefinitions(t *testing.T) {
	t.Parallel()
	text := `"""Größe 😀"""
from typing import overload

LIMIT = 3
LIMIT = 4
a, (b, _c) = 1, (2, 3)
type Rows = list[int]

@cached
async def load(key: str) -> str:
    def inner(): ...
    return key

class Store(Base):
    size = 1

    def __init__(self): ...
    @property
    def name(self): ...
    @name.setter
    def name(self, v): ...
    @overload
    def get(self, k: int): ...
    @overload
    def get(self, k: str): ...
    async def get(self, k): ...
    def _hidden(self): ...

    class Row:
        def cells(self): ...

if FAST:
    def pick(): ...
else:
    def pick(): ...
try:
    pass
except ImportError:
    def _fallback(): ...
`
	f := factsOf(t, "src/größe.py", "python", text)
	same2(t, "symbols", symbolsOf(t, f, text), sorted(
		"variable LIMIT", "variable a", "variable b", "variable -_c", "type Rows", "function load", "class Store", "method Store.__init__", "method Store.name", "accessor Store.name",
		"overload Store.get", "overload Store.get", "method Store.get", "method -Store._hidden", "class Store.Row", "method Store.Row.cells", "function pick", "function pick", "function -_fallback"))
	if s := f.Symbols[slices.IndexFunc(f.Symbols, func(s Symbol) bool { return s.Name == "load" })]; !strings.HasPrefix(text[s.Span.Start:], "@cached") {
		t.Error("the decorator is not part of the definition")
	}
	named := factsOf(t, "a.py", "python", "__all__ = [\"_a\"]\ndef _a(): ...\ndef b(): ...\n")
	if !named.Symbols[1].Exported || named.Symbols[2].Exported {
		t.Error("__all__ does not decide")
	}
}

func TestPythonImports(t *testing.T) {
	t.Parallel()
	f := factsOf(t, "a.py", "python", `from __future__ import annotations
import os, a.b, c.d as e
from . import x, y as z
from ..up.mod import (
    one,
    two as three,
)
from pkg import *
import importlib
def f(name):
    from late import thing as t
    importlib.import_module("plain.name")
    importlib.import_module(name)
    importlib.import_module(f"x.{name}")
    __import__("other")
`)
	same2(t, "imports", importsOf(f), sorted(
		"static os: * as os", "static a.b: * as a.b", "static c.d: * as e", "static .: x as x, y as z", "static ..up.mod: one as one, two as three", "static pkg: * as *",
		"static importlib: * as importlib", "static late: thing as f.<locals>.t", "dynamic plain.name: ", "dynamic ?: ", "dynamic ?: ", "dynamic other: "))
}

func TestPythonCallsFollowTheScopes(t *testing.T) {
	t.Parallel()
	f := factsOf(t, "a.py", "python", `import a.b
import a.c
import tool
from lib import run, seen
def helper(): ...
class Base:
    def step(self): ...
    def go(self, helper):
        self.step()
        self.other()
        helper()
        Base.step(self)
        self.step.cache()
    @staticmethod
    def make(x): x.step()
    step2 = helper()
def main(run):
    run()
    seen()
    a.b.f()
    a.c.g.h()
    a.z()
    tool.do(helper())
    len([])
    missing()
    getattr(tool, "x")()
    [seen() for seen in tool.all()]
    [run() for q in ()]
def late():
    tool()
    tool = 1
def outer():
    from lib import inside
    def helper(): inside()
    helper()
def shared():
    global helper
    helper()
def case(v):
    match v:
        case {"k": seen}: seen()
        case Base(go=run): run()
        case [*rest] as tool: tool(); rest()
    lambda helper: helper()
    if (seen := 1): seen()
`)
	same2(t, "calls", callsOf(f), sorted(
		"Base.go > Base|step", "Base > helper", "main > seen", "main > a.b|f", "main > a.c|g.h", "main > tool|do", "main > helper", "main > missing", "main > tool|all",
		"outer > outer.<locals>.inside", "shared > helper"))
	if f.UnresolvedMemberCalls == 0 {
		t.Error("the calls on values are not counted")
	}
	status := func(name string) string {
		return f.Calls[slices.IndexFunc(f.Calls, func(c Call) bool { return c.Callee[0] == name })].Status
	}
	same2(t, "status", []string{status("missing"), status("seen")}, []string{"undeclared", "known"})
}

func TestMalformedPythonAndRustStayUsable(t *testing.T) {
	t.Parallel()
	for path, text := range map[string]string{
		"a.py": "def good(): ...\ndef broken(:\n    x = (\n\ndef after(): ...\n", "b.py": "\ufeffclass", "c.py": "from import x\nimport\n", "d.py": "\x0c def\tx\n",
		"a.rs": "fn good() {}\nfn broken( {\n", "b.rs": "impl { fn }", "c.rs": "use ::{a, {b}, *}; mod;", "d.rs": "macro_rules! m { ($($x:tt)*) => {",
	} {
		language := map[string]string{"py": "python", "rs": "rust"}[path[2:]]
		f := factsOf(t, path, language, text)
		if len(f.Errors) == 0 {
			t.Error("no error in", path)
		}
		if path[0] == 'a' && !slices.ContainsFunc(f.Symbols, func(s Symbol) bool { return s.Name == "good" }) {
			t.Error("a sound definition is lost in", path)
		}
	}
}

var pyBase = tree{
	"native/app/pyproject.toml":       "[project]\nname = \"app\"\n",
	"native/app/app/__init__.py":      "from .core.gate import Gate as PublicGate\nfrom .core import *\n",
	"native/app/app/core/__init__.py": "from .gate import Gate, open_gate\n__all__ = [\"Gate\", \"open_gate\"]\n",
	"native/app/app/core/gate.py":     "LIMIT = 1\nclass Gate:\n    def ask(self):\n        return self.check()\n    def check(self): ...\ndef open_gate():\n    return Gate()\ndef hidden(): ...\n",
	"native/app/app/ns/deep.py":       "from ..core import gate\nfrom ... import nothing\ndef dig():\n    return gate.open_gate()\n",
	"native/app/tests/conftest.py":    "import app\n",
	"native/app/tests/test_gate.py":   "import json\nimport requests\nfrom app import PublicGate, open_gate\nfrom app.core import gate as g, hidden\nfrom app.ns.deep import dig\nimport app.core.gate\nimport app.core.missing\ndef test_ask():\n    PublicGate()\n    PublicGate.ask()\n    open_gate()\n    g.hidden()\n    app.core.gate.open_gate()\n    dig()\n    json.dumps(1)\n    requests.get(1)\n",
}

func TestPythonGatewayToItsTests(t *testing.T) {
	t.Parallel()
	x := indexOf(t, pyBase)
	const gate, test = "native/app/app/core/gate.py", "native/app/tests/test_gate.py"
	wantEdge(t, x, "calls", gate+"#Gate.ask", gate+"#Gate.check")
	wantEdge(t, x, "calls", gate+"#open_gate", gate+"#Gate")
	wantEdge(t, x, "calls", "native/app/app/ns/deep.py#dig", gate+"#open_gate")
	for _, symbol := range []string{"Gate", "Gate.ask", "open_gate", "hidden"} {
		wantEdge(t, x, "calls", test+"#test_ask", gate+"#"+symbol)
		wantEdge(t, x, "tested-by", gate+"#"+symbol, test)
	}
	wantEdge(t, x, "imports", "native/app/tests/conftest.py", "native/app/app/__init__.py")
	same2(t, "tests", testsOf(t, x, gate+"#Gate.check"), []string{test})
	for reason, target := range map[string]string{"no-such-export": "app.core.hidden", "not-found": "app.core.missing"} {
		if !slices.ContainsFunc(gaps(x, reason), func(g Gap) bool { return Text(g.Target) == target }) {
			t.Error("no gap", reason, target)
		}
	}
	noEdge(t, x, "calls", test, "native/app/tests/conftest.py")
	if x.Files["native/app/tests/conftest.py"].Role != "test" || x.Files[test].Role != "test" || x.Files[gate].Role == "test" {
		t.Error("roles")
	}
}

func TestPythonNeverGuessesAModule(t *testing.T) {
	t.Parallel()
	x := indexOf(t, tree{
		// Two places can hold the module, depending on where Python starts.
		"util.py": "def f(): ...\n", "a/util.py": "def f(): ...\n", "a/two.py": "from util import f\nf()\n",
		// A file with the name of a standard module hides it only sometimes.
		"b/json.py": "def dumps(): ...\n", "b/std.py": "import json\njson.dumps()\n",
		// A name that is bound twice, once by a definition.
		"c/m.py": "def g(): ...\n", "c/shadow.py": "from m import g\ndef g(): ...\ng()\n", "c/two.py": "def g(): ...\n", "c/twice.py": "try:\n    from m import g\nexcept ImportError:\n    from two import g\ng()\n",
		// Elsewhere in the repository, but not on a path that this file has.
		"far/away/only.py": "def h(): ...\n", "d/use.py": "from only import h\nh()\n",
		// Excluded files, and a package that hides its neighbours.
		"evals/answers.py": "def secret_answer(): ...\n", "q/ok.py": "", "q/evil.py": map[string]any{"link": "ok.py"}, "q2.py": "from q import evil\nimport q.evil\n", "e.py": "from evals import answers\nfrom evals.answers import secret_answer\n",
		"p/__init__.py": "", "p/near.py": "def n(): ...\n", "p/abs.py": "import near\nnear.n()\n",
		"s/star1.py": "def k(): ...\n", "s/star2.py": "def k(): ...\n", "s/stars.py": "from star1 import *\nfrom star2 import *\nk()\n",
		"src/lib/__init__.py": "def made(): ...\n", "script.py": "import lib\nlib.made()\n",
		"loop/__init__.py": "from .a import q\n", "loop/a.py": "from . import q\nq()\n",
	})
	for p, reason := range map[string]string{
		"a/two.py": "ambiguous-import", "b/std.py": "ambiguous-import", "c/shadow.py": "ambiguous-import", "c/twice.py": "ambiguous-import", "d/use.py": "not-on-a-known-path",
		"e.py": "excluded-restricted-heldout", "q2.py": "excluded-symlink", "p/abs.py": "not-on-a-known-path", "s/stars.py": "ambiguous-import",
	} {
		if !gapIn(x, reason, p) {
			t.Error("no gap", reason, "in", p)
		}
		noEdge(t, x, "calls", p, "*")
	}
	wantEdge(t, x, "calls", "script.py", "src/lib/__init__.py#made")
	noEdge(t, x, "calls", "loop/a.py", "*")
	if !slices.ContainsFunc(x.Unresolved, func(g Gap) bool { return g.From.Path == "loop/a.py" }) {
		t.Error("a circle of imports is no gap")
	}
	for _, s := range x.Symbols {
		if s.Name == "secret_answer" {
			t.Error("a symbol of an excluded file is in the index")
		}
	}
}

func TestPythonClassBodiesAndReboundNames(t *testing.T) {
	t.Parallel()
	f := factsOf(t, "a.py", "python", `from lib import tool
def helper(): ...
class A:
    def helper(self): ...
    def go(self): helper()
    tool = 1
    rows = [tool() for _ in range(3)]
def late():
    from lib import part
    part = wrap(part)
    part()
def wrap(x): ...
def early():
    part = None
    from lib import part
    part()
`)
	same2(t, "calls", callsOf(f), sorted("A.go > helper", "A > tool", "late > wrap"))
}

func TestPythonLinksThroughOtherModules(t *testing.T) {
	t.Parallel()
	x := indexOf(t, tree{
		"m.py": "def g(): ...\n", "both.py": "from m import g\ndef g(): ...\n", "use.py": "from both import g\ng()\n",
		"many.py": "from typing import overload\n@overload\ndef f(a: int): ...\n@overload\ndef f(a: str): ...\ndef f(a): ...\nf(1)\n",
		// A directory with the name of a standard module hides nothing.
		"logging/notes.py": "x = 1\n", "log.py": "import logging\nlogging.info(1)\n",
		"check/test_x.py": "", "check/x_test.py": "", "check/conftest.py": "", "check/testing.py": "",
	})
	if !gapIn(x, "ambiguous-import", "use.py") {
		t.Error("a name that is imported and defined is chosen")
	}
	noEdge(t, x, "calls", "use.py", "*")
	wantEdge(t, x, "calls", "many.py", "many.py#f")
	for _, g := range x.Unresolved {
		if g.From.Path == "log.py" {
			t.Error(g)
		}
	}
	for p, want := range map[string]OrNull{"check/test_x.py": "test", "check/x_test.py": "test", "check/conftest.py": "test", "check/testing.py": "source"} {
		same2(t, "role of "+p, x.Files[p].Role, want)
	}
}
