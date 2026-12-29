package planning

import (
	"regexp"
	"slices"
	"strconv"
	"strings"
	"sync"

	"github.com/DeFiScoring/model/native/go/internal/jsre"
)

// This file reads issue and document text. The text is data written by anyone: these functions look for fixed forms and
// never act on it. Each pattern works on one line or on a bounded window, so that hostile text cannot take more than linear time.
// All of them run over the text of a page. Its marks stand for the few characters outside ASCII that a rule names.

var pathForm = jsre.Compile(`^[\w@.-][\w@.+-]*(?:/[\w@.+-]+)*/?$`, "")
var fileForm = jsre.Compile(`\.(?:mjs|cjs|js|ts|tsx|jsx|go|py|rs|sql|md|json|jsonc|ya?ml|toml|html|css)$`, "")
var symbolForm = jsre.Compile(`^[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*(?:\(\))?$`, "")
var symbolMark = jsre.Compile(`[a-z][A-Z]|_|\(\)$|^[A-Z][\w]*\.[A-Z]`, "")

// IsPath accepts a repository path as a person writes it: with a slash, or a file name with a known extension.
func IsPath(s string) bool {
	if len(s) > 300 || !isPlain(s) || !pathForm.Test(s) {
		return false
	}
	for x := range strings.SplitSeq(s, "/") {
		if x == "." || x == ".." {
			return false
		}
	}
	return strings.Contains(s, "/") || fileForm.Test(s) || s == "go.mod"
}

func isSymbol(s string) bool {
	return len(s) <= 120 && isPlain(s) && symbolForm.Test(s) && symbolMark.Test(s)
}

// Covers tells whether a named path covers another one. A name without a final slash can be a file or a directory.
func Covers(scope, path string) bool {
	if scope == path {
		return true
	}
	if strings.HasSuffix(scope, "/") {
		return strings.HasPrefix(path, scope) || len(scope) == len(path)+1 && strings.HasPrefix(scope, path)
	}
	return len(path) > len(scope) && path[len(scope)] == '/' && strings.HasPrefix(path, scope)
}

func overlaps(a, b string) bool { return Covers(a, b) || Covers(b, a) }

func space(c byte) bool { return c == ' ' || c >= '\t' && c <= '\r' }
func blank(c byte) bool { return c == ' ' || c == '\t' }
func digit(c byte) bool { return c >= '0' && c <= '9' }
func wordByte(c byte) bool {
	return c == '_' || digit(c) || c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z'
}

func trimStart(s string) string {
	for len(s) > 0 && space(s[0]) {
		s = s[1:]
	}
	return s
}

// eachLine calls f with every line and its offset. A text that ends with a line break has an empty last line.
func eachLine(text string, f func(line string, at int)) {
	for at := 0; at <= len(text); {
		end := len(text)
		if n := strings.IndexByte(text[at:], '\n'); n >= 0 {
			end = at + n
		}
		f(text[at:end], at)
		at = end + 1
	}
}

// fenceAt reads the opening or closing mark of a code block, after quotes and one list mark.
func fenceAt(line string) (run, rest string, ok bool) {
	i := 0
	for i < len(line) && i < 12 && (blank(line[i]) || line[i] == '>') {
		i++
	}
	if i+1 < len(line) && strings.IndexByte("-*+", line[i]) >= 0 && blank(line[i+1]) {
		for i++; i < len(line) && blank(line[i]); i++ {
		}
	}
	if i >= len(line) || line[i] != '`' && line[i] != '~' {
		return "", "", false
	}
	end := i
	for end < len(line) && line[end] == line[i] {
		end++
	}
	return line[i:end], line[end:], end-i >= 3
}

func blankOut(b []byte, from, to int) {
	for i := from; i < to; i++ {
		if b[i] != '\n' {
			b[i] = ' '
		}
	}
}

// mask makes code blocks and comments blank, so offsets stay valid. An open block runs to the end of the text.
func mask(text string) string {
	fenced, commented := strings.Contains(text, "```") || strings.Contains(text, "~~~"), strings.Contains(text, "<!--")
	if !fenced && !commented {
		return text
	}
	out := []byte(text)
	if fenced {
		fence := ""
		eachLine(text, func(line string, at int) {
			run, rest, ok := fenceAt(line)
			closing := false
			if ok && fence == "" && (run[0] != '`' || !strings.Contains(rest, "`")) {
				fence = run
			} else if ok && fence != "" && run[0] == fence[0] && len(run) >= len(fence) && trimStart(rest) == "" {
				closing = true
			}
			if fence != "" {
				blankOut(out, at, at+len(line))
			}
			if closing {
				fence = ""
			}
		})
	}
	s := string(out)
	for a := strings.Index(s, "<!--"); a >= 0; {
		end := len(s)
		if z := strings.Index(s[a:], "-->"); z >= 0 {
			end = a + z + 3
		}
		blankOut(out, a, end)
		n := strings.Index(s[end:], "<!--")
		if n < 0 {
			break
		}
		a = end + n
	}
	return string(out)
}

// eachTick finds the texts in code marks on one line, up to 300 characters long.
func eachTick(s string, shortest int, f func(from, to int)) {
	for i := strings.IndexByte(s, '`'); i >= 0 && i < len(s); {
		j := i + 1
		for j < len(s) && s[j] != '`' && s[j] != '\n' {
			j++
		}
		if n := j - i - 1; j < len(s) && s[j] == '`' && n >= shortest && n <= 300 {
			f(i+1, j)
			j++
		}
		n := strings.IndexByte(s[j:], '`')
		if n < 0 {
			return
		}
		i = j + n
	}
}

// plainOnly makes the text in code marks blank too.
func plainOnly(text string) string {
	if !strings.Contains(text, "`") {
		return text
	}
	out := []byte(text)
	eachTick(text, 0, func(from, to int) { blankOut(out, from-1, to+1) })
	return string(out)
}

// reference is one issue or pull request that a text names. from and to include the words before the number.
type reference struct{ number, start, end, from, to int }

// repoRules are the patterns that contain the name of a repository.
type repoRules struct{ ref, closes, refs, target *jsre.RE }

var rulesCache sync.Map

func escapeName(s string) string {
	var b strings.Builder
	for i := 0; i < len(s); i++ {
		if strings.IndexByte(`.*+?^${}()|[]\`, s[i]) >= 0 {
			b.WriteByte('\\')
		}
		b.WriteByte(s[i])
	}
	return b.String()
}

func rulesFor(repo string) *repoRules {
	if r, ok := rulesCache.Load(repo); ok {
		return r.(*repoRules)
	}
	name := escapeName(repo)
	target := `(?:https://github\.com/` + name + `/issues/|` + name + `#|(?<![\w/-])(?:#|GH-))(\d{1,9})\b`
	// [#7](address) and "issue #7" name the same thing as #7.
	one := `(?:issues?\s+)?\[?(?:` + strings.Replace(target, `(\d`, `(?:\d`, 1) + `)(?:\]\([^\s)]{0,300}\))?`
	list := one + `(?:\s*(?:,|and|&)\s*` + one + `)*`
	r := &repoRules{
		ref:    jsre.Compile(`((?:issues?|prs?|pull requests?|tasks?)[ \t]+)?(?:https://github\.com/`+name+`/(?:issues|pull)/(\d{1,9})\b|`+name+`#(\d{1,9})\b|(?<![\w/&-])(?:#|GH-)(\d{1,9})\b)`, "i"),
		closes: jsre.Compile(`\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\b:?\s+`+list, "i"),
		refs:   jsre.Compile(`\b(?:refs?|references|part of|implement(?:s|ed)?|address(?:es|ed)?)\b:?\s+`+list, "i"),
		target: jsre.Compile(target, "i"),
	}
	// The names of repositories come from input, so the cache must not grow without a limit.
	n := 0
	rulesCache.Range(func(any, any) bool { n++; return n < 64 })
	if n >= 64 {
		rulesCache.Clear()
	}
	rulesCache.Store(repo, r)
	return r
}

func hasDigit(s string) bool { return strings.ContainsAny(s, "0123456789") }

// hasLetter tells whether a text has an ASCII letter.
func hasLetter(s string) bool {
	return strings.ContainsFunc(s, func(r rune) bool { return r >= 'a' && r <= 'z' || r >= 'A' && r <= 'Z' })
}

// containsFold is strings.Contains without case. word must be lower-case ASCII.
func containsFold(s, word string) bool {
	for i := 0; i+len(word) <= len(s); i++ {
		if s[i]|0x20 == word[0]|0x20 && strings.EqualFold(s[i:i+len(word)], word) {
			return true
		}
	}
	return false
}

// numbers finds "#12" in this repository. "owner/other#12" and a link such as "[website #12](...)" belong to another one.
func (r *repoRules) numbers(s string, at int) []reference {
	if !hasDigit(s) {
		return nil
	}
	var out []reference
	for _, m := range r.ref.FindAll(s) {
		g := m.Groups
		if g[4].Start >= 0 {
			from, open := max(0, m.Start-200), strings.LastIndexByte(s[:m.Start+1], '[')
			if open >= from && !strings.Contains(s[open:m.Start], "]") {
				if n := strings.IndexByte(s[m.Start:], ']'); n >= 0 && m.Start+n+1 < len(s) && s[m.Start+n+1] == '(' && hasLetter(s[open:m.Start]) {
					continue
				}
			}
		}
		lead := 0
		if g[1].Start >= 0 {
			lead = g[1].End - g[1].Start
		}
		n, _ := strconv.Atoi(g[2].Text + g[3].Text + g[4].Text)
		out = append(out, reference{n, at + m.Start + lead, at + m.End, m.Start, m.End})
	}
	return out
}

var gapBetween = jsre.Compile(`^\s*(?:\([^()]{0,200}\)\s*)?(?:[,/&+]|and|\]\([^)\s]{0,300}\))?[\s[*_]*(?:and\s+)?$`, "i")
var gapBefore = jsre.Compile(`^[\s*_:\x02[-]*$`, "")

// listAt is the unbroken list of references at the start of a text. "#4, #5 and #6 (notes)" is one. "#4; see #5" ends at 4.
func (r *repoRules) listAt(s string, at int) []reference {
	pos := 0
	all := r.numbers(s, at)
	for i, n := range all {
		re := gapBetween
		if i == 0 {
			re = gapBefore
		}
		if !re.Test(s[pos:n.from]) {
			return all[:i]
		}
		pos = n.to
	}
	return all
}

// unique keeps the place of the first value of each key and the content of the last.
func unique[T any, K comparable](list []T, key func(T) K) []T {
	at, out := map[K]int{}, make([]T, 0, len(list))
	for _, x := range list {
		k := key(x)
		if i, ok := at[k]; ok {
			out[i] = x
			continue
		}
		at[k] = len(out)
		out = append(out, x)
	}
	return out
}

// clause is a sentence or a table cell, with its offset. Code marks must be blank already.
type clause struct {
	text string
	at   int
}

func clauses(text string) []clause {
	var out []clause
	eachLine(text, func(line string, at int) {
		from := 0
		for i := 0; i < len(line); i++ {
			c := line[i]
			if c != '|' && (c != '.' && c != ';' && c != '!' && c != '?' || i+1 < len(line) && !space(line[i+1])) {
				continue
			}
			out = append(out, clause{line[from:i], at + from})
			from = i + 1
		}
		out = append(out, clause{line[from:], at + from})
	})
	return out
}

var negated = jsre.Compile(`(?:\b(?:not|never|nor|no longer|cannot|without)|n['\x03]t)(?:[ \t]+[\w-]{1,30}){0,3}[ \t]*$`, "i")
var otherItem = jsre.Compile(`#\d|\bGH-\d|\b(?:issue|task|pr) \d`, "i")

func tail(s string, n int) string { return s[max(0, len(s)-n):] }

type subjectOf int

const (
	aboutThis subjectOf = iota
	aboutOther
	aboutDenied
)

// about tells whether the words before a statement deny it, or say it about something else.
func about(before string) subjectOf {
	s := tail(before, 200)
	if negated.Test(s) {
		return aboutDenied
	}
	if hasDigit(s) && otherItem.Test(s) {
		return aboutOther
	}
	return aboutThis
}

// heading is a title and the text below it, up to the next heading of the same or a higher level.
type heading struct {
	level       int
	name        string // plain text of the page, for the rules
	from        int
	start, end  int
	first, last int // where the name stands
}

var emphasis = strings.NewReplacer("*", "", "_", "", "`", "")

func sections(text string) []heading {
	var heads []heading
	eachLine(text, func(line string, at int) {
		level := 0
		for level < len(line) && line[level] == '#' {
			level++
		}
		i := level
		for i < len(line) && blank(line[i]) {
			i++
		}
		if level < 1 || level > 6 || i == level || i == len(line) || space(line[i]) {
			return
		}
		name := trimEnd(line[i:])
		end := len(name)
		for end > 0 && name[end-1] == '#' {
			end--
		}
		if end > 0 && end < len(name) && !space(name[end-1]) {
			end = len(name)
		}
		heads = append(heads, heading{level: level, name: trim(emphasis.Replace(name[:end])), from: at, start: at + len(line), first: at + i, last: at + i + end})
	})
	// Each heading ends the open ones of the same or a deeper level.
	var open []int
	for i := range heads {
		for len(open) > 0 && heads[open[len(open)-1]].level >= heads[i].level {
			heads[open[len(open)-1]].end = heads[i].from
			open = open[:len(open)-1]
		}
		open = append(open, i)
	}
	for _, i := range open {
		heads[i].end = len(text)
	}
	return heads
}

type listItem struct {
	checked    *bool
	start, end int
}

// itemOn reads one list item: its box, if it has one, and where its text starts.
func itemOn(line string) (checked *bool, start int, ok bool) {
	i := 0
	for i < len(line) && blank(line[i]) {
		i++
	}
	if i == len(line) {
		return nil, 0, false
	}
	if strings.IndexByte("-*+", line[i]) >= 0 {
		i++
	} else {
		from := i
		for i < len(line) && i-from < 6 && digit(line[i]) {
			i++
		}
		if i == from || i == len(line) || line[i] != '.' && line[i] != ')' {
			return nil, 0, false
		}
		i++
	}
	from := i
	for i < len(line) && blank(line[i]) {
		i++
	}
	if i == from || i == len(line) || space(line[i]) {
		return nil, 0, false
	}
	if i+3 < len(line) && line[i] == '[' && line[i+2] == ']' && (line[i+1] == ' ' || line[i+1]|0x20 == 'x') && blank(line[i+3]) {
		j := i + 3
		for j < len(line) && blank(line[j]) {
			j++
		}
		if j < len(line) && !space(line[j]) {
			done := line[i+1] != ' '
			return &done, j, true
		}
	}
	return nil, i, true
}

// itemsBelow are the list items directly below an offset, after blank lines. Other text ends the list.
func itemsBelow(text string, from, to int) []listItem {
	var out []listItem
	live := true
	eachLine(text[from:to], func(line string, at int) {
		if !live || trimStart(line) == "" {
			return
		}
		if checked, start, ok := itemOn(line); ok {
			out = append(out, listItem{checked, from + at + start, from + at + len(trimEnd(line))})
		} else if len(line) < 2 || !blank(line[0]) || !blank(line[1]) {
			live = false
		}
	})
	return out
}

func lineEnd(text string, at int) int {
	if n := strings.IndexByte(text[at:], '\n'); n >= 0 {
		return at + n
	}
	return len(text)
}

// Span is a range of positions in UTF-16 code units.
type Span struct {
	Start int `json:"start"`
	End   int `json:"end"`
}

// Mention is an issue number with its place.
type Mention struct {
	Number int `json:"number"`
	Start  int `json:"start"`
	End    int `json:"end"`
}

// PathMention is a path with its place.
type PathMention struct {
	Path  string `json:"path"`
	Start int    `json:"start"`
	End   int    `json:"end"`
}

// SymbolMention is a name from code with its place.
type SymbolMention struct {
	Name  string `json:"name"`
	Start int    `json:"start"`
	End   int    `json:"end"`
}

// Criterion is one acceptance criterion. Checked is nil when it has no box.
type Criterion struct {
	Text    string `json:"text"`
	Checked *bool  `json:"checked"`
	Start   int    `json:"start"`
	End     int    `json:"end"`
}

// CitedFile is a link to a file at an exact commit.
type CitedFile struct {
	Repo   string `json:"repo"`
	Commit string `json:"commit"`
	Path   string `json:"path"`
	Start  int    `json:"start"`
	End    int    `json:"end"`
}

// Relation is a statement of an author about two issues: duplicate_of, superseded_by, supersedes or regression_of.
type Relation struct {
	Kind   string `json:"kind"`
	Number int    `json:"number"`
	Start  int    `json:"start"`
	End    int    `json:"end"`
}

// Parsed are the facts of one issue text. Every position counts UTF-16 code units of the body, so that each fact can be cited.
type Parsed struct {
	Key                 *string         `json:"key"`
	MilestoneTag        *string         `json:"milestone_tag"`
	Priority            *string         `json:"priority"`
	DependenciesStated  bool            `json:"dependencies_stated"`
	DependenciesUnclear bool            `json:"dependencies_unclear"`
	DependsOn           []Mention       `json:"depends_on"`
	OwnedPaths          []PathMention   `json:"owned_paths"`
	OwnershipUnclear    bool            `json:"ownership_unclear"`
	Criteria            []Criterion     `json:"criteria"`
	CriteriaUnclear     bool            `json:"criteria_unclear"`
	Objective           *Span           `json:"objective"`
	Mentions            []PathMention   `json:"mentions"`
	Symbols             []SymbolMention `json:"symbols"`
	Cited               []CitedFile     `json:"cited"`
	Relations           []Relation      `json:"relations"`
}

var noneForm = jsre.Compile(`^[\s*_:\x02-]*(?:none|nothing|n/a|no (?:[a-z]{1,12} )?(?:issues?|dependenc(?:y|ies)|tasks?|work))\b`, "i")
var dependsWord = jsre.Compile(`\b(?:depends on|blocked by)\b|^[\s>*_-]{0,20}dependencies\b(?=[*_ \t]{0,6}[:\x02])`, "i")
var dependsHead = jsre.Compile(`^(?:dependencies|depends on|blocked by)\s*:?$`, "i")

// onlyMarks is true when nothing is left but emphasis, separators and spaces.
func onlyMarks(s string) bool {
	for i := 0; i < len(s); i++ {
		if !space(s[i]) && strings.IndexByte("*_:-\x02", s[i]) < 0 {
			return false
		}
	}
	return true
}

// dependencies reads statements about dependencies. unclear means that there is one which these rules cannot read.
func (r *repoRules) dependencies(bare string, parts []clause, heads []heading) (found []Mention, stated, unclear bool) {
	take := func(l []reference) {
		for _, n := range l {
			found = append(found, Mention{n.number, n.start, n.end})
		}
		stated = true
	}
	list := func(items []listItem) {
		for _, i := range items {
			text := bare[i.start:i.end]
			if noneForm.Test(text) {
				stated = true
			} else if n := r.numbers(text, i.start); len(n) == 0 || negated.Test(text[:n[0].from]) {
				unclear = true
			} else {
				take(n)
			}
		}
	}
	read := func(text string, at int, below []listItem) {
		if l := r.listAt(text, at); len(l) > 0 {
			take(l)
		} else if noneForm.Test(text) {
			stated = true
		} else if onlyMarks(text) && len(below) > 0 {
			list(below)
		} else {
			unclear = true
		}
	}
	for _, c := range parts {
		if !containsFold(c.text, "depend") && !containsFold(c.text, "blocked by") {
			continue
		}
		for _, m := range dependsWord.FindAll(c.text) {
			who := about(c.text[:m.Start])
			if who == aboutOther {
				continue
			}
			if who == aboutDenied {
				unclear = true
				continue
			}
			end := c.at + len(c.text)
			var below []listItem
			if end == lineEnd(bare, c.at) {
				below = itemsBelow(bare, end, len(bare))
			}
			read(c.text[m.End:], c.at+m.End, below)
		}
	}
	for _, h := range heads {
		if !dependsHead.Test(h.name) {
			continue
		}
		items, rest := itemsBelow(bare, h.start, h.end), bare[h.start:h.end]
		lead := len(rest) - len(trimStart(rest))
		switch {
		case len(items) > 0:
			list(items)
		case lead == len(rest):
			unclear = true
		case !containsFold(rest, "depends on") && !containsFold(rest, "blocked by") || !dependsPhrase.Test(rest):
			read(rest[lead:min(len(rest), lead+2000)], h.start+lead, nil)
		}
	}
	return unique(found, func(m Mention) int { return m.Number }), stated, unclear
}

var dependsPhrase = jsre.Compile(`\b(?:depends on|blocked by)\b`, "i")

type tick struct {
	value      string
	start, end int
}

func ticks(s string, at int) []tick {
	var out []tick
	eachTick(s, 1, func(from, to int) { out = append(out, tick{trim(s[from:to]), at + from, at + to}) })
	return out
}

var ownWord = jsre.Compile(`\b(?:proposed (?:\w{1,30} )?(?:ownership|path)|owns|owned paths?|ownership)\b`, "i")
var ownHead = jsre.Compile(`^(?:proposed )?(?:ownership|owned paths?)\s*:?$`, "i")

// ownership finds the paths that the issue says it owns. unclear means that a name could not be read, so the list can be too short.
func ownership(text, bare string, parts []clause, heads []heading) (found []PathMention, unclear bool) {
	take := func(from, to int) int {
		last := -1
		for _, x := range ticks(text[from:to], from) {
			if IsPath(x.value) {
				found = append(found, PathMention{x.value, x.start, x.end})
			} else if !isSymbol(x.value) || strings.ContainsAny(x.value, "/*") {
				unclear = true
			}
			last = x.start
		}
		return last
	}
	// The first statement of a sentence reads all names after it. A later one only needs to know whether a name follows it.
	for _, c := range parts {
		if !containsFold(c.text, "own") && !containsFold(c.text, "proposed") {
			continue
		}
		read, last := false, -1
		for _, m := range ownWord.FindAll(c.text) {
			if about(c.text[:m.Start]) != aboutThis {
				continue
			}
			from, end := c.at+m.End, c.at+len(c.text)
			if !read {
				read, last = true, take(from, end)
			}
			if last >= from {
				continue
			}
			var items []listItem
			if end == lineEnd(bare, c.at) && onlyMarks(bare[from:end]) {
				items = itemsBelow(text, end, len(text))
			}
			for _, i := range items {
				if take(i.start, i.end) < 0 {
					unclear = true
				}
			}
			if len(items) == 0 && (strings.EqualFold(m.Text[:min(8, len(m.Text))], "proposed") || strings.EqualFold(m.Text[:min(5, len(m.Text))], "owned")) {
				unclear = true
			}
		}
	}
	for _, h := range heads {
		if ownHead.Test(h.name) && take(h.start, h.end) < 0 {
			unclear = true
		}
	}
	return unique(found, func(p PathMention) string { return p.Path }), unclear
}

// These words are also said about parts of the code. They count only when the sentence is about the issue itself.
// The words are looked for first, because looking back from every character takes quadratic time.
func own(words string) *jsre.RE {
	return jsre.Compile(`\b(?=`+words+`)(?<=^\W*(?:status\W{1,6})?(?:(?:(?:this|the) (?:issue|task|ticket|request|proposal) |this |it )?(?:is|was|has been) (?:(?:now|already|fully) )?|this (?:work|issue|task|ticket) (?:has )?|now |(?:closed|closing|dropped|abandoned),? (?:as )?)?)`+words+`\b`, "i")
}

var relationRules = []struct {
	kind string
	re   *jsre.RE
}{
	{"duplicate_of", jsre.Compile(`\b(?:duplicates?|dupe?s?)(?: of)?\b`, "i")},
	{"duplicate_of", own(`same as\b(?!.{0,60}\b(?:but|except)\b)`)},
	{"superseded_by", jsre.Compile(`\b(?:(?:superseded|obsoleted)(?: in part| partly)? by|superseded in favou?r of|(?:made|rendered) obsolete by)\b`, "i")},
	{"superseded_by", own(`(?:(?:replaced|succeeded) by|(?:superseded|obsolete)[,;:]? (?:see|use)|superseded(?=:)|in favou?r of|(?:moved|continued) (?:to|in)|(?:folded|merged|consolidated) into|no longer needed because of)`)},
	{"superseded_by", own(`(?:(?:please )?(?:use|see)|tracked in)(?=[^\n]{1,300}\binstead\b)`)},
	{"supersedes", jsre.Compile(`\bsupersedes\b`, "i")},
	{"regression_of", jsre.Compile(`\b(?:regression (?:of|from)|reopens|broke again after)\b`, "i")},
}

// A condition, a guess, a question or a quote does not say what is so.
var unsure = jsre.Compile(`\b(?:if|unless|whether|when|once|until|(?<!\b(?:in|since|last|early|late) )may|might|could|should|would|can|perhaps|maybe|possibly)\b(?:[ \t,]+(?:this|it|that|the|a|an|issue|task|ticket|is|was|be|been|being|has|have|now|also|just|already|still|same|all))*[ \t]*$`, "i")

// Something else that the sentence is about: another document, or a part of the code.
var otherSubject = jsre.Compile(`\b[A-Z]{2,10}-\d{1,6}(?:[ \t]+(?:is|was|has been|now|already))*[ \t]*$|~~\s*$`, "")
var quotedLine = jsre.Compile(`^[ \t]{0,12}(?:(?:[-*+]|\d{1,9}[.)])[ \t]{1,8}){0,3}>`, "")

// "The cache is superseded by #2" is about the cache. Only a word that can stand for the whole issue may do that here.
var otherThing = jsre.Compile(`(?<!\b(?:this|that|which|it|issue|task|ticket|request|proposal|work))[ \t]+(?:is|was|are|were|has been|have been)(?:[ \t]+(?:now|already|since|also|fully|partly))*[ \t]*$`, "i")

// Words between quotation marks are the words of somebody else.
func insideQuotes(before string) bool {
	return strings.Count(before, `"`)%2 == 1 || strings.LastIndexByte(before, markOpen) > strings.LastIndexByte(before, markClose)
}

var movedWord = jsre.Compile(`^(?:moved|continued|folded|merged|consolidated)`, "i")
var useWord = jsre.Compile(`^(?:(?:please )?(?:use|see)|tracked in)$`, "i")
var insteadForm = jsre.Compile(`^[\s*_)\]]*instead[\s*_)\]]*$`, "i")
var closingMarks = jsre.Compile(`^[\s*_)\]]*$`, "")
var linkTarget = jsre.Compile(`^\]?\([^)\s]*\)`, "")
var reversed = jsre.Compile(`\b(?:supersedes|replaces|obsoletes) this(?: (?:issue|task|ticket|request|proposal))?\s*(?=$|[,:(])`, "i")

func asserted(text string, c clause) bool {
	end := c.at + len(c.text)
	if end < len(text) && text[end] == '?' {
		return false
	}
	return !quotedLine.Test(text[strings.LastIndexByte(text[:c.at], '\n')+1 : min(len(text), c.at+20)])
}

func stated(before string) bool {
	s := tail(before, 200)
	return about(s) == aboutThis && !unsure.Test(s) && !otherSubject.Test(s)
}

func (r *repoRules) relations(bare string, parts []clause) []Relation {
	out := []Relation{}
	for _, c := range parts {
		if !hasDigit(c.text) { // no relation without a number
			continue
		}
		var found []Relation
		for _, rule := range relationRules {
			for _, m := range rule.re.FindAll(c.text) {
				before := c.text[:m.Start]
				if !stated(before) || insideQuotes(before) || rule.kind == "superseded_by" && otherThing.Test(tail(before, 200)) {
					continue
				}
				rest := c.text[m.End:]
				all := r.listAt(rest, c.at+m.End)
				// A part of the work can move. Only a sentence that ends there moves all of it.
				after := ""
				if len(all) > 0 {
					after = linkTarget.ReplaceString(rest[all[0].end-c.at-m.End:], "")
				}
				if movedWord.Test(m.Text) && !closingMarks.Test(after) {
					continue
				}
				// "Use #2 instead" is about the whole issue. "Use #2 instead of the parser" is not.
				if useWord.Test(m.Text) && !insteadForm.Test(after) {
					continue
				}
				if len(all) > 0 {
					found = append(found, Relation{rule.kind, all[0].number, all[0].start, all[0].end})
				}
			}
		}
		// "#2 supersedes this issue" says it the other way round.
		if containsFold(c.text, "es this") {
			for _, m := range reversed.FindAll(c.text) {
				lead := c.text[:m.Start]
				end := tail(lead, 400)
				all := r.numbers(end, c.at+len(lead)-len(end))
				if len(all) == 0 || slices.ContainsFunc(all, func(n reference) bool { return n.number != all[0].number }) {
					continue
				}
				n := all[len(all)-1]
				if closingMarks.Test(end[n.to:]) && !unsure.Test(tail(lead, 200)) && !insideQuotes(lead) {
					found = append(found, Relation{"superseded_by", n.number, n.start, n.end})
				}
			}
		}
		if len(found) > 0 && asserted(bare, c) {
			out = append(out, found...)
		}
	}
	type key struct {
		kind   string
		number int
	}
	return unique(out, func(x Relation) key { return key{x.Kind, x.Number} })
}

var keyTag = jsre.Compile(`\[([A-Z]{2,10}-\d{1,4})\]`, "")
var milestoneTag = jsre.Compile(`\[(M\d{1,2})\]`, "")
var priorityTag = jsre.Compile(`\[(P\d)\]`, "")
var criteriaHead = jsre.Compile(`^acceptance criteria`, "i")
var objectiveHead = jsre.Compile(`objective|problem|summary`, "i")
var criteriaWords = jsre.Compile(`^[\s>*_#-]{0,12}(?:acceptance (?:criteria|checks?|tests?)|definition of done)\b|^[ \t]{0,12}[-*+][ \t]+\[[ xX]\]`, "im")
var citedLink = jsre.Compile("https://github\\.com/([\\w.-]{1,100}/[\\w.-]{1,100})/blob/([0-9a-f]{40})/([^\\s)#?\\]`\"'<>]{1,500})", "")

func firstGroup(re *jsre.RE, s string) *string {
	if m := re.Find(s); m != nil {
		return &m.Groups[1].Text
	}
	return nil
}

// ParseIssue reads one issue. Nothing in the text can change what this does.
func ParseIssue(repo, title, source string) Parsed {
	r, p := rulesFor(repo), newPage(source)
	p.text = mask(p.raw)
	text := p.text
	bare, heads := plainOnly(text), sections(text)
	parts := clauses(bare)
	out := Parsed{Key: firstGroup(keyTag, title), MilestoneTag: firstGroup(milestoneTag, title), Priority: firstGroup(priorityTag, title)}
	out.DependsOn, out.DependenciesStated, out.DependenciesUnclear = r.dependencies(bare, parts, heads)
	out.OwnedPaths, out.OwnershipUnclear = ownership(text, bare, parts, heads)
	for _, h := range heads {
		if criteriaHead.Test(h.name) {
			eachLine(text[h.start:h.end], func(line string, at int) {
				if checked, start, ok := itemOn(line); ok {
					from, to := h.start+at+start, h.start+at+len(trimEnd(line))
					out.Criteria = append(out.Criteria, Criterion{p.slice(from, to), checked, from, to})
				}
			})
		}
		if out.Objective == nil && objectiveHead.Test(h.name) {
			out.Objective = &Span{h.start, h.end}
		}
	}
	out.Criteria = unique(out.Criteria, func(c Criterion) int { return c.Start })
	slices.SortStableFunc(out.Criteria, func(a, b Criterion) int { return a.Start - b.Start })
	out.CriteriaUnclear = len(out.Criteria) == 0 && criteriaWords.Test(text)
	out.Mentions, out.Symbols = []PathMention{}, []SymbolMention{}
	for _, n := range ticks(text, 0) {
		if IsPath(n.value) {
			out.Mentions = append(out.Mentions, PathMention{n.value, n.start, n.end})
		} else if isSymbol(n.value) {
			out.Symbols = append(out.Symbols, SymbolMention{strings.TrimSuffix(n.value, "()"), n.start, n.end})
		}
	}
	out.Mentions = unique(out.Mentions, func(m PathMention) string { return m.Path })
	out.Symbols = unique(out.Symbols, func(m SymbolMention) string { return m.Name })
	out.Cited = []CitedFile{}
	if strings.Contains(text, "/blob/") {
		for _, m := range citedLink.FindAll(text) {
			path, end := trimMarks(m.Groups[3].Text, ".,;:!*_", 10), m.End
			end -= len(m.Groups[3].Text) - len(path)
			if IsPath(path) || pathForm.Test(path) {
				out.Cited = append(out.Cited, CitedFile{m.Groups[1].Text, m.Groups[2].Text, path, m.Start, end})
			}
		}
		out.Cited = unique(out.Cited, func(c CitedFile) string { return c.Repo + "@" + c.Commit + ":" + c.Path })
	}
	out.Relations = r.relations(bare, parts)
	return out
}

// trimMarks removes up to limit of the given characters from the end.
func trimMarks(s, marks string, limit int) string {
	for ; limit > 0 && s != "" && strings.IndexByte(marks, s[len(s)-1]) >= 0; limit-- {
		s = s[:len(s)-1]
	}
	return s
}

// Links are the issues that a pull request says it closes or refers to.
type Links struct {
	Closes []int `json:"closes"`
	Refs   []int `json:"refs"`
}

// keywordLinks finds issue numbers of this repository that a text names with a keyword.
func (r *repoRules) keywordLinks(text string) Links {
	find := func(re *jsre.RE) []int {
		out := []int{}
		for _, m := range re.FindAll(text) {
			for _, x := range r.target.FindAll(m.Text) {
				n, _ := strconv.Atoi(x.Groups[1].Text)
				out = append(out, n)
			}
		}
		slices.Sort(out)
		return slices.Compact(out)
	}
	if !hasDigit(text) {
		return Links{[]int{}, []int{}}
	}
	l := Links{find(r.closes), find(r.refs)}
	l.Refs = slices.DeleteFunc(l.Refs, func(n int) bool { return slices.Contains(l.Closes, n) })
	return l
}

var closeWord = jsre.Compile(`\b(?:close[sd]?|fix(?:e[sd])?|resolve[sd]?)\b`, "i")

// StatedLinks reads the links of a pull request. A denied keyword still names the issue, but it no longer says that it closes it.
func StatedLinks(repo, title, body string) Links {
	r, text := rulesFor(repo), plainOnly(mask(shadow(title+"\n"+body)))
	if !hasDigit(text) {
		return Links{[]int{}, []int{}}
	}
	var denied []int
	out := []byte(text)
	for _, c := range clauses(text) {
		if !containsFold(c.text, "clos") && !containsFold(c.text, "fix") && !containsFold(c.text, "resolv") {
			continue
		}
		for _, m := range closeWord.FindAll(c.text) {
			if !negated.Test(tail(c.text[:m.Start], 200)) {
				continue
			}
			for _, n := range r.listAt(c.text[m.End:], 0) {
				denied = append(denied, n.number)
			}
			blankOut(out, c.at+m.Start, c.at+m.End)
		}
	}
	l := r.keywordLinks(string(out))
	for _, n := range denied {
		if !slices.Contains(l.Closes, n) {
			l.Refs = append(l.Refs, n)
		}
	}
	slices.Sort(l.Refs)
	l.Refs = slices.Compact(l.Refs)
	return l
}

// These run on raw text. With the flag i, the engine of jsre takes the letters İ and K for parts of a word, and then no name
// starts after them. The standard library does not.
var ghNumber = regexp.MustCompile(`(?i)\b(GH-)(\d)`)
var wwwName = regexp.MustCompile(`(?i)\bwww\.`)

// Safe makes text from a record safe inside Markdown: no mention, link, HTML, entity or issue reference becomes live.
func Safe(s string) string {
	const joiner = "\u2060"
	s = trim(squeeze(s))
	var b strings.Builder
	for i := 0; i < len(s); i++ {
		c := s[i]
		switch {
		case c == '&':
			b.WriteString("&amp;")
			continue
		case strings.IndexByte("\\`*_[]<>|~", c) >= 0:
			b.WriteByte('\\')
		}
		b.WriteByte(c)
		// An escaped underscore is no letter any more, so it does not count as the start of a name.
		if i+1 < len(s) && (c == '@' && wordByte(s[i+1]) && s[i+1] != '_' || c == '#' && digit(s[i+1])) {
			b.WriteString(joiner)
		}
	}
	s = b.String()
	s = ghNumber.ReplaceAllString(s, "${1}"+joiner+"${2}")
	s = wwwName.ReplaceAllString(s, "www"+joiner+".")
	return strings.ReplaceAll(s, "://", ":"+joiner+"//")
}

// Code puts a name from a repository in code marks. It cannot end them early.
func Code(s string) string {
	s = trim(squeeze(strings.ReplaceAll(s, "`", " ")))
	if s == "" {
		s = "?"
	}
	return "`" + s + "`"
}

var stopWords = func() map[string]bool {
	out := map[string]bool{}
	for w := range strings.FieldsSeq("a an and are as at be but by can do does each every for from had has have if in into is it its may more must no not of on one only or our out so such than that the their them then there these they this those to under up use used uses using was we were when where which while who will with without you your should would could") {
		out[w] = true
	}
	return out
}()

// dropLinks puts a space in the place of every address.
func dropLinks(text string) string {
	var b strings.Builder
	from, at := 0, 0
	for {
		n := strings.Index(text[at:], "http")
		if n < 0 {
			break
		}
		at += n
		end := at + len("http")
		if end < len(text) && text[end] == 's' {
			end++
		}
		if !strings.HasPrefix(text[end:], "://") || end+3 == len(text) || space(text[end+3]) {
			at += len("http")
			continue
		}
		for end += 3; end < len(text) && !space(text[end]); end++ {
		}
		b.WriteString(text[from:at])
		b.WriteByte(' ')
		from, at = end, end
	}
	if from == 0 {
		return text
	}
	return b.String() + text[from:]
}

// words are the tokens for a comparison. Names are also split at case and underscores, and a plain plural or verb ending is dropped.
func words(text string) []string {
	text = dropLinks(shadow(text))
	var out []string
	add := func(w string) {
		t := strings.ToLower(w)
		if len(t) == 0 || len(t) < 2 && !digit(t[0]) || stopWords[t] {
			return
		}
		if len(t) > 5 {
			for _, end := range [...]string{"ing", "ed", "es", "s"} {
				if strings.HasSuffix(t, end) {
					t = t[:len(t)-len(end)]
					break
				}
			}
		} else if len(t) > 3 && t[len(t)-1] == 's' && t[len(t)-2] != 's' {
			t = t[:len(t)-1]
		}
		out = append(out, t)
	}
	for i := 0; i < len(text); {
		c := text[i]
		switch {
		case digit(c):
			from := i
			for i < len(text) && digit(text[i]) {
				i++
			}
			for i+1 < len(text) && text[i] == '.' && digit(text[i+1]) {
				for i++; i < len(text) && digit(text[i]); i++ {
				}
			}
			add(text[from:i])
		case c != '_' && wordByte(c):
			from := i
			for ; i < len(text) && wordByte(text[i]); i++ {
				up := text[i] >= 'A' && text[i] <= 'Z'
				if text[i] == '_' {
					add(text[from:i])
					from = i + 1
				} else if up && i > from && (text[i-1] < 'A' || text[i-1] > 'Z') {
					add(text[from:i])
					from = i
				}
			}
			add(text[from:i])
		default:
			i++
		}
	}
	return out
}
