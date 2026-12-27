// Package engineering goes from an issue to a checked draft, in a simulation. It joins the index, the planner, the scheduler,
// the repair engine and the simulated lifecycle.
//
// The code under repair is JavaScript, TypeScript, SQL or Markdown of a synthetic repository. A text pattern can miss a problem.
// It never replaces the tests or the reviewers. Nothing here publishes, merges, deploys or approves.
package engineering

import (
	_ "embed"
	"regexp"
	"slices"
	"strconv"
	"strings"

	"encoding/json/jsontext"

	"github.com/DeFiScoring/model/native/go/internal/jsre"
	"github.com/DeFiScoring/model/native/go/internal/planning"
	"github.com/DeFiScoring/model/native/go/internal/repair"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

//go:embed families.v1.json
var familiesFile []byte

// FamilyLimits bound one patch of a family.
type FamilyLimits struct {
	MaxFiles        int `json:"max_files"`
	MaxChangedLines int `json:"max_changed_lines"`
}

// Family is one kind of engineering work: what a request must say, where it may write, which cases its test must cover and
// which rules a finished patch must meet. Person lists what this application never decides.
type Family struct {
	Label  string            `json:"label"`
	Plan   string            `json:"plan"` // workflow of the planner
	Work   string            `json:"work"`
	Write  []string          `json:"write"`
	Inputs map[string]string `json:"inputs"`
	Cases  []string          `json:"cases"`
	Checks []string          `json:"checks"`
	Limits FamilyLimits      `json:"limits"`
	Person []string          `json:"person"`

	allowed []*regexp.Regexp
}

// Families holds every kind of work. FamilyIDs names them in the order of the file.
var Families, FamilyIDs = loadFamilies()

func loadFamilies() (map[string]*Family, []string) {
	var doc struct {
		Schema   string             `json:"schema"`
		Note     string             `json:"note"`
		Families map[string]*Family `json:"families"`
	}
	if err := wire.Decode(familiesFile, &doc); err != nil || doc.Schema != "dsi.task-families.v1" {
		panic("engineering: the file of the families is damaged")
	}
	var ids []string
	for d := jsontext.NewDecoder(strings.NewReader(string(familiesFile))); ; {
		t, err := d.ReadToken()
		if err != nil {
			break
		}
		if _, known := doc.Families[t.String()]; known && t.Kind() == '"' && d.StackPointer() == jsontext.Pointer("/families/"+t.String()) {
			ids = append(ids, t.String())
		}
	}
	for _, f := range doc.Families {
		for _, w := range f.Write {
			f.allowed = append(f.allowed, regexp.MustCompile(w))
		}
	}
	return doc.Families, ids
}

// FamilyOf returns a family, or an abstention for an unknown one.
func FamilyOf(id string) (*Family, error) {
	if f := Families[id]; f != nil {
		return f, nil
	}
	return nil, wire.Fail(wire.Abstained, "unsupported_family")
}

var (
	testPathRE   = regexp.MustCompile(`(?:^|/)tests?/`)
	addedRE      = regexp.MustCompile(`(?m)^@@ `)
	typeNoteRE   = jsre.Compile(`@ts-(?:ignore|nocheck|expect-error)`, "")
	typeEscapeRE = jsre.Compile(`\bas (?:any|never)\b|\bas unknown as\b|:\s*any\b|<any\b`, "")
	swallowRE    = jsre.Compile(`\bcatch\s*(?:\([^)]*\))?\s*\{\s*(?:(?:return|continue|break)?(?:\s+(?:null|undefined|false|true|0|\[\s*\]|\{\s*\}|""|''))?\s*;?\s*)?\}|\.catch\(\s*(?:async\s*)?(?:\(\s*\w*\s*\)|\w+)\s*=>\s*(?:\{\s*(?:return\s*(?:null|undefined|false)?\s*;?\s*)?\}|null|undefined|false|\[\s*\]|\(\{\s*\}\)|""|'')\s*\)|\.catch\(\s*function\s*\w*\(\w*\)\s*\{\s*\}\s*\)`, "")
	stateRE      = jsre.Compile(`^(?:export\s+)?(?:let|var)\s|^(?:export\s+)?const\s+\w+(?:\s*:[^=\n]+)?\s*=\s*(?:new (?:Map|Set|WeakMap|Array)(?:<[^\n]*>)?\(\s*\)|\{\s*\}|\[\s*\]|Object\.create\(null\))`, "m")
	binaryRE     = jsre.Compile(`\.toFixed\(|\bparseFloat\(|\*\s*100\b|\/\s*100\b|\*\s*\d*\.\d+`, "")
	rawHTMLRE    = jsre.Compile(`\.(?:inner|outer)HTML\b|insertAdjacentHTML|document\.write|dangerouslySetInnerHTML`, "")
	expiryRE     = regexp.MustCompile(`\bexpiration(?:Ttl)?\b`)
	sometimesRE  = regexp.MustCompile(`\?|&&|\|\|`)
	innerRE      = regexp.MustCompile(`\{[^{}]*\}|\?\.`)
	manifestRE   = regexp.MustCompile(`(?:^|/)package(?:-lock)?\.json$`)
	migrationRE  = regexp.MustCompile(`^migrations/(\d{4})_[a-z0-9_]+\.sql$`)

	sqlTokenRE    = regexp.MustCompile("'(?:[^']|'')*'|\"(?:[^\"]|\"\")*\"|`(?:[^`]|``)*`|\\[[^\\]]*\\]|--[^\\n]*|(?s:/\\*.*?(?:\\*/|\\z))")
	createRE      = regexp.MustCompile(`^CREATE (?:UNIQUE )?(?:TABLE|INDEX)\b`)
	asSelectRE    = regexp.MustCompile(`\bAS SELECT\b`)
	addColumnRE   = regexp.MustCompile(`^ALTER TABLE \S+ ADD (?:COLUMN )?`)
	notNullRE     = regexp.MustCompile(`\bNOT NULL\b`)
	realDefaultRE = jsre.Compile(`\bDEFAULT (?!NULL\b)`, "")
	parenRE       = regexp.MustCompile(`\([^()]*\)`)
	fillRE        = regexp.MustCompile(`^UPDATE \S+ SET (\S+) ?= ?([^,]+) WHERE (\S+) IS NULL$`)

	codeTokenRE = jsre.Compile(`\/\/[^\n]*|\/\*[\s\S]*?(?:\*\/|$)|"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*'`, "")
)

// Added is the text of the added lines. The head of the diff ends at the first "@@", so a line that begins with "++" counts too.
func added(f repair.PatchFile) string {
	at := addedRE.FindStringIndex(f.Diff)
	if at == nil {
		return ""
	}
	var out []string
	for l := range strings.SplitSeq(f.Diff[at[0]:], "\n") {
		if strings.HasPrefix(l, "+") {
			out = append(out, l[1:])
		}
	}
	return strings.Join(out, "\n")
}

func product(p repair.Patch) []repair.PatchFile {
	var out []repair.PatchFile
	for _, f := range p.Files {
		if !repair.IsVerifier(f.Path) {
			out = append(out, f)
		}
	}
	return out
}

// plainSQL blanks texts and comments in one pass from left to right, as SQLite reads them. A comment sign inside a text is text,
// and a quote inside a comment is a comment.
func plainSQL(sql string) string {
	s := sqlTokenRE.ReplaceAllStringFunc(sql, func(m string) string {
		switch m[0] {
		case '-', '/':
			return " "
		case '\'':
			return "''"
		}
		var b strings.Builder
		b.WriteByte('"')
		for _, r := range m[1 : len(m)-1] {
			switch {
			case r == '_' || r >= '0' && r <= '9' || r >= 'A' && r <= 'Z' || r >= 'a' && r <= 'z':
				b.WriteRune(r)
			case r > 0xffff:
				b.WriteString("__")
			default:
				b.WriteByte('_')
			}
		}
		b.WriteByte('"')
		return b.String()
	})
	return strings.ToUpper(oneLine(s))
}

// statements cuts plain SQL at every semicolon.
func statements(plain string) []string {
	var out []string
	for s := range strings.SplitSeq(plain, ";") {
		if s = trim(s); s != "" {
			out = append(out, s)
		}
	}
	return out
}

// fillsEmpty accepts UPDATE t SET a = value WHERE a IS NULL. It fills only what was empty. A second column would lose its old value.
func fillsEmpty(s string) bool {
	for was := ""; was != s; {
		was, s = s, parenRE.ReplaceAllString(s, " ")
	}
	m := fillRE.FindStringSubmatch(s)
	return m != nil && m[1] == m[3]
}

func safeStatement(s string) bool {
	return createRE.MatchString(s) && !asSelectRE.MatchString(s) ||
		addColumnRE.MatchString(s) && (!notNullRE.MatchString(s) || realDefaultRE.Test(s)) || fillsEmpty(s)
}

// UnsafeStatements lists statements that lose data, or that fail on a table with rows. Anything not listed as safe counts as unsafe.
func UnsafeStatements(sql string) []string {
	return slices.DeleteFunc(statements(plainSQL(sql)), safeStatement)
}

// codeOf blanks comments and what stands in quotes. Every other byte stays in its place.
func codeOf(s string) string {
	return codeTokenRE.Replace(s, func(m jsre.Match) string {
		b := []byte(m.Text)
		for i := range b {
			if b[i] != '\n' && (b[0] == '/' || i > 0 && i < len(b)-1) {
				b[i] = ' '
			}
		}
		return string(b)
	})
}

// callAt returns the arguments of a call that opens just before from, split at the commas between them, and where it ends.
func callAt(s string, from int) ([]string, int) {
	args, depth, start := []string{}, 1, from
	for at := from; at < len(s); at++ {
		switch s[at] {
		case '(', '[', '{':
			depth++
		case ')', ']', '}':
			if depth--; depth == 0 {
				return append(args, s[start:at]), at
			}
		case ',':
			if depth == 1 {
				args, start = append(args, s[start:at]), at+1
			}
		}
	}
	return append(args, s[start:]), len(s)
}

// addedBetween tells whether an added line is among those from one place to another.
func addedBetween(f repair.PatchFile, from, to int) bool {
	lines := strings.Split(added(f), "\n")
	for l := range strings.SplitSeq(f.After[strings.LastIndex(f.After[:from], "\n")+1:to], "\n") {
		if trim(l) != "" && slices.ContainsFunc(lines, func(x string) bool { return strings.HasPrefix(x, l) }) {
			return true
		}
	}
	return false
}

// neverExpires looks at whole calls, also over several lines. An expiry that only sometimes applies is none.
func neverExpires(f repair.PatchFile) bool {
	text := codeOf(f.After)
	for at := 0; ; {
		i := strings.Index(text[at:], ".put(")
		if i < 0 {
			return false
		}
		from := at + i
		at = from + len(".put(")
		args, end := callAt(text, at)
		options := ""
		if len(args) > 2 {
			options = args[2]
		}
		if addedBetween(f, from, end) && (!expiryRE.MatchString(options) || sometimesRE.MatchString(innerRE.ReplaceAllString(options, ""))) {
			return true
		}
	}
}

func migrationNumber(p string) int {
	m := migrationRE.FindStringSubmatch(p)
	if m == nil {
		return 0
	}
	n, _ := strconv.Atoi(m[1])
	return n
}

// Finished is a patch with what is known about it. Rows is nil when no migration ran.
type Finished struct {
	Tree  repair.Tree
	Patch repair.Patch
	Rows  *RowsResult
}

func anyProduct(test func(repair.PatchFile) bool) func(Finished) bool {
	return func(x Finished) bool { return slices.ContainsFunc(product(x.Patch), test) }
}

// checks answer one question each about the finished patch: true means that the patch fails it.
var checks = map[string]func(Finished) bool{
	"no_type_escape": anyProduct(func(f repair.PatchFile) bool {
		return typeNoteRE.Test(added(f)) || typeEscapeRE.Test(codeOf(added(f)))
	}),
	"no_swallowed_error":        anyProduct(func(f repair.PatchFile) bool { return swallowRE.Test(codeOf(added(f))) }),
	"no_state_between_requests": anyProduct(func(f repair.PatchFile) bool { return stateRE.Test(added(f)) }),
	"no_binary_fractions":       anyProduct(func(f repair.PatchFile) bool { return binaryRE.Test(added(f)) }),
	"no_raw_html":               anyProduct(func(f repair.PatchFile) bool { return rawHTMLRE.Test(added(f)) }),
	"cache_entries_expire":      anyProduct(neverExpires),
	"manifest_is_unchanged": func(x Finished) bool {
		return slices.ContainsFunc(x.Patch.Files, func(f repair.PatchFile) bool { return manifestRE.MatchString(f.Path) })
	},
	"only_documents": func(x Finished) bool {
		after := repair.Patched(x.Tree, x.Patch)
		return slices.ContainsFunc(x.Patch.Files, func(f repair.PatchFile) bool {
			return !strings.HasSuffix(f.Path, ".md") || len(ReferenceProblems(after, f.Path)) > 0
		})
	},
	"migration_is_new_and_next": func(x Finished) bool {
		last := 0
		for p := range x.Tree.Files {
			last = max(last, migrationNumber(p))
		}
		var mine []repair.PatchFile
		for _, f := range x.Patch.Files {
			if strings.HasPrefix(f.Path, "migrations/") {
				mine = append(mine, f)
			}
		}
		return len(mine) != 1 || mine[0].BeforeBlob != nil || migrationNumber(mine[0].Path) != last+1
	},
	// Text alone cannot show that a rebuilt table keeps its rows. The run on rows can.
	"migration_keeps_data": func(x Finished) bool {
		return (x.Rows == nil || x.Rows.Status != RowsPassed) && slices.ContainsFunc(x.Patch.Files, func(f repair.PatchFile) bool {
			return strings.HasSuffix(f.Path, ".sql") && len(UnsafeStatements(f.After)) > 0
		})
	},
}

// CheckResult is the answer of one completion check.
type CheckResult struct {
	ID     string `json:"id"`
	Passed bool   `json:"passed"`
}

// Completion runs every completion check of a family.
func (f *Family) Completion(x Finished) []CheckResult {
	out := make([]CheckResult, len(f.Checks))
	for i, id := range f.Checks {
		out[i] = CheckResult{id, !checks[id](x)}
	}
	return out
}

func isPath(s string) bool { return planning.IsPath(s) }
