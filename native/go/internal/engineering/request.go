package engineering

import (
	"math"
	"regexp"
	"slices"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// RequestSchema names the request.
const RequestSchema = "dsi.engineering-request.v1"

// RegressionTest is the test of a request. Content is nil when the test is in the repository already.
type RegressionTest struct {
	Path    string
	Content *string
}

// Request asks for one change. It keeps the document that it was read from, because the digest of a dossier covers every byte of it.
type Request struct {
	Issue      int
	Family     string
	Base       string
	Good       string // a commit that was correct, or ""
	Targets    []string
	Write      []string
	Test       *RegressionTest
	Cases      map[string]string
	Inputs     map[string]any
	ReadIssues []int

	raw object
}

// MarshalJSON writes the document that the request was read from.
func (r Request) MarshalJSON() ([]byte, error) { return wire.Canonical(r.raw) }

// UnmarshalJSON reads a request and refuses one that is not valid.
func (r *Request) UnmarshalJSON(b []byte) error {
	v, err := wire.Parse(b)
	if err != nil {
		return err
	}
	*r, err = NewRequest(v)
	return err
}

var (
	commitRE = regexp.MustCompile(`^[0-9a-f]{40}$`)
	digestRE = regexp.MustCompile(`^[0-9a-f]{64}$`)
)

var requestKeys = []string{"schema", "issue", "family", "base", "good", "targets", "write", "test", "cases", "inputs", "read_issues"}

func isText(v any, max int) bool {
	s, ok := v.(string)
	return ok && trim(s) != "" && units(s) <= max
}

func isCount(v any) bool {
	n, ok := v.(float64)
	return ok && n >= 1 && n == math.Trunc(n) && n < 1<<53
}

func fits(kind string, v any) bool {
	switch kind {
	case "text":
		return isText(v, 500)
	case "version":
		s, ok := v.(string)
		return ok && versionRE.MatchString(s)
	case "count":
		return isCount(v)
	case "list":
		l, ok := v.([]any)
		return ok && len(l) > 0 && len(l) <= 20 && !slices.ContainsFunc(l, func(x any) bool { return !isText(x, 500) })
	case "object":
		_, ok := v.(object)
		return ok
	}
	s, ok := v.(string)
	return ok && slices.Contains(strings.Split(kind, "|"), s)
}

// paths tells whether v is a list of 1 to 20 texts that all pass a test.
func paths(v any, test func(string) bool) bool {
	l, ok := v.([]any)
	return ok && len(l) > 0 && len(l) <= 20 && !slices.ContainsFunc(l, func(x any) bool { s, ok := x.(string); return !ok || !test(s) })
}

func fileOf(target string) string { p, _, _ := strings.Cut(target, "#"); return p }

// RequestProblems lists every reason why a document cannot be used. An empty list means that its shape is right, not that it is a good idea.
// An unknown family is an error, because nobody knows what such a request needs.
func RequestProblems(v any) ([]string, error) {
	r, ok := v.(object)
	if !ok || r["schema"] != RequestSchema {
		return []string{"not_an_engineering_request"}, nil
	}
	id, _ := r["family"].(string)
	f, err := FamilyOf(id)
	if err != nil {
		return nil, err
	}
	out := []string{}
	add := func(when bool, code string) {
		if when {
			out = append(out, code)
		}
	}
	for k := range r {
		add(!slices.Contains(requestKeys, k), "unknown_field")
	}
	add(!isCount(r["issue"]), "issue_required")
	for _, k := range []string{"base", "good"} {
		x, has := r[k]
		s, _ := x.(string)
		add((has || k == "base") && !commitRE.MatchString(s), k+"_must_be_a_full_commit")
	}
	add(!paths(r["targets"], func(s string) bool { return isPath(fileOf(s)) }), "targets_required")
	add(!paths(r["write"], func(s string) bool {
		if strings.HasSuffix(s, "/") {
			s += "x.y"
		}
		return isPath(s)
	}), "write_scope_required")
	inputs, isList := r["inputs"].(object)
	add(!isList && r["inputs"] != nil, "unknown_input")
	for k, kind := range f.Inputs {
		add(!fits(kind, inputs[k]), "input_"+k)
	}
	for k := range inputs {
		_, known := f.Inputs[k]
		add(!known, "unknown_input")
	}
	if r["test"] != nil || len(f.Cases) > 0 {
		test, _ := r["test"].(object)
		path, _ := test["path"].(string)
		content, has := test["content"]
		_, isString := content.(string)
		add(!isPath(path) || !has || content != nil && !isString, "test_required")
	}
	cases, _ := r["cases"].(object)
	for _, c := range f.Cases {
		add(!isText(cases[c], 300), "case_"+c)
	}
	if l, has := r["read_issues"]; has {
		numbers, ok := l.([]any)
		add(!ok || slices.ContainsFunc(numbers, func(x any) bool { return !isCount(x) }), "read_issues_not_valid")
	}
	return sorted(out), nil
}

func stringsOf(v any) []string {
	l, _ := v.([]any)
	out := make([]string, 0, len(l))
	for _, x := range l {
		if s, ok := x.(string); ok {
			out = append(out, s)
		}
	}
	return out
}

// NewRequest reads a valid request. It goes through the text form, so that a value made in Go has the types of a parsed file.
func NewRequest(v any) (Request, error) {
	b, err := wire.Canonical(v)
	if err == nil {
		v, err = wire.Parse(b)
	}
	if err != nil {
		return Request{}, wire.Fail(wire.Usage, "request_not_valid")
	}
	bad, err := RequestProblems(v)
	if err != nil {
		return Request{}, err
	}
	if len(bad) > 0 {
		return Request{}, wire.Fail(wire.Usage, "request_not_valid", strings.Join(some(bad, 8), ", "))
	}
	o := v.(object)
	r := Request{raw: o, Targets: stringsOf(o["targets"]), Write: stringsOf(o["write"]), Cases: map[string]string{}}
	r.Family, _ = o["family"].(string)
	r.Base, _ = o["base"].(string)
	r.Good, _ = o["good"].(string)
	r.Inputs, _ = o["inputs"].(object)
	issue, _ := o["issue"].(float64)
	r.Issue = int(issue)
	if t, ok := o["test"].(object); ok {
		r.Test = &RegressionTest{}
		r.Test.Path, _ = t["path"].(string)
		if s, ok := t["content"].(string); ok {
			r.Test.Content = &s
		}
	}
	cases, _ := o["cases"].(object)
	for k, x := range cases {
		if s, ok := x.(string); ok {
			r.Cases[k] = s
		}
	}
	list, _ := o["read_issues"].([]any)
	for _, x := range list {
		n, _ := x.(float64)
		r.ReadIssues = append(r.ReadIssues, int(n))
	}
	return r, nil
}

// testContent is the regression test that the request brings along, or "".
func (r Request) testContent() string {
	if r.Test == nil || r.Test.Content == nil {
		return ""
	}
	return *r.Test.Content
}

// files are the paths of the targets without their symbols, in the order of the request.
func (r Request) files() []string {
	out := make([]string, len(r.Targets))
	for i, t := range r.Targets {
		out[i] = fileOf(t)
	}
	return out
}

// covers tells whether one entry of a write scope covers a path.
func covers(scope, path string) bool {
	return path == scope || strings.HasSuffix(scope, "/") && strings.HasPrefix(path, scope)
}

// ScopeProblem is a path that this kind of work may not write.
type ScopeProblem struct{ Reason, Path string }

func (p ScopeProblem) String() string { return p.Reason + ":" + p.Path }

// ScopeProblems lists the paths that this kind of work may not write. A new test next to the change is always allowed.
func (r Request) ScopeProblems() []ScopeProblem {
	f, out := Families[r.Family], []string{}
	for _, p := range r.Write {
		examples := []string{p}
		if strings.HasSuffix(p, "/") {
			examples = []string{p + "x.mjs", p + "x.ts", p + "x.md", p + "0001_x.sql"}
		}
		allowed := testPathRE.MatchString(p) || slices.ContainsFunc(examples, func(x string) bool {
			return slices.ContainsFunc(f.allowed, func(re *regexp.Regexp) bool { return re.MatchString(x) })
		})
		if !allowed {
			out = append(out, "outside_family_scope:"+p)
		}
	}
	for _, t := range r.files() {
		if !slices.ContainsFunc(r.Write, func(w string) bool { return covers(w, t) }) {
			out = append(out, "target_outside_write_scope:"+t)
		}
	}
	list := []ScopeProblem{}
	for _, s := range sorted(out) {
		reason, path, _ := strings.Cut(s, ":")
		list = append(list, ScopeProblem{reason, path})
	}
	return list
}

// Template is a request to fill in, with the start of its regression test and what the family says.
type Template struct {
	Request  object       `json:"request"`
	MayWrite []string     `json:"may_write"`
	Checks   []string     `json:"checks"`
	Limits   FamilyLimits `json:"limits"`
	Person   []string     `json:"person"`
}

// NewTemplate makes a template. Its request is not valid until everything has been filled in.
func NewTemplate(id string) (Template, error) {
	f, err := FamilyOf(id)
	if err != nil {
		return Template{}, err
	}
	inputs := object{}
	for k, kind := range f.Inputs {
		switch kind {
		case "text":
			inputs[k] = "…"
		case "version":
			inputs[k] = "0.0.0"
		case "count":
			inputs[k] = 0
		case "list":
			inputs[k] = []any{}
		case "object":
			inputs[k] = object{}
		default:
			inputs[k] = kind
		}
	}
	r := object{"schema": RequestSchema, "issue": 0, "family": id, "base": "", "targets": []any{}, "write": []any{}, "inputs": inputs}
	if len(f.Cases) > 0 {
		cases := object{}
		content := "import test from \"node:test\";\nimport assert from \"node:assert/strict\";\n\n"
		for _, c := range f.Cases {
			title := strings.ReplaceAll(c, "_", " ")
			cases[c] = title
			content += `test("` + title + `", () => assert.fail("not written"));` + "\n"
		}
		r["cases"], r["test"] = cases, object{"path": "test/regression.test.mjs", "content": content}
	}
	return Template{r, f.Write, f.Checks, f.Limits, f.Person}, nil
}
