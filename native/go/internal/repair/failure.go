package repair

import (
	"regexp"
	"slices"
	"strconv"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/jsre"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// State is the end of a run of one test file, or of one test.
type State string

// A run is passed, failed or broken. Broken means that it gave no result to trust: never a pass, and never a failure of the code.
// A test is passed, failed or skipped. A test that is marked as todo counts as skipped.
const (
	Passed  State = "passed"
	Failed  State = "failed"
	Skipped State = "skipped"
	Broken  State = "broken"
)

// TestError is what a failing test threw. A missing name, code or message is nil.
type TestError struct {
	Name    *string `json:"name"`
	Code    *string `json:"code"`
	Message *string `json:"message"`
	Stack   *string `json:"stack"`
	Kind    *string `json:"kind"`             // how the runner failed the test, such as testTimeoutFailure, hookFailed or cancelledByParent
	Causes  []Cause `json:"causes,omitempty"` // the errors behind this one
}

// Cause is one error behind another one.
type Cause struct {
	Code  *string `json:"code"`
	Stack *string `json:"stack"`
}

// Test is the result of one test or suite.
type Test struct {
	Name  string     `json:"name"`
	State State      `json:"state"`
	Error *TestError `json:"error"`
}

// Run is the result of one test file in a replica.
type Run struct {
	File         string   `json:"file"`
	State        State    `json:"state"`
	Reason       *string  `json:"reason"` // why the run is broken
	Argv         []string `json:"argv"`
	ExitCode     *int     `json:"exit_code"`
	Tests        []Test   `json:"tests"`
	Stderr       string   `json:"stderr"`
	OutputDigest string   `json:"output_digest"`
}

var testish = jsre.Compile(`(?:^|\/)(?:test|tests|fixtures|__tests__)\/|\.(?:test|spec)\.[cm]?js$`, "")

// Frame is one line of a stack that lies in the repository. Name is "" for code outside a function.
type Frame struct {
	Path string
	Line int
	Name string
}

var frameForm = jsre.Compile(`^\s+at (?:async )?(?:(?:new )?([\w$.<>]+)(?: \[as [^\]]+\])? \()?((?!node:)[^\s():][^():]*):(\d+):\d+\)?$`, "")

// Frames lists the frames of a stack that lie in the repository.
func Frames(stack string) []Frame {
	out := []Frame{}
	for l := range strings.SplitSeq(stack, "\n") {
		m := frameForm.Find(l)
		if m == nil || strings.HasPrefix(m.Groups[2].Text, "/") || strings.Contains(m.Groups[2].Text, "node_modules/") {
			continue
		}
		n, err := strconv.Atoi(m.Groups[3].Text)
		if err != nil {
			continue
		}
		out = append(out, Frame{m.Groups[2].Text, n, m.Groups[1].Text})
	}
	return out
}

var moving = []struct {
	re *jsre.RE
	to string
}{
	{jsre.Compile(`\u001b\[[\d;]*m`, ""), ""}, {jsre.Compile(`\b\d{4}-\d\d-\d\dT[\d:.]+Z?\b`, ""), "<time>"}, {jsre.Compile(`\b(?:0x)?[0-9a-f]{12,}\b`, "i"), "<hex>"},
	{jsre.Compile(`\b\d{4,}\b`, ""), "<n>"}, {jsre.Compile(`:\d+:\d+`, ""), ":<pos>"}, {jsre.Compile(`[ \t]+`, ""), " "},
}

// Normalize removes what changes between two runs of the same failure: addresses, times, long numbers and digests.
func Normalize(text string) string {
	for _, r := range moving {
		text = r.re.ReplaceString(text, r.to)
	}
	return cut(trim(text), 1200)
}

// Failure names a failing test in a way that survives moved lines.
type Failure struct {
	File    string  `json:"file"`
	Test    string  `json:"test"`
	Error   *string `json:"error"`
	Code    *string `json:"code"`
	Message string  `json:"message"`
	At      *string `json:"at"` // path#function of the first frame in product code
}

// Signature is a Failure with its digest.
type Signature struct {
	Failure
	Digest string `json:"digest"`
}

// SignatureOf names the failure of one test.
func SignatureOf(file string, t Test) Signature {
	e := t.Error
	if e == nil {
		e = &TestError{}
	}
	f := Failure{File: file, Test: t.Name, Error: e.Name, Code: e.Code, Message: Normalize(deref(e.Message))}
	for _, x := range Frames(deref(e.Stack)) {
		if !testish.Test(x.Path) {
			f.At = new(x.Path + "#" + x.Name)
			break
		}
	}
	return Signature{f, wire.MustDigest(f)}
}

// FailuresOf lists the signatures of every failing test in some runs, by digest. A test that only wraps failing subtests is left out.
func FailuresOf(runs ...Run) []Signature {
	out := []Signature{}
	for _, r := range runs {
		for _, t := range r.Tests {
			if t.State == Failed && (t.Error == nil || deref(t.Error.Kind) != "subtestsFailed") {
				out = append(out, SignatureOf(r.File, t))
			}
		}
	}
	slices.SortStableFunc(out, func(a, b Signature) int { return wire.Compare(a.Digest, b.Digest) })
	return out
}

func has(list []Signature, digest string) bool {
	return slices.ContainsFunc(list, func(s Signature) bool { return s.Digest == digest })
}

var systemCodes = []string{"ECONNREFUSED", "ECONNRESET", "ENOTFOUND", "EAI_AGAIN", "ENETUNREACH", "EHOSTUNREACH", "ETIMEDOUT", "EADDRINUSE", "EPIPE", "ENOSPC", "EDQUOT", "EIO", "EROFS", "EACCES", "EPERM", "EMFILE", "ENOMEM", "CERT_HAS_EXPIRED", "UND_ERR_CONNECT_TIMEOUT", "ERR_ACCESS_DENIED", "ERR_NETWORK_BLOCKED"}

var anyFrame = jsre.Compile(`^\s+at .*$`, "m")

// inRepository tells whether the first frame of a stack lies in the repository.
// A system error comes from Node itself. An error with the same code that a test makes on purpose starts in a file of the repository.
func inRepository(stack string) bool {
	m := anyFrame.Find(stack)
	return m != nil && len(Frames(m.Text)) > 0
}

func fromSystem(s Signature, runs []Run) bool {
	system := func(code, stack *string) bool {
		return code != nil && slices.Contains(systemCodes, *code) && !inRepository(deref(stack))
	}
	for _, r := range runs {
		for _, t := range r.Tests {
			if t.Name != s.Test || t.Error == nil {
				continue
			}
			if system(t.Error.Code, t.Error.Stack) || slices.ContainsFunc(t.Error.Causes, func(c Cause) bool { return system(c.Code, c.Stack) }) {
				return true
			}
		}
	}
	return false
}

var (
	noModule   = regexp.MustCompile(`Cannot find module '([^'\n]+)'`)
	atFile     = jsre.Compile(`^(?:file:\/\/)?([^\s:]+):\d+$`, "m")
	notFound   = regexp.MustCompile(`ERR_MODULE_NOT_FOUND|Cannot find (?:package|module)`)
	noExport   = jsre.Compile(`^SyntaxError: The requested module .* does not provide an export`, "m")
	syntaxFail = jsre.Compile(`^SyntaxError\b`, "m")
)

type verdict struct{ kind, reason string }

// brokenBy says why a test file gave no result at all: something is not installed, or a file of the repository is missing or cannot be read.
func brokenBy(run Run) verdict {
	err := run.Stderr
	where := func(path string) string {
		if testish.Test(path) {
			return "test_or_fixture"
		}
		return "broken_code"
	}
	switch {
	case notFound.MatchString(err):
		if m := noModule.FindStringSubmatch(err); m != nil && !strings.HasPrefix(m[1], "/") && !strings.Contains(m[1], "node_modules/") && strings.ContainsAny(m[1], "./") {
			return verdict{where(m[1]), "own_module_missing"}
		}
		return verdict{"environment", "module_not_found"}
	case noExport.Test(err):
		return verdict{"broken_code", "export_missing"}
	case syntaxFail.Test(err):
		if m := atFile.Find(err); m != nil {
			return verdict{where(m.Groups[1].Text), "syntax_error"}
		}
		return verdict{"broken_code", "syntax_error"}
	}
	return verdict{"environment", deref(run.Reason)}
}

// CICheck is one check of a CI result.
type CICheck struct {
	ID    string `json:"id"`
	State string `json:"state"`
}

// CI is the part about checks of a GitHub packet (#15).
type CI struct {
	SHA           string    `json:"sha"`
	Result        string    `json:"result"`
	Checks        []CICheck `json:"checks"`
	MixedOutcomes []string  `json:"mixed_outcomes"`
}

// CIProblem says why CI evidence cannot stand for this commit, or "".
func CIProblem(ci *CI, base string) string {
	switch {
	case ci == nil:
		return ""
	case ci.SHA != base:
		return "wrong_revision"
	case ci.Result == "failed":
		return ""
	case slices.ContainsFunc(ci.Checks, func(c CICheck) bool { return c.State == "cancelled" }):
		return "canceled_workflow"
	case ci.Result == "passed":
		return "ci_did_not_fail"
	}
	return "ci_result_unknown"
}

// RunEvidence is what a classification keeps of a run.
type RunEvidence struct {
	File         string  `json:"file"`
	State        State   `json:"state"`
	Reason       *string `json:"reason"`
	OutputDigest string  `json:"output_digest"`
}

// Classification says what kind of failure it is. Only the kind "code" may lead to a patch. Every other kind is an explained stop.
type Classification struct {
	Kind       string        `json:"kind"`
	Reason     string        `json:"reason"`
	Signatures []Signature   `json:"signatures"`
	Evidence   []RunEvidence `json:"evidence"`
}

// Classify judges repeated runs of one test file on the unchanged base.
func Classify(runs []Run, ci *CI) Classification {
	evidence := make([]RunEvidence, len(runs))
	for i, r := range runs {
		evidence[i] = RunEvidence{r.File, r.State, r.Reason, r.OutputDigest}
	}
	say := func(kind, reason string, s ...Signature) Classification {
		return Classification{kind, reason, append([]Signature{}, s...), evidence}
	}
	if len(runs) < 3 {
		return say("unknown", "too_few_repeats")
	}
	first := runs[0]
	if !slices.ContainsFunc(runs, func(r Run) bool { return r.State != Broken }) {
		why := brokenBy(first)
		if slices.ContainsFunc(runs, func(r Run) bool { return brokenBy(r) != why }) {
			why = verdict{"environment", deref(first.Reason)}
		}
		return say(why.kind, why.reason)
	}
	all := FailuresOf(first)
	var union []Signature
	differ := false
	for _, r := range runs {
		s := FailuresOf(r)
		differ = differ || r.State != first.State || !slices.EqualFunc(s, all, func(a, b Signature) bool { return a.Digest == b.Digest })
		for _, x := range s {
			if !has(union, x.Digest) {
				union = append(union, x)
			}
		}
	}
	if differ {
		return say("flaky", "results_differ_between_runs", union...)
	}
	red := ci != nil && ci.Result == "failed"
	switch {
	case first.State == Passed && red:
		return say("environment", "not_reproduced")
	case first.State == Passed:
		return say("none", "no_failure")
	case ci != nil && len(ci.MixedOutcomes) > 0:
		return say("flaky", "ci_passed_and_failed_on_this_commit", all...)
	}
	system := 0
	var product []Signature
	for _, s := range all {
		if fromSystem(s, runs) {
			system++
			continue
		}
		// An error thrown inside the test or its fixture, before product code gave an answer, is no defect of the product.
		// A test that never gets its answer is different: it waited for product code, in every run and until its own limit.
		late := slices.ContainsFunc(first.Tests, func(t Test) bool {
			return t.Name == s.Test && t.Error != nil && deref(t.Error.Kind) == "testTimeoutFailure"
		})
		if deref(s.Code) == "ERR_ASSERTION" || s.At != nil || late {
			product = append(product, s)
		}
	}
	switch {
	case system == len(all):
		return say("environment", "system_error", all...)
	case len(product) == 0:
		return say("test_or_fixture", "error_outside_product_code", all...)
	}
	return say("code", "same_failure_every_run", product...)
}
