package goci

import (
	"bytes"
	json "encoding/json/v2"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

const triageCommit = "1234567890abcdef1234567890abcdef12345678"
const tallyPackage = "example.invalid/fixture/tally"
const neighborPackage = "example.invalid/fixture/neighbor"

func triageArgs(extra ...string) []string {
	return append([]string{"--name", "example/fixture", "--commit", triageCommit,
		"--workflow", ".github/workflows/native-go.yml", "--run-id", "42", "--attempt", "1",
		"--package", tallyPackage}, extra...)
}

func runGoTriage(t *testing.T, events string, args ...string) ([]byte, error) {
	t.Helper()
	var report bytes.Buffer
	_, err := Run(args, wire.IO{In: strings.NewReader(events), Out: &report})
	return report.Bytes(), err
}

const goRed = `{"Action":"start","Package":"example.invalid/fixture/tally"}
{"Action":"run","Package":"example.invalid/fixture/tally","Test":"TestSum"}
{"Action":"output","Package":"example.invalid/fixture/tally","Test":"TestSum","Output":"synthetic-private-log-marker"}
{"Action":"fail","Package":"example.invalid/fixture/tally","Test":"TestSum"}
{"Action":"fail","Package":"example.invalid/fixture/tally"}
`

const goPassingNeighbor = `{"Action":"start","Package":"example.invalid/fixture/neighbor"}
{"Action":"run","Package":"example.invalid/fixture/neighbor","Test":"TestUnaffected"}
{"Action":"pass","Package":"example.invalid/fixture/neighbor","Test":"TestUnaffected"}
{"Action":"pass","Package":"example.invalid/fixture/neighbor"}
`

func TestGoTriageKeepsStableCaseAndBuildEvidence(t *testing.T) {
	t.Parallel()
	const buildPackage = "example.invalid/fixture/compile"
	log := goRed + goPassingNeighbor + `{"Action":"build-output","ImportPath":"example.invalid/fixture/dependency","Output":"ignored compiler text"}
{"Action":"build-fail","ImportPath":"example.invalid/fixture/dependency"}
{"Action":"start","Package":"example.invalid/fixture/compile"}
{"Action":"fail","Package":"example.invalid/fixture/compile","FailedBuild":"example.invalid/fixture/dependency"}
`
	args := triageArgs("--package", neighborPackage, "--package", buildPackage, "--exit-code", "1")
	data, err := runGoTriage(t, log, args...)
	if err != nil {
		t.Fatal(err)
	}
	var report goTriageReport
	if err := json.Unmarshal(data, &report); err != nil {
		t.Fatal(err)
	}
	if report.Commit != triageCommit || report.Outcome != "failed" || report.OutputDigest != wire.SHA256Hex([]byte(log)) || len(report.Packages) != 3 {
		t.Fatalf("unexpected report: %s", data)
	}
	build, neighbor, red := report.Packages[0], report.Packages[1], report.Packages[2]
	if build.Outcome != "build_failure" || build.FailedBuild != "example.invalid/fixture/dependency" ||
		neighbor.Outcome != "passed" || red.Outcome != "test_failure" || len(red.Tests) != 1 ||
		red.Tests[0].Name != "TestSum" || red.Tests[0].Outcome != "failed" {
		t.Fatalf("unexpected package outcomes: %s", data)
	}
	if bytes.Contains(data, []byte("synthetic-private-log-marker")) || report.Digest == "" {
		t.Fatal("report exposed raw diagnostic text or omitted its digest")
	}
	repeat, err := runGoTriage(t, log, args...)
	if err != nil || !bytes.Equal(data, repeat) {
		t.Fatal("same input did not reproduce the report", err)
	}
}

func TestGoTriagePreservesPrintableSubtestNames(t *testing.T) {
	t.Parallel()
	name := "TestSum/ETH:USDC,+δ#01"
	log := strings.ReplaceAll(goRed, "TestSum", name)
	data, err := runGoTriage(t, log, triageArgs("--exit-code", "1")...)
	var report goTriageReport
	if err != nil || json.Unmarshal(data, &report) != nil ||
		len(report.Packages) != 1 || len(report.Packages[0].Tests) != 1 ||
		report.Packages[0].Tests[0].Name != name {
		t.Fatalf("subtest name did not survive triage: %s (%v)", data, err)
	}
}

func TestGoTriageRefusesUnboundOrPartialTraces(t *testing.T) {
	t.Parallel()
	for _, c := range []struct {
		name, log, reason string
		extra             []string
	}{
		{"missing package", goRed, "go_ci_trace_incomplete", []string{"--package", neighborPackage}},
		{"active test", `{"Action":"start","Package":"example.invalid/fixture/tally"}
{"Action":"run","Package":"example.invalid/fixture/tally","Test":"TestSum"}
{"Action":"fail","Package":"example.invalid/fixture/tally"}
`, "go_ci_trace_incomplete", nil},
		{"missing terminal package", strings.TrimSuffix(goRed, `{"Action":"fail","Package":"example.invalid/fixture/tally"}`+"\n"), "go_ci_trace_incomplete", nil},
		{"duplicate terminal", goRed + `{"Action":"fail","Package":"example.invalid/fixture/tally"}` + "\n", "go_ci_trace_malformed", nil},
		{"outside package scope", goRed + goPassingNeighbor, "go_ci_package_outside_scope", nil},
		{"conflicting duplicate JSON key", strings.Replace(goRed, `"Action":"start"`, `"Action":"start","Action":"pass"`, 1), "go_ci_trace_malformed", nil},
		{"control character in a case name", strings.Replace(goRed, "TestSum", `TestSum/forged\nline`, 1), "go_ci_trace_malformed", nil},
		{"invalid JSON suffix", goRed + "trailing input\n", "go_ci_trace_malformed", nil},
		{"case result without a run", strings.Replace(goRed, `"Action":"run"`, `"Action":"output"`, 1), "go_ci_trace_malformed", nil},
		{"successful exit for failed suite", goRed, "go_ci_exit_mismatch", []string{"--exit-code", "0"}},
		{"abnormal runner exit", goRed, "go_ci_labels_invalid", []string{"--exit-code", "137"}},
		{"floating revision", goRed, "go_ci_labels_invalid", []string{"--commit", "main"}},
		{"duplicate package declaration", goRed, "go_ci_package_scope_invalid", []string{"--package", tallyPackage}},
		{"oversized trace", strings.Repeat("x", maxGoTraceBytes+1), "go_ci_trace_too_large", nil},
	} {
		t.Run(c.name, func(t *testing.T) {
			args := triageArgs(append([]string{"--exit-code", "1"}, c.extra...)...)
			data, err := runGoTriage(t, c.log, args...)
			if wire.CodeOf(err) != c.reason || len(data) != 0 {
				t.Fatalf("got %v and %q, want %s without a report", err, data, c.reason)
			}
		})
	}
}

func TestGoTriageSeparatesNoTestsFromPassesAndPackageFailures(t *testing.T) {
	t.Parallel()
	const start = `{"Action":"start","Package":"example.invalid/fixture/tally"}` + "\n"
	for _, c := range []struct {
		name, terminal, outcome, class, exit string
	}{
		{"no tests", "skip", "no_tests", "skipped", "0"},
		{"startup failure", "fail", "failed", "package_failure", "1"},
	} {
		t.Run(c.name, func(t *testing.T) {
			log := start + `{"Action":"` + c.terminal + `","Package":"example.invalid/fixture/tally"}` + "\n"
			data, err := runGoTriage(t, log, triageArgs("--exit-code", c.exit)...)
			if err != nil {
				t.Fatal(err)
			}
			var report goTriageReport
			if err := json.Unmarshal(data, &report); err != nil || len(report.Packages) != 1 ||
				report.Outcome != c.outcome || report.Packages[0].Outcome != c.class {
				t.Fatalf("unexpected report: %s (%v)", data, err)
			}
		})
	}

	log := strings.ReplaceAll(goPassingNeighbor, neighborPackage, tallyPackage)
	first, err := runGoTriage(t, log, triageArgs("--exit-code", "0")...)
	if err != nil || !bytes.Contains(first, []byte(`"outcome": "no_failure"`)) {
		t.Fatal("passing trace refused", err, string(first))
	}
	var partial goTriageReport
	data, err := runGoTriage(t, log+`{"Action":"start","Package":"example.invalid/fixture/neighbor"}
{"Action":"skip","Package":"example.invalid/fixture/neighbor"}
`, triageArgs("--exit-code", "0", "--package", neighborPackage)...)
	if err != nil || json.Unmarshal(data, &partial) != nil || partial.Outcome != "incomplete" {
		t.Fatal("a skipped package made the verified trace look complete", err, string(data))
	}

	second, err := runGoTriage(t, log, triageArgs("--exit-code", "0", "--attempt", "2")...)
	var old, new goTriageReport
	if err != nil || json.Unmarshal(first, &old) != nil || json.Unmarshal(second, &new) != nil ||
		old.OutputDigest != new.OutputDigest || old.Digest == new.Digest {
		t.Fatal("attempt identity did not change the report digest", err)
	}
}
