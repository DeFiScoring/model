package planning

import (
	"bytes"
	"context"
	"encoding/json/jsontext"
	json "encoding/json/v2"
	"errors"
	"io"
	"slices"
	"strconv"
	"strings"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/evalpath"
	"github.com/DeFiScoring/model/native/go/internal/githubsnapshot"
	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/index"
	"github.com/DeFiScoring/model/native/go/internal/jsre"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// FactsSchema names what planning knows about one revision. Symbols, routes, tables and test links come from the code
// index (#9) when it is supplied. Without it they are unknown, not empty.
const FactsSchema = "dsi.planning-facts.v1"

const maxFileBytes = 512 * 1024

var never = jsre.Compile(`(?:^|/)(?:node_modules|vendor)/|(?:^|/)(?:\.env|\.dev\.vars|\.npmrc)|\.(?:pem|key|p12)$`, "i")

// secrets are the files with secrets as the code index (#9) names them, so that both leave out the same files.
var secrets = index.DefaultPolicy().Secrets()

// Excluded tells whether planning never reads a path. Evaluation content and secrets never reach a plan, with or without an
// index. A different spelling is no way in.
func Excluded(path string) bool {
	if evalpath.Held(path) {
		return true
	}
	path = shadow(path)
	return evalpath.Held(path) || never.Test(path) || slices.ContainsFunc(secrets, func(r *jsre.RE) bool { return r.Test(path) })
}

var codeFile = jsre.Compile(`\.(?:mjs|cjs|js|ts|jsx|tsx)$`, "")
var nativeSource = jsre.Compile(`\.(?:go|py|rs)$`, "")
var testFile = jsre.Compile(`(?:^|/)(?:tests?|__tests__)/|\.(?:test|spec)\.[a-z]+$|_test\.go$|(?:^|/)(?:test_[^/]*|[^/]*_test|conftest)\.py$`, "")
var migrationFile = jsre.Compile(`(?:^|/)migrations/.*\.sql$`, "")
var decisionFile = jsre.Compile(`(?:^|/)(?:adrs?|decisions)/[^/]+\.md$|(?:^|/)adr-?\d+[^/]*\.md$`, "i")
var manifestFile = jsre.Compile(`(?:^|/)(?:package\.json|wrangler\.jsonc?)$`, "")

func isCode(p string) bool     { return codeFile.Test(shadow(p)) }
func isManifest(p string) bool { return p == "package.json" || strings.HasSuffix(p, "/package.json") }

func roleOf(path string) string {
	p := shadow(path)
	switch {
	case testFile.Test(p):
		return "test"
	case migrationFile.Test(p):
		return "migration"
	case decisionFile.Test(p):
		return "decision"
	case strings.HasSuffix(p, ".md"):
		return "doc"
	case strings.HasPrefix(p, ".github/workflows/"):
		return "workflow"
	case manifestFile.Test(p):
		return "manifest"
	case codeFile.Test(p) || nativeSource.Test(p) || strings.HasSuffix(p, ".sql"):
		return "source"
	}
	return "other"
}

// Optional is a list that is null when nobody could look, and empty when there was nothing.
type Optional[T any] []T

// MarshalJSON writes null for a list that is not known.
func (l Optional[T]) MarshalJSON() ([]byte, error) {
	if l == nil {
		return []byte("null"), nil
	}
	return json.Marshal([]T(l))
}

// FileFact is one file at the revision.
type FileFact struct {
	Blob  string `json:"blob"`
	Bytes int64  `json:"bytes"`
	Role  string `json:"role"`
}

// Document holds the facts of one Markdown file. A span counts UTF-16 code units of the decoded text.
type Document struct {
	Path           string          `json:"path"`
	Title          string          `json:"title"`
	Status         *string         `json:"status"`
	SupersededBy   *string         `json:"superseded_by"`
	SupersededSpan *Span           `json:"superseded_span"`
	Paths          []DocumentPath  `json:"paths"`
	Names          []DocumentName  `json:"names"`
	Values         []DocumentValue `json:"values"`
}

// DocumentPath is a file that a document names, in a link or in code marks.
type DocumentPath struct {
	Path string `json:"path"`
	Link bool   `json:"link"`
	Span Span   `json:"span"`
}

// DocumentName is a name from code in a document.
type DocumentName struct {
	Name string `json:"name"`
	Span Span   `json:"span"`
}

// DocumentValue is a value that a document states for a name.
type DocumentValue struct {
	Name  string `json:"name"`
	Value string `json:"value"`
	Span  Span   `json:"span"`
}

// Constant is an exported constant with a plain value.
type Constant struct {
	Path  string `json:"path"`
	Name  string `json:"name"`
	Value string `json:"value"`
	Span  Span   `json:"span"`
}

// Dependency is one entry of a package manifest.
type Dependency struct {
	Path  string `json:"path"`
	Name  string `json:"name"`
	Range string `json:"range"`
	Dev   bool   `json:"dev"`
	Span  *Span  `json:"span"`
}

// Debt is a mark such as TODO, or a test that is switched off.
type Debt struct {
	Path string `json:"path"`
	Kind string `json:"kind"`
	Span Span   `json:"span"`
}

// RouteFact is a route with the code that answers it.
type RouteFact struct {
	Route   RouteName `json:"route"`
	Handler CodePlace `json:"handler"`
	Source  string    `json:"source"`
	Span    ByteSpan  `json:"span"`
}

// TableFact is a table with the migrations that change it.
type TableFact struct {
	Name       string   `json:"name"`
	Schema     string   `json:"schema"`
	Migrations []string `json:"migrations"`
}

// FileEdge joins two files.
type FileEdge struct {
	Type       string  `json:"type"`
	From       string  `json:"from"`
	To         string  `json:"to"`
	Confidence float64 `json:"confidence"`
}

// CommitFile is one changed file of a commit. Previous is its name before a rename.
type CommitFile struct {
	Status   string  `json:"status"`
	Previous *string `json:"previous"`
	Path     string  `json:"path"`
}

// PullRef is a pull request that a revert names.
type PullRef struct {
	Repo   *string `json:"repo"`
	Number int     `json:"number"`
}

// CommitFact is one commit of the history, newest first.
type CommitFact struct {
	SHA          string       `json:"sha"`
	At           string       `json:"at"`
	Subject      string       `json:"subject"`
	Pull         *int         `json:"pull"`
	Reverts      []string     `json:"reverts"`
	RevertsPulls []PullRef    `json:"reverts_pulls"`
	Files        []CommitFile `json:"files"`
}

// Defect is a commit that repaired something.
type Defect struct {
	SHA     string   `json:"sha"`
	At      string   `json:"at"`
	Defect  bool     `json:"defect"`
	Classes []string `json:"classes"`
}

// FactsData is the part of the facts that the digest covers.
type FactsData struct {
	Schema       string              `json:"schema"`
	Repo         string              `json:"repo"`
	Commit       string              `json:"commit"`
	Files        map[string]FileFact `json:"files"`
	Documents    []Document          `json:"documents"`
	Decisions    []string            `json:"decisions"`
	Dependencies []Dependency        `json:"dependencies"`
	Constants    []Constant          `json:"constants"`
	Debt         []Debt              `json:"debt"`
	Symbols      Optional[Symbol]    `json:"symbols"`
	Routes       Optional[RouteFact] `json:"routes"`
	Tables       Optional[TableFact] `json:"tables"`
	Edges        Optional[FileEdge]  `json:"edges"`
	Commits      []CommitFact        `json:"commits"`
	Defects      []Defect            `json:"defects"`
	Skipped      int                 `json:"skipped"`
	Gaps         []string            `json:"gaps"`
}

var statusForm = jsre.Compile(`^[^\w\n]{0,20}status\W{1,6}(accepted|proposed|rejected|deprecated|superseded|decided|draft|approved)\b`, "im")

// Only a line that starts with the statement is about this decision. "X is superseded by this" is about X.
var supersededForm = jsre.Compile(`^[^\w\n]{0,20}(?:status\W{1,6})?superseded by\b[^\n]{0,200}`, "im")
var decisionTarget = jsre.Compile("\\]\\(([^)\\s]+)\\)|`([^`]+)`|\\b(ADR-?\\d+)\\b", "i")
var namedInDocument = jsre.Compile("`([^`\\n]{1,300})`|\\]\\(([^)\\s#]{1,300})(?:#[^)\\n]{0,300})?\\)", "")
var absoluteLink = jsre.Compile(`^[a-z][a-z+.-]*:|^/`, "i")
var relativeLink = jsre.Compile(`^[\w@./+-]+$`, "")

func documentFacts(path, source string) Document {
	p := newPage(source)
	p.text = mask(p.raw)
	text, heads := p.text, sections(p.text)
	d := Document{Path: path, Paths: []DocumentPath{}, Names: []DocumentName{}}
	if len(heads) > 0 {
		d.Title = githubsnapshot.Sanitize(trim(emphasis.Replace(p.slice(heads[0].first, heads[0].last))), 200).Text
	}
	if m := statusForm.Find(text[:min(1500, len(text))]); m != nil {
		s := strings.ToLower(m.Groups[1].Text)
		d.Status = &s
	}
	dir := strings.Split(path, "/")
	dir = dir[:len(dir)-1]
	resolve := func(target string) string {
		out := slices.Clone(dir)
		for s := range strings.SplitSeq(target, "/") {
			if s == ".." {
				out = out[:max(0, len(out)-1)]
			} else if s != "." && s != "" {
				out = append(out, s)
			}
		}
		return strings.Join(out, "/")
	}
	if m := supersededForm.Find(text); m != nil {
		by := "unnamed"
		if t := decisionTarget.Find(m.Text); t != nil {
			for i, g := range t.Groups[1:] {
				if g.Start < 0 {
					continue
				}
				if by = p.slice(m.Start+g.Start, m.Start+g.End); i == 0 {
					by = resolve(by)
				}
			}
		}
		d.SupersededBy, d.SupersededSpan = &by, &Span{m.Start, m.End}
	}
	for _, m := range namedInDocument.FindAll(text) {
		span, name := Span{m.Start, m.End}, m.Groups[1].Text
		switch {
		case m.Groups[2].Start >= 0:
			if link := m.Groups[2].Text; !absoluteLink.Test(link) && relativeLink.Test(link) {
				d.Paths = append(d.Paths, DocumentPath{resolve(link), true, span})
			}
		case IsPath(name):
			d.Paths = append(d.Paths, DocumentPath{name, false, span})
		case isSymbol(name):
			d.Names = append(d.Names, DocumentName{strings.TrimSuffix(name, "()"), span})
		}
	}
	d.Values = statedValues(text)
	return d
}

var numberForm = jsre.Compile(`^-?(?:\d[\d_]*|\d{1,3}(?:,\d{3})+)(?:\.\d+)?$`, "")

// literal gives one spelling per value: quotes and digit separators do not matter.
func literal(s string) string {
	if s != "" && strings.IndexByte("`\"'", s[0]) >= 0 {
		s = s[1:]
	}
	if s != "" && strings.IndexByte("`\"'", s[len(s)-1]) >= 0 {
		s = s[:len(s)-1]
	}
	s = trim(s)
	if !hasDigit(s) || !numberForm.Test(s) {
		return s
	}
	f, err := strconv.ParseFloat(strings.NewReplacer("_", "", ",", "").Replace(s), 64)
	if err != nil {
		return s
	}
	out, _ := wire.FormatNumber(f)
	return out
}

var comparableForm = jsre.Compile(`^-?\d+(?:\.\d+)*$|^(?:true|false)$`, "")

// isComparable is true for numbers, versions and booleans. A word can be a type or an example.
func isComparable(v string) bool { return isPlain(v) && comparableForm.Test(v) }

var unitForm = jsre.Compile(`^\s{0,2}(?:%|\x04|[a-z\x05]{1,2}\b|m?secs?\b|mins?\b|hrs?\b|hours?\b|days?\b|weeks?\b|months?\b|years?\b|(?:milli)?seconds?\b|minutes?\b|[KMGT]i?B\b|bytes?\b|bps\b|percent\b)`, "i")
var valueName = jsre.Compile(`^[A-Za-z_$][\w$]*[_A-Z][\w$]*$`, "")
var ruleCell = jsre.Compile(`^\s*:?-+:?\s*$`, "")
var valueHead = jsre.Compile(`^\W*(?:default(?: value)?|value)\W*$`, "i")
var typeHead = jsre.Compile(`type|unit|meaning|description`, "i")
var nameCell = jsre.Compile("^\\s*`([^`]{1,100})`\\s*$", "")
var statedValue = jsre.Compile("^\\s{0,3}(?:is(?: set to)?|=|:|defaults to)\\s{0,3}(`[^`]{1,60}`|\"[^\"]{1,60}\"|[^\\s]{1,60})", "")

type cell struct {
	text string
	from int
}

func cellsOf(line string) []cell {
	var out []cell
	from := strings.IndexByte(line, '|') + 1
	for {
		n := strings.IndexByte(line[from:], '|')
		if n < 0 {
			return out
		}
		out = append(out, cell{line[from : from+n], from})
		from += n + 1
	}
}

// valueColumn finds the column that holds values, from the row above the rule of a table, or -1.
func valueColumn(head []cell, width int) int {
	named := -1
	for i, c := range head {
		if i > 0 && valueHead.Test(c.text) {
			if named >= 0 {
				named = -2
				break
			}
			named = i
		}
	}
	if named >= 0 {
		return named
	}
	if width == 2 && (len(head) < 2 || !typeHead.Test(head[1].text)) {
		return 1
	}
	return -1
}

// statedValues reads "`NAME` is 300", "`NAME` = 300", and tables with a value column. A number with a unit is left out,
// because the code can use another one.
func statedValues(text string) []DocumentValue {
	out := []DocumentValue{}
	column := -1
	var last []cell
	eachLine(text, func(line string, at int) {
		if strings.HasPrefix(trimStart(line), "|") && len(line) <= 2000 {
			cells := cellsOf(line)
			if !slices.ContainsFunc(cells, func(c cell) bool { return !ruleCell.Test(c.text) }) {
				column = valueColumn(last, len(cells))
			}
			if column >= 0 && column < len(cells) {
				if m := nameCell.Find(cells[0].text); m != nil && valueName.Test(m.Groups[1].Text) {
					c := cells[column]
					if v := literal(trim(c.text)); isComparable(v) {
						out = append(out, DocumentValue{m.Groups[1].Text, v, Span{at + cells[0].from, at + c.from + len(c.text)}})
					}
				}
			}
			last = cells
			return
		}
		column, last = -1, nil
		if !strings.Contains(line, "`") {
			return
		}
		eachName(line, func(from, to int) {
			if !valueName.Test(line[from:to]) {
				return
			}
			rest := line[to+1 : min(len(line), to+101)]
			v := statedValue.Find(rest)
			if v == nil {
				return
			}
			raw := strings.TrimRight(v.Groups[1].Text, ".,;:)")
			value := literal(raw)
			if isComparable(value) && (raw != v.Groups[1].Text || !unitForm.Test(rest[v.End:])) {
				out = append(out, DocumentValue{line[from:to], value, Span{at + from - 1, at + to + 1 + v.End - (len(v.Groups[1].Text) - len(raw))}})
			}
		})
	})
	return out
}

// eachName finds names of up to 100 characters in code marks on one line.
func eachName(line string, f func(from, to int)) {
	for i := strings.IndexByte(line, '`'); i >= 0; {
		n := strings.IndexByte(line[i+1:], '`')
		if n < 0 {
			return
		}
		j := i + 1 + n
		if n >= 1 && n <= 100 {
			f(i+1, j)
			if n = strings.IndexByte(line[j+1:], '`'); n < 0 {
				return
			}
			j += 1 + n
		}
		i = j
	}
}

var constantForm = jsre.Compile(`^export const ([A-Za-z_$][\w$]*)\s*=\s*("[^"\n]{0,80}"|'[^'\n]{0,80}'|-?\d[\d_]*(?:\.\d+)?|true|false);?[ \t]*(?://.*)?$`, "m")
var debtMark = jsre.Compile(`(?://|/\*|^\s*\*).{0,900}?\b(TODO|FIXME|HACK|XXX)\b`, "")
var testOff = jsre.Compile(`\b(?:test|it|describe)\.(skip|todo|only)\b`, "")

func containsAny(s string, list ...string) bool {
	return slices.ContainsFunc(list, func(x string) bool { return strings.Contains(s, x) })
}

func codeFacts(path, role, source string) (constants []Constant, debt []Debt) {
	p := newPage(source)
	if role != "test" && strings.Contains(p.text, "export const ") {
		for _, m := range constantForm.FindAll(p.text) {
			constants = append(constants, Constant{path, m.Groups[1].Text, literal(p.slice(m.Groups[2].Start, m.Groups[2].End)), Span{m.Start, m.End}})
		}
	}
	if !containsAny(p.text, "TODO", "FIXME", "HACK", "XXX", ".skip", ".todo", ".only") {
		return constants, nil
	}
	eachLine(p.text, func(line string, at int) {
		if len(line) > 1000 {
			return
		}
		if containsAny(line, "TODO", "FIXME", "HACK", "XXX") {
			if m := debtMark.Find(line); m != nil {
				debt = append(debt, Debt{path, strings.ToLower(m.Groups[1].Text), Span{at + m.Start, at + len(trimEnd(line))}})
			}
		}
		if containsAny(line, ".skip", ".todo", ".only") {
			if m := testOff.Find(line); m != nil {
				debt = append(debt, Debt{path, "test_" + m.Groups[1].Text, Span{at + m.Start, at + m.End}})
			}
		}
	})
	return constants, debt
}

type manifestEntry struct{ name, value string }

// objectEntries reads the members of one JSON object in their order, and skips the content of all others.
func objectEntries(d *jsontext.Decoder, f func(key string, value jsontext.Value)) error {
	if d.PeekKind() != '{' {
		return d.SkipValue()
	}
	if _, err := d.ReadToken(); err != nil {
		return err
	}
	for d.PeekKind() != '}' {
		k, err := d.ReadToken()
		if err != nil {
			return err
		}
		name := k.String()
		v, err := d.ReadValue()
		if err != nil {
			return err
		}
		f(name, v)
	}
	_, err := d.ReadToken()
	return err
}

var entryForm = jsre.Compile(`^"[^\n]{0,300}?"\s*:\s*"[^"\n]{0,300}"`, "")

// manifestFacts reads the dependencies of a package manifest. ok is false when it is not valid JSON.
func manifestFacts(path, source string) (out []Dependency, ok bool) {
	groups := map[string][]manifestEntry{}
	d := jsontext.NewDecoder(strings.NewReader(source))
	bad := objectEntries(d, func(key string, value jsontext.Value) {
		if key != "dependencies" && key != "devDependencies" {
			return
		}
		_ = objectEntries(jsontext.NewDecoder(bytes.NewReader(value)), func(name string, v jsontext.Value) {
			var s string
			if v.Kind() == '"' && json.Unmarshal(v, &s) == nil {
				groups[key] = append(groups[key], manifestEntry{name, s})
			}
		})
	}) != nil
	if !bad {
		_, err := d.ReadToken()
		bad = !errors.Is(err, io.EOF)
	}
	if bad {
		return nil, false
	}
	p := newPage(source)
	for _, group := range []string{"dependencies", "devDependencies"} {
		// The first implementation listed whole-number names first, in their order.
		slices.SortStableFunc(groups[group], func(a, b manifestEntry) int { return numberFirst(a.name, b.name) })
		for _, e := range groups[group] {
			out = append(out, Dependency{path, e.name, e.value, group == "devDependencies", entrySpan(p, group, e.name)})
		}
	}
	return out, true
}

func numberFirst(a, b string) int {
	index := func(s string) (int64, bool) {
		n, ok := smallNumber(s)
		return n, ok && n < 1<<32-1 && strconv.FormatInt(n, 10) == s
	}
	x, first := index(a)
	y, second := index(b)
	switch {
	case first && second:
		return int(x - y)
	case first:
		return -1
	case second:
		return 1
	}
	return 0
}

// entrySpan is the line of one dependency in a manifest.
func entrySpan(p *page, group, name string) *Span {
	quoted, err := wire.AppendString(nil, name)
	if err != nil {
		return nil
	}
	from := max(0, strings.Index(p.src, `"`+group+`"`))
	n := strings.Index(p.src[from:], string(quoted))
	if n < 0 {
		return nil
	}
	start := p.unitAt(from + n)
	m := entryForm.Find(p.text[start:min(len(p.text), start+700)])
	if m == nil {
		return nil
	}
	return &Span{start, start + m.End}
}

var pullSubject = jsre.Compile(`\(#(\d{1,9})\)\s*$`, "")
var revertsCommit = jsre.Compile(`^This reverts commit ([0-9a-f]{40})\b`, "m")
var revertsPull = jsre.Compile(`^Reverts ([\w.-]{1,100}/[\w.-]{1,100})?#(\d{1,9})\b`, "m")

// history reads the log without patches. Names come with their rename source.
func history(ctx context.Context, repo gitread.Repo, commit string, limit int) ([]CommitFact, error) {
	b, _, err := repo.Read(ctx, nil, nil, "log", "-z", "--max-count="+strconv.Itoa(limit), "--no-merges", "-M", "--name-status", "--format=commit%x00%H%x00%cI%x00%s%x00%b%x00", commit)
	if err != nil {
		return nil, err
	}
	// A message cannot hold a NUL, so the fields can be counted. Nothing in a message can look like a boundary.
	t := strings.Split(decodeText(b), "\x00")
	bad := wire.Fail(wire.Internal, "unreadable_history")
	field := func(i int) string { return strings.TrimLeft(t[i], "\n") }
	type rawCommit struct {
		CommitFact
		message string
	}
	var raw []rawCommit
	for i := 0; i < len(t); {
		if field(i) == "" {
			i++
			continue
		}
		if field(i) != "commit" || i+4 >= len(t) || !shaForm.MatchString(t[i+1]) {
			return nil, bad
		}
		at, err := time.Parse(time.RFC3339, t[i+2])
		if err != nil {
			return nil, bad
		}
		c := rawCommit{CommitFact{SHA: t[i+1], At: wire.FormatUTC(at.UnixMilli()), Subject: t[i+3], Files: []CommitFile{}}, t[i+4]}
		i += 5
	files:
		for i < len(t) {
			s := field(i)
			switch {
			case s == "":
				i++
			case s == "commit":
				break files
			case (s[0] == 'R' || s[0] == 'C') && strings.Trim(s[1:], "0123456789") == "" && i+2 < len(t):
				c.Files = append(c.Files, CommitFile{s[:1], &t[i+1], t[i+2]})
				i += 3
			case len(s) == 1 && strings.Contains("AMDTUX", s) && i+1 < len(t):
				c.Files = append(c.Files, CommitFile{s, nil, t[i+1]})
				i += 2
			default:
				return nil, bad
			}
		}
		raw = append(raw, c)
	}
	out := make([]CommitFact, len(raw))
	return out, each(len(raw), func(i int) error {
		c := raw[i].CommitFact
		if m := pullSubject.Find(shadow(c.Subject)); m != nil {
			if n, _ := strconv.Atoi(m.Groups[1].Text); n > 0 {
				c.Pull = &n
			}
		}
		c.Subject = githubsnapshot.Sanitize(c.Subject, 200).Text
		c.Reverts, c.RevertsPulls = []string{}, []PullRef{}
		if message := shadow(raw[i].message); strings.Contains(message, "evert") {
			for _, m := range revertsCommit.FindAll(message) {
				c.Reverts = append(c.Reverts, m.Groups[1].Text)
			}
			for _, m := range revertsPull.FindAll(message) {
				n, _ := strconv.Atoi(m.Groups[2].Text)
				ref := PullRef{nil, n}
				if m.Groups[1].Start >= 0 {
					ref.Repo = &m.Groups[1].Text
				}
				c.RevertsPulls = append(c.RevertsPulls, ref)
			}
		}
		c.Files = slices.DeleteFunc(c.Files, func(f CommitFile) bool {
			return Excluded(f.Path) || f.Previous != nil && *f.Previous != "" && Excluded(*f.Previous)
		})
		out[i] = c
		return nil
	})
}

// ReadOptions name what to read. Repo is owner/repository, for citations. Index is a code index of the same commit, or nil.
type ReadOptions struct {
	Clone        string
	Repo         string
	Rev          string
	Index        *Index
	HistoryLimit int // 0 means 500
}

// ReadRepository reads the facts of one commit. It uses Git objects only: nothing is checked out or run.
func ReadRepository(ctx context.Context, o ReadOptions) (*Facts, error) {
	repo := gitread.Repo{Dir: o.Clone}
	if o.HistoryLimit == 0 {
		o.HistoryLimit = 500
	}
	commit, err := repo.ResolveCommit(ctx, o.Rev)
	if err != nil {
		return nil, err
	}
	gaps := gapSet{}
	if x := o.Index; x != nil && (x.Schema != "dsi.code-index.v1" || x.Repo != o.Repo) {
		return nil, wire.Fail(wire.Usage, "bad_index")
	} else if x != nil && x.Commit != commit {
		return nil, wire.Fail(wire.Drift, "index_revision_mismatch")
	}
	tree, err := repo.ListTree(ctx, commit)
	if err != nil {
		return nil, err
	}
	d := FactsData{Schema: FactsSchema, Repo: o.Repo, Commit: commit, Files: map[string]FileFact{}, Documents: []Document{}, Decisions: []string{}, Dependencies: []Dependency{}, Constants: []Constant{}, Debt: []Debt{}, Defects: []Defect{}}
	f := &Facts{git: repo, blobs: blobStore{git: repo, known: map[string][]byte{}}, held: evalpath.Blobs(tree)}
	type file struct {
		path string
		FileFact
	}
	var wanted []file
	var oids []string
	for _, e := range tree {
		f.all = append(f.all, e.Path)
		if e.Type != "blob" || e.Mode == "120000" || !e.ValidPath || Excluded(e.Path) || f.held[e.OID] {
			d.Skipped++
			continue
		}
		x := file{e.Path, FileFact{e.OID, e.Bytes, roleOf(e.Path)}}
		if o.Index != nil {
			if indexed, ok := o.Index.Files[e.Path]; ok {
				if indexed.Blob != e.OID || indexed.Bytes != e.Bytes {
					return nil, wire.Fail(wire.Drift, "index_blob_mismatch")
				}
				if indexed.Role != nil {
					x.Role = *indexed.Role
				}
			}
		}
		d.Files[e.Path] = x.FileFact
		f.paths = append(f.paths, e.Path)
		if e.Bytes <= maxFileBytes && (strings.HasSuffix(e.Path, ".md") || isCode(e.Path) || isManifest(e.Path)) {
			wanted = append(wanted, x)
			oids = append(oids, e.OID)
		}
	}
	blobs, err := repo.ReadBlobs(ctx, oids)
	if err != nil {
		return nil, err
	}
	f.blobs.keep(blobs)
	type facts struct {
		document  *Document
		deps      []Dependency
		constants []Constant
		debt      []Debt
		broken    bool
	}
	read := make([]facts, len(wanted))
	_ = each(len(wanted), func(i int) error {
		w, r := wanted[i], &read[i]
		text := decodeText(blobs[w.Blob])
		switch {
		case strings.HasSuffix(w.path, ".md"):
			x := documentFacts(w.path, text)
			r.document = &x
		case isManifest(w.path):
			var ok bool
			r.deps, ok = manifestFacts(w.path, text)
			r.broken = !ok
		default:
			r.constants, r.debt = codeFacts(w.path, w.Role, text)
		}
		return nil
	})
	for _, r := range read {
		if r.document != nil {
			d.Documents = append(d.Documents, *r.document)
			if d.Files[r.document.Path].Role == "decision" {
				d.Decisions = append(d.Decisions, r.document.Path)
			}
		}
		d.Dependencies = append(d.Dependencies, r.deps...)
		d.Constants = append(d.Constants, r.constants...)
		d.Debt = append(d.Debt, r.debt...)
		gaps.add(r.broken, "manifest_unreadable")
	}
	if d.Commits, err = history(ctx, repo, commit, o.HistoryLimit); err != nil {
		return nil, err
	}
	shallow, _, err := repo.Read(ctx, nil, nil, "rev-parse", "--is-shallow-repository")
	if err != nil {
		return nil, err
	}
	gaps.add(len(d.Commits) == o.HistoryLimit || strings.TrimSpace(string(shallow)) == "true", "history_truncated")
	gaps.add(o.Index == nil, "code_index_not_supplied")
	for _, c := range d.Commits {
		if classes := classifyDefect(c.Subject, c.Files); classes != nil {
			d.Defects = append(d.Defects, Defect{c.SHA, c.At, true, classes})
		}
	}
	if o.Index != nil {
		d.addIndex(o.Index)
	}
	d.Gaps = gaps.list()
	f.Data = d
	return f, f.prepare()
}

// addIndex takes what planning may show. An index can hold files that planning must not show.
func (d *FactsData) addIndex(x *Index) {
	excluded := map[string]bool{}
	for _, e := range x.Excluded {
		excluded[e.Path] = true
	}
	known := func(path string) bool {
		_, onDisk := d.Files[path]
		_, indexed := x.Files[path]
		return path == "" || onDisk && indexed && !excluded[path]
	}
	d.Symbols, d.Routes, d.Tables, d.Edges = []Symbol{}, []RouteFact{}, []TableFact{}, []FileEdge{}
	for _, s := range x.Symbols {
		if s.Path != "" && known(s.Path) {
			d.Symbols = append(d.Symbols, s)
		}
	}
	tables := map[[2]string]int{}
	for _, e := range x.Edges {
		if !known(e.From.Path) || !known(e.To.Path) || !known(e.Source) {
			continue
		}
		switch e.Type {
		case "implements-route":
			from, to := e.From, e.To
			if to.Route == nil {
				from, to = to, from
			}
			if to.Route != nil {
				d.Routes = append(d.Routes, RouteFact{*to.Route, CodePlace{from.Path, from.Symbol}, e.Source, e.Span})
			}
		case "migrates":
			t := e.To
			if t.Table == "" {
				t = e.From
			}
			k := [2]string{t.Schema, t.Table}
			i, seen := tables[k]
			if !seen {
				i = len(d.Tables)
				tables[k] = i
				d.Tables = append(d.Tables, TableFact{Name: t.Table, Schema: t.Schema})
			}
			d.Tables[i].Migrations = append(d.Tables[i].Migrations, e.Source)
		}
		if e.From.Path != "" && e.To.Path != "" {
			d.Edges = append(d.Edges, FileEdge{e.Type, e.From.Path, e.To.Path, e.Confidence})
		}
	}
	for i := range d.Tables {
		d.Tables[i].Migrations = sortedUnique(d.Tables[i].Migrations)
	}
}
