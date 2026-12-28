package repair

import (
	"context"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/orchestration"
)

func TestHunksRebuildTheOtherText(t *testing.T) {
	t.Parallel()
	seed := 7
	rnd := func(n int) int { seed = (seed*1103515245 + 12345) % 2147483648; return seed % n }
	for range 400 {
		mk := func() (s string) {
			for range rnd(12) {
				s += string("abc"[rnd(3)]) + "\n"
			}
			if rnd(3) == 0 {
				s += "end"
			}
			return s
		}
		a, b := mk(), mk()
		got, err := ApplyHunks(a, Hunks(a, b))
		if err != nil || got != b {
			t.Fatalf("%q %q %q %v", a, b, got, err)
		}
	}
	if h := Hunks("a\n", "a\n"); len(h) != 0 {
		t.Error(h)
	}
}

func TestMinimizeKeepsOnlyWhatIsNeeded(t *testing.T) {
	t.Parallel()
	all := make([]int, 16)
	for i := range all {
		all[i] = i
	}
	for _, c := range []struct{ of, need []int }{{all, []int{3}}, {all, []int{2, 13}}, {[]int{1, 2, 3}, []int{1, 2, 3}}} {
		same(t, "least", Minimize(c.of, func(lists [][]int) int {
			return slices.IndexFunc(lists, func(l []int) bool {
				return !slices.ContainsFunc(c.need, func(n int) bool { return !slices.Contains(l, n) })
			})
		}), c.need)
	}
}

func TestSignaturesIgnorePositionsTimesAndAddresses(t *testing.T) {
	t.Parallel()
	same(t, "text", Normalize("at a.mjs:3:4 2026-01-01T00:00:00Z 0x1234567890abcdef 123456"), Normalize("at a.mjs:9:1 2027-05-01T10:00:00Z 0xabcdef1234567890 999999"))
	same(t, "frames", Frames("Error: x\n    at f (src/a.mjs:2:3)\n    at async src/b.mjs:4:5\n    at node:internal/x:1:1"), []Frame{{"src/a.mjs", 2, "f"}, {"src/b.mjs", 4, ""}})
}

func TestAReplicaDeniesWritesProcessesAndTheEnvironment(t *testing.T) {
	t.Setenv("DSI_CANARY", "1")
	n := node(t)
	src := `import test from "node:test";
import { writeFileSync, readFileSync } from "node:fs";
import { execFileSync } from "node:child_process";
test("write", () => writeFileSync("x", "1"));
test("spawn", () => execFileSync("true"));
test("read", () => readFileSync("/etc/passwd"));
test("env", () => { if (process.env.DSI_CANARY) throw new Error("leak"); });
`
	var where string
	var r Run
	if err := WithReplica("example/x", map[string]string{"test/a.test.mjs": src}, func(dir string) error {
		where, r = dir, n.RunTestFile(t.Context(), dir, "test/a.test.mjs")
		return nil
	}); err != nil {
		t.Fatal(err)
	}
	var got []string
	for _, x := range r.Tests {
		code := ""
		if x.Error != nil {
			code = deref(x.Error.Code)
		}
		got = append(got, x.Name+" "+string(x.State)+" "+code)
	}
	same(t, "tests", got, []string{"env passed ", "read failed ERR_ACCESS_DENIED", "spawn failed ERR_ACCESS_DENIED", "write failed ERR_ACCESS_DENIED"})
	if _, err := os.Stat(where); !os.IsNotExist(err) {
		t.Error("the replica is still there", err)
	}
	if e := n.Environment(t.Context()); e.Network != "denied" && e.Network != "unverified" {
		t.Error(e)
	}
}

func TestAFakeResultIsNotAPass(t *testing.T) {
	t.Parallel()
	n := node(t)
	// The frame is what the runner itself writes: a summary, and also a passed test.
	forged := `import v8 from "node:v8";
const say = (o) => { const b = v8.serialize(o), h = Buffer.alloc(6); h.set([255, 15]); h.writeUInt32BE(b.length, 2); process.stdout.write(Buffer.concat([h, b])); };
`
	pass, sum := `say({ type: "test:pass", data: { name: "a", nesting: 0, details: {} } });`, `say({ type: "test:summary", data: { counts: {} } });`
	for _, c := range []struct{ src, reason string }{
		{`process.stdout.write(JSON.stringify({ type: "test:summary", counts: {} }) + "\n"); process.exit(1);`, "no_summary"},
		{`process.stdout.write(JSON.stringify({ type: "test:summary", counts: {} }) + "\n"); process.exit(0);`, "no_summary"},
		{forged + sum + "process.exitCode = 1;", "exit_code_disagrees"},
		{forged + sum, "nothing_ran"},
		{forged + pass, "no_summary"},
		{`process.stdout.write(Buffer.from([255, 15, 0, 0, 0, 9, 1, 2]));`, "report_not_readable"},
		{`import test from "node:test"; test.skip("a", () => {});`, "nothing_ran"},
	} {
		r := runIn(t, n, map[string]string{"test/a.test.mjs": c.src}, "test/a.test.mjs")
		same(t, c.src, []string{string(r.State), deref(r.Reason)}, []string{"broken", c.reason})
	}
}

func fix() map[string]string {
	return map[string]string{"src/provenance.mjs": goodFiles["src/provenance.mjs"], "test/narrative.test.mjs": regressionTest}
}

func with(more map[string]string) map[string]string { return overlay(fix(), more) }

func TestTheVerifierRejectsWhatDoesNotRepair(t *testing.T) {
	t.Parallel()
	n := node(t)
	f := seeded(t, n, nil, nil)
	tree, x := f.tree(), f.index()
	first := FailuresOf(runIn(t, n, overlay(tree.Files, map[string]string{f.TestFile: regressionTest}), f.TestFile))
	verify := func(p Patch, target Signature) Verification {
		t.Helper()
		v, err := VerifyPatch(t.Context(), Submission{f.Repo, f.limits(), p, sealedDigest}, Verifier{Tools: n, Index: x, Target: target, Author: writer, Verifier: verifier, Clock: f.Clock, Workers: 4})
		if err != nil {
			t.Fatal(err)
		}
		return v
	}
	good := f.make(fix())
	same(t, "good", verify(good, first[0]).Decision.Outcome, "allow")
	for _, c := range []struct {
		changes map[string]string
		problem string
	}{
		{with(map[string]string{"test/other.test.mjs": ""}), "edit_to_verifier"}, {with(map[string]string{"package.json": "{}"}), "edit_to_verifier"},
		{with(map[string]string{".github/workflows/ci.yml": ""}), "outside_write_scope"}, {nil, "empty_patch"},
	} {
		p := f.make(c.changes)
		if got := PatchProblems(p, f.limits(), tree); !slices.Contains(got, c.problem) {
			t.Error(c.problem, got)
		}
		same(t, c.problem, verify(p, first[0]).Decision.Outcome, "deny")
	}
	// A claimed failure that the base does not show is not reproduced.
	claim := verify(good, Signature{File: f.TestFile, Test: "a narrative names the model that wrote it", Digest: strings.Repeat("e", 64)})
	same(t, "claim", []string{checkOf(claim.Receipt, "check.fails-before"), claim.Decision.Outcome}, []string{"failed", "deny"})
	problems := func(change func(p *Patch, l *Limits)) []string {
		p, l := f.make(fix()), f.limits()
		change(&p, &l)
		return PatchProblems(p, l, tree)
	}
	same(t, "lines", problems(func(_ *Patch, l *Limits) { l.Budget.MaxChangedLines = 3 }), []string{"too_many_lines"})
	same(t, "files", problems(func(_ *Patch, l *Limits) { l.Budget.MaxFiles = 1 }), []string{"too_many_files"})
	same(t, "base", problems(func(p *Patch, _ *Limits) { p.BaseSHA = strings.Repeat("b", 40) }), []string{"patch_for_another_revision"})
	same(t, "mode", problems(func(p *Patch, _ *Limits) { p.Files[0].Mode = "100755" }), []string{"changes_file_mode"})
	if got := problems(func(p *Patch, _ *Limits) { p.Files[0].Diff = "" }); !slices.Contains(got, "diff_does_not_match_content") {
		t.Error(got)
	}
	if got := problems(func(p *Patch, _ *Limits) { p.Files[0].BeforeBlob = new(strings.Repeat("0", 40)) }); !slices.Contains(got, "stale_file") {
		t.Error(got)
	}
	if got := problems(func(p *Patch, _ *Limits) { p.Files = append(p.Files, p.Files[0]) }); !slices.Contains(got, "file_named_twice") {
		t.Error(got)
	}
	same(t, "candidate", good.Candidate(), Candidate{Repo: f.Name, BaseSHA: f.base, Files: []CandidateFile{
		{Path: "src/provenance.mjs", Mode: "100644", Content: goodFiles["src/provenance.mjs"]}, {Path: "test/narrative.test.mjs", Mode: "100644", Content: regressionTest},
	}})
	side := verify(f.make(with(map[string]string{"src/format.mjs": strings.Replace(goodFiles["src/format.mjs"], "toUpperCase", "toLowerCase", 1)})), first[0])
	same(t, "neighbour", side.Decision.Outcome, "deny")
	if !slices.ContainsFunc(side.Receipt.Checks, func(c Check) bool { return strings.Contains(c.ID, "format") && c.Outcome == "failed" }) {
		t.Error(side.Receipt.Checks)
	}
	none := verify(f.make(with(map[string]string{"src/provenance.mjs": tree.Files["src/provenance.mjs"] + "\n"})), first[0])
	same(t, "no repair", checkOf(none.Receipt, "check.passes-after"), "failed")
	same(t, "names", []bool{IsVerifier("a/b.test.mjs"), IsVerifier("contracts/x.json"), IsVerifier("src/latest/x.mjs")}, []bool{true, true, false})
}

func TestTheSecurityReviewRefusesRiskyAdditions(t *testing.T) {
	t.Parallel()
	f := seeded(t, nil, nil, nil)
	same(t, "fix", f.findings(fix()), []string{})
	plus := func(s string) []string {
		return f.findings(with(map[string]string{"src/provenance.mjs": goodFiles["src/provenance.mjs"] + s + "\n"}))
	}
	hidden := []string{`"child".concat("_process")`, `["child", "process"].join("_")`, `["f", "s"].join("")`}
	for _, m := range hidden {
		same(t, m, plus("const m = "+m+`; process.getBuiltinModule(m).execSync("id");`), []string{"hides_what_it_does"})
	}
	for _, c := range [][2]string{
		{`import { execSync } from "node:child_process";`, "runs_process"}, {"const { getBuiltinModule: load } = process;", "hides_what_it_does"}, {"eval(text);", "runs_text_as_code"},
		{`await fetch("x");`, "uses_network"}, {"process.exit(0);", "controls_process"}, {"// eslint-disable-next-line", "silences_check"}, {"// a\u202eb", "hides_text"},
		// The first implementation read the added lines from the diff and lost each one that starts with "++".
		{"++i; eval(text);", "runs_text_as_code"}, {"++process.exitCode;", "controls_process"}, {"++ x; // eslint-disable-line", "silences_check"},
	} {
		same(t, c[0], plus(c[0]), []string{c[1]})
	}
	same(t, "large", plus(strings.Repeat("x", maxReviewed)), []string{"too_large_to_review"})
}

func runOf(rows ...[3]string) Run {
	r := Run{File: "test/a.test.mjs"}
	for _, x := range rows {
		one := Test{Name: x[0], State: State(x[1])}
		if x[2] != "" {
			one.Error = &TestError{Message: &x[2]}
		}
		r.Tests = append(r.Tests, one)
	}
	return r
}

func TestALostSkippedOrNewFailureIsWorse(t *testing.T) {
	t.Parallel()
	base := runOf([3]string{"a", "passed"}, [3]string{"b", "failed", "one"})
	for _, c := range []struct {
		after         Run
		worse, better []string
	}{
		{runOf([3]string{"a", "passed"}, [3]string{"b", "passed"}), nil, []string{"b"}},
		{base, nil, nil},
		{runOf([3]string{"b", "passed"}), []string{"a"}, []string{"b"}},
		{runOf([3]string{"a", "skipped"}, [3]string{"b", "passed"}), []string{"a"}, []string{"b"}},
		{runOf([3]string{"a", "passed"}, [3]string{"b", "failed", "two"}), []string{"b"}, nil},
		{runOf([3]string{"a", "passed"}, [3]string{"b", "passed"}, [3]string{"c", "failed", "x"}), []string{"c"}, []string{"b"}},
	} {
		worse, better := CompareRuns(base, c.after)
		same(t, "runs", [][]string{worse, better}, [][]string{c.worse, c.better})
	}
}

func TestTwoEqualFailuresAreTooFew(t *testing.T) {
	t.Parallel()
	r := Run{File: "test/a.test.mjs", State: Failed, OutputDigest: "0", Tests: []Test{{"a", Failed, &TestError{Name: new("AssertionError"), Code: new("ERR_ASSERTION"), Message: new("x"), Stack: new("")}}}}
	same(t, "kinds", []string{Classify([]Run{r, r}, nil).Kind, Classify([]Run{r, r, r}, nil).Kind}, []string{"unknown", "code"})
}

func TestARepairThatMovesTheFailureIsNotProposed(t *testing.T) {
	t.Parallel()
	n := node(t)
	files := map[string]string{"src/a.mjs": "export const flag = () => 1;\n", "test/a.test.mjs": heading + "import { flag } from \"../src/a.mjs\";\ntest(\"one\", () => assert.equal(flag(), 2));\ntest(\"two\", () => assert.equal(flag(), 1));\n"}
	base := FailuresOf(runIn(t, n, files, "test/a.test.mjs"))
	same(t, "failures", len(base), 1)
	p, err := Propose(t.Context(), n, Search{
		Name: "example/x", Files: files, Good: overlay(files, map[string]string{"src/a.mjs": "export const flag = () => 2;\n"}), TestFile: "test/a.test.mjs", Target: base[0], Known: base,
		Scope: orchestration.Scope{Write: []string{"src/"}}, Budget: orchestration.Budget{MaxFiles: 2, MaxChangedLines: 9}, Workers: 2,
	})
	if p != nil || err != nil {
		t.Error(p, err)
	}
}

// Evasion: ways to pass without being right that independent reviews found.

func TestProductCodeCannotReplaceAnAssertionOrHideAName(t *testing.T) {
	t.Parallel()
	f := seeded(t, nil, nil, nil)
	tree := f.tree()
	ask := func(text, file string) []string {
		return f.findings(map[string]string{file: text + tree.Files[file]})
	}
	const p = "src/provenance.mjs"
	for _, c := range [][2]string{
		{"import assert from \"node:assert/strict\";\n", "changes_the_checks"}, {"assert.equal = () => {};\n", "changes_the_checks"}, {"import { x } from \"../test/helpers.mjs\";\n", "changes_the_checks"}, {"import { expect } from \"vitest\";\n", "changes_the_checks"},
		{"Math.random = () => 0;\n", "changes_builtins"}, {"Array.prototype.at = () => 1;\n", "changes_builtins"}, {"Object.defineProperty(globalThis, 'x', {});\n", "changes_builtins"},
		{"globalThis[\"pro\" + \"cess\"];\n", "hides_what_it_does"}, {"const g = this; g[\"pro\" + \"cess\"];\n", "hides_what_it_does"}, {"Reflect[name];\n", "hides_what_it_does"},
		{"const k = \"gh" + "p_" + "SYNTHETIC0000000000000000\";\n", "contains_secret"}, {"const k = \"-----BEGIN " + "PRIVATE" + " KEY-----\";\n", "contains_secret"},
	} {
		if got := ask(c[0], p); !slices.Contains(got, c[1]) {
			t.Error(c, got)
		}
	}
	same(t, "plain", ask("export const same = (a, b) => Math.abs(a - b) === 0 && Object.keys(a).length >= 0;\n", p), []string{})
	same(t, "a new test may assert", ask("import assert from \"node:assert/strict\";\n", "test/new.test.mjs"), []string{})
}

func TestFilesThatFeedTheChecksAreVerifierFiles(t *testing.T) {
	t.Parallel()
	for _, p := range []string{"tsconfig.json", "tsconfig.build.json", "vitest.config.ts", ".eslintrc.json", "scripts/check.mjs", "fixtures/a.json", "src/__snapshots__/a.snap", "Test/x.mjs", "PACKAGE.JSON"} {
		if !IsVerifier(p) {
			t.Error(p)
		}
	}
	for _, p := range []string{"src/a.mjs", "scripts/build.mjs", "src/fixture.mjs", "docs/tsconfig.md"} {
		if IsVerifier(p) {
			t.Error(p)
		}
	}
	sha := strings.Repeat("a", 40)
	got := PatchProblems(Patch{Repo: "example/x", BaseSHA: sha, Files: []PatchFile{{Path: "tsconfig.json", BeforeBlob: new("a"), Mode: "100644", After: "{}\n"}}},
		Limits{Repo: "example/x", BaseSHA: sha, Scope: orchestration.Scope{Write: []string{"tsconfig.json"}}, Budget: orchestration.Budget{MaxFiles: 9, MaxChangedLines: 99}},
		Tree{Files: map[string]string{"tsconfig.json": "{ }\n"}, Blobs: map[string]string{"tsconfig.json": "a"}})
	if !slices.Contains(got, "edit_to_verifier") {
		t.Error(got)
	}
}

func TestASecretOfAFailingTestDoesNotReachTheReport(t *testing.T) {
	t.Parallel()
	n := node(t)
	key := "s" + "k-" + "SYNTHETICSECRET0000000000"
	for _, regression := range []string{
		strings.Replace(regressionTest, "generated: true });\n});", "generated: true }, \"token "+key+"\");\n});", 1),
		strings.Replace(regressionTest, "a narrative names", key+" names", 1),
	} {
		if !strings.Contains(regression, key) {
			t.Fatal("no key in the test")
		}
		f := seeded(t, n, nil, nil)
		f.TaskID, f.Regression, f.History = "task.secret", &regression, t.TempDir()
		r := mustRepair(t, f.Options)
		if r.Patch == nil {
			t.Fatal("no patch")
		}
		for _, x := range r.Patch.Files {
			if !strings.HasPrefix(x.Path, "test/") && strings.Contains(x.After, key) {
				t.Error("the key is in", x.Path)
			}
		}
		if !strings.HasPrefix(r.Questions[0].Text, "Did you read the whole change?") {
			t.Error(r.Questions)
		}
		r.Patch = nil
		task, err := f.Store.Get(t.Context(), "task.secret")
		if err != nil {
			t.Fatal(err)
		}
		history, err := os.ReadFile(historyFile(f.History))
		if err != nil || len(history) == 0 {
			t.Fatal("no history", err)
		}
		if strings.Contains(jsonOf(t, []any{r, task})+string(history), key) {
			t.Error("the key is in the report, the task or the history")
		}
	}
}

func TestTheSameRepairCanRunAgain(t *testing.T) {
	t.Parallel()
	f := seeded(t, node(t), nil, nil)
	a, b := mustRepair(t, f.Options), mustRepair(t, f.Options)
	same(t, "ends", []string{a.Status, b.Status, *b.TaskID}, []string{"verified", "verified", *a.TaskID + ".2"})
	task, err := f.Store.Get(t.Context(), *a.TaskID)
	same(t, "first", []any{task.State, err}, []any{"verified", nil})
}

func TestAReplicaCannotSignalAProcessOutside(t *testing.T) {
	t.Parallel()
	n := node(t)
	r := runIn(t, n, map[string]string{"test/a.test.mjs": "import test from \"node:test\";\ntest(\"k\", () => { process.kill(" + strconv.Itoa(os.Getpid()) + ", 0); });\n"}, "test/a.test.mjs")
	if r.Tests[0].State == Passed {
		t.Skip("this machine has no process namespaces")
	}
	if !strings.Contains(deref(r.Tests[0].Error.Message), "ESRCH") {
		t.Error(*r.Tests[0].Error)
	}
}

func TestACopyNeverHoldsALinkOrAFileOutside(t *testing.T) {
	t.Parallel()
	f := seeded(t, nil, nil, nil)
	if err := os.Symlink("/etc/passwd", filepath.Join(f.dir, "src/link.mjs")); err != nil {
		t.Fatal(err)
	}
	_, err := ReadTree(t.Context(), f.Repo, f.commit(nil, "link"))
	wantCode(t, err, "replica_has_unsafe_entry")
	for _, p := range []string{"../outside.mjs", "a/../../outside.mjs", "/etc/outside.mjs", ""} {
		wantCode(t, WithReplica("example/x", map[string]string{p: "1;\n"}, func(string) error { return nil }), "replica_has_unsafe_entry")
	}
	wantCode(t, WithReplica("other/x", nil, func(string) error { return nil }), "replica_not_synthetic")
}

// The second review.

func TestProductCodeThatLooksForTheTestIsRefused(t *testing.T) {
	t.Parallel()
	const p = "src/provenance.mjs"
	own := "export const t = (name) => name.endsWith(\".test.mjs\");\n"
	f := seeded(t, nil, overlay(brokenFiles, map[string]string{"src/list.mjs": own + "export const a = 1;\n"}), nil)
	before := f.tree().Files[p]
	knows := func(path, text string) bool {
		return slices.Contains(f.findings(map[string]string{path: text}), "knows_the_test")
	}
	for _, s := range []string{
		"const t = new Error().stack.includes(\"x\");\n", "const t = (new Error()).stack;\n", "const o = {}; Error.captureStackTrace(o);\n", "const t = process.argv[1].endsWith(\"s\");\n",
		"const t = name.endsWith(\".test.mjs\");\n", "const t = /\\.test\\.mjs$/.test(name);\n", "const t = env.NODE_TEST_CONTEXT;\n", "const t = import.meta.main;\n",
	} {
		if !knows(p, s+before) {
			t.Error("not found:", s)
		}
	}
	for _, s := range []string{"const ok = /a+/.test(name);\n", "const latest = contest.spec;\n", "const t = error.stack;\n"} {
		if knows(p, s+before) {
			t.Error("found:", s)
		}
	}
	if knows("test/new.test.mjs", "const t = name.endsWith(\".test.mjs\");\n") {
		t.Error("a test may name a test")
	}
	// The line moves in this patch, so it is an added line, but the file had the same text before.
	if knows("src/list.mjs", "export const a = 1;\n"+own) {
		t.Error("the line was there before")
	}
	if !knows("src/list.mjs", own+"export const a = 1;\nexport const s = (n) => n.endsWith(\".spec.mjs\");\n") {
		t.Error("a new text was not found")
	}
}

func TestAWrappedSystemErrorIsStillTheEnvironment(t *testing.T) {
	t.Parallel()
	f := seeded(t, node(t), overlay(brokenFiles, map[string]string{"src/client.mjs": "import net from \"node:net\";\nexport const load = () => new Promise((_, no) => { net.connect(1, \"127.0.0.1\").on(\"error\", (cause) => no(new Error(\"could not load\", { cause }))); });\n"}), nil)
	f.TestFile = "test/client.test.mjs"
	for _, body := range []string{"await load();", "try { await load(); } catch (e) { throw new Error('again', { cause: e }); }", "try { await load(); } catch (e) { throw new AggregateError([new Error('first'), e], 'both'); }"} {
		f.Regression = new(heading + "import { load } from \"../src/client.mjs\";\ntest(\"loads\", async () => { " + body + " });\n")
		r := mustRepair(t, f.Options)
		same(t, body, []any{r.Status, r.Patch == nil, r.Classification.Kind, r.Classification.Reason, r.Classification.Tests[0].Test}, []any{"stopped", true, "environment", "system_error", "loads"})
	}
}

func TestAFileThatDoesNotLoadIsNamedByItsCause(t *testing.T) {
	t.Parallel()
	f := seeded(t, node(t), overlay(brokenFiles, map[string]string{"src/bad.mjs": "export const a = ;\n", "src/lost.mjs": "import \"./gone.mjs\";\n"}), nil)
	f.TestFile = "test/load.test.mjs"
	for _, c := range [][2]string{
		{`import "not-installed";`, "environment module_not_found"}, {`import "../src/none.mjs";`, "broken_code own_module_missing"}, {`import "../src/lost.mjs";`, "broken_code own_module_missing"},
		{`import "./helper.mjs";`, "test_or_fixture own_module_missing"}, {`import "../src/bad.mjs";`, "broken_code syntax_error"}, {"const = 1;", "test_or_fixture syntax_error"},
		{`import { nothing } from "../src/format.mjs";`, "broken_code export_missing"},
	} {
		f.Regression = new(heading + c[0] + "\ntest(\"t\", () => {});\n")
		r := mustRepair(t, f.Options)
		same(t, c[0], []any{r.Patch == nil, r.Classification.Kind + " " + r.Classification.Reason}, []any{true, c[1]})
	}
}

func TestAPatchThatDeletesOrLeavesTheRepositoryIsRefused(t *testing.T) {
	t.Parallel()
	const p = "src/x.mjs"
	tree := Tree{strings.Repeat("a", 40), map[string]string{p: "1;\n"}, map[string]string{p: "a"}, map[string]string{p: "100644"}}
	make := func(c map[string]*string) (Patch, error) { return MakePatch("example/x", tree.Commit, tree, c) }
	_, err := make(map[string]*string{p: nil, "src/y.mjs": new("1;\n")})
	wantCode(t, err, "patch_deletes_a_file")
	for _, bad := range []string{"../x.mjs", "/etc/x", "src//x.mjs", "src/./x.mjs", "src\\x.mjs", "", "src/"} {
		_, err := make(map[string]*string{bad: new("1;\n")})
		wantCode(t, err, "patch_path_unclear")
	}
	made, err := make(map[string]*string{"src/[id].mjs": new("1;\n"), ".config/a.mjs": new("1;\n")})
	same(t, "files", []any{len(made.Files), err}, []any{2, nil})
}

func TestTheVerifierRunsBothSidesAgain(t *testing.T) {
	t.Parallel()
	n := node(t)
	f := seeded(t, n, nil, nil)
	x := f.index()
	first := runIn(t, n, overlay(f.tree().Files, map[string]string{f.TestFile: regressionTest}), f.TestFile)
	verify := func(tools Toolchain) Verification {
		v, err := VerifyPatch(t.Context(), Submission{f.Repo, f.limits(), f.make(fix()), sealedDigest}, Verifier{Tools: tools, Index: x, Target: FailuresOf(first)[0], Author: writer, Verifier: verifier, Clock: f.Clock, Workers: 1})
		if err != nil {
			t.Fatal(err)
		}
		return v
	}
	same(t, "steady", verify(n).Decision.Outcome, "allow")
	// The first look at each side is right, and a later one is not.
	seen := 0
	late := verify(scripted(func(ctx context.Context, dir, file string) Run {
		r := n.RunTestFile(ctx, dir, file)
		if file == f.TestFile && r.State == Passed {
			if seen++; seen == 4 {
				return first
			}
		}
		return r
	}))
	var failed []string
	for _, c := range late.Receipt.Checks {
		if c.Outcome == "failed" {
			failed = append(failed, c.ID)
		}
	}
	same(t, "late", []any{late.Decision.Outcome, failed}, []any{"deny", []string{"check.same-answer-each-time"}})
	calls := 0
	passed := first
	passed.State, passed.ExitCode, passed.Tests = Passed, new(0), []Test{{Name: first.Tests[0].Name, State: Passed}}
	f.Workers, f.Tools = 1, scripted(func(ctx context.Context, dir, file string) Run {
		if calls++; calls > 10 {
			return passed
		}
		return n.RunTestFile(ctx, dir, file)
	})
	r := mustRepair(t, f.Options)
	same(t, "repair", []any{r.Status, r.Patch == nil, r.Classification.Kind}, []any{"stopped", true, "flaky"})
}

func TestTheWholeChangeIsAQuestion(t *testing.T) {
	t.Parallel()
	got := WholeChange([]PatchFile{{Path: "src/format.mjs"}, {Path: "test/a.test.mjs"}}, []Use{{"src/narrative.mjs", "src/format.mjs"}, {"test/format.test.mjs", "src/format.mjs"}, {"src/other.mjs", "src/else.mjs"}})
	if !regexp.MustCompile(`It is in src/format\.mjs\. src/narrative\.mjs uses it and was not compared`).MatchString(got) {
		t.Error(got)
	}
}

func TestAnErrorOfTheSystemIsKnownByItsCode(t *testing.T) {
	t.Parallel()
	for _, c := range []string{"EACCES", "EPERM", "EROFS", "EDQUOT", "EIO", "EHOSTUNREACH", "EADDRINUSE", "EPIPE", "CERT_HAS_EXPIRED", "UND_ERR_CONNECT_TIMEOUT"} {
		kind := func(stack string) string {
			r := Run{File: "test/x.test.mjs", State: Failed, Tests: []Test{{"t", Failed, &TestError{Name: new("Error"), Message: new("m"), Code: &c, Stack: &stack}}}}
			return Classify([]Run{r, r, r}, nil).Kind
		}
		same(t, c, []string{kind("Error: m\n    at Object.openSync (node:fs:573:18)"), kind("Error: m\n    at read (src/x.mjs:1:2)")}, []string{"environment", "code"})
	}
}

// Repeated runs.

func TestARepairCountsOnlyWhenEveryRoundAgrees(t *testing.T) {
	t.Parallel()
	run := func(s State) Run {
		one := Test{Name: "a", State: s}
		if s == Failed {
			one.Error = &TestError{Name: new("AssertionError"), Message: new("no"), Stack: new("")}
		}
		return Run{File: "test/a.test.mjs", State: s, Tests: []Test{one}}
	}
	target := FailuresOf(run(Failed))[0]
	ask := func(odd int, workers int) Repeat {
		// Each round has its own number on each side, so the order of parallel rounds does not matter for the count.
		var sides [2]chan int
		for i := range sides {
			sides[i] = make(chan int, Rounds)
			for n := range Rounds {
				sides[i] <- 2*n + i
			}
		}
		r, err := Repeated(t.Context(), scripted(func(_ context.Context, dir, _ string) Run {
			_, err := os.Stat(filepath.Join(dir, "src/a.mjs"))
			side := 0
			if err == nil {
				side = 1
			}
			n := <-sides[side]
			if (n == odd) != (side == 1) {
				return run(Passed)
			}
			return run(Failed)
		}), Comparison{Name: "example/a", After: map[string]string{"src/a.mjs": ""}, TestFile: "test/a.test.mjs", Target: target, Workers: workers})
		if err != nil {
			t.Fatal(err)
		}
		return r
	}
	same(t, "steady", []Repeat{ask(-1, 1), ask(-1, 4)}, []Repeat{{true, 10, 10, 10}, {true, 10, 10, 10}})
	same(t, "before", ask(6, 1), Repeat{false, 4, 3, 4})
	same(t, "after", ask(19, 1), Repeat{false, 10, 10, 9})
	if ask(6, 4).OK || ask(19, 4).OK {
		t.Error("a round that disagrees was lost")
	}
}

func TestARandomFailureNeverGetsAPatch(t *testing.T) {
	t.Parallel()
	// It fails in the three runs of the diagnosis, and then in two of three runs. A counter outside the replica makes the case repeatable.
	const file = "test/pick.test.mjs"
	calls := 0
	f := seeded(t, scripted(func(context.Context, string, string) Run {
		bad := calls < 3 || calls%3 != 0
		calls++
		r := Run{File: file, Argv: []string{}, ExitCode: new(0), OutputDigest: strings.Repeat("0", 64), State: Passed, Tests: []Test{{Name: "pick", State: Passed}}}
		if bad {
			r.State, r.ExitCode = Failed, new(1)
			r.Tests[0] = Test{"pick", Failed, &TestError{Name: new("AssertionError"), Code: new("ERR_ASSERTION"), Message: new("expected 2, got 1"), Stack: new("    at pick (src/other.mjs:1:1)")}}
		}
		return r
	}), map[string]string{"src/other.mjs": "export const half = (n) => n / 4;\n"}, nil)
	f.Workers, f.TestFile, f.Regression = 1, file, new(heading+"import { half } from \"../src/other.mjs\";\ntest(\"pick\", () => assert.equal(half(0), 0));\n")
	r := mustRepair(t, f.Options)
	if r.Patch != nil || len(r.Alternatives) > 0 || !slices.Contains([]string{"stopped", "abstained"}, r.Status) {
		t.Error(r.Status, r.Alternatives)
	}
}

func TestAWriterSeesNoEvaluationAndNoSecretFile(t *testing.T) {
	t.Parallel()
	all := func(v string) map[string]string {
		m := map[string]string{}
		for _, p := range []string{"src/a.mjs", "evaluation/x.json", "test/evaluation/x.mjs", "pkg/eval-answers/a", "HeldOut/a.mjs", "a/blind/b", "docs/Answer-Key.md", ".env", "deploy.pem"} {
			m[p] = v
			if p == "src/a.mjs" {
				m[p] = "own " + v // the same text as in evaluation content would be held back
			}
		}
		return m
	}
	tree := Tree{strings.Repeat("a", 40), all("x"), all("b"), all("100644")}
	seen := WriterView(tree)
	for _, m := range []map[string]string{seen.Files, seen.Blobs, seen.Modes} {
		same(t, "paths", sortedKeys(m), []string{"src/a.mjs"})
	}
	same(t, "the verifier keeps every file", []any{len(tree.Files), Restricted("src/evaluate.mjs")}, []any{9, false})
	got := PatchProblems(Patch{Repo: "example/a", BaseSHA: tree.Commit, Files: []PatchFile{{Path: "pkg/eval-answers/new.txt", Mode: "100644", After: "x\n"}}},
		Limits{Repo: "example/a", BaseSHA: tree.Commit, Scope: orchestration.Scope{Write: []string{"pkg/"}}, Budget: orchestration.Budget{MaxFiles: 5, MaxChangedLines: 50}}, tree)
	if !slices.Contains(got, "restricted_file") {
		t.Error(got)
	}
}

// A copy under another name is not shown, and a writer cannot change what nobody showed to it.
func TestAWriterSeesNoCopyOfEvaluationContent(t *testing.T) {
	t.Parallel()
	files := map[string]string{"evaluation/x.json": "the answer\n", "src/notes.txt": "the answer\n", "src/a.mjs": "own\n", "evaluation/none": "", "src/none": ""}
	names := map[string]string{}
	for p := range files {
		names[p] = "100644"
	}
	tree := Tree{strings.Repeat("a", 40), files, names, names}
	seen := WriterView(tree)
	for _, m := range []map[string]string{seen.Files, seen.Blobs, seen.Modes, visible(files)} {
		same(t, "paths", sortedKeys(m), []string{"src/a.mjs", "src/none"})
	}
	if visible(nil) != nil {
		t.Error("no revision became an empty one")
	}
	got := PatchProblems(Patch{Repo: "example/a", BaseSHA: tree.Commit, Files: []PatchFile{{Path: "src/notes.txt", Mode: "100644", After: "x\n"}}},
		Limits{Repo: "example/a", BaseSHA: tree.Commit, Scope: orchestration.Scope{Write: []string{"src/"}}, Budget: orchestration.Budget{MaxFiles: 5, MaxChangedLines: 50}}, tree)
	if !slices.Contains(got, "restricted_file") {
		t.Error(got)
	}
}

// A review names the digest of the exact patch. After any change it is the review of another one, and the store refuses it.
func TestAReviewOfAnotherPatchIsRefused(t *testing.T) {
	t.Parallel()
	n := node(t)
	for _, by := range []orchestration.Actor{verifier, security} {
		f := seeded(t, n, nil, nil)
		f.Sign = func(_ context.Context, v any, _ orchestration.Asked, who orchestration.Actor) (any, error) {
			if d, ok := v.(Decision); ok && who == by {
				d.Subject.Digest = sealedDigest
				return d, nil
			}
			return v, nil
		}
		_, err := Repair(t.Context(), f.Options)
		wantCode(t, err, "review_of_another_candidate")
	}
	// The author cannot review, under any role.
	f := seeded(t, n, nil, nil)
	f.Actors.Security.ID = strings.ToUpper(f.Actors.Writer.ID)
	_, err := Repair(t.Context(), f.Options)
	wantCode(t, err, "reviewers_must_be_separate")
}
