package index

import (
	"iter"
	"sync"
	"unicode/utf16"
	"unsafe"

	sitter "github.com/tree-sitter/go-tree-sitter"
	javascript "github.com/tree-sitter/tree-sitter-javascript/bindings/go"
	python "github.com/tree-sitter/tree-sitter-python/bindings/go"
	rust "github.com/tree-sitter/tree-sitter-rust/bindings/go"
	typescript "github.com/tree-sitter/tree-sitter-typescript/bindings/go"
)

// ParserVersion names the grammars that give facts. A test compares it with go.mod, because another grammar can give other facts.
const ParserVersion = "2+core-0.25.0+javascript-0.25.0+typescript-0.23.2+python-0.25.0+rust-0.24.2"

type grammar struct {
	lang   *sitter.Language
	kinds  []string
	named  []bool
	fields map[string]uint16
	pool   sync.Pool // of *sitter.Parser
}

func newGrammar(p unsafe.Pointer) *grammar {
	g := &grammar{lang: sitter.NewLanguage(p), fields: map[string]uint16{}}
	for i := range g.lang.NodeKindCount() {
		g.kinds = append(g.kinds, g.lang.NodeKindForId(uint16(i)))
		g.named = append(g.named, g.lang.NodeKindIsNamed(uint16(i)))
	}
	for i := range g.lang.FieldCount() {
		g.fields[g.lang.FieldNameForId(uint16(i+1))] = uint16(i + 1)
	}
	return g
}

var grammars = sync.OnceValue(func() map[string]*grammar {
	return map[string]*grammar{
		"javascript": newGrammar(javascript.Language()),
		"typescript": newGrammar(typescript.LanguageTypescript()),
		"tsx":        newGrammar(typescript.LanguageTSX()),
		"python":     newGrammar(python.Language()),
		"rust":       newGrammar(rust.Language()),
	}
})

// Syntax is a syntax tree copied into Go memory. The parser's own tree is closed before Parse returns, so there is
// nothing to release, and many goroutines can read one tree.
type Syntax struct {
	text  string
	kinds []string
	field map[string]uint16
	nodes []node
}

// node is one visible node. The nodes stand in the order of the text, a parent before its children.
type node struct {
	kind, field        uint16
	flags              uint8
	start, end         uint32
	parent, first, nxt int32 // -1 for none
}

const (
	flagNamed = 1 << iota
	flagMissing
	flagError
)

const errorKind = 65535

// Syn is a place in a syntax tree. The zero Syn is "no node": its kind and text are empty and it has no relatives.
type Syn struct {
	s *Syntax
	i int32
}

// Parse reads a text in "javascript", "typescript", "tsx", "python" or "rust". It is false for another language. Damaged source still gives a tree.
func Parse(text, language string) (*Syntax, bool) {
	g := grammars()[language]
	if g == nil {
		return nil, false
	}
	p, _ := g.pool.Get().(*sitter.Parser)
	if p == nil {
		p = sitter.NewParser()
		if err := p.SetLanguage(g.lang); err != nil {
			panic("index: grammar does not fit the parser")
		}
	}
	defer g.pool.Put(p)
	tree := p.Parse([]byte(text), nil)
	defer func() { tree.Close() }()
	s := &Syntax{text: text, kinds: g.kinds, field: g.fields}
	if !tree.RootNode().HasError() {
		s.copy(tree, g.named, nil)
		return s, true
	}
	// How the parser repairs damaged source depends on the number of bytes that it skips. The first implementation gave it
	// UTF-16, so such a file is read again in that form. A file without an error has one tree in both forms.
	tree.Close()
	units, at := utf16Text(text)
	tree = p.ParseUTF16LE(units, nil)
	s.copy(tree, g.named, at)
	return s, true
}

// utf16Text is the text in UTF-16 with the byte offset of each unit and of the end.
func utf16Text(text string) ([]uint16, []uint32) {
	units, at := make([]uint16, 0, len(text)), make([]uint32, 0, len(text)+1)
	for i, r := range text {
		n := len(units)
		units = utf16.AppendRune(units, r)
		for range len(units) - n {
			at = append(at, uint32(i))
		}
	}
	return units, append(at, uint32(len(text)))
}

// copy reads the tree once. at maps units of UTF-16 to bytes, and is nil when the tree counts bytes.
func (s *Syntax) copy(tree *sitter.Tree, named []bool, at []uint32) {
	c := tree.Walk()
	defer c.Close()
	root := c.Node()
	broken := root.HasError()
	s.nodes = make([]node, 0, root.DescendantCount())
	parent, before := int32(-1), int32(-1)
	for {
		n := c.Node()
		here := int32(len(s.nodes))
		x := node{kind: n.KindId(), field: c.FieldId(), start: uint32(n.StartByte()), end: uint32(n.EndByte()), parent: parent, first: -1, nxt: -1}
		if at != nil {
			x.start, x.end = at[x.start/2], at[x.end/2]
		}
		if x.kind == errorKind || named[x.kind] {
			x.flags |= flagNamed
		}
		if broken {
			if n.IsMissing() {
				x.flags |= flagMissing
			}
			if n.HasError() {
				x.flags |= flagError
			}
		}
		s.nodes = append(s.nodes, x)
		if before >= 0 {
			s.nodes[before].nxt = here
		} else if parent >= 0 {
			s.nodes[parent].first = here
		}
		if c.GotoFirstChild() {
			parent, before = here, -1
			continue
		}
		before = here
		for !c.GotoNextSibling() {
			if !c.GotoParent() {
				return
			}
			before = parent
			parent = s.nodes[parent].parent
		}
	}
}

// Root is the whole program.
func (s *Syntax) Root() Syn { return Syn{s, 0} }

func (n Syn) at(i int32) Syn {
	if i < 0 {
		return Syn{}
	}
	return Syn{n.s, i}
}

// OK is false for "no node".
func (n Syn) OK() bool { return n.s != nil }

// Kind is the name of the grammar rule or the token itself.
func (n Syn) Kind() string {
	if n.s == nil {
		return ""
	}
	k := n.s.nodes[n.i].kind
	if k == errorKind {
		return "ERROR"
	}
	return n.s.kinds[k]
}

// Is tells whether the kind is one of the given ones.
func (n Syn) Is(kinds ...string) bool {
	k := n.Kind()
	for _, x := range kinds {
		if x == k {
			return n.s != nil
		}
	}
	return false
}

// Start is the offset of the first byte.
func (n Syn) Start() int {
	if n.s == nil {
		return 0
	}
	return int(n.s.nodes[n.i].start)
}

// End is the offset after the last byte.
func (n Syn) End() int {
	if n.s == nil {
		return 0
	}
	return int(n.s.nodes[n.i].end)
}

// Text is the source of the node. It shares memory with the whole text.
func (n Syn) Text() string {
	if n.s == nil {
		return ""
	}
	return n.s.text[n.Start():n.End()]
}

func (n Syn) flag(f uint8) bool { return n.s != nil && n.s.nodes[n.i].flags&f != 0 }

// Named is false for tokens such as "(".
func (n Syn) Named() bool { return n.flag(flagNamed) }

// Missing is true for a token that the parser added to repair the text.
func (n Syn) Missing() bool { return n.flag(flagMissing) }

// HasError is true when the parser did not understand something in the node.
func (n Syn) HasError() bool { return n.flag(flagError) }

// Parent is the node around this one.
func (n Syn) Parent() Syn {
	if n.s == nil {
		return n
	}
	return n.at(n.s.nodes[n.i].parent)
}

// Children are the direct children with all tokens.
func (n Syn) Children() iter.Seq[Syn] {
	return func(yield func(Syn) bool) {
		if n.s == nil {
			return
		}
		for i := n.s.nodes[n.i].first; i >= 0; i = n.s.nodes[i].nxt {
			if !yield(Syn{n.s, i}) {
				return
			}
		}
	}
}

// NamedChildren are the direct children without tokens. Comments are among them.
func (n Syn) NamedChildren() iter.Seq[Syn] {
	return func(yield func(Syn) bool) {
		for c := range n.Children() {
			if c.Named() && !yield(c) {
				return
			}
		}
	}
}

// All is the node and everything in it, in the order of the text.
func (n Syn) All() iter.Seq[Syn] {
	return func(yield func(Syn) bool) {
		if n.s == nil {
			return
		}
		stop := int32(len(n.s.nodes))
		for up := n; up.OK(); up = up.Parent() {
			if next := n.s.nodes[up.i].nxt; next >= 0 {
				stop = next
				break
			}
		}
		for i := n.i; i < stop; i++ {
			if !yield(Syn{n.s, i}) {
				return
			}
		}
	}
}

// Field is the first child with a field name of the grammar.
func (n Syn) Field(name string) Syn {
	if n.s == nil {
		return n
	}
	id, ok := n.s.field[name]
	if !ok {
		return Syn{}
	}
	for i := n.s.nodes[n.i].first; i >= 0; i = n.s.nodes[i].nxt {
		if n.s.nodes[i].field == id {
			return Syn{n.s, i}
		}
	}
	return Syn{}
}

// StartRow is the line of the first byte, counted from 0 as in a syntax tree.
func (n Syn) StartRow() int { return n.row(n.Start()) }

// EndRow is the line of the end, counted from 0.
func (n Syn) EndRow() int { return n.row(n.End()) }

func (n Syn) row(at int) int {
	if n.s == nil {
		return 0
	}
	rows := 0
	for i := range at {
		if n.s.text[i] == '\n' {
			rows++
		}
	}
	return rows
}
