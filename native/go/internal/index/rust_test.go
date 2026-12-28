package index

import (
	"slices"
	"strings"
	"testing"
)

func TestRustDefinitions(t *testing.T) {
	t.Parallel()
	text := `//! Größe 😀
/// Text about Limit.
#[derive(Debug)]
pub struct Limit { a: u8 }
pub(crate) enum Kind { A, B }
union Bits { a: u8 }
type Rows = Vec<u8>;
pub const MAX: u8 = 1;
static NAME: &str = "x";
pub trait Read {
    const SIZE: u8;
    type Out;
    fn read(&self);
    fn twice(&self) { self.read() }
}
impl Limit {
    pub fn new() -> Self { Self::check(); Limit { a: 1 } }
    fn check() { fn inner() {} inner() }
}
impl<T> Read for Wrapper<T> { fn read(&self) {} }
impl<T: Read> Named for T { fn name() {} }
macro_rules! make { () => {} }
#[macro_export]
macro_rules! open { () => {} }
extern "C" { fn getpid() -> i32; }
async unsafe fn run() {}
mod outside;
mod tests {
    use super::*;
    fn helper() {}
    #[test]
    fn works() { helper(); run() }
    #[tokio::test]
    async fn waits() {}
}
`
	f := factsOf(t, "src/lib.rs", "rust", text)
	same2(t, "symbols", symbolsOf(t, f, text), sorted(
		"struct Limit", "enum Kind", "union -Bits", "type -Rows", "const MAX", "static -NAME", "trait Read", "const Read.SIZE", "type Read.Out", "method Read.read", "method Read.twice",
		"method Limit.new", "method -Limit.check", "method Wrapper.read", "macro -make!", "macro open!", "function -getpid", "function -run", "module -tests", "function -tests.helper",
		"function -tests.works", "function -tests.waits"))
	var titles []string
	for _, c := range f.Tests {
		titles = append(titles, c.Title)
	}
	same2(t, "tests", titles, []string{"tests.works", "tests.waits"})
	same2(t, "calls", callsOf(f), sorted("Read.twice > Read::read", "Limit.new > Limit::check", "tests.works > helper", "tests.works > run"))
}

func TestRustImportsAndScopes(t *testing.T) {
	t.Parallel()
	f := factsOf(t, "src/a.rs", "rust", `use crate::b::{self, C, d::{E as F, *}};
pub use super::g::h;
use ::outer::k as _;
mod child;
#[path = "other/file.rs"]
mod named;
fn main(run: u8) {
    use crate::late::thing;
    thing();
    run();
    free();
    let free = 1;
    free();
    let made = |x: u8| x();
    match run { C(y) if y() => y(), F => F(), other => other() }
    if let Some(z) = go() { z() }
    for i in list() { i() }
    x.save(m::load());
    assert_eq!(deep(1), vec![other_one(), y.not_this(2)]);
    matches!(hidden(), 1);
    unknown!(also_hidden());
    <T as Trait>::name();
    Vec::<u8>::new();
    crate::direct::call::<E>(1);
    String::from("x");
    { fn free() {} free() }
}
fn generic<T: Make>() { T::make(); }
`)
	same2(t, "imports", importsOf(f), sorted(
		"use crate::b: b as b", "use crate::b::C: C as C", "use crate::b::d::E: E as F", "use crate::b::d: * as *", "reexport super::g::h: h as h", "use outer::k: k as _", "mod child: * as child",
		"mod ./other/file.rs: * as named", "use crate::late::thing: thing as main.<locals>.thing"))
	same2(t, "calls", callsOf(f), sorted(
		"main > main.<locals>.thing", "main > free", "main > C", "main > F", "main > go", "main > list", "main > m::load", "main > deep", "main > other_one", "main > unknown!", "main > Vec::new", "main > crate::direct::call", "main > String::from")[1:])
}

var rustBase = tree{
	"native/rust/Cargo.toml":                         "[workspace]\nmembers = [\"crates/*\"]\n",
	"native/rust/crates/dsi-fin/Cargo.toml":          "[package]\nname = \"dsi-fin\"\n",
	"native/rust/crates/dsi-fin/src/lib.rs":          "pub mod risk;\nmod util;\npub use risk::{health, Health};\npub use util::round;\n",
	"native/rust/crates/dsi-fin/src/risk.rs":         "mod parts;\nuse crate::round;\nuse parts::*;\npub struct Health;\nimpl Health {\n    pub fn new() -> Self { Health }\n}\npub fn health() { round(); piece(); Health::new(); }\n#[cfg(test)]\nmod tests {\n    use super::*;\n    fn set_up() {}\n    #[test]\n    fn is_healthy() { set_up(); health(); }\n}\n",
	"native/rust/crates/dsi-fin/src/risk/parts.rs":   "pub fn piece() { super::super::util::round(); }\n",
	"native/rust/crates/dsi-fin/src/util.rs":         "pub fn round() {}\n#[macro_export]\nmacro_rules! exact { () => {} }\n",
	"native/rust/crates/dsi-fin/tests/fin.rs":        "mod common;\nuse dsi_fin::{exact, health, risk, Health};\n#[test]\nfn end_to_end() {\n    common::ready();\n    health();\n    risk::health();\n    Health::new();\n    Health::default();\n    exact!();\n}\n",
	"native/rust/crates/dsi-fin/tests/common/mod.rs": "pub fn ready() {}\n",
	"native/rust/crates/dsi-cli/Cargo.toml":          "[package]\nname = \"dsi-cli\"\n[[bin]]\nname = \"dsi\"\npath = \"src/start.rs\"\n",
	"native/rust/crates/dsi-cli/src/start.rs":        "fn main() { let h = dsi_fin::health(); serde::go(); std::process::exit(0) }\n",
}

func TestRustFinanceSymbolToItsCallers(t *testing.T) {
	t.Parallel()
	x := indexOf(t, rustBase)
	const root = "native/rust/crates/dsi-fin/"
	risk, util := root+"src/risk.rs", root+"src/util.rs"
	wantEdge(t, x, "calls", risk+"#health", util+"#round")
	wantEdge(t, x, "calls", risk+"#health", root+"src/risk/parts.rs#piece")
	wantEdge(t, x, "calls", risk+"#health", risk+"#Health.new")
	wantEdge(t, x, "calls", root+"src/risk/parts.rs#piece", util+"#round")
	wantEdge(t, x, "calls", "native/rust/crates/dsi-cli/src/start.rs#main", risk+"#health")
	wantEdge(t, x, "calls", root+"tests/fin.rs#end_to_end", risk+"#health")
	wantEdge(t, x, "calls", root+"tests/fin.rs#end_to_end", risk+"#Health.new")
	wantEdge(t, x, "calls", root+"tests/fin.rs#end_to_end", root+"tests/common/mod.rs#ready")
	wantEdge(t, x, "tested-by", risk+"#health", root+"tests/fin.rs")
	// A test beside the code is named itself, and its own helpers are not what it tests.
	wantEdge(t, x, "tested-by", risk+"#health", risk+"#tests.is_healthy")
	noEdge(t, x, "tested-by", risk+"#tests.set_up", "*")
	same2(t, "tests of a change", testsOf(t, x, util+"#round"), sorted(risk, root+"tests/fin.rs"))
	if !gapIn(x, "no-such-member", root+"tests/fin.rs") {
		t.Error("a derived function is no gap")
	}
	if x.Files[root+"tests/fin.rs"].Role != "test" {
		t.Error("role")
	}
}

func TestRustNeverGuesses(t *testing.T) {
	t.Parallel()
	x := indexOf(t, tree{
		"Cargo.toml": "[package]\nname = \"one\"\n",
		"src/lib.rs": "mod a;\nmod b;\nmod stars;\nmod gone;\nmod both;\nmod held;\nmod made;\nmod cycle;\n#[cfg(unix)]\nfn twin() {}\n#[cfg(windows)]\nfn twin() {}\nfn uses() { twin(); nowhere(); }\n",
		"src/a.rs":   "pub fn f() {}\n", "src/b.rs": "pub fn f() {}\n",
		"src/stars.rs": "use crate::a::*;\nuse crate::b::*;\nfn go() { f(); }\n",
		"src/both.rs":  "", "src/both/mod.rs": "",
		"src/made.rs":  "macro_rules! build { ($n:ident) => { pub struct $n; } }\nbuild!(Thing);\nfn go() { Thing::new(); outside!(); }\n",
		"src/cycle.rs": "pub use self::x as y;\npub use self::y as x;\nfn go() { x(); }\n",
		"src/held.rs":  map[string]any{"link": "a.rs"}, "loose.rs": "use crate::a::f;\nfn go() { f(); }\n",
	})
	for _, w := range [][2]string{{"ambiguous-import", "src/stars.rs"}, {"duplicate-symbol", "src/lib.rs"}, {"undeclared-name", "src/lib.rs"}, {"not-found", "src/lib.rs"},
		{"ambiguous-import", "src/lib.rs"}, {"excluded-symlink", "src/lib.rs"}, {"macro-not-expanded", "src/made.rs"}, {"module-in-no-crate", "loose.rs"}} {
		if !gapIn(x, w[0], w[1]) {
			t.Error("no gap", w)
		}
	}
	for _, p := range []string{"src/stars.rs", "src/lib.rs", "src/cycle.rs", "loose.rs"} {
		noEdge(t, x, "calls", p, "*")
	}
	wantEdge(t, x, "calls", "src/made.rs", "src/made.rs#build!")
}

// The names of a module, a macro and a function are three spaces in Rust.
func TestRustNameSpaces(t *testing.T) {
	t.Parallel()
	x := indexOf(t, tree{
		"Cargo.toml":    "[package]\nname = \"one\"\n[lib]\nname = \"uno\"\n",
		"src/lib.rs":    "pub mod digest;\npub use digest::digest;\nmod user;\n",
		"src/digest.rs": "pub fn digest() {}\npub fn other() {}\n",
		"src/user.rs":   "use crate::digest;\nuse serde_json::json;\nfn json() {}\nfn go() { digest(); digest::other(); json(); json!({\"a\": digest()}); }\n",
		"tests/t.rs":    "use uno::digest::other;\n#[test]\nfn t() { other(); }\n",
	})
	wantEdge(t, x, "calls", "src/user.rs#go", "src/digest.rs#digest")
	wantEdge(t, x, "calls", "src/user.rs#go", "src/digest.rs#other")
	wantEdge(t, x, "calls", "src/user.rs#go", "src/user.rs#json")
	wantEdge(t, x, "calls", "tests/t.rs#t", "src/digest.rs#other")
	if g := gaps(x, "ambiguous-import"); len(g) != 0 {
		t.Error(g)
	}
}

var mixed = with(pyBase, rustBase)

// A rename, a move and a deletion reach the files that depend on them, and every step equals a full build.
func TestPythonAndRustIncrementalEqualsFull(t *testing.T) {
	t.Parallel()
	r := newRepo(t)
	const gate, risk = "native/app/app/core/gate.py", "native/rust/crates/dsi-fin/src/risk.rs"
	old := r.commit(mixed)
	cur := r.build(old)
	for _, s := range []struct {
		name  string
		files tree
		stale string // a file that nobody edited and whose edges changed
	}{
		{"Python rename", tree{gate: strings.ReplaceAll(mixed[gate].(string), "open_gate", "start_gate")}, "native/app/app/ns/deep.py"},
		{"Rust rename", tree{risk: strings.ReplaceAll(mixed[risk].(string), "fn health", "fn healthy")}, "native/rust/crates/dsi-cli/src/start.rs"},
		{"moved test", tree{"native/app/tests/test_gate.py": nil, "native/app/tests/deep/test_gate.py": mixed["native/app/tests/test_gate.py"]}, ""},
		{"module becomes a package", tree{gate: nil, "native/app/app/core/gate/__init__.py": mixed[gate]}, "native/app/app/ns/deep.py"},
		{"deleted module", tree{"native/rust/crates/dsi-fin/src/util.rs": nil}, risk},
		{"no crate any more", tree{"native/rust/crates/dsi-fin/Cargo.toml": nil}, "native/rust/crates/dsi-cli/src/start.rs"},
		{"evaluation content", tree{"native/app/evals/cases.py": "def secret_case(): ...\n"}, ""},
		{"restored", with(mixed, tree{"native/app/evals/cases.py": nil}), ""},
	} {
		rev := r.commit(s.files)
		next := r.update(cur, rev)
		full := r.build(rev)
		if next.Digest != full.Digest || next.FactsDigest != full.FactsDigest {
			t.Error(s.name, "differs from a full build")
		}
		if s.stale != "" && !slices.Contains(next.Delta.Invalidated, s.stale) {
			t.Error(s.name, "does not reach", s.stale, next.Delta.Invalidated)
		}
		cur = next
	}
	// A symbol at two revisions: each index knows its own name only.
	now := r.update(cur, r.commit(tree{risk: strings.ReplaceAll(mixed[risk].(string), "fn health", "fn healthy")}))
	then := r.build(old)
	same2(t, "old name", []int{len(FindSymbols(then.Index, "health")), len(FindSymbols(now.Index, "health"))}, []int{1, 0})
	same2(t, "new name", []int{len(FindSymbols(then.Index, "healthy")), len(FindSymbols(now.Index, "healthy"))}, []int{0, 1})
	refused(t, RequireRevision(now.Index, old), "index_revision_mismatch")
}

func TestEveryPythonAndRustSpanRoundTrips(t *testing.T) {
	t.Parallel()
	r := newRepo(t)
	b := r.build(r.commit(with(mixed, tree{"native/app/ü.py": "# 😀 é\ndef größe():\n    return größe()\n", "native/rust/ü.rs": "// 😀 é\nfn a() { a(); }\n"})))
	n := 0
	for _, e := range b.Index.Edges {
		c, err := Cite(t.Context(), r.repo, b.Index, e.Source, e.Span.Start, e.Span.End)
		if err != nil {
			t.Fatal(err)
		}
		if got, err := ResolveCitation(t.Context(), r.repo, name, c); err != nil || !got.OK {
			t.Error(e.Source, e.Span, got, err)
		}
		n++
	}
	if n < 40 {
		t.Error("too few edges", n)
	}
}

func TestGeneratedAndForeignCodeIsLeftOut(t *testing.T) {
	t.Parallel()
	for p, want := range map[string]string{
		"a/.venv/lib/x.py": "dependency", "lib/site-packages/x/y.py": "dependency", "a/__pycache__/x.py": "generated", "a/x_pb2.py": "generated", "a/x_pb2_grpc.py": "generated",
		"native/rust/target/debug/build/x/out.rs": "generated", "target/release/x.rs": "generated", "src/target/mod.rs": "", "src/venv.py": "", "native/python/eval/x.py": "restricted-heldout",
	} {
		same2(t, p, reasonFor(t, p), want)
	}
}

func TestAShallowCloneHasTheSameIndex(t *testing.T) {
	t.Parallel()
	r := newRepo(t)
	r.commit(tree{"old.py": "x = 1\n"})
	rev := r.commit(mixed)
	c := &testRepo{t, r.repo}
	c.repo.Dir = t.TempDir()
	r.git("clone", "-q", "--depth", "1", "file://"+r.repo.Dir, c.repo.Dir)
	same2(t, "digest", c.build(rev).Digest, r.build(rev).Digest)
}

func TestRustCallsThatOnlyTheCompilerKnowsAreCounted(t *testing.T) {
	t.Parallel()
	for text, want := range map[string]int{
		"fn a(x: X) { x.save(); }": 1, "fn a(x: X) { println!(\"{}\", x.save()); }": 1, "fn a() { assert!(<T>::name()); }": 1, "fn a() { <T as U>::name(); }": 1,
		"fn a(f: F) { f(); }": 1, "fn a(f: F) { vec![f()]; }": 1, "fn a() { b(); }\nfn b() {}": 0, "struct S; impl S { fn a(&self) { self.b(); self.c(); } fn b(&self) {} }": 1,
	} {
		f := factsOf(t, "src/a.rs", "rust", text)
		same2(t, text, f.UnresolvedMemberCalls, want)
	}
	// An item in a function hides the variables around it.
	f := factsOf(t, "src/a.rs", "rust", "fn go() {}\nfn a(go: F) { go(); fn inner() { go(); } }")
	same2(t, "calls", callsOf(f), []string{"a > go"})
}

func TestAFunctionIsNoRustPath(t *testing.T) {
	t.Parallel()
	x := indexOf(t, tree{
		"Cargo.toml": "[package]\nname = \"one\"\n", "src/lib.rs": "mod a;\nuse a::digest;\nfn go() { digest::outside(); digest(); }\n", "src/a.rs": "pub fn digest() {}\n",
	})
	wantEdge(t, x, "calls", "src/lib.rs#go", "src/a.rs#digest")
	if len(x.Unresolved) != 0 { // "digest::" can only be the crate
		t.Error(x.Unresolved)
	}
}
