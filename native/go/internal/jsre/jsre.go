// Package jsre runs regular expressions of the first implementation with ECMAScript meaning.
//
// The standard library has no look-around, and rules about text were tuned with it. Rewriting them by hand would change
// what they find. Use the standard library for every new rule. The engine backtracks, so bound the text before a match.
package jsre

import (
	"strings"

	"github.com/dlclark/regexp2"
)

// RE is a compiled expression. It is safe for concurrent use.
type RE struct {
	re *regexp2.Regexp
	// fold is set for the flag i without u. ECMAScript then never lets another character match an ASCII letter.
	fold bool
}

// The engine takes the Kelvin sign for a k and the dotted capital I for an i, also in \w. A word right after one of them would stay
// hidden. While it matches, it sees a letter without a case in their place. That is one character too, so no position moves.
var neutral = strings.NewReplacer("\u212a", "\u2135", "\u0130", "\u01bb")

func (r *RE) seen(s string) string {
	if r.fold && strings.ContainsAny(s, "\u212a\u0130") {
		return neutral.Replace(s)
	}
	return s
}

// Match holds byte offsets into the text. A group that did not take part has Start -1.
type Match struct {
	Start, End int
	Text       string
	Groups     []Group // Groups[0] is the whole match
}

// Group is one captured group.
type Group struct {
	Start, End int
	Text       string
}

// Compile accepts the flags i, m, s and u. It panics on a bad pattern, because patterns are constants.
func Compile(pattern, flags string) *RE {
	opts := regexp2.RegexOptions(regexp2.ECMAScript)
	dotAll := false
	for _, f := range flags {
		switch f {
		case 'i':
			opts |= regexp2.IgnoreCase
		case 'm':
			opts |= regexp2.Multiline
		case 's':
			dotAll = true
		case 'u':
			opts |= regexp2.Unicode
		default:
			panic("jsre: unknown flag " + string(f))
		}
	}
	return &RE{regexp2.MustCompile(translate(pattern, dotAll, opts&regexp2.Multiline != 0), opts), opts&regexp2.IgnoreCase != 0 && opts&regexp2.Unicode == 0}
}

// translate writes out what the engine reads differently: "." stops at four line ends, and "$" without m is the very end.
func translate(p string, dotAll, multi bool) string {
	var b strings.Builder
	class := false
	for i := 0; i < len(p); i++ {
		c := p[i]
		switch {
		case c == '\\' && i+1 < len(p):
			i++
			// The engine counts é as a part of a word. ECMAScript does not, so a token right after it would stay hidden.
			switch {
			case p[i] == 'b' && !class:
				b.WriteString(`(?:(?<=\w)(?!\w)|(?<!\w)(?=\w))`)
			case p[i] == 'B' && !class:
				b.WriteString(`(?:(?<=\w)(?=\w)|(?<!\w)(?!\w))`)
			default:
				b.WriteByte(c)
				b.WriteByte(p[i])
			}
			continue
		case class:
			class = c != ']'
			if c == '[' {
				b.WriteByte('\\')
			}
		case strings.HasPrefix(p[i:], "[^]"):
			b.WriteString(`[\s\S]`)
			i += 2
			continue
		case c == '[':
			class = true
		case c == '.' && dotAll:
			b.WriteString(`[\s\S]`)
			continue
		case c == '.':
			b.WriteString(`[^\n\r\u2028\u2029]`)
			continue
		case c == '$' && !multi:
			b.WriteString(`(?![\s\S])`)
			continue
		case c == '$':
			b.WriteString(`(?=[\n\r\u2028\u2029]|(?![\s\S]))`)
			continue
		case c == '^' && multi:
			b.WriteString(`(?<![^\n\r\u2028\u2029])`)
			continue
		}
		b.WriteByte(c)
	}
	return b.String()
}

func must[T any](v T, err error) T {
	if err != nil {
		panic(err) // only a match timeout can fail, and none is set
	}
	return v
}

// Test tells whether the expression matches anywhere.
func (r *RE) Test(s string) bool { return must(r.re.MatchString(r.seen(s))) }

// Find is the first match, or nil.
func (r *RE) Find(s string) *Match {
	m := r.all(s, 1)
	if len(m) == 0 {
		return nil
	}
	return &m[0]
}

// FindAll is every match from left to right, as with the g flag.
func (r *RE) FindAll(s string) []Match { return r.all(s, -1) }

func (r *RE) all(s string, limit int) []Match {
	m := must(r.re.FindStringMatch(r.seen(s)))
	if m == nil {
		return nil
	}
	at, ascii := offsets(s)
	pos := func(i int) int {
		if ascii {
			return i
		}
		return at[i]
	}
	var out []Match
	for ; m != nil && limit != 0; limit-- {
		x := Match{Start: pos(m.Index), End: pos(m.Index + m.Length)}
		x.Text = s[x.Start:x.End]
		for _, g := range m.Groups() {
			if len(g.Captures) == 0 {
				x.Groups = append(x.Groups, Group{Start: -1, End: -1})
				continue
			}
			a, b := pos(g.Index), pos(g.Index+g.Length)
			x.Groups = append(x.Groups, Group{a, b, s[a:b]})
		}
		out = append(out, x)
		m = must(r.re.FindNextMatch(m))
	}
	return out
}

// offsets maps the position of a character to its byte. The engine counts characters.
func offsets(s string) ([]int, bool) {
	ascii := true
	for i := 0; i < len(s); i++ {
		if s[i] >= 0x80 {
			ascii = false
			break
		}
	}
	if ascii {
		return nil, true
	}
	at := make([]int, 0, len(s)+1)
	for i := range s {
		at = append(at, i)
	}
	return append(at, len(s)), false
}

// Replace puts what f returns in the place of every match.
func (r *RE) Replace(s string, f func(Match) string) string {
	found := r.FindAll(s)
	if len(found) == 0 {
		return s
	}
	var b strings.Builder
	last := 0
	for _, m := range found {
		b.WriteString(s[last:m.Start])
		b.WriteString(f(m))
		last = m.End
	}
	b.WriteString(s[last:])
	return b.String()
}

// ReplaceString puts a fixed text in the place of every match. "$1" has no special meaning.
func (r *RE) ReplaceString(s, to string) string {
	return r.Replace(s, func(Match) string { return to })
}

// Split cuts a text at every match, without the groups.
func (r *RE) Split(s string) []string {
	var out []string
	last := 0
	for _, m := range r.FindAll(s) {
		if m.End == m.Start && (m.Start == 0 || m.Start == len(s)) {
			continue
		}
		out = append(out, s[last:m.Start])
		last = m.End
	}
	return append(out, s[last:])
}
