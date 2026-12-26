package wire

import (
	"fmt"
	"math"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/DeFiScoring/model/contracts"
)

// Contracts are the names that Problems knows.
var Contracts = []string{"task", "evidence", "citation", "permission", "decision", "receipt", "process-request", "process-response"}

var schemas = map[string]map[string]any{}

// ServiceRoles are the roles of the control plane. SpecialistRoles are all others except human-owner.
var ServiceRoles, SpecialistRoles []string

func init() {
	for _, name := range append([]string{"common"}, Contracts...) {
		b, err := contracts.Files.ReadFile("schemas/" + name + ".v1.schema.json")
		if err != nil {
			panic(err)
		}
		v, err := Parse(b)
		if err != nil {
			panic(err)
		}
		schemas[name] = v.(map[string]any)
	}
	for _, s := range schemas {
		checkSchema(s)
	}
	defs := schemas["common"]["$defs"].(map[string]any)
	ServiceRoles = strs(defs["service_role"].(map[string]any)["enum"])
	for _, r := range strs(defs["role"].(map[string]any)["enum"]) {
		if r != "human-owner" && !slices.Contains(ServiceRoles, r) {
			SpecialistRoles = append(SpecialistRoles, r)
		}
	}
}

func strs(v any) []string {
	out := []string{}
	for _, e := range v.([]any) {
		out = append(out, e.(string))
	}
	return out
}

// Keywords that say something about the value. checkSchema refuses any other, so no rule is ever skipped in silence.
var keywords = []string{"type", "properties", "required", "additionalProperties", "enum", "const", "items", "minItems", "maxItems", "uniqueItems", "minLength", "maxLength", "pattern", "minimum", "maximum", "$ref", "anyOf", "oneOf", "allOf", "if", "then", "else"}
var notes = []string{"$schema", "$id", "title", "description", "$defs"}

func checkSchema(s map[string]any) {
	for k, v := range s {
		if !slices.Contains(keywords, k) && !slices.Contains(notes, k) {
			panic("wire: schema keyword is not supported: " + k)
		}
		switch k {
		case "properties", "$defs":
			for _, x := range v.(map[string]any) {
				checkSchema(x.(map[string]any))
			}
		case "items", "if", "then", "else":
			checkSchema(v.(map[string]any))
		case "anyOf", "oneOf", "allOf":
			for _, x := range v.([]any) {
				checkSchema(x.(map[string]any))
			}
		case "pattern":
			matcher(v.(string))
		case "additionalProperties":
			if v != false {
				panic("wire: only additionalProperties: false is supported")
			}
		}
	}
}

var compiled = map[string]func(string) bool{}

// Go has no look-ahead, so the patterns for paths are written out here. Every other pattern compiles as it stands.
func matcher(p string) func(string) bool {
	if f, ok := compiled[p]; ok {
		return f
	}
	var f func(string) bool
	switch p {
	case `^(?!/)(?!.*(?:^|/)\.{1,2}(?:/|$))(?!.*//)(?!.*/$)[^\u0000-\u001f\u007f\u2028\u2029\\]+$`:
		f = func(s string) bool { return plainPath(s) && !strings.HasSuffix(s, "/") }
	case `^(?!/)(?!.*(?:^|/)\.{1,2}(?:/|$))(?!.*//)[^\u0000-\u001f\u007f\u2028\u2029\\*?]+$`:
		f = func(s string) bool { return plainPath(s) && !strings.ContainsAny(s, "*?") }
	default:
		re := regexp.MustCompile(p) // an unknown look-ahead stops the program here
		f = re.MatchString
	}
	compiled[p] = f
	return f
}

// plainPath is the path rule of common.v1. A directory may end in "/".
func plainPath(s string) bool {
	if s == "" || strings.HasPrefix(s, "/") || strings.Contains(s, "//") || !utf8.ValidString(s) {
		return false
	}
	for part := range strings.SplitSeq(s, "/") {
		if part == "." || part == ".." {
			return false
		}
	}
	return !strings.ContainsFunc(s, func(r rune) bool { return r < 0x20 || r == 0x7f || r == 0x2028 || r == 0x2029 || r == '\\' })
}

// InScope is true when a path is an exact scope, or lies below a scope that ends in "/". A name without the final "/" is one file.
func InScope(path string, scopes []string) bool {
	return plainPath(path) && slices.ContainsFunc(scopes, func(s string) bool {
		return path == s || strings.HasSuffix(s, "/") && strings.HasPrefix(path, s)
	})
}

type finding struct{ at, keyword string }

func pointer(at, key string) string {
	return at + "/" + strings.NewReplacer("~", "~0", "/", "~1").Replace(key)
}

func resolve(ref string) map[string]any {
	name, ok := strings.CutPrefix(ref, "common.v1.schema.json#/$defs/")
	if ok {
		return schemas["common"]["$defs"].(map[string]any)[name].(map[string]any)
	}
	base, ok := strings.CutSuffix(ref, ".v1.schema.json")
	if !ok || schemas[base] == nil {
		panic("wire: unknown reference " + ref)
	}
	return schemas[base]
}

func typeOK(t string, v any) bool {
	switch x := v.(type) {
	case nil:
		return t == "null"
	case bool:
		return t == "boolean"
	case string:
		return t == "string"
	case float64:
		return t == "number" || t == "integer" && x == math.Trunc(x)
	case []any:
		return t == "array"
	case map[string]any:
		return t == "object"
	}
	return false
}

func equal(a, b any) bool {
	x, err1 := Canonical(a)
	y, err2 := Canonical(b)
	return err1 == nil && err2 == nil && string(x) == string(y)
}

// check returns every violation, also the ones of each branch, in the way the first validator did.
func check(s map[string]any, v any, at string) []finding {
	var out []finding
	add := func(k string) { out = append(out, finding{at, k}) }
	if t, ok := s["type"]; ok {
		var types []string
		if one, ok := t.(string); ok {
			types = []string{one}
		} else {
			types = strs(t)
		}
		if !slices.ContainsFunc(types, func(t string) bool { return typeOK(t, v) }) {
			return []finding{{at, "type"}}
		}
	}
	if ref, ok := s["$ref"]; ok {
		out = append(out, check(resolve(ref.(string)), v, at)...)
	}
	if e, ok := s["enum"]; ok && !slices.ContainsFunc(e.([]any), func(x any) bool { return equal(x, v) }) {
		add("enum")
	}
	if c, ok := s["const"]; ok && !equal(c, v) {
		add("const")
	}
	limit := func(k string) (float64, bool) { n, ok := s[k].(float64); return n, ok }
	switch x := v.(type) {
	case string:
		n := float64(utf8.RuneCountInString(x))
		if m, ok := limit("maxLength"); ok && n > m {
			add("maxLength")
		}
		if m, ok := limit("minLength"); ok && n < m {
			add("minLength")
		}
		if p, ok := s["pattern"]; ok && !compiled[p.(string)](x) {
			add("pattern")
		}
	case float64:
		if m, ok := limit("minimum"); ok && x < m {
			add("minimum")
		}
		if m, ok := limit("maximum"); ok && x > m {
			add("maximum")
		}
	case []any:
		if m, ok := limit("maxItems"); ok && float64(len(x)) > m {
			add("maxItems")
		}
		if m, ok := limit("minItems"); ok && float64(len(x)) < m {
			add("minItems")
		}
		if items, ok := s["items"].(map[string]any); ok {
			for i, e := range x {
				out = append(out, check(items, e, at+"/"+strconv.Itoa(i))...)
			}
		}
		if s["uniqueItems"] == true {
			seen := map[string]bool{}
			for _, e := range x {
				b, _ := Canonical(e)
				if seen[string(b)] {
					add("uniqueItems")
					break
				}
				seen[string(b)] = true
			}
		}
	case map[string]any:
		props, _ := s["properties"].(map[string]any)
		if req, ok := s["required"]; ok {
			for _, k := range strs(req) {
				if _, has := x[k]; !has {
					add("required")
				}
			}
		}
		if s["additionalProperties"] == false {
			for k := range x {
				if _, has := props[k]; !has {
					add("additionalProperties")
				}
			}
		}
		for k, sub := range props {
			if e, has := x[k]; has {
				out = append(out, check(sub.(map[string]any), e, pointer(at, k))...)
			}
		}
	}
	for _, k := range []string{"anyOf", "oneOf"} {
		if branches, ok := s[k].([]any); ok {
			var all []finding
			good := 0
			for _, b := range branches {
				f := check(b.(map[string]any), v, at)
				if len(f) == 0 {
					good++
				}
				all = append(all, f...)
			}
			if good == 0 {
				out = append(append(out, all...), finding{at, k})
			} else if k == "oneOf" && good > 1 {
				add(k)
			}
		}
	}
	if all, ok := s["allOf"].([]any); ok {
		for _, b := range all {
			out = append(out, check(b.(map[string]any), v, at)...)
		}
	}
	if cond, ok := s["if"].(map[string]any); ok {
		branch := "then"
		if len(check(cond, v, at)) > 0 {
			branch = "else"
		}
		if b, ok := s[branch].(map[string]any); ok {
			if f := check(b, v, at); len(f) > 0 {
				out = append(append(out, f...), finding{at, "if"})
			}
		}
	}
	return out
}

var utcForm = regexp.MustCompile(`^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d)(\.\d{3})?Z$`)

// UTCMillis reads a contract timestamp. It is false for another form and for a date that does not exist.
func UTCMillis(s string) (int64, bool) {
	if !utcForm.MatchString(s) {
		return 0, false
	}
	t, err := time.Parse(time.RFC3339, s)
	if err != nil {
		return 0, false
	}
	return t.UnixMilli(), true
}

// FormatUTC writes milliseconds as a contract timestamp with a fraction.
func FormatUTC(ms int64) string { return time.UnixMilli(ms).UTC().Format("2006-01-02T15:04:05.000Z") }

var order = map[string][2]string{"decision": {"decided_at", "expires_at"}, "permission": {"requested_at", "expires_at"}, "receipt": {"started_at", "finished_at"}, "task": {"created_at", "updated_at"}}

// TerminalStates are the task states that never change again.
var TerminalStates = []string{"verified", "rejected", "expired"}

type object = map[string]any

func str(o object, k string) string  { s, _ := o[k].(string); return s }
func num(o object, k string) float64 { n, _ := o[k].(float64); return n }
func list(o object, k string) []any  { l, _ := o[k].([]any); return l }
func obj(o object, k string) object  { m, _ := o[k].(object); return m }

func rules(name string, v object, add func(string)) {
	when := func(cond bool, code string) {
		if cond {
			add(code)
		}
	}
	switch name {
	case "citation":
		l := obj(v, "locator")
		_, chars := l["end_char"]
		when(v["kind"] == "git" && num(v, "end_line") < num(v, "start_line"), "line_range_reversed")
		when(v["kind"] == "git" && num(v, "end_byte") <= num(v, "start_byte"), "byte_range_empty")
		when(v["kind"] == "document" && chars && num(l, "end_char") <= num(l, "start_char"), "char_range_empty")
	case "evidence":
		trust, admitted := str(v, "trust"), v["admission"] == "admitted"
		when(v["kind"] == "model-output" && trust != "untrusted" && trust != "unreviewed", "model_output_cannot_be_trusted")
		when(str(obj(v, "produced_by"), "kind") == "model" && (trust == "deterministic" || trust == "reviewed"), "model_cannot_vouch_for_itself")
		when(admitted && trust == "untrusted", "untrusted_evidence_admitted")
		when(admitted && len(list(v, "citations")) == 0 && len(list(v, "parents")) == 0, "admitted_without_provenance")
		when(slices.Contains(list(v, "parents"), v["id"]), "evidence_is_its_own_parent")
		for _, c := range list(v, "citations") {
			rules("citation", c.(object), add)
		}
	case "task":
		state, writes, leased := str(v, "state"), len(list(obj(v, "scope"), "write")) > 0, v["lease"] != nil
		read, write, terminal := v["mode"] == "read-only", v["mode"] == "write", slices.Contains(TerminalStates, state)
		when(read && writes, "read_only_task_has_write_scope")
		when(read && leased, "read_only_task_has_lease")
		when(write && state != "proposed" && !writes, "write_task_without_write_scope")
		when(write && (state == "leased" || state == "running") && !leased, "writer_without_lease")
		when(terminal != (v["terminal_reason"] != nil), "terminal_reason_mismatch")
		when(terminal && leased, "terminal_task_holds_lease")
		when(v["parent"] == v["id"] || slices.Contains(list(v, "depends_on"), v["id"]), "task_depends_on_itself")
	case "decision":
		by := str(obj(v, "decided_by"), "kind")
		when(v["kind"] == "human-approval" && by != "human", "approval_not_by_human")
		when(v["kind"] == "permission" && by == "model", "permission_decided_by_model")
		when(v["kind"] == "permission" && v["policy_digest"] == nil, "permission_without_policy")
	case "receipt":
		n, ids, blocked := map[string]float64{}, map[string]bool{}, false
		for _, e := range list(v, "checks") {
			c := e.(object)
			o, id := str(c, "outcome"), str(c, "id")
			n[o]++
			when(ids[id], "duplicate_check_id")
			ids[id] = true
			blocked = blocked || c["required"] == true && (o == "skipped" || o == "not_run")
			when(o == "passed" && c["exit_code"] != nil && num(c, "exit_code") != 0, "passed_check_with_nonzero_exit")
		}
		for _, k := range []string{"passed", "failed", "skipped", "not_run"} {
			when(n[k] != num(obj(v, "counts"), k), "counts_do_not_match_checks")
		}
		want := "passed"
		if n["failed"] > 0 {
			want = "failed"
		} else if blocked || n["passed"] == 0 {
			want = "incomplete"
		}
		when(v["result"] != want, "result_does_not_follow_from_checks")
		when(v["independent"] == true && str(obj(v, "author"), "id") == str(obj(v, "verifier"), "id"), "verifier_is_author")
	case "process-request":
		d, err := Digest(v["input"])
		when(err != nil || d != v["input_digest"], "input_digest_mismatch")
	case "process-response":
		d, err := Digest(v["output"])
		when(v["error"] == nil && (err != nil || d != v["output_digest"]), "output_digest_mismatch")
		when(v["error"] != nil && (v["output"] != nil || v["output_digest"] != nil), "error_with_output")
	}
}

func dates(v any, add func(string)) {
	switch x := v.(type) {
	case []any:
		for _, e := range x {
			dates(e, add)
		}
	case object:
		for k, e := range x {
			if s, ok := e.(string); ok && (k == "at" || strings.HasSuffix(k, "_at")) {
				if _, ok := UTCMillis(s); !ok {
					add("impossible_date")
				}
			} else {
				dates(e, add)
			}
		}
	}
}

// Problems is a sorted list of what is wrong with a value. Empty means valid. Values are never repeated, only their places.
func Problems(name string, value any) []string {
	if !slices.Contains(Contracts, name) {
		panic("wire: unknown contract " + name)
	}
	v, err := Generic(value)
	if err != nil {
		return []string{"rule:not_json"}
	}
	v = numbers(v)
	set := map[string]bool{}
	for _, f := range check(schemas[name], v, "") {
		set[fmt.Sprintf("schema:%s:%s", max(f.at, "/"), f.keyword)] = true
	}
	if len(set) == 0 {
		o, add := v.(object), func(code string) { set["rule:"+code] = true }
		if !strings.HasPrefix(name, "process-") { // the input of a command has its own contract
			dates(v, add)
		}
		if r, ok := order[name]; ok {
			from, ok1 := UTCMillis(str(o, r[0]))
			to, ok2 := UTCMillis(str(o, r[1]))
			if ok1 && ok2 && to < from {
				add("time_range_reversed")
			}
		}
		rules(name, o, add)
	}
	out := make([]string, 0, len(set))
	for k := range set {
		out = append(out, k)
	}
	slices.SortFunc(out, Compare)
	return out
}

// numbers makes every number a float64, as after a parse.
func numbers(v any) any {
	switch x := v.(type) {
	case int:
		return float64(x)
	case int64:
		return float64(x)
	case []any:
		out := make([]any, len(x))
		for i, e := range x {
			out[i] = numbers(e)
		}
		return out
	case object:
		out := make(object, len(x))
		for k, e := range x {
			out[k] = numbers(e)
		}
		return out
	}
	return v
}

// AssertContract returns a usage failure that lists the places of up to eight problems.
func AssertContract(name string, value any) error {
	if p := Problems(name, value); len(p) > 0 {
		return Fail(Usage, "invalid_"+strings.ReplaceAll(name, "-", "_"), strings.Join(p[:min(8, len(p))], ", "))
	}
	return nil
}

// Asked is the question that a decision must answer.
type Asked struct {
	Kind, SubjectKind string
	Subject           any
	At                string
}

// DecisionAllows returns "allowed", or the reason of a refusal. This checks the form and the subject of a decision.
// It is no proof of who decided: only the authority service can verify that.
func DecisionAllows(decision any, q Asked) (bool, string) {
	if len(Problems("decision", decision)) > 0 {
		return false, "invalid_decision"
	}
	now, ok := UTCMillis(q.At)
	if !ok {
		return false, "invalid_time"
	}
	g, _ := Generic(decision)
	d := g.(object)
	want, err := Digest(q.Subject)
	from, _ := UTCMillis(str(d, "decided_at"))
	to, _ := UTCMillis(str(d, "expires_at"))
	switch s := obj(d, "subject"); {
	case d["kind"] != q.Kind:
		return false, "wrong_decision_kind"
	case err != nil || s["kind"] != q.SubjectKind || s["digest"] != want:
		return false, "subject_changed"
	case d["outcome"] != "allow":
		return false, "not_allowed"
	case now < from:
		return false, "not_yet_valid"
	case now >= to:
		return false, "decision_expired"
	}
	return true, "allowed"
}
