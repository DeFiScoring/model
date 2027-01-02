// Package goci reads structured Go CI evidence for repair triage.
package goci

import (
	"bufio"
	"bytes"
	"flag"
	"io"
	"regexp"
	"slices"
	"strings"
	"unicode"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

const maxGoTraceBytes = 4 << 20

var (
	goTriageRepo     = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9_.-]*/[A-Za-z0-9][A-Za-z0-9_.-]*$`)
	goTriageWorkflow = regexp.MustCompile(`^\.github/workflows/[A-Za-z0-9][A-Za-z0-9_.-]*\.ya?ml$`)
	goTriageCommit   = regexp.MustCompile(`^[0-9a-f]{40}$`)
	goPackageName    = regexp.MustCompile(`^[A-Za-z0-9_][A-Za-z0-9_.-]*(/[A-Za-z0-9_][A-Za-z0-9_.-]*)*$`)
	goBuildID        = regexp.MustCompile(`^[A-Za-z0-9_][A-Za-z0-9_./-]*( \[[A-Za-z0-9_][A-Za-z0-9_./-]*\.test\])?$`)
)

type goTriageMeta struct {
	Repository string `json:"repository"`
	Commit     string `json:"commit"`
	Workflow   string `json:"workflow"`
	RunID      int64  `json:"run_id"`
	Attempt    int64  `json:"attempt"`
	ExitCode   int    `json:"exit_code"`
}

type goTestResult struct {
	Name    string `json:"name"`
	Outcome string `json:"outcome"`
}

type goPackageResult struct {
	Name        string         `json:"name"`
	Outcome     string         `json:"outcome"`
	FailedBuild string         `json:"failed_build,omitempty"`
	Tests       []goTestResult `json:"tests"`
}

type goTriageReport struct {
	goTriageMeta
	Schema       string            `json:"schema"`
	Outcome      string            `json:"outcome"`
	OutputDigest string            `json:"output_digest"`
	Packages     []goPackageResult `json:"packages"`
	Digest       string            `json:"digest,omitempty"`
}

type goPackageTrace struct {
	started   bool
	result    goPackageResult
	tests     map[string]string
	testFails bool
}

type goTraceEvent struct{ action, pkg, test, imported, failedBuild string }

func readGoTraceEvent(data []byte) (e goTraceEvent, ok bool) {
	parsed, err := wire.ParseStrict(data)
	object, shape := parsed.(map[string]any)
	if err != nil || !shape {
		return e, false
	}
	for name, value := range map[string]*string{
		"Action": &e.action, "Package": &e.pkg, "Test": &e.test, "ImportPath": &e.imported, "FailedBuild": &e.failedBuild,
	} {
		if raw, present := object[name]; present {
			text, isString := raw.(string)
			if !isString || text == "" || len(text) > 320 {
				return e, false
			}
			*value = text
		}
	}
	// Go testing rewrites whitespace and escapes nonprinting runes in subtest names.
	return e, e.action != "" &&
		strings.IndexFunc(e.test, func(r rune) bool { return !unicode.IsPrint(r) || unicode.IsSpace(r) }) < 0 &&
		(e.failedBuild == "" || goBuildID.MatchString(e.failedBuild))
}

func goTerminal(action string) string {
	switch action {
	case "pass":
		return "passed"
	case "fail":
		return "failed"
	case "skip":
		return "skipped"
	}
	return ""
}

func (p *goPackageTrace) event(e goTraceEvent, buildFailures map[string]bool) bool {
	if e.action == "start" {
		if p.started || e.test != "" || e.failedBuild != "" {
			return false
		}
		p.started = true
		return true
	}
	if !p.started || p.result.Outcome != "" {
		return false
	}
	if e.action == "output" || e.action == "attr" {
		return e.failedBuild == ""
	}
	terminal := goTerminal(e.action)
	if e.test != "" {
		if e.failedBuild != "" {
			return false
		}
		switch {
		case e.action == "run" && p.tests[e.test] == "":
			p.tests[e.test] = "running"
			return true
		case e.action == "pause" || e.action == "cont":
			return p.tests[e.test] == "running"
		case terminal != "" && p.tests[e.test] == "running":
			p.tests[e.test] = terminal
			p.testFails = p.testFails || terminal == "failed"
			return true
		}
		return false
	}
	if terminal == "" || p.testFails && terminal != "failed" || terminal == "skipped" && len(p.tests) != 0 {
		return false
	}
	if e.failedBuild != "" {
		if terminal != "failed" || len(p.tests) != 0 || !buildFailures[e.failedBuild] {
			return false
		}
		p.result.FailedBuild = e.failedBuild
		p.result.Outcome = "build_failure"
	} else if terminal == "failed" && p.testFails {
		p.result.Outcome = "test_failure"
	} else if terminal == "failed" {
		p.result.Outcome = "package_failure"
	} else {
		p.result.Outcome = terminal
	}
	return true
}

// triageGo summarizes operator-supplied Go CI evidence. The report binds the
// input bytes to the supplied labels. It conveys no execution or patch authority.
func triageGo(meta goTriageMeta, expected []string, input io.Reader) (goTriageReport, error) {
	var report goTriageReport
	bad := wire.Fail(wire.Usage, "go_ci_trace_malformed")
	incomplete := wire.Fail(wire.Abstained, "go_ci_trace_incomplete")
	const maxSafe = 1<<53 - 1
	if !goTriageRepo.MatchString(meta.Repository) || len(meta.Repository) > 200 ||
		!goTriageCommit.MatchString(meta.Commit) || !goTriageWorkflow.MatchString(meta.Workflow) || len(meta.Workflow) > 200 ||
		meta.RunID < 1 || meta.RunID > maxSafe || meta.Attempt < 1 || meta.Attempt > maxSafe ||
		(meta.ExitCode != 0 && meta.ExitCode != 1) || len(expected) == 0 || len(expected) > 256 {
		return report, wire.Fail(wire.Usage, "go_ci_labels_invalid")
	}
	packages := map[string]*goPackageTrace{}
	for _, name := range expected {
		if len(name) > 320 || !goPackageName.MatchString(name) || packages[name] != nil {
			return report, wire.Fail(wire.Usage, "go_ci_package_scope_invalid")
		}
		packages[name] = &goPackageTrace{result: goPackageResult{Name: name, Tests: []goTestResult{}}, tests: map[string]string{}}
	}
	raw, err := io.ReadAll(io.LimitReader(input, maxGoTraceBytes+1))
	if err != nil {
		return report, wire.Fail(wire.Unavailable, "go_ci_trace_unreadable")
	}
	if len(raw) > maxGoTraceBytes {
		return report, wire.Fail(wire.Usage, "go_ci_trace_too_large")
	}
	buildFailures := map[string]bool{}
	lines := bufio.NewScanner(bytes.NewReader(raw))
	lines.Buffer(nil, 256<<10)
	for lines.Scan() {
		e, ok := readGoTraceEvent(lines.Bytes())
		if !ok {
			return report, bad
		}
		if e.action == "build-output" || e.action == "build-fail" {
			if e.pkg != "" || e.test != "" || e.failedBuild != "" || !goBuildID.MatchString(e.imported) {
				return report, bad
			}
			if e.action == "build-fail" {
				buildFailures[e.imported] = true
			}
			continue
		}
		p := packages[e.pkg]
		if p == nil {
			return report, wire.Fail(wire.Refused, "go_ci_package_outside_scope")
		}
		if e.imported != "" || !p.event(e, buildFailures) {
			return report, bad
		}
	}
	if lines.Err() != nil {
		return report, bad
	}

	report = goTriageReport{goTriageMeta: meta, Schema: "dsi.go-ci-triage.v1", OutputDigest: wire.SHA256Hex(raw)}
	failed, passedTest, skipped := false, false, false
	for _, name := range slices.Sorted(slices.Values(expected)) {
		p := packages[name]
		if p.result.Outcome == "" {
			return goTriageReport{}, incomplete
		}
		for test, state := range p.tests {
			if state == "running" {
				return goTriageReport{}, incomplete
			}
			p.result.Tests = append(p.result.Tests, goTestResult{test, state})
			passedTest = passedTest || state == "passed"
			skipped = skipped || state == "skipped"
		}
		slices.SortFunc(p.result.Tests, func(a, b goTestResult) int { return wire.Compare(a.Name, b.Name) })
		switch p.result.Outcome {
		case "test_failure", "package_failure", "build_failure":
			failed = true
		case "skipped":
			skipped = true
		}
		report.Packages = append(report.Packages, p.result)
	}
	if failed != (meta.ExitCode == 1) || !failed && len(buildFailures) != 0 {
		return goTriageReport{}, wire.Fail(wire.Refused, "go_ci_exit_mismatch")
	}
	switch {
	case failed:
		report.Outcome = "failed"
	case !passedTest:
		report.Outcome = "no_tests"
	case skipped:
		report.Outcome = "incomplete"
	default:
		report.Outcome = "no_failure"
	}
	report.Digest, err = wire.Digest(report)
	return report, err
}

// Run reads an operator-supplied Go test trace from stdin and writes a diagnostic report.
func Run(args []string, out wire.IO) (int, error) {
	var labels goTriageMeta
	var packages []string
	flags := flag.NewFlagSet("repair triage-go", flag.ContinueOnError)
	flags.SetOutput(io.Discard)
	flags.StringVar(&labels.Repository, "name", "", "")
	flags.StringVar(&labels.Commit, "commit", "", "")
	flags.StringVar(&labels.Workflow, "workflow", "", "")
	flags.Int64Var(&labels.RunID, "run-id", 0, "")
	flags.Int64Var(&labels.Attempt, "attempt", 0, "")
	flags.IntVar(&labels.ExitCode, "exit-code", -1, "")
	flags.Func("package", "", func(name string) error {
		packages = append(packages, name)
		return nil
	})
	if flags.Parse(args) != nil || flags.NArg() != 0 {
		return 0, wire.Fail(wire.Usage, "invalid_arguments")
	}
	report, err := triageGo(labels, packages, out.In)
	if err != nil {
		return 0, err
	}
	data, err := wire.Pretty(report)
	if err != nil {
		return 0, err
	}
	if _, err := out.Out.Write(data); err != nil {
		return 0, wire.Fail(wire.Unavailable, "output_not_writable")
	}
	return 0, nil
}
