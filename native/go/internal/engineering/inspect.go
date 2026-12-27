package engineering

import (
	"cmp"
	"fmt"
	"iter"
	"maps"
	"math"
	"regexp"
	"slices"
	"strconv"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/index"
	"github.com/DeFiScoring/model/native/go/internal/jsre"
	"github.com/DeFiScoring/model/native/go/internal/repair"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Finding is what a reader would ask about a change. A refusal fails the patch. A question goes to the reviewers with its line, because
// the code can be right. Path and Line can be absent.
type Finding struct {
	ID    string `json:"id"`
	Level string `json:"level"`
	Path  string `json:"path"`
	Line  *int   `json:"line"`
	Text  string `json:"text"`
}

// SourceFile is a path with its text.
type SourceFile struct{ Path, Text string }

type syn = index.Syn

func languageOf(path string) string {
	switch {
	case strings.HasSuffix(path, ".tsx"):
		return "tsx"
	case typescriptRE.MatchString(path):
		return "typescript"
	case javascriptRE.MatchString(path):
		return "javascript"
	}
	return ""
}

var (
	typescriptRE = regexp.MustCompile(`\.[cm]?ts$`)
	javascriptRE = regexp.MustCompile(`\.(?:[cm]?js|jsx)$`)
	assertRE     = regexp.MustCompile(`^assert(?:\.\w+)?$|^expect$`)
	fetchRE      = regexp.MustCompile(`^(?:globalThis\.)?fetch$`)
	negativeRE   = jsre.Compile(`^-\s*[\d.]`, "")
	asyncRE      = regexp.MustCompile(`^async\b`)
	castRE       = jsre.Compile(`\bas\s+(?:unknown|never)$`, "")
	jsNumberRE   = regexp.MustCompile(`^[+-]?(?:\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+(?:[eE][+-]?\d+)?)$`)
	jsRadixRE    = regexp.MustCompile(`^0(?:[xX][0-9a-fA-F]+|[oO][0-7]+|[bB][01]+)$`)
)

var functionKinds = []string{"function_declaration", "generator_function_declaration", "function_expression", "generator_function", "arrow_function", "method_definition"}

// common values are in every program. Meeting one of them in a test means nothing.
var common = map[string]bool{"": true, "0": true, "1": true, "-1": true, "2": true, "10": true, "100": true, "1000": true, "GET": true, "POST": true, "PUT": true, "DELETE": true, "HEAD": true, "utf8": true, "200": true, "404": true, "405": true, "500": true}

// walk is the node and every named node in it, in the order of the text.
func walk(n syn) iter.Seq[syn] {
	return func(yield func(syn) bool) {
		for x := range n.All() {
			if (x == n || x.Named()) && !yield(x) {
				return
			}
		}
	}
}

func anyNode(n syn, test func(syn) bool) bool {
	for x := range walk(n) {
		if test(x) {
			return true
		}
	}
	return false
}

// kids are the named children without comments.
func kids(n syn) []syn {
	var out []syn
	for c := range n.NamedChildren() {
		if c.Kind() != "comment" {
			out = append(out, c)
		}
	}
	return out
}

func kid(n syn, i int) syn {
	if l := kids(n); i < len(l) {
		return l[i]
	}
	return syn{}
}

func inFunction(n syn) bool {
	for p := n.Parent(); p.OK(); p = p.Parent() {
		if p.Is(functionKinds...) {
			return true
		}
	}
	return false
}

func topLevel(n syn) bool {
	p := n.Parent()
	return p.Kind() == "program" || p.Kind() == "export_statement" && p.Parent().Kind() == "program"
}

// jsNumber reads a number as ECMAScript does. What is no number is NaN.
func jsNumber(s string) float64 {
	s = trim(s)
	switch {
	case s == "":
		return 0
	case jsRadixRE.MatchString(s):
		f := 0.0
		base := map[byte]float64{'x': 16, 'o': 8, 'b': 2}[s[1]|0x20]
		for _, c := range s[2:] {
			d, _ := strconv.ParseInt(string(c), 16, 8)
			f = f*base + float64(d)
		}
		return f
	case jsNumberRE.MatchString(s):
		f, _ := strconv.ParseFloat(s, 64)
		return f
	}
	return math.NaN()
}

func numberText(f float64) string {
	switch {
	case math.IsNaN(f):
		return "NaN"
	case math.IsInf(f, 1):
		return "Infinity"
	case math.IsInf(f, -1):
		return "-Infinity"
	}
	s, _ := wire.FormatNumber(f)
	return s
}

// literal is the value of a string or number without parts that are computed.
func literal(n syn) (string, bool) {
	clean := func() string {
		return numberText(jsNumber(strings.TrimSuffix(strings.ReplaceAll(n.Text(), "_", ""), "n")))
	}
	switch n.Kind() {
	case "string":
		if s := n.Text(); len(s) >= 2 {
			return s[1 : len(s)-1], true
		}
		return "", true
	case "number":
		return clean(), true
	case "unary_expression":
		if negativeRE.Test(n.Text()) {
			return clean(), true
		}
	}
	return "", false
}

func literals(nodes ...syn) []string {
	var out []string
	for _, n := range nodes {
		if v, ok := literal(n); ok {
			out = append(out, v)
		}
	}
	return out
}

func nothing(n syn) bool {
	switch n.Text() {
	case "null", "undefined", "false", "{}":
		return true
	}
	return false
}

// newLines are the lines of the new text, counted from 0, that the patch wrote. atLeast is 1 to count the place of a deletion too.
func newLines(before, after string, atLeast int) map[int]bool {
	out, shift := map[int]bool{}, 0
	for _, h := range repair.Hunks(before, after) {
		for i := range max(atLeast, len(h.Lines)) {
			out[h.From+shift+i] = true
		}
		shift += len(h.Lines) - (h.To - h.From)
	}
	return out
}

// rows turns offsets into lines without counting from the start each time.
type rows []int

func rowsOf(text string) rows {
	out := rows{0}
	for i := range len(text) {
		if text[i] == '\n' {
			out = append(out, i+1)
		}
	}
	return out
}

func (r rows) at(offset int) int {
	i, found := slices.BinarySearch(r, offset)
	if found {
		return i
	}
	return i - 1
}

func (r rows) touch(n syn, lines map[int]bool) bool {
	for i := r.at(n.Start()); i <= r.at(n.End()); i++ {
		if lines[i] {
			return true
		}
	}
	return false
}

type pair [2]string

// known are the values of the regression test, and pairs of a value that goes in and one that is expected in the same assertion.
type known struct {
	pairs  map[pair]bool
	values map[string]bool
}

func pairsOf(test *SourceFile) known {
	k := known{map[pair]bool{}, map[string]bool{}}
	if test == nil {
		return k
	}
	tree, ok := index.Parse(test.Text, cmp.Or(languageOf(test.Path), "javascript"))
	if !ok {
		return k
	}
	for n := range walk(tree.Root()) {
		if v, ok := literal(n); ok && !common[v] {
			k.values[v] = true
		}
		if n.Kind() != "call_expression" || !assertRE.MatchString(n.Field("function").Text()) {
			continue
		}
		all := unique(literals(slices.Collect(walk(n))...))
		for _, a := range all {
			for _, b := range all {
				if a != b {
					k.pairs[pair{a, b}] = true
				}
			}
		}
	}
	return k
}

type inspection struct {
	family string
	maxAge float64
	root   syn
	known  known
	async  map[string]bool
}

type rule func(n syn, c *inspection) (level, text string)

var structureRules = map[string]rule{
	"silent_failure": silentFailure, "shared_state": sharedState, "unbounded_call": unboundedCall, "cache_time": cacheTime,
	"one_case_answer": oneCaseAnswer, "type_escape": typeEscape, "to_binary": toBinary, "not_awaited": notAwaited,
}

// Structure names the rules over the syntax tree, in the order in which a receipt lists them.
var Structure = []string{"silent_failure", "shared_state", "unbounded_call", "cache_time", "one_case_answer", "type_escape", "to_binary", "not_awaited"}

// silentFailure finds an error that becomes silence. Turning it into another value can be right, so that is a question.
func silentFailure(n syn, _ *inspection) (string, string) {
	if n.Kind() == "catch_clause" {
		body, name := n.Field("body"), n.Field("parameter")
		inner := kids(body)
		if len(inner) == 0 {
			return Refuse, "An error disappears in an empty catch block."
		}
		used := anyNode(body, func(x syn) bool {
			return x.Is("throw_statement", "call_expression") || name.OK() && x.Kind() == "identifier" && x.Text() == name.Text()
		})
		if !used {
			for _, x := range inner {
				if x.Kind() != "return_statement" || len(kids(x)) > 0 && !nothing(kid(x, 0)) {
					return Ask, "An error is caught without being used or reported. Is that meant?"
				}
			}
			return Refuse, "An error becomes an empty value and nobody hears about it."
		}
	}
	if f := n.Field("function"); n.Kind() == "call_expression" && f.Kind() == "member_expression" && f.Field("property").Text() == "catch" {
		if x := kid(n.Field("arguments"), 0); x.Is(functionKinds...) {
			body := x.Field("body")
			if body.OK() && (nothing(body) || body.Kind() == "statement_block" && len(kids(body)) == 0) {
				return Refuse, "A rejected promise disappears."
			}
		}
	}
	return "", ""
}

var changes = []string{"set", "add", "push", "delete", "clear", "unshift", "splice", "pop", "shift"}

func sharedState(n syn, c *inspection) (string, string) {
	if !n.Is("lexical_declaration", "variable_declaration") || c.family != "cloudflare_worker" && c.family != "queue_job" || !topLevel(n) {
		return "", ""
	}
	for _, d := range kids(n) {
		if d.Kind() != "variable_declarator" {
			continue
		}
		name := d.Field("name").Text()
		reaches := func(x syn) bool {
			for {
				if x.Text() == name && x.OK() {
					return true
				}
				if !x.Is("member_expression", "subscript_expression") {
					return false
				}
				x = x.Field("object")
			}
		}
		changed := anyNode(c.root, func(x syn) bool {
			hit := false
			switch x.Kind() {
			case "assignment_expression", "augmented_assignment_expression":
				hit = reaches(x.Field("left"))
			case "update_expression":
				hit = reaches(x.Field("argument"))
			case "call_expression":
				f := x.Field("function")
				hit = f.Kind() == "member_expression" && slices.Contains(changes, f.Field("property").Text()) && reaches(f.Field("object"))
			}
			return hit && inFunction(x)
		})
		if changed {
			return Refuse, "`" + name + "` keeps a value between requests. Another instance does not see it."
		}
	}
	return "", ""
}

func unboundedCall(n syn, c *inspection) (string, string) {
	if c.family != "node_service" && c.family != "cloudflare_worker" && c.family != "queue_job" || n.Kind() != "call_expression" || !fetchRE.MatchString(n.Field("function").Text()) {
		return "", ""
	}
	options := kid(n.Field("arguments"), 1)
	if options.OK() && options.Kind() != "object" {
		return Ask, "Do the options of this request have a time limit?"
	}
	for _, x := range kids(options) {
		if x.Kind() == "spread_element" || x.Field("key").Text() == "signal" || x.Text() == "signal" {
			return "", ""
		}
	}
	return Refuse, "This request can wait forever. It has no `signal`."
}

func cacheTime(n syn, c *inspection) (string, string) {
	if c.family != "kv_cache" || n.Kind() != "call_expression" || n.Field("function").Field("property").Text() != "put" {
		return "", ""
	}
	options := kid(n.Field("arguments"), 2)
	if !options.OK() {
		return Refuse, "This entry never expires."
	}
	var ttl syn
	if options.Kind() == "object" {
		for _, x := range kids(options) {
			key := x.Field("key")
			if !key.OK() {
				key = x
			}
			if key.Text() == "expirationTtl" {
				ttl = x
				break
			}
		}
	}
	if !ttl.OK() {
		return Ask, "Does this entry expire in time?"
	}
	value, ok := literal(ttl.Field("value"))
	if !ok {
		return Ask, "Is the lifetime at most " + numberText(c.maxAge) + " seconds?"
	}
	switch seconds := jsNumber(value); {
	case seconds > c.maxAge:
		return Refuse, "The entry lives " + value + " seconds. The request allows " + numberText(c.maxAge) + "."
	case seconds < 60:
		return Refuse, "KV refuses a lifetime below 60 seconds."
	}
	return "", ""
}

// compared are the literals that a condition compares something with.
func compared(condition syn) []string {
	equality := func(x syn) bool {
		if x.Kind() != "binary_expression" {
			return false
		}
		op := x.Field("operator").Text()
		return op == "==" || op == "==="
	}
	if equality(condition) {
		return literals(condition.Field("left"), condition.Field("right"))
	}
	var out []string
	for x := range walk(condition) {
		if equality(x) {
			out = append(out, literals(x.Field("left"), x.Field("right"))...)
		}
	}
	return out
}

func answered(n syn) []string {
	out := literals(n)
	if n.Is("return_statement", "statement_block", "expression_statement", "assignment_expression", "parenthesized_expression", "object", "array", "pair", "ternary_expression") {
		for _, x := range kids(n) {
			out = append(out, answered(x)...)
		}
	}
	return out
}

func oneCaseAnswer(n syn, c *inspection) (string, string) {
	judge := func(inputs, results []string) (string, string) {
		for _, a := range inputs {
			for _, b := range results {
				if c.known.pairs[pair{a, b}] {
					return Refuse, "The code answers `" + cut(b, 60) + "` for `" + cut(a, 60) + "`. The test expects exactly that."
				}
			}
		}
		for _, a := range inputs {
			if c.known.values[a] {
				return Ask, "The code compares with `" + cut(a, 60) + "`, a value from the test. Is it a rule or only this case?"
			}
		}
		return "", ""
	}
	switch n.Kind() {
	case "if_statement", "ternary_expression":
		return judge(compared(n.Field("condition")), answered(n.Field("consequence")))
	case "switch_case":
		var results []string
		for i, x := range kids(n) {
			if i > 0 {
				results = append(results, answered(x)...)
			}
		}
		return judge(literals(n.Field("value")), results)
	case "pair":
		if n.Parent().Parent().Kind() != "variable_declarator" {
			break
		}
		key := n.Field("key")
		k, ok := literal(key)
		if key.Kind() == "property_identifier" {
			k, ok = key.Text(), true
		}
		if v, is := literal(n.Field("value")); ok && is && c.known.pairs[pair{k, v}] {
			return Ask, "A table has the pair `" + cut(k, 60) + "` and `" + cut(v, 60) + "`, which the test expects. Is it complete?"
		}
	}
	return "", ""
}

func typeEscape(n syn, _ *inspection) (string, string) {
	switch n.Kind() {
	case "predefined_type":
		if n.Text() == "any" {
			return Refuse, "`any` turns the type check off."
		}
	case "as_expression":
		if anyNode(n, func(x syn) bool { return x != n && x.Kind() == "as_expression" && castRE.Test(x.Text()) }) {
			return Refuse, "A double cast turns the type check off."
		}
	}
	return "", ""
}

// toBinary asks about Number(). Of an exact integer it is right and of "0.1" it is not, and the text does not show which one it is.
func toBinary(n syn, c *inspection) (string, string) {
	if c.family != "financial_calculation" || !n.Is("call_expression", "new_expression") {
		return "", ""
	}
	f := n.Field("function")
	if !f.OK() {
		f = n.Field("constructor")
	}
	if f.Text() != "Number" {
		return "", ""
	}
	return Ask, "`" + cut(n.Text(), 80) + "` makes a binary number. Is its input always a whole number in the safe range?"
}

func notAwaited(n syn, c *inspection) (string, string) {
	if n.Kind() != "expression_statement" || kid(n, 0).Kind() != "call_expression" {
		return "", ""
	}
	if f := kid(n, 0).Field("function"); f.Kind() == "identifier" && c.async[f.Text()] {
		return Ask, "Nobody waits for `" + f.Text() + "` and its error is lost. Is that meant?"
	}
	return "", ""
}

// guards are what protects the code. When a file has fewer of them after the patch, a reviewer must look.
var guards = [][2]string{{"throw_statement", "throw"}, {"try_statement", "try"}, {"await_expression", "await"}}

// protection counts the guards and lists the conditions that decide whether the code throws. A changed one can switch a guard off,
// although every throw is still there.
func protection(root syn) (map[string]int, []string) {
	count, conditions := map[string]int{}, []string{}
	for n := range walk(root) {
		count[n.Kind()]++
		if n.Kind() != "throw_statement" {
			continue
		}
		below := n
		for p := n.Parent(); p.OK() && !p.Is(functionKinds...); below, p = p, p.Parent() {
			if p.Kind() == "if_statement" {
				c := oneLine(p.Field("condition").Text())
				if p.Field("alternative") == below {
					c = "else of " + c
				}
				conditions = append(conditions, c)
				break
			}
		}
	}
	return count, conditions
}

// Inspect reads the changed code as a syntax tree. It sees one file at a time and proves nothing about behavior. test is the regression
// test of the request, or nil. The order of the findings is fixed.
func Inspect(family string, inputs map[string]any, patch repair.Patch, tree repair.Tree, test *SourceFile) []Finding {
	c := inspection{family: family, known: pairsOf(test), maxAge: math.NaN()}
	if f, ok := inputs["max_age_seconds"].(float64); ok {
		c.maxAge = f
	}
	out := []Finding{}
	for _, f := range patch.Files {
		if language := languageOf(f.Path); language != "" && !repair.IsVerifier(f.Path) {
			out = append(out, c.file(f, language, tree)...)
		}
	}
	line := func(f Finding) int {
		if f.Line == nil {
			return 0
		}
		return *f.Line
	}
	order := func(a, b Finding) int {
		return cmp.Or(wire.Compare(a.Path, b.Path), cmp.Compare(line(a), line(b)), wire.Compare(a.ID, b.ID), wire.Compare(a.Text, b.Text))
	}
	slices.SortStableFunc(out, order)
	return slices.CompactFunc(out, func(a, b Finding) bool { return order(a, b) == 0 && a.Level == b.Level })
}

func (c inspection) file(f repair.PatchFile, language string, tree repair.Tree) []Finding {
	now, ok := index.Parse(f.After, language)
	if !ok {
		return nil
	}
	out := []Finding{}
	add := func(id, level string, line *int, text string) {
		out = append(out, Finding{id, level, f.Path, line, text})
	}
	first := 1
	c.root, c.async = now.Root(), map[string]bool{}
	if c.root.HasError() {
		add("syntax", Refuse, &first, "The parser does not understand this file.")
	}
	for n := range walk(c.root) {
		if n.Kind() == "function_declaration" && asyncRE.MatchString(n.Text()) {
			c.async[n.Field("name").Text()] = true
		}
	}
	before, existed := tree.Files[f.Path]
	fresh, places := newLines(before, f.After, 0), rowsOf(f.After)
	for n := range walk(c.root) {
		if !places.touch(n, fresh) {
			continue
		}
		for _, id := range Structure {
			if level, text := structureRules[id](n, &c); level != "" {
				line := places.at(n.Start()) + 1
				add(id, level, &line, text)
			}
		}
	}
	if !existed {
		return out
	}
	was, ok := index.Parse(before, language)
	if !ok {
		return out
	}
	oldCount, gone := protection(was.Root())
	newCount, left := protection(c.root)
	for _, g := range guards {
		if n := oldCount[g[0]] - newCount[g[0]]; n > 0 {
			add("guard_removed", Ask, nil, fmt.Sprintf("The file has %d fewer `%s` than before. Is that meant?", n, g[1]))
		}
	}
	gone = slices.DeleteFunc(gone, func(x string) bool {
		i := slices.Index(left, x)
		if i >= 0 {
			left = slices.Delete(left, i, i+1)
		}
		return i >= 0
	})
	// A throw that is gone is already named above.
	if len(gone) > oldCount["throw_statement"]-newCount["throw_statement"] {
		for _, x := range gone {
			add("guard_changed", Ask, nil, "The code no longer throws under the condition `"+cut(x, 120)+"`. Is every case that it refused still refused?")
		}
	}
	return out
}

// Reached are the exported names of a changed file that use something that the patch changed, directly or through other names of
// the file. Names are compared as text, so a name that is used twice for different things counts too. Values are no functions, such as a limit.
type Reached struct {
	Functions []string `json:"functions"`
	Values    []string `json:"values"`
}

// ReachedBy compares two versions of one file.
func ReachedBy(before, after, language string) Reached {
	tree, ok := index.Parse(after, language)
	if !ok {
		return Reached{[]string{}, []string{}}
	}
	fresh, places := newLines(before, after, 1), rowsOf(after)
	type item struct {
		name     string
		function bool
		uses     map[string]bool
	}
	words := func(n syn) map[string]bool {
		out := map[string]bool{}
		if strings.HasSuffix(n.Kind(), "identifier") {
			out[n.Text()] = true
			return out
		}
		for x := range walk(n) {
			if x.Is("identifier", "shorthand_property_identifier", "shorthand_property_identifier_pattern", "type_identifier") {
				out[x.Text()] = true
			}
		}
		return out
	}
	var list []item
	exported, hit := map[string]bool{}, map[string]bool{}
	everything := false
	for top := range tree.Root().NamedChildren() {
		if top.Kind() == "comment" {
			continue
		}
		n, open := top, top.Kind() == "export_statement"
		if d := top.Field("declaration"); open && d.OK() {
			n = d
		}
		if n.Kind() == "export_statement" {
			for s := range walk(n) {
				if s.Kind() == "export_specifier" {
					exported[s.Field("name").Text()] = true
				}
			}
			continue
		}
		add := func(name string, node syn, function bool) {
			list = append(list, item{name, function, words(node)})
			if places.touch(node, fresh) {
				hit[name] = true
			}
			if open {
				exported[name] = true
			}
		}
		switch {
		case n.Is("lexical_declaration", "variable_declaration"):
			for d := range n.NamedChildren() {
				if d.Kind() == "variable_declarator" {
					for name := range words(d.Field("name")) {
						add(name, d, d.Field("value").Is("arrow_function", "function_expression", "generator_function"))
					}
				}
			}
		case n.Kind() == "import_statement":
			for name := range words(n) {
				add(name, n, false)
			}
		case n.Field("name").OK():
			add(n.Field("name").Text(), n, strings.Contains(n.Kind(), "function") || strings.Contains(n.Kind(), "class"))
		case places.touch(n, fresh):
			everything = true
		}
	}
	if everything {
		for _, d := range list {
			hit[d.name] = true
		}
	}
	for size := -1; size != len(hit); {
		size = len(hit)
		for _, d := range list {
			for u := range d.uses {
				if u != d.name && hit[u] {
					hit[d.name] = true
				}
			}
		}
	}
	functions, values := map[string]bool{}, map[string]bool{}
	for _, d := range list {
		if exported[d.name] && hit[d.name] {
			if d.function {
				functions[d.name] = true
			} else {
				values[d.name] = true
			}
		}
	}
	names := func(m map[string]bool) []string {
		return append([]string{}, slices.SortedFunc(maps.Keys(m), wire.Compare)...)
	}
	return Reached{names(functions), names(values)}
}
