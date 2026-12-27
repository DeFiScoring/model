package index

import (
	"bytes"
	"cmp"
	"encoding/json/jsontext"
	"io"
	"slices"
	"strconv"
	"strings"
	"unicode/utf8"

	"golang.org/x/text/cases"
	"golang.org/x/text/language"

	"github.com/DeFiScoring/model/native/go/internal/jsre"
)

func isASCII(s string) bool {
	for i := range len(s) {
		if s[i] >= utf8.RuneSelf {
			return false
		}
	}
	return true
}

// isWordByte is \w of the old rules, which is ASCII only.
func isWordByte(c byte) bool {
	return c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z' || c >= '0' && c <= '9' || c == '_'
}

func isLetter(c byte) bool { return c|0x20 >= 'a' && c|0x20 <= 'z' }

// isSpace is white space as ECMAScript counts it.
func isSpace(r rune) bool {
	switch {
	case r <= ' ':
		return r == ' ' || r >= '\t' && r <= '\r'
	case r < 0xa0:
		return false
	case r >= 0x2000 && r <= 0x200a:
		return true
	}
	switch r {
	case 0xa0, 0x1680, 0x2028, 0x2029, 0x202f, 0x205f, 0x3000, 0xfeff:
		return true
	}
	return false
}

func hasSpace(s string) bool { return strings.ContainsFunc(s, isSpace) }

// upper and lower follow the full Unicode mapping, as the old names of tables did.
func upper(s string) string {
	if isASCII(s) {
		return strings.ToUpper(s)
	}
	return cases.Upper(language.Und).String(s)
}

func lower(s string) string {
	if isASCII(s) {
		return strings.ToLower(s)
	}
	return cases.Lower(language.Und, cases.HandleFinalSigma(true)).String(s)
}

// units is the length in UTF-16 units, which the limits of the old rules count.
func units(s string) int {
	n := 0
	for _, r := range s {
		n++
		if r > 0xffff {
			n++
		}
	}
	return n
}

// cut keeps at most n UTF-16 units. A character that does not fit whole is left out.
func cut(s string, n int) string {
	for i, r := range s {
		if n--; r > 0xffff {
			n--
		}
		if n < 0 {
			return s[:i]
		}
	}
	return s
}

// found is a path in a text with its byte offset.
type found struct {
	value string
	at    int
}

// PathMentions finds file paths of a repository that are written in a text.
func PathMentions(text string) []string {
	out := []string{}
	for _, m := range mentions(text) {
		out = append(out, m.value)
	}
	return out
}

// mentions reads the text once. It finds what this expression finds, and a test compares both:
//
//	(?<![\w@/.-])(?:\.{1,2}\/)*[\w.-]+(?:\/[\w.[\]-]+)+\.[A-Za-z]\w{0,9}(?![\w/])
func mentions(text string) []found {
	var out []found
	name := func(c byte) bool { return isWordByte(c) || c == '.' || c == '-' }
	for i := 0; i < len(text); {
		// A path starts at a name that does not continue something else.
		if !name(text[i]) || i > 0 && (name(text[i-1]) || text[i-1] == '@' || text[i-1] == '/') {
			i++
			continue
		}
		k := i + 1
		for k < len(text) && name(text[k]) {
			k++
		}
		if k == len(text) || text[k] != '/' {
			i = k
			continue
		}
		// The rest is a chain of parts with one "/" between them. The path ends at the last place that can end one.
		end, part := -1, k
		for ; k < len(text); k++ {
			c := text[k]
			if c == '/' {
				if part == k-1 {
					break
				}
				part = k
			} else if c == '.' && k > part+1 && k+1 < len(text) && isLetter(text[k+1]) {
				e := k + 2
				for e < len(text) && isWordByte(text[e]) {
					e++
				}
				if e-k-2 <= 9 && (e == len(text) || text[e] != '/') {
					end = e
				}
			} else if !name(c) && c != '[' && c != ']' {
				break
			}
		}
		if end < 0 {
			i = k // no later start in this chain can end better
			continue
		}
		out = append(out, found{text[i:end], i})
		i = end
	}
	return out
}

func mentionFacts(text, basis string) []Mention {
	out := []Mention{}
	for _, m := range mentions(text) {
		out = append(out, Mention{Basis: basis, Value: m.value, Span: Span{Start: m.at, End: m.at + len(m.value)}})
	}
	return out
}

var heading = jsre.Compile(`^ {0,3}#{1,6}\s+(.+?)\s*#*$`, "")

// fenceOf is the run of "`" or "~" that opens or closes a code block, or "".
func fenceOf(line string) string {
	s := strings.TrimLeft(line, " ")
	if len(line)-len(s) > 3 || s == "" || s[0] != '`' && s[0] != '~' {
		return ""
	}
	n := len(s) - len(strings.TrimLeft(s, s[:1]))
	if n < 3 {
		return ""
	}
	return s[:n]
}

func markdown(text string, f *Facts) {
	f.Paths = mentionFacts(text, "text")
	fence := ""
	for at := 0; at < len(text); {
		end := len(text)
		if nl := strings.IndexByte(text[at:], '\n'); nl >= 0 {
			end = at + nl
		}
		line := strings.TrimSuffix(text[at:end], "\r")
		if x := fenceOf(line); x != "" && (fence == "" || x[0] == fence[0] && len(x) >= len(fence)) {
			if fence == "" {
				fence = x
			} else {
				fence = ""
			}
		}
		if fence == "" && strings.HasPrefix(strings.TrimLeft(line, " "), "#") {
			if m := heading.Find(line); m != nil {
				f.Symbols = append(f.Symbols, Symbol{Name: m.Groups[1].Text, Kind: "heading", Exported: true, Span: Span{Start: at, End: at + len(line)}})
			}
		}
		at = end + 1
	}
}

var (
	yamlComment = jsre.Compile(`(^|\s)#[^\n]*`, "")
	npmCommand  = jsre.Compile(`\bnpm (?:run(?: -s| --silent)? )?([\w:-]+)`, "")
	npmBuiltIn  = []string{"ci", "install", "i", "exec", "run", "audit", "pack", "publish"}
)

// commands reads workflow and package scripts: files they name, and npm scripts they run. Comments are dropped.
func commands(text, language string, f *Facts) {
	live := text
	f.Scripts = []Script{}
	if language == "workflow" {
		live = yamlComment.Replace(text, func(m jsre.Match) string {
			b := []byte(m.Text)
			for i := range b {
				if b[i] != '\n' {
					b[i] = ' '
				}
			}
			return string(b)
		})
		for _, m := range npmCommand.FindAll(live) {
			if name := m.Groups[1].Text; !slices.Contains(npmBuiltIn, name) {
				f.NpmRuns = append(f.NpmRuns, NpmRun{Script: name, Span: Span{Start: m.Start, End: m.End}})
			}
		}
	}
	f.Paths = mentionFacts(live, "command")
	if language == "manifest" {
		f.Scripts = scripts(text)
	}
}

// scripts reads the scripts of a manifest. A manifest that is not JSON has none. A repeated key counts as npm counts it: the last one wins.
func scripts(text string) []Script {
	d := jsontext.NewDecoder(strings.NewReader(text), jsontext.AllowDuplicateNames(true), jsontext.AllowInvalidUTF8(true))
	out := []Script{}
	if t, err := d.ReadToken(); err != nil || t.Kind() != '{' {
		return out
	}
	var body jsontext.Value
	for d.PeekKind() == '"' {
		k, err := d.ReadToken()
		if err != nil {
			return out
		}
		name := k.String()
		v, err := d.ReadValue()
		if err != nil {
			return out
		}
		if name == "scripts" {
			body = v.Clone()
		}
	}
	if t, err := d.ReadToken(); err != nil || t.Kind() != '}' {
		return out
	}
	if _, err := d.ReadToken(); err != io.EOF {
		return out
	}
	d = jsontext.NewDecoder(bytes.NewReader(body), jsontext.AllowDuplicateNames(true), jsontext.AllowInvalidUTF8(true))
	if body.Kind() != '{' {
		return out
	}
	_, _ = d.ReadToken()
	at := map[string]int{}
	type entry struct {
		name string
		v    jsontext.Value
	}
	var list []entry
	for d.PeekKind() == '"' {
		k, _ := d.ReadToken()
		name := k.String()
		v, _ := d.ReadValue()
		i, seen := at[name]
		if !seen {
			i = len(list)
			at[name] = i
			list = append(list, entry{name: name})
		}
		list[i].v = v.Clone()
	}
	// The first implementation listed names that are whole numbers first.
	slices.SortStableFunc(list, func(a, b entry) int { return cmp.Compare(arrayIndex(a.name), arrayIndex(b.name)) })
	for _, e := range list {
		if e.v.Kind() != '"' {
			continue
		}
		b, _ := jsontext.AppendUnquote(nil, e.v)
		out = append(out, Script{Name: e.name, Paths: PathMentions(string(b))})
	}
	return out
}

func arrayIndex(k string) uint64 {
	n, err := strconv.ParseUint(k, 10, 32)
	if err != nil || n == 1<<32-1 || strconv.FormatUint(n, 10) != k {
		return 1 << 40
	}
	return n
}
