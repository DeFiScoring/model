package repair

import (
	"context"
	"fmt"
	"runtime"
	"slices"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/githubsnapshot"
	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/index"
	"github.com/DeFiScoring/model/native/go/internal/jsre"
	"github.com/DeFiScoring/model/native/go/internal/orchestration"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// repeats is how often a failing test runs before the first judgment.
const repeats = 3

var testFileName = jsre.Compile(`^(?:[\w.-]+\/)*tests?\/(?:[\w.-]+\/)*[\w.-]+\.test\.mjs$`, "")

// Failing describes a failing test at one commit of a synthetic repository.
type Failing struct {
	Repo       gitread.Repo
	Name       string  // repository, under example/
	Base       string  // revision with the failure
	Good       *string // an earlier revision without it, or nil
	TestFile   string
	Regression *string // the text of a new test file, or nil when the test is on the base
	CI         *CI     // evidence of a workflow run, or nil
	Workers    int     // test processes at the same time. 0 chooses
}

func (f Failing) workers() int {
	if f.Workers > 0 {
		return f.Workers
	}
	return min(4, runtime.GOMAXPROCS(0))
}

// Diagnosis is what repeated runs on the unchanged base say.
type Diagnosis struct {
	Tree           Tree
	Files          map[string]string // the tree with the regression test
	Runs           []Run
	Classification Classification
}

// Diagnose runs the test several times on the unchanged base and says what kind of failure it is.
func Diagnose(ctx context.Context, f Failing, tools Toolchain) (Diagnosis, error) {
	d := Diagnosis{}
	var err error
	if d.Tree, err = ReadTree(ctx, f.Repo, f.Base); err != nil {
		return d, err
	}
	if !testFileName.Test(f.TestFile) {
		return d, wire.Fail(wire.Usage, "bad_test_file")
	}
	d.Files = d.Tree.Files
	_, known := d.Tree.Files[f.TestFile]
	switch {
	case f.Regression != nil && known:
		return d, wire.Fail(wire.Refused, "edit_to_verifier", "the test exists on the base")
	case f.Regression == nil && !known:
		return d, wire.Fail(wire.Usage, "unknown_test_file")
	case f.Regression != nil:
		d.Files = overlay(d.Files, map[string]string{f.TestFile: *f.Regression})
	}
	stop := func(reason string) (Diagnosis, error) {
		d.Classification = Classification{Kind: "evidence", Reason: reason, Signatures: []Signature{}, Evidence: []RunEvidence{}}
		return d, nil
	}
	// Evidence for another commit, or from a run that did not finish, says nothing about this one. Do not run on a guess.
	if problem := CIProblem(f.CI, d.Tree.Commit); problem != "" {
		return stop(problem)
	}
	if f.Good != nil {
		ok, err := earlier(ctx, f.Repo, *f.Good, d.Tree.Commit)
		if err != nil {
			return d, err
		}
		if !ok {
			return stop("good_revision_is_not_an_ancestor")
		}
	}
	more := func(n int) (err error) {
		type answer struct {
			run Run
			err error
		}
		inOrder(ctx, n, f.workers(), func(ctx context.Context, _ int) (a answer) {
			a.err = WithReplica(f.Name, d.Files, func(dir string) error {
				a.run = tools.RunTestFile(ctx, dir, f.TestFile)
				return nil
			})
			return a
		}, func(_ int, a answer) bool {
			err = a.err
			d.Runs = append(d.Runs, a.run)
			return err == nil
		})
		if err == nil {
			err = cancelled(ctx)
		}
		return err
	}
	if err := more(repeats); err != nil {
		return d, err
	}
	d.Classification = Classify(d.Runs, f.CI)
	// A random failure often looks steady three times. A test that hangs is not asked again, because each run costs its full time limit.
	if d.Classification.Kind == "code" && !slices.ContainsFunc(d.Runs, func(r Run) bool { return r.State != Failed }) {
		if err := more(Rounds - repeats); err != nil {
			return d, err
		}
		d.Classification = Classify(d.Runs, f.CI)
	}
	return d, nil
}

// earlier is true when good is a strict ancestor of base. Only then can their difference hold the cause.
func earlier(ctx context.Context, repo gitread.Repo, good, base string) (bool, error) {
	g, err := repo.ResolveCommit(ctx, good)
	if err != nil || g == base {
		return false, err
	}
	return repo.IsAncestor(ctx, g, base)
}

// Actors are the four separate parts of a repair.
type Actors struct {
	Lead, Writer, Verifier, Security orchestration.Actor
}

// Compared is what a comparison of the old and the new behavior needs.
type Compared struct {
	Name  string
	Tree  Tree
	Patch Patch
	Tests []string // the failing test file first, then a few that the change can affect
}

// Doubt is a question for a reviewer. Path is nil when it is about the whole change.
type Doubt struct {
	Path *string `json:"path"`
	Text string  `json:"text"`
}

// Options of a repair.
type Options struct {
	Failing
	TestName  *string // nil takes the first failing test
	Workflow  string  // "" is .github/workflows/ci.yml
	Scope     orchestration.Scope
	Budget    orchestration.Budget
	Store     *orchestration.Store
	Authority bridge.Authority // nil refuses every repair
	Leases    bridge.Leases    // nil refuses every repair
	Actors    Actors
	History   string // directory of earlier failures, or ""
	Clock     func() int64
	Tools     Toolchain
	TaskID    string // "" chooses one from the commit and the failure
	// Sign returns the envelope that the store can authenticate. The host holds the keys. about is what the value has to be signed for:
	// orchestration.Host.Request makes the request of the authority from it. A receipt has no question of its own, so it can stay as it is.
	// Without it reviews are stored as given, and a store that checks signatures refuses them.
	Sign func(ctx context.Context, value any, about orchestration.Asked, by orchestration.Actor) (any, error)
	// Behavior runs the old and the new code side by side and returns questions about what changed. Without it the report says that nobody did.
	Behavior func(ctx context.Context, c Compared) ([]Doubt, error)
}

// Workflow names the file of the CI workflow at the base.
type Workflow struct {
	Path string `json:"path"`
	Blob string `json:"blob"`
}

// Classified is a Classification in a report.
type Classified struct {
	Kind     string        `json:"kind"`
	Reason   string        `json:"reason"`
	Evidence []RunEvidence `json:"evidence"`
	Tests    []ShortTest   `json:"tests"`
}

// ShortTest names a failing test.
type ShortTest struct {
	Test  string  `json:"test"`
	Error *string `json:"error"`
	Code  *string `json:"code"`
}

// Hypothesis is one of several competing explanations. The repair supports one or none of them. It proves none.
type Hypothesis struct {
	ID      string             `json:"id"`
	Claim   string             `json:"claim"`
	Basis   map[string]float64 `json:"basis"`
	Path    string             `json:"path,omitzero"`
	Line    int                `json:"line,omitzero"`
	EndLine int                `json:"end_line,omitzero"`
	Status  string             `json:"status"`
}

// Earlier is a similar failure from the history.
type Earlier struct {
	Similarity  float64  `json:"similarity"`
	Exact       bool     `json:"exact"`
	Outcome     string   `json:"outcome"`
	Files       []string `json:"files"`
	PatchDigest *string  `json:"patch_digest"`
	Method      *string  `json:"method"`
}

// OtherFailure is a failure that the repair does not aim at.
type OtherFailure struct {
	File   string `json:"file"`
	Test   string `json:"test"`
	Digest string `json:"digest"`
}

// Listed is an edit that passes, for a person to judge.
type Listed struct {
	Method string `json:"method"`
	Diff   string `json:"diff"`
}

// Report is a dsi.repair-report.v1. Status is stopped, abstained or the final state of the task.
type Report struct {
	Schema           string           `json:"schema"`
	Repo             string           `json:"repo"`
	BaseSHA          string           `json:"base_sha"`
	GoodSHA          *string          `json:"good_sha"`
	TestFile         string           `json:"test_file"`
	Workflow         *Workflow        `json:"workflow"`
	Classification   Classified       `json:"classification"`
	Failure          *Signature       `json:"failure"`
	OtherFailures    []OtherFailure   `json:"other_failures"`
	Suspects         []Suspect        `json:"suspects"`
	Hypotheses       []Hypothesis     `json:"hypotheses"`
	SimilarFailures  []Earlier        `json:"similar_failures"`
	Status           string           `json:"status"`
	TaskID           *string          `json:"task_id"`
	Patch            *Patch           `json:"patch"`
	PatchDigest      *string          `json:"patch_digest"`
	Method           *string          `json:"method"`
	Receipt          *Receipt         `json:"receipt"`
	SecurityFindings []string         `json:"security_findings"`
	Alternatives     []Listed         `json:"alternatives"`
	ResidualRisks    []string         `json:"residual_risks"`
	UnrunTests       []string         `json:"unrun_tests"`
	Repeated         *Repeat          `json:"repeated"`
	Questions        []Doubt          `json:"questions"`
	Cause            []index.Citation `json:"cause,omitempty"`
}

var exactKey = jsre.Compile(`digest$|_sha$|^id$|^path$|^file$`, "")

func cleanValue(v any) any {
	switch x := v.(type) {
	case string:
		return githubsnapshot.Sanitize(x, 4000).Text
	case []any:
		for i := range x {
			x[i] = cleanValue(x[i])
		}
	case map[string]any:
		for k := range x {
			if !exactKey.Test(k) {
				x[k] = cleanValue(x[k])
			}
		}
	}
	return v
}

// cleaned removes secrets from every text of a value. Text from a test or a log can hold one. Digests and paths stay as they are.
func cleaned[T any](v T) (out T, err error) {
	b, err := wire.Canonical(v)
	if err != nil {
		return out, wire.Fail(wire.Internal, "report_not_canonical")
	}
	x, err := wire.Parse(b)
	if err != nil {
		return out, wire.Fail(wire.Internal, "report_not_canonical")
	}
	if b, err = wire.Canonical(cleanValue(x)); err != nil {
		return out, wire.Fail(wire.Internal, "report_not_canonical")
	}
	return out, wire.Decode(b, &out)
}

// texts are the parts of a report that can hold text of a failing test.
type texts struct {
	Classification Classified     `json:"classification"`
	Failure        *Signature     `json:"failure"`
	Other          []OtherFailure `json:"other_failures"`
	Hypotheses     []Hypothesis   `json:"hypotheses"`
	Similar        []Earlier      `json:"similar_failures"`
	Suspects       []Suspect      `json:"suspects"`
	Alternatives   []Listed       `json:"alternatives"`
	Risks          []string       `json:"residual_risks"`
	Questions      []Doubt        `json:"questions"`
}

// Repair goes from a failing test to a sealed and reviewed candidate patch, or to an explained stop.
// The result is a proposal: nothing here writes to a repository, a branch or GitHub. The report shows no secret from a failing test.
func Repair(ctx context.Context, o Options) (Report, error) {
	r, err := try(ctx, o)
	if err != nil {
		return Report{}, err
	}
	t, err := cleaned(texts{r.Classification, r.Failure, r.OtherFailures, r.Hypotheses, r.SimilarFailures, r.Suspects, r.Alternatives, r.ResidualRisks, r.Questions})
	if err != nil {
		return Report{}, err
	}
	r.Classification, r.Failure, r.OtherFailures, r.Hypotheses, r.SimilarFailures, r.Suspects, r.Alternatives, r.ResidualRisks, r.Questions = t.Classification, t.Failure, t.Other, t.Hypotheses, t.Similar, t.Suspects, t.Alternatives, t.Risks, t.Questions
	return r, nil
}

func hypotheses(suspects []Suspect, hints []Hit) []Hypothesis {
	var out []Hypothesis
	for i, s := range suspects[:min(3, len(suspects))] {
		out = append(out, Hypothesis{ID: fmt.Sprintf("h%d", i+1), Claim: "The defect is in " + s.Path + "#" + s.Symbol + ".", Basis: s.Reasons, Path: s.Path, Line: s.Line, EndLine: s.EndLine, Status: "open"})
	}
	out = append(out, Hypothesis{ID: "test", Claim: "The expectation in the test is wrong.", Basis: map[string]float64{}, Status: "open"})
	if len(hints) > 0 {
		where := strings.Join(hints[0].Files, ", ")
		if where == "" {
			where = "an unknown file"
		}
		out = append(out, Hypothesis{ID: "history", Claim: "It repeats an earlier failure in " + where + ".", Basis: map[string]float64{"similarity": hints[0].Similarity}, Status: "open"})
	}
	return out
}

func try(ctx context.Context, o Options) (Report, error) {
	d, err := Diagnose(ctx, o.Failing, o.Tools)
	if err != nil {
		return Report{}, err
	}
	tree, known := d.Tree, d.Classification.Signatures
	r := Report{
		Schema: "dsi.repair-report.v1", Repo: o.Name, BaseSHA: tree.Commit, TestFile: o.TestFile, Classification: Classified{d.Classification.Kind, d.Classification.Reason, d.Classification.Evidence, []ShortTest{}},
		OtherFailures: []OtherFailure{}, Suspects: []Suspect{}, Hypotheses: []Hypothesis{}, SimilarFailures: []Earlier{}, Status: "stopped",
		SecurityFindings: []string{}, Alternatives: []Listed{}, ResidualRisks: []string{}, UnrunTests: []string{}, Questions: []Doubt{},
	}
	if o.Workflow == "" {
		o.Workflow = ".github/workflows/ci.yml"
	}
	if blob, ok := tree.Blobs[o.Workflow]; ok {
		r.Workflow = &Workflow{o.Workflow, blob}
	}
	for _, s := range known[:min(10, len(known))] {
		r.Classification.Tests = append(r.Classification.Tests, ShortTest{s.Test, s.Error, s.Code})
	}
	save := func(outcome string, more Record) error {
		if o.History == "" || len(known) == 0 {
			return nil
		}
		s := known[0]
		if r.Failure != nil {
			s = *r.Failure
		}
		var err error
		if more.Signature, err = cleaned(s); err != nil {
			return err
		}
		if more.Files == nil {
			more.Files = []string{}
		}
		more.Classification, more.Outcome, more.BaseSHA, more.At = d.Classification.Kind, outcome, tree.Commit, wire.FormatUTC(o.Clock())
		_, err = Remember(o.History, more)
		return err
	}
	if d.Classification.Kind != "code" {
		return r, save("stopped", Record{})
	}

	target := known[0]
	if o.TestName != nil {
		i := slices.IndexFunc(known, func(s Signature) bool { return s.Test == *o.TestName })
		if i < 0 {
			return r, wire.Fail(wire.Usage, "test_did_not_fail")
		}
		target = known[i]
	}
	built, err := index.Build(ctx, o.Repo, index.Options{Name: o.Name, Rev: tree.Commit, Workers: o.workers()})
	if err != nil {
		return r, err
	}
	var good Tree
	changed := map[string][]Hunk{}
	if o.Good != nil {
		if good, err = ReadTree(ctx, o.Repo, *o.Good); err != nil {
			return r, err
		}
		r.GoodSHA = &good.Commit
		for p, text := range tree.Files {
			if old, ok := good.Files[p]; ok && old != text {
				changed[p] = Hunks(text, old)
			}
		}
	}
	edges, err := EdgesWith(built, o.TestFile, d.Files[o.TestFile], target.Test)
	if err != nil {
		return r, err
	}
	q := Question{Repo: o.Repo, Index: built.Index, Edges: edges, Files: tree.Files, Failure: target, Changed: changed, Limit: 10}
	if i := slices.IndexFunc(d.Runs[0].Tests, func(t Test) bool { return t.Name == target.Test }); i >= 0 && d.Runs[0].Tests[i].Error != nil {
		q.Error = *d.Runs[0].Tests[i].Error
	}
	suspects, err := Localize(ctx, q)
	if err != nil {
		return r, err
	}
	var hints []Hit
	if o.History != "" {
		if hints, _, err = Similar(o.History, target); err != nil {
			return r, err
		}
	}
	r.Failure, r.Status, r.Suspects, r.Hypotheses = &target, "abstained", append(r.Suspects, suspects[:min(5, len(suspects))]...), hypotheses(suspects, hints)
	for _, s := range known {
		if s.Digest != target.Digest || s.Test != target.Test {
			r.OtherFailures = append(r.OtherFailures, OtherFailure{s.File, s.Test, s.Digest})
		}
	}
	for _, h := range hints {
		r.SimilarFailures = append(r.SimilarFailures, Earlier{h.Similarity, h.Exact, h.Outcome, h.Files, h.PatchDigest, h.Method})
	}

	id, err := o.propose(ctx, tree, target)
	if err != nil {
		return r, err
	}
	r.TaskID = &id
	work := &worker{o: o, d: d, good: good, target: target, suspects: suspects, index: built.Index, report: &r}
	done, err := orchestration.RunTask(ctx, orchestration.Run{
		Store: o.Store, Authority: o.Authority, Leases: o.Leases, ID: id, Actor: o.Actors.Writer, Worktree: "replica." + tree.Commit[:12], TTL: worktreeTTL, Clock: o.Clock,
		Steps: orchestration.Steps{
			Tools:    []orchestration.Tool{{ID: "generate", Run: work.generate}},
			Verify:   orchestration.Reviewer{ID: o.Actors.Verifier.ID, Review: work.verify},
			Security: orchestration.Reviewer{ID: o.Actors.Security.ID, Review: work.security},
		},
	})
	if isAbstention(err) {
		return r, work.explain(ctx, id, save)
	}
	if err != nil {
		return r, err
	}
	r.Status = done.Task.State
	return r, work.conclude(ctx, id, save)
}
