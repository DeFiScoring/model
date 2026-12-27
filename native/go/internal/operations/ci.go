package operations

import (
	"regexp"
	"runtime"
	"slices"
	"strconv"
	"strings"
	"sync"
	"unicode"
	"unicode/utf8"

	"golang.org/x/text/unicode/norm"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// This file reads CI results for one exact commit and explains the first failure that means something. Logs are untrusted: nothing
// in them is executed or followed, and their text does not leave this file except as a scrubbed test name and a checked path.

// FailureKinds lists every kind that Analyze can give.
var FailureKinds = [...]string{"unit_test", "integration_test", "build", "dependency", "type", "lint", "missing_check", "canceled", "flaky", "environment", "stale_commit", "timeout", "incomplete_artifact", "unknown"}

// Rerunnable are the failures that a second run of the same commit can clear. All others need a new candidate or a person.
var Rerunnable = [...]string{"flaky", "environment", "canceled", "timeout", "incomplete_artifact"}

// Revisable are the failures that a new candidate can clear. A dependency change is a person's own pull request.
var Revisable = [...]string{"unit_test", "integration_test", "build", "type", "lint"}

// Required names a check that must pass.
type Required struct {
	Name     string `json:"name"`
	Workflow string `json:"workflow"`
}

// CheckRun is one check of a CI verdict.
type CheckRun struct {
	Name     string `json:"name"`
	Workflow string `json:"workflow"`
	State    string `json:"state"`
	RunID    *int64 `json:"run_id"`
	Attempt  *int64 `json:"attempt"`
	Reason   string `json:"reason"`
	Rerun    bool   `json:"rerun"`
}

// CIResult is the verdict of the GitHub connector for one commit. Its summary field is not here, because nobody may trust it.
type CIResult struct {
	SHA    string     `json:"sha"`
	Event  string     `json:"event"`
	Checks []CheckRun `json:"checks"` // nil means that this is no result
	// MixedOutcomes names checks that both failed and passed on this commit.
	MixedOutcomes []string `json:"mixed_outcomes"`
	// Gaps says what the connector could not read. Nil means that nobody knows.
	Gaps []string `json:"gaps"`
}

// GateCheck is what the gate found about one required check.
type GateCheck struct {
	Name     string `json:"name"`
	Workflow string `json:"workflow"`
	State    string `json:"state"`
	Attempt  *int64 `json:"attempt"`
	RunID    *int64 `json:"run_id"`
}

// Gate is the decision about CI for one commit.
type Gate struct {
	Accepted bool        `json:"accepted"`
	Pending  bool        `json:"pending"`
	SHA      string      `json:"sha"`
	Reasons  []string    `json:"reasons"`
	Checks   []GateCheck `json:"checks"`
	Mixed    []string    `json:"mixed"`
}

// CheckGate accepts CI only when every required check passed on this head. A skipped, canceled, missing, pending, stale or unknown
// check never counts as passed.
func CheckGate(ci *CIResult, head string, required []Required) Gate {
	g := Gate{SHA: head, Reasons: []string{}, Checks: []GateCheck{}, Mixed: []string{}}
	if ci == nil || ci.Checks == nil {
		g.Reasons = append(g.Reasons, "no_result")
		return g
	}
	reasons := map[string]bool{}
	if ci.SHA != head {
		reasons["result_for_another_commit"] = true
	}
	if ci.Event != "pull_request" {
		reasons["result_for_another_event"] = true
	}
	if ci.Gaps == nil {
		reasons["gap_gaps_unknown"] = true
	}
	for _, x := range ci.Gaps {
		reasons["gap_"+x] = true
	}
	if len(required) == 0 {
		reasons["required_checks_unknown"] = true
	}
	still, broken := false, false
	for _, r := range required {
		c, hits := GateCheck{Name: r.Name, Workflow: r.Workflow, State: "missing"}, 0
		for _, x := range ci.Checks {
			if x.Name == r.Name && x.Workflow == r.Workflow {
				if hits++; hits == 1 {
					c.State, c.Attempt, c.RunID = x.State, x.Attempt, x.RunID
				}
			}
		}
		if hits > 1 {
			c.State = "ambiguous"
		}
		switch c.State {
		case "passed":
		case "":
			c.State = "unknown"
			fallthrough
		default:
			reasons["check_"+c.State] = true
		}
		still = still || c.State == "pending" || c.State == "missing"
		broken = broken || c.State != "pending" && c.State != "missing" && c.State != "passed"
		g.Checks = append(g.Checks, c)
	}
	for r := range reasons {
		g.Reasons = append(g.Reasons, r)
	}
	slices.SortFunc(g.Reasons, wire.Compare)
	g.Accepted, g.Pending = len(reasons) == 0, ci.SHA == head && still && !broken
	g.Mixed = append(g.Mixed, ci.MixedOutcomes...)
	slices.SortFunc(g.Mixed, wire.Compare)
	return g
}

var (
	stamp = pattern(`^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?Z ?`, "")
	ansi  = pattern(`\u001b(?:\[[0-?]*[ -/]*[@-~]|\][^\u0007\u001b]*(?:\u0007|\u001b\\)?)`, "")
	// Passed tests, warnings, and lines that only repeat that something else failed. They are never the cause.
	noise = pattern(`^(?:##\[error\])?(?:Error: )?(?:Process completed with exit code \d+|npm (?:ERR!|error)(?: (?:code (?:ELIFECYCLE|1)|errno \d+|A complete log|Lifecycle script|command |path |signal ).*| Test failed.*)?$|\d+ subtests? failed|.*subtestsFailed)|^\s*(?:ok \d+\b|[✔✓√] |# Subtest: |PASS(?:ED)?\b|npm (?:WARN|warn)\b|##\[(?:warning|notice|debug)\]|\[PASS\])|^\s*# (?:fail|tests|pass|cancelled|skipped|todo|suites|duration_ms)\b`, "")
)

const file = `((?:[\w@.+-]+/)*[\w@.+-]+\.[A-Za-z]{1,5})`

// rule names a line. path, line and test are the numbers of the groups that hold them, or 0. Every line that fits has one of the parts of
// signs in it, in small letters. Looking for them first saves almost all of the work.
type rule struct {
	group, name      string
	re               *regexp.Regexp
	path, line, test int
	signs            string
}

func (r *rule) possible(small string) bool {
	for s := range strings.SplitSeq(r.signs, "|") {
		if strings.Contains(small, s) {
			return true
		}
	}
	return false
}

// smallLetters changes only A to Z, as the rules without case do.
func smallLetters(s string) string {
	return strings.Map(func(r rune) rune {
		if r >= 'A' && r <= 'Z' {
			return r + 'a' - 'A'
		}
		return r
	}, s)
}

// Order matters only within one line: the first rule that matches a line names it. The earliest matching line wins.
var rules = []rule{
	// First, because the name of a test can contain any word, also the message of another rule.
	{"test", "tap", pattern(`^\s*not ok \d+ - (.+?)\s*$`, ""), 0, 0, 1, "not ok "},
	{"test", "spec", pattern(`^\s*✖ (.+?) \([\d.]+ms\)\s*$`, ""), 0, 0, 1, "✖ "},
	{"timeout", "job_time_limit", pattern(`has exceeded the maximum execution time|The (?:job|operation) (?:was canceled because it )?exceeded the (?:time|execution) limit`, "i"), 0, 0, 0, "exceeded the "},
	{"environment", "runner_lost", pattern(`The runner has received a shutdown signal|lost communication with the server|The hosted runner .* (?:lost|encountered)`, "i"), 0, 0, 0, "the runner has received|lost communication|the hosted runner"},
	{"environment", "disk_or_memory", pattern(`\bENOSPC\b|No space left on device|\bENOMEM\b|JavaScript heap out of memory|Killed process \d+|oom-kill`, "i"), 0, 0, 0, "enospc|no space left|enomem|heap out of memory|killed process|oom-kill"},
	{"environment", "network", pattern(`\b(?:ENOTFOUND|EAI_AGAIN|ECONNRESET|ECONNREFUSED|ETIMEDOUT|ENETUNREACH)\b|Could not resolve host|TLS handshake timeout|\bHTTP(?:/\d(?:\.\d)?)? (?:502|503|504)\b|returned error: 50[234]\b|\b50[234] (?:Bad Gateway|Service Unavailable|Gateway Time-?out)`, "i"), 0, 0, 0, "enotfound|eai_again|econnre|etimedout|enetunreach|could not resolve host|tls handshake|http|returned error: 50|bad gateway|service unavailable|gateway time"},
	{"incomplete_artifact", "artifact", pattern(`Unable to download artifact|Artifact not found|No files were found with the provided path|artifact.*(?:digest|checksum).*mismatch`, "i"), 0, 0, 0, "artifact|no files were found"},
	{"dependency", "lock_out_of_date", pattern("`npm ci` can only install packages when|lock file.*(?:out of (?:date|sync)|not up to date)|Missing: .+ from lock file", "i"), 0, 0, 0, "`npm ci`|lock file"},
	{"dependency", "version_conflict", pattern(`\bERESOLVE\b|\bETARGET\b|No matching version found|\bEBADENGINE\b|Unsupported engine|ResolutionImpossible|conflicting dependencies`, "i"), 0, 0, 0, "eresolve|etarget|no matching version|ebadengine|unsupported engine|resolutionimpossible|conflicting dep"},
	{"type", "typescript", pattern(`^`+file+`[(:](\d+)[,:]\d+\)?(?: -|:) error TS\d+`, ""), 1, 2, 0, " error ts"},
	{"type", "python", pattern(`^`+file+`:(\d+)(?::\d+)?: error: .+\[[a-z-]+\]$`, ""), 1, 2, 0, " error: "},
	{"build", "bundler", pattern(`✘ \[ERROR\]|^(?:Module not found|ERROR in )|Could not resolve ["'][^"']+["']|Rollup failed to resolve`, "i"), 0, 0, 0, "✘ [error]|module not found|error in |could not resolve |rollup failed"},
	{"build", "syntax", pattern(`^(?:Uncaught )?SyntaxError\b|error: (?:cannot find symbol|expected)|Compiler run failed`, ""), 0, 0, 0, "syntaxerror|error: |compiler run failed"},
	{"build", "missing_module", pattern(`ERR_MODULE_NOT_FOUND|Cannot find (?:module|package) '`, ""), 0, 0, 0, "err_module_not_found|cannot find "},
	// Without a duration it may be a test or the error of a tool, so the rules above come first.
	{"test", "spec", pattern(`^\s*✖ (.+?)\s*$`, ""), 0, 0, 1, "✖ "},
	{"test", "pytest", pattern(`^FAILED `+file+`::([^\s]+)`, ""), 1, 0, 2, "failed "},
	{"test", "runner_file", pattern(`^\s*(?:FAIL|❯)\s+`+file+`(?: > (.+))?`, ""), 1, 0, 2, "fail|❯"},
	{"test", "forge", pattern(`^\[FAIL[.:](?:.*?)\] (\w+)\(`, ""), 0, 0, 1, "[fail"},
}

var (
	// An assertion quotes values. A value that looks like a network error is not one.
	compared   = pattern(`\bexpected\b.*\b(?:but|got|received|actual|to (?:be|equal|match))\b`, "i")
	quoted     = pattern(`^\s*(?:expected|actual)\s*:|^\s*[+-]\s+(?:[\w$]+:\s*)?['"\d{[]`, "")
	eslintFile = pattern(`^(?:/\S*?/)?`+file+`$`, "")
	eslintRow  = pattern(`^\s+(\d+):\d+\s+error\s+\S`, "")
	location   = pattern(`(?:location: '|\bat (?:.*\()?|file://)(?:/[^\s'():]*?/)?((?:src|test|tests|lib|app|functions|packages|scripts|evaluation|policy|ops|benchmarks)/[\w@./+-]+\.[a-z]{1,5}):(\d+)`, "")
	integrated = pattern(`(?:^|[/_.-])(?:integration|e2e|end-to-end|contract-tests?)(?:[/_.-]|$)`, "i")
	expectedIn = pattern(`# (?:TODO|SKIP)\b`, "i")
	errorMark  = pattern(`^##\[error\](?:Error: )?`, "")
	message    = pattern(`^\s*(?:error|message): `, "")
	numbers    = pattern(`0x[0-9a-fA-F]+|0X[0-9a-fA-F]+|\d+`, "")
)

const (
	named = `(?:pass(?:word|wd|phrase|code)?|pwd?|secret|token|credential|key|auth(?:orization)?|session|cookie)s?`
	inner = `"[^"]*"?|'[^']*'?`
	given = `(?:(?:bearer|basic|token)\s+)?(?:` + inner + `|\S+)`
)

var (
	// name=value, name: value, name is value, name "value", --name value, bearer value
	secretValue = pattern(`[\w-]*`+named+`["']?(?:(?:\s*[:=]\s*|\s+is\s+)`+given+`|\s+(?:`+inner+`))|--[\w-]*`+named+`\s+`+given+`|\bbearer\s+\S+`, "i")
	address     = pattern(`\S*(?:://|@)\S*`, "")
	longRun     = pattern(`[A-Za-z0-9_+/=-]{20,}`, "")
	spaces      = pattern(`\s+`, "")
)

// Scrub makes the name of a test safe to repeat. Whoever wrote the test wrote its name. What looks like a secret, link or address
// is cut. A secret without any sign of being one stays.
func Scrub(s string) string {
	s = strings.Map(func(r rune) rune {
		switch {
		case unicode.Is(unicode.Cf, r):
			return -1
		case r == ' ' || unicode.In(r, unicode.L, unicode.N, unicode.P, unicode.S):
			return r
		}
		return ' '
	}, norm.NFC.String(strings.ToValidUTF8(s, "\ufffd")))
	for _, re := range []*regexp.Regexp{secretValue, address, longRun} {
		s = re.ReplaceAllLiteralString(s, "[cut]")
	}
	s = trimSpace(spaces.ReplaceAllLiteralString(s, " "))
	n := 0
	for i := range s {
		if n++; n > 160 {
			return s[:i]
		}
	}
	return s
}

func normal(s string) string {
	return cutUnits(trimSpace(numbers.ReplaceAllLiteralString(s, "#")), 300)
}

// FirstFailure is the earliest line of a log that means something.
type FirstFailure struct {
	Kind          string   `json:"kind"`
	Rule          string   `json:"rule"`
	LogLine       int      `json:"log_line"`
	Path          *string  `json:"path"`
	Line          *int64   `json:"line"`
	Test          *string  `json:"test"`
	Fingerprint   string   `json:"fingerprint"`
	ExcerptDigest string   `json:"excerpt_digest"`
	OtherKinds    []string `json:"other_kinds"`
	Failures      int      `json:"failures"`
	Inside        *string  `json:"inside"`
	SameMessage   bool     `json:"same_message"`
}

const (
	maxLog  = 8_000_000 // UTF-16 units
	maxLine = 2000
)

// line is what one line of a log says on its own.
type line struct {
	text  string
	split bool // the limit cut a character in two
	file  string
	row   int64
	lint  bool
	rule  int // index into rules, or -1
	at    []int
	plain string
}

func atoi(s string) (int64, bool) {
	n, err := strconv.ParseInt(s, 10, 64)
	return n, err == nil && n <= 1<<53-1
}

// endsWithRule tells whether a line ends in two blanks and the name of a lint rule.
func endsWithRule(s string) bool {
	left := strings.TrimRightFunc(s, func(r rune) bool {
		return r >= '0' && r <= '9' || r|0x20 >= 'a' && r|0x20 <= 'z' || strings.ContainsRune("_@/-", r)
	})
	a, size := utf8.DecodeLastRuneInString(left)
	b, _ := utf8.DecodeLastRuneInString(left[:len(left)-size])
	return len(left) < len(s) && isSpace(a) && isSpace(b)
}

func readLine(s string) line {
	if strings.IndexByte(s, 0x1b) >= 0 {
		s = ansi.ReplaceAllLiteralString(s, "")
	}
	if s != "" && s[0] >= '0' && s[0] <= '9' {
		s = s[len(stamp.FindString(s)):]
	}
	s = strings.TrimSuffix(s, "\r")
	short := cutUnits(s, maxLine)
	l := line{text: short, rule: -1}
	if len(short) < len(s) {
		n := 0
		for _, r := range short {
			n++
			if r > 0xffff {
				n++
			}
		}
		l.split = n < maxLine
	}
	// Every rule needs three characters at least.
	if len(short) < 3 || noise.MatchString(short) {
		l.rule = -2
		return l
	}
	// The name of a file ends in letters.
	if last := short[len(short)-1] | 0x20; last >= 'a' && last <= 'z' {
		if m := eslintFile.FindStringSubmatch(short); m != nil {
			l.file = m[1]
			return l
		}
	}
	if endsWithRule(short) {
		if m := eslintRow.FindStringSubmatch(short); m != nil {
			l.lint = true
			l.row, _ = atoi(m[1])
		}
	}
	l.plain = short[len(errorMark.FindString(short)):]
	small := smallLetters(l.plain)
	for i := range rules {
		r := &rules[i]
		if !r.possible(small) {
			continue
		}
		if m := r.re.FindStringSubmatchIndex(l.plain); m != nil {
			// TAP marks an expected failure on the same line. It is not one.
			if r.group != "test" || !expectedIn.MatchString(short) {
				l.rule, l.at = i, m
			}
			break
		}
	}
	return l
}

func (l line) group(i int) string {
	if i == 0 || l.at[2*i] < 0 {
		return ""
	}
	return l.plain[l.at[2*i]:l.at[2*i+1]]
}

// readLines reads every line on its own, in parallel, because a log can hold millions of them.
func readLines(text string) []line {
	raw := strings.Split(cutUnits(strings.ToValidUTF8(text, "\ufffd"), maxLog), "\n")
	out := make([]line, len(raw))
	size := max(500, len(raw)/(4*runtime.GOMAXPROCS(0))+1)
	var wg sync.WaitGroup
	for from := 0; from < len(raw); from += size {
		part := func() {
			for i := from; i < min(from+size, len(raw)); i++ {
				out[i] = readLine(raw[i])
			}
		}
		if len(raw) <= size {
			part()
		} else {
			wg.Go(part)
		}
	}
	wg.Wait()
	return out
}

type hit struct {
	i                 int
	group, name       string
	path, test        string
	line              int64
	hasLine, testRule bool
}

// ReadFailure finds the earliest line that means something, or nil. tree limits the paths that may be reported.
func ReadFailure(text string, tree []string, check string) *FirstFailure {
	known := make(map[string]bool, len(tree))
	for _, t := range tree {
		known[t] = true
	}
	path := func(p string) string {
		if p == "" || known[p] {
			return p
		}
		for _, t := range tree {
			if strings.HasSuffix(p, "/"+t) {
				return t
			}
		}
		return ""
	}
	lines := readLines(text)
	var found []hit
	current := ""
	for i, l := range lines {
		switch {
		case l.rule == -2 && trimSpace(l.text) != "":
			continue
		case l.file != "":
			current = l.file
			continue
		case l.lint && current != "":
			found = append(found, hit{i: i, group: "lint", name: "eslint", path: current, line: l.row, hasLine: l.row > 0})
			continue
		}
		if trimSpace(l.text) == "" {
			current = ""
		}
		if l.rule >= 0 {
			r := rules[l.rule]
			h := hit{i: i, group: r.group, name: r.name, path: l.group(r.path), test: l.group(r.test), testRule: r.group == "test"}
			h.line, h.hasLine = atoi(l.group(r.line))
			found = append(found, h)
		}
	}
	if len(found) == 0 {
		return nil
	}
	top := found[0]
	// A test failure is printed before its location and message. Look at its own block only.
	end := min(len(lines), top.i+60)
	for _, h := range found[1:] {
		if h.testRule {
			end = min(end, h.i)
			break
		}
	}
	block := lines[top.i:end]
	out := &FirstFailure{Kind: top.group, Rule: top.name, LogLine: top.i + 1, OtherKinds: []string{}}
	where := path(top.path)
	if where != "" && top.hasLine {
		out.Line = &top.line
	}
	if top.path == "" {
		for _, l := range block {
			if m := location.FindStringSubmatch(l.text); m != nil && path(m[1]) != "" {
				where = path(m[1])
				if n, ok := atoi(m[2]); ok {
					out.Line = &n
				}
				break
			}
		}
	}
	if where != "" {
		out.Path = &where
	}
	if top.testRule {
		// An error inside the block of a failed test can show that the machine, not the code, was at fault.
	machine:
		for _, r := range rules {
			if r.group != "environment" && r.group != "incomplete_artifact" {
				continue
			}
			for _, l := range block[1:] {
				if r.re.MatchString(l.text) && !noise.MatchString(l.text) && !quoted.MatchString(l.text) && !compared.MatchString(l.text) {
					out.Inside = &r.group
					break machine
				}
			}
		}
		out.Kind = "unit_test"
		if integrated.MatchString(where) || integrated.MatchString(check) {
			out.Kind = "integration_test"
		}
	}
	messages, distinct := 0, map[string]bool{}
	others := map[string]bool{}
	for _, h := range found {
		if h.group == top.group {
			out.Failures++
		} else {
			others[h.group] = true
		}
		if h.testRule {
			for _, l := range lines[h.i:min(len(lines), h.i+12)] {
				if message.MatchString(l.text) {
					if m := normal(l.text); m != "" {
						messages++
						distinct[m] = true
					}
					break
				}
			}
		}
	}
	out.SameMessage = messages >= 3 && len(distinct) == 1
	for g := range others {
		out.OtherKinds = append(out.OtherKinds, g)
	}
	slices.SortFunc(out.OtherKinds, wire.Compare)
	var stable *string
	if top.test != "" {
		name := Scrub(top.test)
		same := normal(name)
		out.Test, stable = &name, &same
	}
	out.Fingerprint = wire.MustDigest(map[string]any{"kind": out.Kind, "rule": out.Rule, "path": pointed(out.Path), "test": pointed(stable)})
	excerpt := make([]string, len(block))
	for i, l := range block {
		if excerpt[i] = l.text; l.split {
			excerpt[i] += string(utf8.RuneError)
		}
	}
	out.ExcerptDigest = wire.SHA256Hex([]byte(strings.Join(excerpt, "\n")))
	return out
}

func pointed(s *string) any {
	if s == nil {
		return nil
	}
	return *s
}

// Reproduction proposes how to see a failure again. The command comes from a fixed table, never from the log.
type Reproduction struct {
	Possible  bool     `json:"possible"`
	Reason    string   `json:"reason,omitzero"`
	Revision  string   `json:"revision"`
	Argv      []string `json:"argv,omitzero"`
	Runs      int      `json:"runs,omitzero"`
	TimeoutMS int64    `json:"timeout_ms,omitzero"`
	Network   string   `json:"network,omitzero"`
	Workspace string   `json:"workspace,omitzero"`
	Expect    string   `json:"expect,omitzero"`
}

func reproduce(kind string, f *FirstFailure, head string) Reproduction {
	var argv []string
	switch kind {
	case "unit_test", "integration_test", "flaky":
		argv = []string{"npm", "test"}
	case "build", "lint":
		argv = []string{"npm", "run", kind}
	case "type":
		argv = []string{"npm", "run", "typecheck"}
	case "dependency":
		argv = []string{"npm", "ci", "--ignore-scripts"}
	case "unknown":
		return Reproduction{Reason: "cause_unknown", Revision: head}
	default:
		return Reproduction{Reason: "not_caused_by_the_commit", Revision: head}
	}
	if f != nil && f.Path != nil && strings.HasSuffix(*f.Path, ".test.mjs") {
		argv = []string{"node", "--import", "./test/support/no-network.mjs", "--test", *f.Path}
	}
	r := Reproduction{Possible: true, Revision: head, Argv: argv, Runs: 3, TimeoutMS: 300_000, Network: "denied", Workspace: "disposable", Expect: "the same failure in every run. If it passes, the cause is not the commit alone"}
	if kind == "flaky" {
		r.Runs, r.Expect = 10, "both outcomes in ten runs. Ten equal results do not prove that it is stable"
	}
	return r
}

// JobLog is the text of one job.
type JobLog struct {
	Check    string `json:"check"`
	Workflow string `json:"workflow"`
	Text     string `json:"text"`
}

// AnalyzedCheck names the check that an analysis is about.
type AnalyzedCheck struct {
	Name     string `json:"name"`
	Workflow string `json:"workflow"`
	State    string `json:"state"`
	Attempt  *int64 `json:"attempt"`
}

// Analysis explains why CI was not accepted and what can be done about it. Next is new_candidate, rerun_once or person.
type Analysis struct {
	Schema          string         `json:"schema"`
	Kind            string         `json:"kind"`
	Confidence      string         `json:"confidence"`
	Head            string         `json:"head"`
	Check           *AnalyzedCheck `json:"check"`
	FirstFailure    *FirstFailure  `json:"first_failure"`
	Alternatives    []string       `json:"alternatives"`
	MissingEvidence []string       `json:"missing_evidence"`
	Next            string         `json:"next"`
	Reproduction    Reproduction   `json:"reproduction"`
}

// CIFacts is everything that an analysis depends on.
type CIFacts struct {
	CI     *CIResult
	Gate   Gate
	Logs   []JobLog // of the checks that did not pass
	Tree   []string // paths that may be reported
	Waited bool     // the time for CI is over
}

// Analyze explains the result of a gate that did not accept.
func Analyze(in CIFacts) Analysis {
	g := in.Gate
	done := func(kind, confidence string, check *GateCheck, first *FirstFailure, alternatives, missing []string) Analysis {
		a := Analysis{Schema: "dsi.ci-analysis.v1", Kind: kind, Confidence: confidence, Head: g.SHA, FirstFailure: first, Alternatives: []string{}, MissingEvidence: append([]string{}, missing...), Next: "person", Reproduction: reproduce(kind, first, g.SHA)}
		for _, x := range alternatives {
			if x != kind && !slices.Contains(a.Alternatives, x) {
				a.Alternatives = append(a.Alternatives, x)
			}
		}
		slices.SortFunc(a.Alternatives, wire.Compare)
		slices.SortFunc(a.MissingEvidence, wire.Compare)
		if check != nil {
			a.Check = &AnalyzedCheck{check.Name, check.Workflow, check.State, check.Attempt}
		}
		switch {
		case check != nil && check.State == "pending":
			// GitHub does not rerun a job that is still running, and stopping one is not an operation that DSI has.
		case slices.Contains(Rerunnable[:], kind):
			a.Next = "rerun_once"
		case slices.Contains(Revisable[:], kind):
			a.Next = "new_candidate"
		}
		return a
	}
	if g.Accepted {
		return done("unknown", "low", nil, nil, nil, nil)
	}
	if in.CI == nil || in.CI.SHA != g.SHA {
		return done("stale_commit", "high", nil, nil, nil, nil)
	}
	by := func(state string) *GateCheck {
		for i := range g.Checks {
			if g.Checks[i].State == state {
				return &g.Checks[i]
			}
		}
		return nil
	}
	logOf := func(c *GateCheck) string {
		for _, l := range in.Logs {
			if l.Check == c.Name && l.Workflow == c.Workflow {
				return l.Text
			}
		}
		return ""
	}
	bad := by("failed")
	if bad == nil {
		if c := by("stale"); c != nil {
			return done("stale_commit", "high", c, nil, nil, nil)
		}
		if c := by("cancelled"); c != nil {
			f := ReadFailure(logOf(c), in.Tree, "")
			switch {
			case f == nil:
				return done("canceled", "high", c, nil, nil, nil)
			case f.Kind == "timeout":
				// GitHub reports a job that ran out of time as canceled. Only its message tells the two apart.
				return done("timeout", "high", c, f, nil, nil)
			}
			return done("canceled", "medium", c, f, []string{f.Kind}, nil)
		}
		if c := by("skipped"); c != nil {
			return done("missing_check", "high", c, nil, nil, nil)
		}
		if c := by("pending"); c != nil {
			if in.Waited {
				return done("timeout", "low", c, nil, []string{"environment", "missing_check"}, nil)
			}
			return done("unknown", "low", c, nil, nil, nil)
		}
		if c := by("missing"); c != nil {
			return done("missing_check", "high", c, nil, nil, nil)
		}
		var c *GateCheck
		if i := slices.IndexFunc(g.Checks, func(c GateCheck) bool { return c.State != "passed" }); i >= 0 {
			c = &g.Checks[i]
		}
		return done("unknown", "low", c, nil, nil, []string{"complete_check_list"})
	}
	log := logOf(bad)
	if log == "" {
		return done("unknown", "low", bad, nil, []string{"unit_test", "environment"}, []string{"job_log"})
	}
	f := ReadFailure(log, in.Tree, bad.Name)
	if f == nil {
		return done("unknown", "low", bad, nil, nil, []string{"recognizable_error"})
	}
	var missing []string
	if f.Path == nil && slices.Contains([]string{"unit_test", "integration_test", "type", "lint"}, f.Kind) {
		missing = append(missing, "file_of_the_failure")
	}
	if slices.Contains(g.Mixed, bad.Name) {
		return done("flaky", "medium", bad, f, []string{f.Kind, "environment"}, missing)
	}
	if f.Inside != nil {
		return done(*f.Inside, "medium", bad, f, []string{f.Kind}, missing)
	}
	// Many tests with one identical message usually share one cause outside the tests, often the machine.
	if f.SameMessage {
		return done(f.Kind, "low", bad, f, []string{"environment"}, append(missing, "cause_shared_by_all_failures"))
	}
	others := slices.Clone(f.OtherKinds)
	for i := range others {
		if others[i] == "test" {
			others[i] = "unit_test"
		}
	}
	confidence := "high"
	if len(others)+len(missing) > 0 {
		confidence = "medium"
	}
	return done(f.Kind, confidence, bad, f, others, missing)
}
