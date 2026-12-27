package repair

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"encoding/base64"
	"errors"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/orchestration"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

func ciOf(sha string) *CI {
	return &CI{SHA: sha, Result: "failed", Checks: []CICheck{{ID: "check", State: "failed"}}}
}

func TestAFailingTestBecomesAVerifiedMinimalPatch(t *testing.T) {
	t.Parallel()
	f := seeded(t, node(t), nil, nil)
	head := f.git("rev-parse", "HEAD")
	f.CI = ciOf(f.base)
	r := mustRepair(t, f.Options)
	same(t, "end", []any{r.Classification.Kind, len(r.Classification.Evidence), r.Status, *r.Method}, []any{"code", 10, "verified", "revert_minimal_hunks"})
	same(t, "suspect", []string{r.Suspects[0].Path, r.Suspects[0].Symbol, r.Hypotheses[0].Status}, []string{"src/provenance.mjs", "describeSource", "supported"})
	if r.Workflow == nil || r.Workflow.Blob == "" {
		t.Error("no workflow")
	}
	// Only the defect is repaired. The comment that changed in the same commit stays.
	var files []any
	for _, x := range r.Patch.Files {
		files = append(files, x.Path, x.ChangedLines)
	}
	same(t, "files", files, []any{"src/provenance.mjs", 2, "test/narrative.test.mjs", strings.Count(regressionTest, "\n")})
	same(t, "after", r.Patch.Files[0].After, goodFiles["src/provenance.mjs"])
	digest, _ := r.Patch.Digest()
	same(t, "digest", *r.PatchDigest, digest)
	same(t, "cause", len(r.Cause), 1)
	// The unrelated red test stays red and is reported.
	if !slices.ContainsFunc(r.ResidualRisks, func(s string) bool { return strings.Contains(s, "test/other.test.mjs fails in the same way") }) {
		t.Error(r.ResidualRisks)
	}
	same(t, "receipt", wire.Problems("receipt", *r.Receipt), wire.Problems("receipt", *r.Receipt)[:0])
	same(t, "receipt", []any{r.Receipt.Result, r.Receipt.Independent, checkOf(*r.Receipt, "check.fails-before"), checkOf(*r.Receipt, "check.passes-after")}, []any{"passed", true, "passed", "passed"})
	task, err := f.Store.Get(t.Context(), *r.TaskID)
	same(t, "task", []any{task.State, err}, []any{"verified", nil})
	// Nothing was written to the repository, and Git accepts the diff.
	same(t, "repository", []string{f.git("rev-parse", "HEAD"), f.git("status", "--porcelain")}, []string{head, ""})
	var diff strings.Builder
	for _, x := range r.Patch.Files {
		diff.WriteString(x.Diff)
	}
	file := filepath.Join(t.TempDir(), "p.diff")
	if err := os.WriteFile(file, []byte(diff.String()), 0o600); err != nil {
		t.Fatal(err)
	}
	f.git("apply", "--check", file)
	// The authority was asked, and nobody compared the behavior, which the report says.
	if f.authority.asked.Load() == 0 || f.authority.token.Load() != 1 {
		t.Error("the authority was not asked")
	}
	same(t, "questions", r.Questions[1], Doubt{Text: notCompared})
}

func TestTwoRunsGiveTheSameReport(t *testing.T) {
	t.Parallel()
	f := seeded(t, node(t), nil, nil)
	a := mustRepair(t, f.Options)
	f.TaskID = "task.repair.second"
	b := mustRepair(t, f.Options)
	same(t, "report", jsonOf(t, []any{b.PatchDigest, b.Suspects, b.Classification}), jsonOf(t, []any{a.PatchDigest, a.Suspects, a.Classification}))
}

func TestWithoutAGoodCommitAnEditRuleRepairsIt(t *testing.T) {
	t.Parallel()
	f := seeded(t, node(t), nil, nil)
	f.Good = nil
	r := mustRepair(t, f.Options)
	same(t, "end", []string{r.Status, *r.Method, r.Patch.Files[0].After}, []string{"verified", "template_property_name", goodFiles["src/provenance.mjs"]})
}

func TestAFailureWithoutASmallRepairIsAnAbstention(t *testing.T) {
	t.Parallel()
	f := seeded(t, node(t), overlay(brokenFiles, map[string]string{"src/provenance.mjs": "export function describeSource() {\n  return {};\n}\n"}), nil)
	f.Good = nil
	r := mustRepair(t, f.Options)
	task, err := f.Store.Get(t.Context(), *r.TaskID)
	same(t, "end", []any{r.Status, r.Patch == nil, r.Classification.Kind, task.State, err, len(r.Suspects) > 0}, []any{"abstained", true, "code", "expired", nil, true})
}

func TestBadEvidenceStopsBeforeAnyRun(t *testing.T) {
	t.Parallel()
	f := seeded(t, scripted(func(context.Context, string, string) Run { t.Error("must not run"); return Run{} }), nil, nil)
	why := func(change func(o *Options)) string {
		o := f.Options
		change(&o)
		r := mustRepair(t, o)
		same(t, "end", []any{r.Status, r.Patch == nil, r.Classification.Kind}, []any{"stopped", true, "evidence"})
		return r.Classification.Reason
	}
	same(t, "revision", why(func(o *Options) { o.CI = ciOf(strings.Repeat("f", 40)) }), "wrong_revision")
	same(t, "canceled", why(func(o *Options) {
		o.CI = &CI{SHA: f.base, Result: "incomplete", Checks: []CICheck{{"check", "cancelled"}}}
	}), "canceled_workflow")
	same(t, "passed", why(func(o *Options) { o.CI = ciOf(f.base); o.CI.Result = "passed" }), "ci_did_not_fail")
	same(t, "history", why(func(o *Options) { o.Base, o.Good = f.good, &f.base }), "good_revision_is_not_an_ancestor")
	same(t, "same revision", why(func(o *Options) { o.Good = &f.base }), "good_revision_is_not_an_ancestor")
	list, err := f.Store.List(t.Context())
	same(t, "tasks", []any{len(list), err}, []any{0, nil})
}

func TestFlakyAndEnvironmentalFailuresGetNoPatch(t *testing.T) {
	t.Parallel()
	n := node(t)
	f := seeded(t, n, nil, map[string]string{
		"test/net.test.mjs":     "import test from \"node:test\";\nimport { readFileSync } from \"node:fs\";\ntest(\"reads outside\", () => readFileSync(\"/etc/hostname\"));\n",
		"test/missing.test.mjs": "import \"not-installed\";\n",
		"test/loop.test.mjs":    "for (;;);\n",
		"test/fixture.test.mjs": "import test from \"node:test\";\ntest(\"bad fixture\", () => { null.x; });\n",
	})
	calls := 0
	sometimes := scripted(func(ctx context.Context, dir, file string) Run {
		if calls++; calls == 2 {
			r := n.RunTestFile(ctx, dir, "test/format.test.mjs")
			r.File = file
			return r
		}
		return n.RunTestFile(ctx, dir, file)
	})
	mixed := ciOf(f.base)
	mixed.MixedOutcomes = []string{"check"}
	for _, c := range []struct {
		file         string
		change       func(o *Options)
		kind, reason string
	}{
		{"", func(o *Options) { o.Tools, o.Workers = sometimes, 1 }, "flaky", "results_differ_between_runs"},
		{"", func(o *Options) { o.CI = mixed }, "flaky", "ci_passed_and_failed_on_this_commit"},
		{"format", func(o *Options) { o.CI = ciOf(f.base) }, "environment", "not_reproduced"},
		{"format", nil, "none", "no_failure"},
		{"net", nil, "environment", "system_error"},
		{"missing", nil, "environment", "module_not_found"},
		{"fixture", nil, "test_or_fixture", "error_outside_product_code"},
		{"loop", func(o *Options) { o.Tools = n.WithTimeout(700 * time.Millisecond) }, "environment", "timeout"},
	} {
		o := f.Options
		if c.file != "" {
			o.TestFile, o.Regression = "test/"+c.file+".test.mjs", nil
		}
		if c.change != nil {
			c.change(&o)
		}
		r := mustRepair(t, o)
		same(t, c.file+" "+c.reason, []any{r.Status, r.Patch == nil, len(r.Classification.Evidence), r.Classification.Kind, r.Classification.Reason}, []any{"stopped", true, 3, c.kind, c.reason})
	}
	list, err := f.Store.List(t.Context())
	same(t, "tasks", []any{len(list), err}, []any{0, nil})
}

func TestTheCallerCannotReplaceATestOrRunRealCode(t *testing.T) {
	t.Parallel()
	f := seeded(t, node(t), nil, nil)
	for _, c := range []struct{ file, name, code string }{
		{"test/format.test.mjs", f.Name, "edit_to_verifier"}, {"../x.test.mjs", f.Name, "bad_test_file"}, {f.TestFile, "DeFiScoring/website", "replica_not_synthetic"},
	} {
		o := f.Options
		o.TestFile, o.Name = c.file, c.name
		_, err := Repair(t.Context(), o)
		wantCode(t, err, c.code)
	}
	f.Regression = nil
	_, err := Repair(t.Context(), f.Options)
	wantCode(t, err, "unknown_test_file")
}

func TestARepairOutsideTheScopeOrTheLimitIsNotProposed(t *testing.T) {
	t.Parallel()
	n := node(t)
	a := seeded(t, n, nil, nil)
	a.Scope.Write = []string{"src/format.mjs", "test/"}
	same(t, "scope", mustRepair(t, a.Options).Status, "abstained")
	b := seeded(t, n, nil, nil)
	b.Budget.MaxChangedLines = 1
	same(t, "lines", mustRepair(t, b.Options).Status, "abstained")
}

func TestHistoryFindsAnEarlierFailure(t *testing.T) {
	t.Parallel()
	f := seeded(t, node(t), nil, nil)
	f.History = t.TempDir()
	a := mustRepair(t, f.Options)
	rows, _, err := Recall(f.History)
	if err != nil || len(rows) != 1 {
		t.Fatal(rows, err)
	}
	same(t, "row", []any{rows[0].Outcome, rows[0].Files}, []any{"verified", []string{"src/provenance.mjs", "test/narrative.test.mjs"}})
	f.TaskID = "task.repair.again"
	b := mustRepair(t, f.Options)
	same(t, "similar", []any{b.SimilarFailures[0].Exact, *b.SimilarFailures[0].PatchDigest}, []any{true, *a.PatchDigest})
	evil := rows[0]
	evil.Files = []string{"evil"}
	bad, err := wire.Canonical(line{strings.Repeat("0", 64), evil})
	if err != nil {
		t.Fatal(err)
	}
	h, err := os.OpenFile(historyFile(f.History), os.O_APPEND|os.O_WRONLY, 0)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := h.WriteString(string(bad) + "\nnot json\n"); err != nil {
		t.Fatal(err)
	}
	if err := h.Close(); err != nil {
		t.Fatal(err)
	}
	hits, damaged, err := Similar(f.History, *a.Failure)
	same(t, "damaged", []any{damaged, err, slices.ContainsFunc(hits, func(h Hit) bool { return slices.Contains(h.Files, "evil") })}, []any{2, nil, false})
	revoked := rows[0]
	revoked.Outcome, revoked.PatchDigest = "revoked", a.PatchDigest
	if _, err := Remember(f.History, revoked); err != nil {
		t.Fatal(err)
	}
	hits, _, err = Similar(f.History, *a.Failure)
	same(t, "revoked", []any{len(hits), err}, []any{0, nil})
}

func TestTheCommandPrintsAReportAndReturnsItsExitCode(t *testing.T) {
	t.Parallel()
	node(t)
	f := seeded(t, nil, nil, nil)
	home := filepath.Join(t.TempDir(), "home")
	if err := os.Mkdir(home, 0o700); err != nil {
		t.Fatal(err)
	}
	file := filepath.Join(t.TempDir(), "narrative.test.txt")
	if err := os.WriteFile(file, []byte(regressionTest), 0o600); err != nil {
		t.Fatal(err)
	}
	env := func(k string) string { return map[string]string{"DSI_HOME": home, "PATH": os.Getenv("PATH")}[k] }
	live := &granting{clock: func() int64 { return time.Now().UnixMilli() }}
	call := func(c wire.Command, args ...string) (int, map[string]any, error) {
		var out bytes.Buffer
		code, err := c.Run(t.Context(), append([]string{"--repo", f.dir, "--name", f.Name, "--base", f.base}, args...), wire.IO{Out: &out, Err: &out, Env: env})
		if err != nil {
			return wire.ExitCode(err), nil, err
		}
		v, err := wire.Parse(out.Bytes())
		if err != nil {
			t.Fatal(err)
		}
		return code, v.(map[string]any), nil
	}
	whole := []string{"--good", f.good, "--test", f.TestFile, "--regression", file, "--write", "src/", "--write", "test/"}
	code, r, err := call(NewCommand(live, live), whole...)
	if err != nil {
		t.Fatal(err)
	}
	same(t, "verified", []any{code, r["status"]}, []any{0, "verified"})
	code, r, err = call(Command, "--test", "test/format.test.mjs", "--write", "src/")
	if err != nil {
		t.Fatal(err)
	}
	same(t, "none", []any{code, r["classification"].(map[string]any)["kind"]}, []any{5, "none"})
	code, _, err = call(Command, "--test", "test/format.test.mjs")
	same(t, "option", []any{code, wire.CodeOf(err)}, []any{2, "option_required"})
	// Nobody configured an authority: no patch, and the exit code of a refusal.
	code, _, err = call(Command, whole...)
	same(t, "authority", []any{code, wire.CodeOf(err)}, []any{3, "halted"})
}

const clampCode = "export function clamp(x, lo, hi) {\n  if (x < lo) return lo;\n  if (x > hi) return hi;\n  return x;\n}\n"

func clampTest(rows ...[3]string) string {
	s := heading + "import { clamp } from \"../src/clamp.mjs\";\n"
	for _, r := range rows {
		s += `test("` + r[0] + `", () => assert.equal(clamp(` + r[1] + `, 0, 1), ` + r[2] + "));\n"
	}
	return s
}

func clampFixture(t *testing.T, rows ...[3]string) *fixture {
	f := seeded(t, node(t), map[string]string{"src/clamp.mjs": strings.Replace(clampCode, "x > hi", "x < hi", 1)}, map[string]string{"src/clamp.mjs": clampCode, "test/clamp.test.mjs": clampTest(rows...)})
	f.Regression, f.TestFile = nil, "test/clamp.test.mjs"
	return f
}

func TestOperatorEditsAreListedAndNeverChosen(t *testing.T) {
	t.Parallel()
	f := clampFixture(t, [3]string{"zero", "0", "0"})
	f.Good = nil
	r := mustRepair(t, f.Options)
	same(t, "end", []any{r.Status, r.Patch == nil, len(r.Alternatives) > 1}, []any{"abstained", true, true})
	for _, l := range []string{"+  if (x <= lo) return lo;", "+  if (x > hi) return hi;"} {
		if !slices.ContainsFunc(r.Alternatives, func(a Listed) bool { return strings.Contains(a.Diff, l) }) {
			t.Error("not listed:", l)
		}
	}
}

func TestARepairSaysWhichOtherTestsTurnGreen(t *testing.T) {
	t.Parallel()
	f := clampFixture(t, [3]string{"low", "0.5", "0.5"}, [3]string{"high", "3", "1"})
	r := mustRepair(t, f.Options)
	same(t, "end", []any{r.Status, r.Patch.Files[0].After, len(r.OtherFailures)}, []any{"verified", clampCode, 1})
	if !slices.ContainsFunc(r.ResidualRisks, func(s string) bool { return strings.Contains(s, "1 other failing tests pass") }) {
		t.Error(r.ResidualRisks)
	}
}

type envelope struct {
	Value     any    `json:"value"`
	Signature string `json:"signature"`
}

func TestReviewsAreSignedByAPort(t *testing.T) {
	t.Parallel()
	n := node(t)
	keys := map[string]ed25519.PrivateKey{verifier.ID: ed25519.NewKeyFromSeed(bytes.Repeat([]byte{1}, 32)), security.ID: ed25519.NewKeyFromSeed(bytes.Repeat([]byte{2}, 32))}
	bad := errors.New("bad_signature")
	authenticate := func(_ context.Context, e any, _ orchestration.Asked) (orchestration.Checked, error) {
		sent, err := wire.Canonical(e)
		if err != nil {
			return orchestration.Checked{}, bad
		}
		if e, err = wire.Parse(sent); err != nil {
			return orchestration.Checked{}, bad
		}
		m, _ := e.(map[string]any)
		value, _ := m["value"].(map[string]any)
		by, _ := value["decided_by"].(map[string]any)
		if value["schema"] == "dsi.receipt.v1" {
			by, _ = value["verifier"].(map[string]any)
		}
		id, _ := by["id"].(string)
		text, _ := m["signature"].(string)
		signature, _ := base64.StdEncoding.DecodeString(text)
		b, err := wire.Canonical(value)
		if err != nil || keys[id] == nil || !ed25519.Verify(keys[id].Public().(ed25519.PublicKey), b, signature) {
			return orchestration.Checked{}, bad
		}
		return orchestration.Checked{Value: value}, nil
	}
	var asked []string
	signed := func(own func(orchestration.Actor) string) func(context.Context, any, orchestration.Asked, orchestration.Actor) (any, error) {
		return func(_ context.Context, v any, about orchestration.Asked, by orchestration.Actor) (any, error) {
			asked = append(asked, about.Purpose+" "+by.Role)
			b, err := wire.Canonical(v)
			if err != nil {
				return nil, err
			}
			return envelope{v, base64.StdEncoding.EncodeToString(ed25519.Sign(keys[own(by)], b))}, nil
		}
	}
	one := seeded(t, n, nil, nil)
	one.Store = openStore(t, orchestration.Options{Authenticate: authenticate})
	one.Sign = signed(func(a orchestration.Actor) string { return a.ID })
	r := mustRepair(t, one.Options)
	same(t, "signed", []any{r.Status, asked}, []any{"verified", []string{"receipt test-simulation-engineer", "review test-simulation-engineer", "review security-reviewer"}})
	reviews, err := one.Store.Reviews(t.Context(), *r.TaskID)
	if err != nil || len(reviews) != 2 || !reviews[0].Authenticated || !reviews[1].Authenticated {
		t.Error("not authenticated", reviews, err)
	}
	if p := wire.Problems("receipt", *r.Receipt); len(p) > 0 {
		t.Error("the report keeps the plain receipt", p)
	}
	for _, sign := range []func(context.Context, any, orchestration.Asked, orchestration.Actor) (any, error){nil, signed(func(orchestration.Actor) string { return security.ID })} {
		f := seeded(t, n, nil, nil)
		f.Store = openStore(t, orchestration.Options{Authenticate: authenticate})
		f.Sign = sign
		if r, err := Repair(t.Context(), f.Options); err == nil {
			t.Error("a store that checks signatures took an unsigned review", r.Status)
		}
	}
}

// Without an authority, with one that stopped all work and with one that does not answer, no patch is sealed.
func TestNoAuthorityNoPatch(t *testing.T) {
	t.Parallel()
	f := seeded(t, node(t), nil, nil)
	f.Authority, f.Leases = nil, nil
	r, err := Repair(t.Context(), f.Options)
	wantCode(t, err, "halted")
	if r.Patch != nil {
		t.Error("a patch without an authority")
	}
	f.Authority = f.authority
	_, err = Repair(t.Context(), f.Options) // grants, but no write lease
	if err == nil || wire.ExitCode(err) != 3 && wire.ExitCode(err) != 6 {
		t.Error("sealed without a write lease:", err)
	}
	list, err := f.Store.List(t.Context())
	if err != nil {
		t.Fatal(err)
	}
	for _, x := range list {
		if c, err := f.Store.Candidate(t.Context(), x.ID); c != nil || err != nil {
			t.Error("a sealed candidate", x.ID, err)
		}
	}
}

func TestACancelledRepairEndsSoonAndLeavesNothing(t *testing.T) {
	t.Parallel()
	n := node(t)
	f := seeded(t, n, nil, map[string]string{"test/loop.test.mjs": "for (;;);\n"})
	f.Regression, f.TestFile = nil, "test/loop.test.mjs"
	ctx, cancel := context.WithTimeout(t.Context(), 300*time.Millisecond)
	defer cancel()
	from := time.Now()
	_, err := Repair(ctx, f.Options)
	wantCode(t, err, "cancelled")
	if d := time.Since(from); d > 5*time.Second {
		t.Error("took", d)
	}
}

// What the app of the first implementation asked by running both versions comes from a port. Its text is cleaned as every other one.
func TestQuestionsOfTheBehaviorPort(t *testing.T) {
	t.Parallel()
	f := seeded(t, node(t), nil, nil)
	name := "AK" + "IA" + "SYNTHETIC0000000"
	var asked Compared
	f.Behavior = func(_ context.Context, c Compared) ([]Doubt, error) {
		asked = c
		return []Doubt{{new("src/provenance.mjs"), "`" + name + "` uses what changed and no test that ran calls it."}}, nil
	}
	r := mustRepair(t, f.Options)
	same(t, "asked", []any{asked.Tests, asked.Patch.Files[0].Path}, []any{[]string{f.TestFile}, "src/provenance.mjs"})
	if len(r.Questions) != 2 || !strings.Contains(r.Questions[1].Text, "no test that ran calls it") || strings.Contains(jsonOf(t, r.Questions), name) {
		t.Error(r.Questions)
	}
	if !strings.HasPrefix(r.Questions[0].Text, "Did you read the whole change? It is in src/provenance.mjs. src/narrative.mjs uses it") {
		t.Error(r.Questions[0].Text)
	}
}
