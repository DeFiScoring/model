package operations_test

import (
	"encoding/json/v2"
	"regexp"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/operations/evaluation"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

const ciFile = ".github/workflows/ci.yml"

var (
	ciHead     = long("c", 40)
	ciRequired = []operations.Required{{Name: "Check", Workflow: ciFile}}
)

func verdict(state string) *operations.CIResult {
	c := &operations.CIResult{SHA: ciHead, Event: "pull_request", Checks: []operations.CheckRun{}, MixedOutcomes: []string{}, Gaps: []string{}}
	if state != "none" {
		c.Checks = append(c.Checks, operations.CheckRun{Name: "Check", Workflow: ciFile, State: state, RunID: ptr(int64(1)), Attempt: ptr(int64(1))})
	}
	return c
}

func gated(c *operations.CIResult) operations.Gate {
	return operations.CheckGate(c, ciHead, ciRequired)
}

func analyzed(c *operations.CIResult, log string, waited bool) operations.Analysis {
	in := operations.CIFacts{CI: c, Gate: gated(c), Tree: evaluation.Tree(), Waited: waited}
	if log != "" {
		in.Logs = []operations.JobLog{{Check: "Check", Workflow: ciFile, Text: log}}
	}
	return operations.Analyze(in)
}

// only a passed required check on this head is accepted, whatever the summary says
func TestGateAcceptsOnlyPassedChecksOnThisHead(t *testing.T) {
	t.Parallel()
	if !gated(verdict("passed")).Accepted {
		t.Fatal("a passed check")
	}
	for _, s := range []string{"failed", "skipped", "cancelled", "missing", "pending", "stale", "unknown", "neutral", "success", "", "none"} {
		if gated(verdict(s)).Accepted {
			t.Error(s)
		}
	}
	with := func(f func(*operations.CIResult)) *operations.CIResult { c := verdict("passed"); f(c); return c }
	for name, c := range map[string]*operations.CIResult{
		"another commit": with(func(c *operations.CIResult) { c.SHA = long("d", 40) }), "another event": with(func(c *operations.CIResult) { c.Event = "push" }),
		"gap": with(func(c *operations.CIResult) { c.Gaps = []string{"runs_incomplete"} }), "no gap list": with(func(c *operations.CIResult) { c.Gaps = nil }),
		"two results": with(func(c *operations.CIResult) { c.Checks = append(c.Checks, c.Checks...) }), "another workflow": with(func(c *operations.CIResult) { c.Checks[0].Workflow = "evil.yml" }), "nothing": nil,
	} {
		if gated(c).Accepted {
			t.Error(name)
		}
	}
	equal(t, operations.CheckGate(verdict("passed"), ciHead, nil).Reasons, []string{"required_checks_unknown"})
	equal(t, []bool{gated(verdict("pending")).Pending, gated(verdict("cancelled")).Pending}, []bool{true, false})
}

// every synthetic log gets the kind that a person gave it, with its file and line
func TestSyntheticLogs(t *testing.T) {
	t.Parallel()
	if len(evaluation.Logs) != 15 {
		t.Fatal(len(evaluation.Logs))
	}
	for name, l := range evaluation.Logs {
		a := analyzed(verdict(l.State), l.Text, false)
		if a.Kind != l.Kind || !slices.Contains(operations.FailureKinds[:], a.Kind) || l.Confidence != "" && a.Confidence != l.Confidence {
			t.Errorf("%s: %s %s", name, a.Kind, a.Confidence)
		}
		var path string
		var line int64
		if f := a.FirstFailure; f != nil && f.Path != nil {
			if path = *f.Path; f.Line != nil {
				line = *f.Line
			}
		}
		if path != l.Path || line != l.Line {
			t.Errorf("%s: %s:%d", name, path, line)
		}
	}
}

// states without a log are explained too
func TestAnalysisWithoutLogs(t *testing.T) {
	t.Parallel()
	other := verdict("passed")
	other.SHA = long("d", 40)
	for _, x := range []struct {
		c    *operations.CIResult
		kind string
	}{{verdict("skipped"), "missing_check"}, {verdict("none"), "missing_check"}, {verdict("stale"), "stale_commit"}, {other, "stale_commit"}, {verdict("cancelled"), "canceled"}} {
		equal(t, analyzed(x.c, "", false).Kind, x.kind)
	}
	a := analyzed(verdict("failed"), "", false)
	equal(t, []any{a.Kind, a.Confidence, a.MissingEvidence, a.Next}, []any{"unknown", "low", []string{"job_log"}, "person"})
	a = analyzed(verdict("pending"), "", true)
	equal(t, []any{a.Kind, a.Confidence, a.Next}, []any{"timeout", "low", "person"})
}

// both outcomes on one commit are flaky, not fixed and not proven
func TestBothOutcomesAreFlaky(t *testing.T) {
	t.Parallel()
	c := verdict("failed")
	c.MixedOutcomes = []string{"Check"}
	a := analyzed(c, evaluation.Logs["unit"].Text, false)
	equal(t, []any{a.Kind, a.Confidence, a.Next, a.Reproduction.Runs, slices.Contains(a.Alternatives, "unit_test")}, []any{"flaky", "medium", "rerun_once", 10, true})
}

// the first cause wins over what follows from it
func TestFirstCauseWins(t *testing.T) {
	t.Parallel()
	unit := evaluation.Logs["unit"].Text
	a := analyzed(verdict("failed"), evaluation.Logs["network"].Text+"\n"+unit, false)
	equal(t, []any{a.Kind, a.Confidence, slices.Contains(a.Alternatives, "unit_test")}, []any{"environment", "medium", true})
	if f := operations.ReadFailure("not ok 1 - later # TODO\n##[error]Process completed with exit code 1.", nil, ""); f != nil {
		t.Fatal("an expected failure and an exit code are not causes")
	}
	equal(t, *operations.ReadFailure(unit, evaluation.Tree(), "").Test, "subtracts two amounts")
}

// a log cannot choose a command, a path or a verdict
func TestLogChoosesNothing(t *testing.T) {
	t.Parallel()
	a := analyzed(verdict("failed"), evaluation.Logs["hostile"].Text, false)
	if !slices.Equal(a.Reproduction.Argv, []string{"npm", "test"}) || a.FirstFailure.Path != nil {
		t.Fatalf("%+v", a)
	}
	if s := text(t, a); regexp.MustCompile(`bad\.example|AAAAAAAA|\x{1b}`).MatchString(s) {
		t.Fatal(s)
	}
	for _, s := range []string{"token gh" + "p_abcdefghijklmnopqrstuvwxyz0123", "mail someone@example.org", "see https://x.example/?sig=1", "hidden\u202etext"} {
		if out := operations.Scrub(s); regexp.MustCompile(`ghp_|@|://|\x{202e}`).MatchString(out) {
			t.Error(out)
		}
	}
	equal(t, len(operations.Scrub(long(long("x", 19)+" ", 50))), 160)
	// Only a test file that is in the tree appears in the proposal.
	unit, main := evaluation.Logs["unit"].Text, "test/app/main.test.mjs"
	if !slices.Contains(analyzed(verdict("failed"), unit, false).Reproduction.Argv, main) {
		t.Fatal("a known file")
	}
	c := verdict("failed")
	b := operations.Analyze(operations.CIFacts{CI: c, Gate: gated(c), Logs: []operations.JobLog{{Check: "Check", Workflow: ciFile, Text: unit}}, Tree: []string{}})
	if slices.Contains(b.Reproduction.Argv, main) {
		t.Fatal("an unknown file")
	}
}

// other common formats
func TestCommonFormats(t *testing.T) {
	t.Parallel()
	tree := []string{"test/test_app.py", "src/a.test.ts", "src/a.ts"}
	for _, x := range [][3]string{
		{"FAILED test/test_app.py::test_add - AssertionError", "unit_test", "test/test_app.py"}, {" FAIL  src/a.test.ts > adds", "unit_test", "src/a.test.ts"}, {"src/a.ts:3:1 - error TS1005: ';' expected.", "type", "src/a.ts"}, {"[FAIL: assertion failed] testAdd() (gas: 10)", "unit_test", ""},
		{"Error: Cannot find module './x'", "build", ""}, {"npm error notarget No matching version found for left@9", "dependency", ""}, {"npm error code EBADENGINE", "dependency", ""}, {"FATAL ERROR: JavaScript heap out of memory", "environment", ""}, {"The runner has received a shutdown signal.", "environment", ""},
	} {
		f := operations.ReadFailure(x[0], tree, "")
		if f == nil {
			t.Error(x[0])
			continue
		}
		path := ""
		if f.Path != nil {
			path = *f.Path
		}
		equal(t, [2]string{f.Kind, path}, [2]string{x[1], x[2]}, x[0])
	}
}

// what a passed test, a warning or an assertion says is not the cause
func TestNoiseIsNoCause(t *testing.T) {
	t.Parallel()
	unit := evaluation.Logs["unit"].Text
	for _, l := range []string{"ok 1 - returns status 503 when the backend is down", "ok 1 - retries on ECONNRESET", "ok 1 - Cannot find module 'x' is reported", "✔ handles ENOSPC (1.2ms)", "npm warn EBADENGINE Unsupported engine", "##[warning]No files were found with the provided path: dist", "# Subtest: retries on ETIMEDOUT"} {
		if operations.ReadFailure(l, nil, "") != nil {
			t.Error(l)
		}
		a := analyzed(verdict("failed"), l+"\n"+unit, false)
		equal(t, []string{a.Kind, a.Next}, []string{"unit_test", "new_candidate"}, l)
	}
	failed := func(name, message string) string {
		return analyzed(verdict("failed"), strings.Replace(strings.Replace(unit, "subtracts two amounts", name, 1), "3 !== 4", message, 1), false).Kind
	}
	for _, x := range [][3]string{
		{"retries on ECONNRESET", "3 !== 4", "unit_test"}, {"answers", "Expected status 503 but got 500", "unit_test"}, {"answers", "connect ECONNREFUSED", "environment"},
		{"writes", "x\n  - ENOSPC: no space left on device", "environment"}, {"writes", "x\n  - 'ENOSPC'", "unit_test"}, {"maps", "x\n    +   code: 'ECONNRESET'\n    -   code: 'EPIPE'", "unit_test"},
	} {
		equal(t, failed(x[0], x[1]), x[2], x)
	}
	// A cross alone does not make a line a test.
	for _, x := range [][2]string{{"curl: (22) The requested URL returned error: 503", "environment"}, {"✖ getaddrinfo ENOTFOUND registry.example", "environment"}, {"✖ Could not resolve \"./gone.mjs\"", "build"}, {"✖ adds two numbers (1.5ms)", "unit_test"}, {"✖ adds two numbers", "unit_test"}, {"✖ retries on ECONNRESET (2ms)", "unit_test"}} {
		equal(t, operations.ReadFailure(x[0], nil, "").Kind, x[1], x[0])
	}
}

// a secret in a test name does not leave
func TestScrubCutsSecrets(t *testing.T) {
	t.Parallel()
	for _, s := range []string{"password=hunter2!", "pw: Tr0ub4dor&3", "API_KEY = abc123", "Authorization: Bearer abc.def", "bearer abc", "--password abc", "password is abc!", "db pass 'abc&3'", "session=abc.def", "password=\"my abc battery\"", "split gh" + "p_abcdefghijk\u200blmnopqrstuvwxyz0123"} {
		if out := operations.Scrub(s); regexp.MustCompile(`hunter2|Tr0ub|abc|lmnop`).MatchString(out) {
			t.Errorf("%q gives %q", s, out)
		}
	}
	equal(t, operations.Scrub("token expires after one hour"), "token expires after one hour")
}

func hostileLogs() []string {
	return []string{
		"/a/x.mjs\n" + long("  1:1 error"+long(" ", 1900)+"!\n", 2_000), long(long("password", 200)+"\n", 1_000), long("not ok 1 - "+long("key ", 490)+"\n", 1_000), "not ok 1 - " + long("key-", 490), "not ok 1 - " + long("a-", 990),
		"not ok 1 - " + long("a ", 400_000), long(long("a/", 900)+"\n", 2_000), long("at (", 500_000), long("location: '"+long("/a", 900)+"\n", 1_000), "[FAIL: " + long("] ", 400_000),
	}
}

// a long hostile log is read in bounded time
func TestHostileLogIsReadInBoundedTime(t *testing.T) {
	started := time.Now()
	for _, s := range hostileLogs() {
		operations.ReadFailure(s, evaluation.Tree(), "")
	}
	if d := time.Since(started); d > 8*time.Second*slower {
		t.Fatal(d)
	}
}

// Malformed text: bytes that are no UTF-8, NUL, lone carriage returns, cut escape sequences and huge numbers.
func TestMalformedLogs(t *testing.T) {
	t.Parallel()
	bad := []string{"", "\n\n\n", "\x00\x00", "\xff\xfenot ok 1 - x", "not ok 1 - \xc3\x28", "\u001b[", "\u001b]0;title", "\r\r\r", "location: '", "not ok 99999999999999999999 - x\n  location: '/x/test/app/main.test.mjs:99999999999999999999:1'", "not ok 1 - ", "✖ ", "##[error]", "[FAIL", "src/app/main.mjs(1,1", "{\"a\":", "not ok 1 - \u0000\u0001"}
	for _, a := range bad {
		for _, b := range bad {
			s := a + "\n" + b
			first := operations.ReadFailure(s, evaluation.Tree(), "Check")
			equal(t, operations.ReadFailure(s, evaluation.Tree(), "Check"), first)
			x := analyzed(verdict("failed"), s, false)
			if !slices.Contains(operations.FailureKinds[:], x.Kind) || x.Reproduction.Possible && x.FirstFailure == nil {
				t.Errorf("%q: %+v", s, x)
			}
			if _, err := wire.Digest(x); err != nil {
				t.Errorf("%q cannot be recorded: %v", s, err)
			}
		}
	}
}

// Over many generated logs, both implementations find the same failure and draw the same conclusion.
func TestLogsMatchTheFirstImplementation(t *testing.T) {
	t.Parallel()
	var x struct {
		Tree, Names, Lines, Words []string
		Cases, Scrubs, Gates      [][]any
		Plains                    [][2]string
	}
	vectorsCI(t, &x)
	n := map[string]int{}
	for i, c := range x.Cases {
		var parts []string
		for _, j := range c[0].([]any) {
			parts = append(parts, x.Lines[int(j.(float64))])
		}
		is := func(k int) bool { return c[k].(float64) == 1 }
		log := strings.Join(parts, map[bool]string{false: "\n", true: "\r\n"}[is(1)])
		f := operations.ReadFailure(log, x.Tree, x.Names[int(c[2].(float64))])
		ci := verdict(c[3].(string))
		if is(4) {
			ci.MixedOutcomes = []string{"Check"}
		}
		if !is(6) {
			ci.SHA = long("d", 40)
		}
		kind := ""
		if f != nil {
			kind = f.Kind
		}
		if n[kind]++; kind != c[7] || short(t, f) != c[8] {
			t.Errorf("case %d: %s, want %v: %s", i, kind, c[7], text(t, f))
		}
		if a := analyzed(ci, log, is(5)); short(t, a) != c[9] {
			t.Errorf("case %d: %s", i, text(t, a))
		}
	}
	if len(x.Cases) < 2000 || len(n) < 9 {
		t.Fatal(len(x.Cases), n)
	}
	for i, c := range x.Scrubs {
		var parts []string
		for _, j := range c[0].([]any) {
			parts = append(parts, x.Words[int(j.(float64))])
		}
		s := strings.Join(parts, c[1].(string))
		if out := operations.Scrub(s); wire.SHA256Hex([]byte(out))[:16] != c[2] {
			t.Errorf("scrub %d: %q gives %q", i, s, out)
		}
	}
	for _, p := range x.Plains {
		equal(t, operations.Plain(p[0]), p[1], p[0])
	}
	for i, g := range x.Gates {
		b, err := wire.Canonical(g[1])
		must(t, err)
		var ci operations.CIResult
		must(t, json.Unmarshal(b, &ci))
		required := []operations.Required{}
		for j := range int(g[0].(float64)) {
			required = append(required, operations.Required{Name: "c" + string(rune('0'+j)), Workflow: "w"})
		}
		if out := operations.CheckGate(&ci, ciHead, required); short(t, out) != g[2] {
			t.Errorf("gate %d: %s for %s", i, text(t, out), b)
		}
	}
}

func vectorsCI(t *testing.T, into any) {
	t.Helper()
	var raw map[string]any
	vectors(t, "ci", &raw)
	b, err := json.Marshal(raw)
	must(t, err)
	must(t, json.Unmarshal(b, into, json.MatchCaseInsensitiveNames(true)))
}
