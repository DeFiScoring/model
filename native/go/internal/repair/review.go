package repair

import (
	"context"
	"fmt"
	"regexp"
	"slices"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/index"
	"github.com/DeFiScoring/model/native/go/internal/jsre"
	"github.com/DeFiScoring/model/native/go/internal/orchestration"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// The two reviews of a sealed patch. Each starts again from Git objects and trusts nothing that the author said.
// A review is a statement about exact bytes. Whether it counts is for the store and the authority to decide.

// Subject names what a decision or a receipt is about.
type Subject struct {
	Kind   string `json:"kind"`
	Digest string `json:"digest"`
}

// Decision is a dsi.decision.v1.
type Decision struct {
	Schema       string              `json:"schema"`
	ID           string              `json:"id"`
	Kind         string              `json:"kind"`
	Subject      Subject             `json:"subject"`
	Outcome      string              `json:"outcome"`
	Reason       string              `json:"reason"`
	DecidedBy    orchestration.Actor `json:"decided_by"`
	PolicyDigest *string             `json:"policy_digest"`
	EvidenceIDs  []string            `json:"evidence_ids"`
	DecidedAt    string              `json:"decided_at"`
	ExpiresAt    string              `json:"expires_at"`
}

// Check is one check of a receipt.
type Check struct {
	ID           string    `json:"id"`
	Argv         *[]string `json:"argv"`
	Required     bool      `json:"required"`
	Outcome      string    `json:"outcome"`
	ExitCode     *int      `json:"exit_code"`
	OutputDigest *string   `json:"output_digest"`
}

// Counts says how many checks ended in each way.
type Counts struct {
	Passed  int `json:"passed"`
	Failed  int `json:"failed"`
	Skipped int `json:"skipped"`
	NotRun  int `json:"not_run"`
}

// Receipt is a dsi.receipt.v1. It is evidence and never an approval.
type Receipt struct {
	Schema        string              `json:"schema"`
	ID            string              `json:"id"`
	TaskID        string              `json:"task_id"`
	Subject       Subject             `json:"subject"`
	Repo          string              `json:"repo"`
	BaseSHA       string              `json:"base_sha"`
	Author        orchestration.Actor `json:"author"`
	Verifier      orchestration.Actor `json:"verifier"`
	Independent   bool                `json:"independent"`
	Checks        []Check             `json:"checks"`
	Counts        Counts              `json:"counts"`
	Result        string              `json:"result"`
	InputDigests  []string            `json:"input_digests"`
	OutputDigests []string            `json:"output_digests"`
	Environment   Environment         `json:"environment"`
	Limitations   []string            `json:"limitations"`
	StartedAt     string              `json:"started_at"`
	FinishedAt    string              `json:"finished_at"`
}

var notSlug = regexp.MustCompile(`[^A-Za-z0-9]+`)

func slug(p string) string { return strings.Trim(notSlug.ReplaceAllString(p, "-"), "-") }

const day = 86_400_000

func decide(who orchestration.Actor, subject, outcome, reason string, now int64) (Decision, error) {
	d := Decision{
		Schema: "dsi.decision.v1", ID: "decision." + slug(who.Role) + "." + subject[:min(12, len(subject))], Kind: "review", Subject: Subject{"patch", subject}, Outcome: outcome, Reason: reason,
		DecidedBy: who, EvidenceIDs: []string{}, DecidedAt: wire.FormatUTC(now), ExpiresAt: wire.FormatUTC(now + day),
	}
	return d, wire.AssertContract("decision", d)
}

var testFileForm = jsre.Compile(`(?:^|\/)tests?\/.*\.test\.mjs$`, "")

// Selection lists the test files of a review besides the failing one.
type Selection struct {
	Affected []string `json:"affected"` // those that the change can affect
	Run      []string `json:"run"`
	Unrun    []string `json:"unrun"`
}

// maxTests bounds a review. Tests beyond it are listed as not run.
const maxTests = 40

// SelectTests chooses the test files to run: those that the change can affect, then neighbours.
func SelectTests(x *index.Index, tree Tree, patch Patch, testFile string) (Selection, error) {
	s := Selection{[]string{}, []string{}, []string{}}
	var known []string
	for _, f := range patch.Files {
		if _, ok := x.Files[f.Path]; ok {
			known = append(known, f.Path)
		}
	}
	if len(known) > 0 {
		r, err := index.Impact(x, known, index.DefaultImpact)
		if err != nil {
			return s, err
		}
		for _, t := range r.Tests {
			if t.Path != testFile {
				s.Affected = append(s.Affected, t.Path)
			}
		}
	}
	dir := testFile[:strings.LastIndexByte(testFile, '/')+1]
	var tests, near []string
	for _, p := range sortedKeys(tree.Files) {
		if p == testFile || !testFileForm.Test(p) {
			continue
		}
		tests = append(tests, p)
		if strings.HasPrefix(p, dir) {
			near = append(near, p)
		}
	}
	for _, p := range slices.Concat(s.Affected, near) {
		if len(s.Run) < maxTests && slices.Contains(tests, p) && !slices.Contains(s.Run, p) {
			s.Run = append(s.Run, p)
		}
	}
	for _, p := range tests {
		if !slices.Contains(s.Run, p) {
			s.Unrun = append(s.Unrun, p)
		}
	}
	return s, nil
}

// CompareRuns compares two runs of one test file by the names of the tests. A missing, skipped, newly failing or differently failing test is worse.
func CompareRuns(before, after Run) (worse, better []string) {
	group := func(r Run) (names []string, by map[string][]string) {
		by = map[string][]string{}
		for _, t := range r.Tests {
			if by[t.Name] == nil {
				names = append(names, t.Name)
			}
			s := string(t.State)
			if t.State == Failed {
				s = "failed " + SignatureOf(r.File, t).Digest
			}
			by[t.Name] = append(by[t.Name], s)
		}
		return names, by
	}
	oldNames, x := group(before)
	newNames, y := group(after)
	for _, name := range newNames {
		if x[name] == nil && slices.ContainsFunc(y[name], func(s string) bool { return s != "passed" }) {
			worse = append(worse, name)
		}
	}
	for _, name := range oldNames {
		old, now := x[name], y[name]
		if slices.Equal(old, now) {
			continue
		}
		good := len(now) == len(old)
		for i := range now {
			good = good && (now[i] == old[i] || now[i] == "passed" && strings.HasPrefix(old[i], "failed"))
		}
		if good {
			better = append(better, name)
		} else {
			worse = append(worse, name)
		}
	}
	return worse, better
}

// Submission is a sealed patch with what a reviewer needs to judge it.
type Submission struct {
	Repo   gitread.Repo
	Task   Limits
	Patch  Patch
	Sealed string // digest of the whole sealed candidate. The decision and the receipt name it
}

// Verification is the result of VerifyPatch.
type Verification struct {
	Decision Decision
	Receipt  Receipt
	Tests    Selection
	Problems []string
	Target   []Test // results of the failing test file after the patch, without their errors
}

// Verifier runs the checks of the first review.
type Verifier struct {
	Tools    Toolchain
	Index    *index.Index
	Target   Signature // the failure that the patch must remove
	Author   orchestration.Actor
	Verifier orchestration.Actor
	Clock    func() int64
	Workers  int
}

// VerifyPatch is the independent verification. The failure must exist on the base and be gone after the patch,
// and no other test may be lost, skipped or fail in a new way.
func VerifyPatch(ctx context.Context, s Submission, v Verifier) (Verification, error) {
	started := v.Clock()
	out := Verification{Tests: Selection{[]string{}, []string{}, []string{}}, Target: []Test{}}
	tree, err := ReadTree(ctx, s.Repo, s.Task.BaseSHA)
	if err != nil {
		return out, err
	}
	var checks []Check
	limitations := []string{}
	note := func(format string, a ...any) { limitations = append(limitations, fmt.Sprintf(format, a...)) }
	add := func(id, outcome string, digest *string) *Check {
		checks = append(checks, Check{ID: "check." + id, Required: true, Outcome: outcome, OutputDigest: digest})
		return &checks[len(checks)-1]
	}
	word := func(ok bool) string {
		if ok {
			return "passed"
		}
		return "failed"
	}
	out.Problems = PatchProblems(s.Patch, s.Task, tree)
	add("patch-limits", word(len(out.Problems) == 0), nil)
	if len(out.Problems) == 0 {
		file := v.Target.File
		if out.Tests, err = SelectTests(v.Index, tree, s.Patch, file); err != nil {
			return out, err
		}
		// A new test file runs on the base too: without the repair it must fail.
		news := map[string]string{}
		for _, f := range s.Patch.Files {
			if IsVerifier(f.Path) {
				news[f.Path] = f.After
			}
		}
		files := append([]string{file}, out.Tests.Run...)
		old, fresh := overlay(tree.Files, news), Patched(tree, s.Patch)
		before, after, err := sweep(ctx, v.Tools, s.Task.Repo, old, fresh, files, v.Workers)
		if err != nil {
			return out, err
		}
		failsBefore, fixed := has(FailuresOf(before[0]), v.Target.Digest), passes(after[0], v.Target.Test)
		// The base run exits with an error on purpose, so the check compares results and names no command.
		add("fails-before", word(failsBefore), &before[0].OutputDigest)
		end := word(fixed)
		if !fixed && after[0].State == Broken {
			end = "not_run"
		}
		add("passes-after", end, &after[0].OutputDigest)
		for _, t := range after[0].Tests {
			out.Target = append(out.Target, Test{Name: t.Name, State: t.State})
		}
		// Only worth the time when the single runs already look right.
		if failsBefore && fixed {
			again, err := Repeated(ctx, v.Tools, Comparison{Name: s.Task.Repo, Before: old, After: fresh, TestFile: file, Target: v.Target, Workers: v.Workers})
			if err != nil {
				return out, err
			}
			add("same-answer-each-time", word(again.OK), nil)
			if !again.OK {
				note("The test does not decide: of %d runs each, it failed %d times before the patch and passed %d times after it.", again.Rounds, again.BeforeFailed, again.AfterPassed)
			}
		}
		for i, f := range files {
			b, a := before[i], after[i]
			id := fmt.Sprintf("test-%d.%s", i, slug(f))
			if a.State == Broken {
				add(id, word(b.State == Broken), nil)
				if b.State == Broken {
					note("%s gives no result before and after the patch.", f)
				}
				continue
			}
			worse, better := CompareRuns(b, a)
			c := add(id, word(len(worse) == 0), &a.OutputDigest)
			if len(worse) > 0 || a.State == Passed {
				c.Argv, c.ExitCode = &a.Argv, a.ExitCode
			}
			if len(worse) > 0 {
				if a.ExitCode != nil && *a.ExitCode == 0 {
					c.ExitCode = nil
				}
				continue
			}
			better = slices.DeleteFunc(better, func(n string) bool { return f == file && n == v.Target.Test })
			if len(better) > 0 {
				note("%s: %d other failing tests pass after the patch.", f, len(better))
			}
			// A file that stays red exits with an error, so its check compares results and names no command.
			if a.State == Failed {
				note("%s fails in the same way before and after the patch.", f)
			}
		}
	}
	for _, p := range out.Tests.Unrun {
		note("Not run: %s", p)
	}
	env := v.Tools.Environment(ctx)
	if env.Network != "denied" {
		note("The network was not blocked during the tests.")
	}
	if err := cancelled(ctx); err != nil {
		return out, err
	}
	var n Counts
	for _, c := range checks {
		switch c.Outcome {
		case "passed":
			n.Passed++
		case "failed":
			n.Failed++
		default:
			n.NotRun++
		}
	}
	result, outcome, reason := "passed", "allow", "checks_passed"
	if n.Failed > 0 {
		result, outcome = "failed", "deny"
	} else if n.NotRun > 0 {
		result, outcome = "incomplete", "abstain"
	}
	if result != "passed" {
		if reason = "checks_not_passed"; len(out.Problems) > 0 {
			reason = out.Problems[0]
		}
	}
	digest, err := s.Patch.Digest()
	if err != nil {
		return out, wire.Fail(wire.Usage, "patch_not_canonical")
	}
	inputs := []string{digest, v.Target.Digest}
	slices.Sort(inputs)
	finished := v.Clock()
	out.Receipt = Receipt{
		Schema: "dsi.receipt.v1", ID: "receipt." + s.Sealed[:min(16, len(s.Sealed))], TaskID: s.Task.TaskID, Subject: Subject{"patch", s.Sealed}, Repo: s.Task.Repo, BaseSHA: s.Task.BaseSHA,
		Author: v.Author, Verifier: v.Verifier, Independent: !strings.EqualFold(v.Author.ID, v.Verifier.ID), Checks: checks, Counts: n, Result: result, InputDigests: inputs, OutputDigests: []string{}, Environment: env,
		Limitations: limitations[:min(64, len(limitations))], StartedAt: wire.FormatUTC(started), FinishedAt: wire.FormatUTC(finished),
	}
	if err := wire.AssertContract("receipt", out.Receipt); err != nil {
		return out, err
	}
	out.Decision, err = decide(v.Verifier, s.Sealed, outcome, reason, finished)
	return out, err
}

// sweep runs test files on both sides, each side in one copy.
func sweep(ctx context.Context, tools Toolchain, name string, old, fresh map[string]string, files []string, workers int) (before, after []Run, err error) {
	before, after = make([]Run, len(files)), make([]Run, len(files))
	err = WithReplica(name, old, func(was string) error {
		return WithReplica(name, fresh, func(is string) error {
			inOrder(ctx, 2*len(files), workers, func(ctx context.Context, i int) Run {
				return tools.RunTestFile(ctx, []string{was, is}[i%2], files[i/2])
			}, func(i int, r Run) bool {
				[][]Run{before, after}[i%2][i/2] = r
				return true
			})
			return cancelled(ctx)
		})
	})
	return before, after, err
}

type risk struct {
	reason string
	re     *jsre.RE
}

func risks(pairs ...string) []risk {
	out := make([]risk, 0, len(pairs)/2)
	for i := 0; i < len(pairs); i += 2 {
		out = append(out, risk{pairs[i], jsre.Compile(pairs[i+1], "")})
	}
	return out
}

const nodeNetwork = `\bnode:(?:net|http|https|tls|dgram|dns)\b|\bWebSocket\b`

var risky = risks(
	"runs_process", `\bchild_process\b|(?<![.\w$])exec(?:File|Sync|FileSync)?\s*\(|\bspawn(?:Sync)?\s*\(`,
	"runs_text_as_code", `\beval\s*\(|\bnew Function\b|\bnode:vm\b|\bimport\s*\(`,
	"uses_network", `(?<!\basync\s+)\bfetch\s*\(|`+nodeNetwork,
	"controls_process", `\bprocess\.(?:exit|exitCode|reallyExit|abort|kill|on|stdout|stderr|binding|dlopen)\b|\btest:(?:pass|summary)\b`,
	"reads_environment", `\bprocess\.env\b`,
	"touches_files", `\bnode:fs\b`,
	"contains_secret", `-----BEGIN [A-Z ]*PRIVATE KEY|\b(?:gh[opsur]_|github_pat_|sk-|AKIA)[A-Za-z0-9_-]{16,}`,
	"hides_text", `[\u200b-\u200f\u202a-\u202e\u2060-\u2069\ufeff]`,
	"silences_check", `eslint-disable|@ts-(?:ignore|nocheck)|\.(?:skip|only|todo)\s*\(|\b(?:skip|todo):\s*true`,
)

// Only for product code: a test may use an assertion library and replace a clock.
var productRisks = risks(
	"changes_the_checks", `["'](?:node:)?(?:assert(?:\/strict)?|test)["']|["'](?:vitest|jest|chai|expect|@jest\/\w+)["']|["'][^"'\n]*(?:\/|^)(?:tests?|__tests__)\/[^"'\n]*["']|\bassert(?:\.\w+)*\s*=(?![=>])`,
	"changes_builtins", `\b(?:Object|Array|String|Number|Boolean|Math|JSON|Promise|Date|Map|Set|RegExp|Error|Symbol|Function|Reflect|console|globalThis|global)(?:\.\w+)+\s*=(?![=>])|\bObject\s*\.\s*(?:assign|definePropert(?:y|ies)|setPrototypeOf)\s*\(\s*(?:globalThis|global|assert|Math|JSON|\w+\.prototype)\b`,
	"hides_what_it_does", `\b(?:globalThis|global|process|Reflect)\s*(?:\?\.)?\[|\[\s*(?:["'][^"'\n]*["']|`+"`[^`\\n]*`"+`)\s*\+|\.constructor\s*\.\s*constructor\b|\bcreateRequire\b|\bgetBuiltinModule\b|\b_?linkedBinding\b`,
)

var (
	// Ways to find out that a test is running. What the file already did before the patch may stay.
	knowsTheTest = jsre.Compile("[\"'`][^\"'`\\n]*\\.(?:test|spec)\\b[^\"'`\\n]*[\"'`]"+`|\\\.(?:test|spec)\b|\bprocess\s*\??\.\s*(?:argv0?|execArgv|title|mainModule)\b|\brequire\s*\.\s*main\b|\bimport\.meta\.main\b|\bNODE_(?:ENV|TEST_CONTEXT)\b|\b(?:capture|prepare)StackTrace\b|\bnew\s+\w*Error\s*\([^)]*\)\s*\)?\s*\??\.\s*stack\b`, "")
	fetches      = jsre.Compile(`\bfetch\s*\(`, "")
	otherNetwork = jsre.Compile(nodeNetwork, "")
	testNetwork  = jsre.Compile(`(?<![.\w$])fetch\s*\(|`+nodeNetwork, "")
	hostForm     = jsre.Compile("\\b(?:https?|wss?):\\/\\/[^\\s\"'`/?#]+", "i")
	childProcess = jsre.Compile(`\bchild_process\b`, "")
	execCall     = jsre.Compile(`\.exec\w*\s*\(`, "")
)

func hosts(text string) map[string]bool {
	out := map[string]bool{}
	for _, m := range hostForm.FindAll(text) {
		out[strings.ToLower(m.Text)] = true
	}
	return out
}

// quiet tells whether the network use of a file is one that it already had, to the same addresses.
// A test calls a Worker as worker.fetch(). Tests run without a network, so only the global fetch counts there.
func quiet(path, before, added string) bool {
	if IsVerifier(path) {
		return !testNetwork.Test(added)
	}
	if !fetches.Test(before) || otherNetwork.Test(added) {
		return false
	}
	known := hosts(before)
	for h := range hosts(added) {
		if !known[h] {
			return false
		}
	}
	return true
}

// addedLines returns the new lines of a file, each after a "+". They come from the texts and not from the diff:
// a new line that starts with "++" looks like the head of a diff and was once left out of the review.
func addedLines(before, after string) string {
	var out []string
	for _, h := range Hunks(before, after) {
		for _, l := range h.Lines {
			out = append(out, "+"+strings.TrimSuffix(l, "\n"))
		}
	}
	return strings.Join(out, "\n")
}

// maxReviewed bounds the text of a review. A pattern can take long on an endless line, and a small repair never comes near.
const maxReviewed = 1 << 20

// SecurityReview looks at the added lines. A match is a refusal, because a small repair should need none of these.
func SecurityReview(ctx context.Context, s Submission, reviewer orchestration.Actor, clock func() int64) (Decision, []string, error) {
	tree, err := ReadTree(ctx, s.Repo, s.Task.BaseSHA)
	if err != nil {
		return Decision{}, nil, err
	}
	found := map[string]bool{}
	for _, p := range PatchProblems(s.Patch, s.Task, tree) {
		found[p] = true
	}
	for _, f := range s.Patch.Files {
		for _, r := range fileRisks(f, tree.Files[f.Path]) {
			found[r] = true
		}
	}
	list := sortedKeys(found)
	outcome, reason := "allow", "no_risky_change"
	if len(list) > 0 {
		outcome, reason = "deny", list[0]
	}
	d, err := decide(reviewer, s.Sealed, outcome, reason, clock())
	return d, list, err
}

func fileRisks(f PatchFile, before string) []string {
	var out []string
	added := addedLines(before, f.After)
	if len(added) > maxReviewed {
		return []string{"too_large_to_review"}
	}
	for _, r := range risky {
		if r.re.Test(added) && (r.reason != "uses_network" || !quiet(f.Path, before, added)) {
			out = append(out, r.reason)
		}
	}
	if !IsVerifier(f.Path) {
		for _, r := range productRisks {
			if r.re.Test(added) {
				out = append(out, r.reason)
			}
		}
		if slices.ContainsFunc(knowsTheTest.FindAll(added), func(m jsre.Match) bool { return !strings.Contains(before, m.Text) }) {
			out = append(out, "knows_the_test")
		}
	}
	// regex.exec() is no process. In a file that can start one, any exec() may be.
	if childProcess.Test(f.After) && execCall.Test(added) {
		out = append(out, "runs_process")
	}
	return out
}
