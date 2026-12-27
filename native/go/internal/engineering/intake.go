package engineering

import (
	"context"
	"errors"
	"slices"

	json "encoding/json/v2"

	"github.com/DeFiScoring/model/native/go/internal/githubsnapshot"
	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/index"
	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/planning"
	"github.com/DeFiScoring/model/native/go/internal/repair"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// This file goes from an issue snapshot to a dossier: which revision, which code, who owns it, who else works on it, what to do, and
// whether the failure really happens. The dossier is ready, or stopped with every reason. It starts nothing.

// DossierSchema names the dossier.
const DossierSchema = "dsi.engineering-dossier.v1"

// The two states of a dossier.
const (
	Ready   = "ready"
	Stopped = "stopped"
)

// Reason is why a dossier is stopped. Detail names the path, issue or pull request that it is about.
type Reason struct {
	Code   string
	Detail map[string]any
}

// MarshalJSON writes the code and the detail as one flat object.
func (r Reason) MarshalJSON() ([]byte, error) {
	o := object{"reason": r.Code}
	for k, v := range r.Detail {
		o[k] = v
	}
	return wire.Canonical(o)
}

// UnmarshalJSON reads what MarshalJSON wrote.
func (r *Reason) UnmarshalJSON(b []byte) error {
	var o object
	if err := json.Unmarshal(b, &o); err != nil {
		return err
	}
	r.Code, _ = o["reason"].(string)
	delete(o, "reason")
	r.Detail = o
	return nil
}

// DossierIssue is the issue of a dossier.
type DossierIssue struct {
	Number    int    `json:"number"`
	Title     string `json:"title"`
	DependsOn []int  `json:"depends_on"`
}

// DossierFile tells whether a target exists.
type DossierFile struct {
	Path   string `json:"path"`
	Exists bool   `json:"exists"`
}

// DossierCode is what the code index knows about the targets.
type DossierCode struct {
	IndexDigest string             `json:"index_digest"`
	Files       []DossierFile      `json:"files"`
	DependsOnIt []planning.Reached `json:"depends_on_it"`
	Tests       []planning.Reached `json:"tests"`
	Uses        []string           `json:"uses"`
}

// DossierRelated lists issues that a person should read first.
type DossierRelated struct {
	Candidates []planning.Candidate `json:"candidates"`
	Gaps       []string             `json:"gaps"`
}

// DossierSpec is the specification of the planner.
type DossierSpec struct {
	Digest string `json:"digest"`
	Spec   any    `json:"spec"`
}

// DossierCI is the analysis of the failed check.
type DossierCI struct {
	Kind           string   `json:"kind"`
	AnalysisDigest string   `json:"analysis_digest"`
	Gate           []string `json:"gate"`
}

// BrokenReference is a reference of a document to a file that does not exist.
type BrokenReference struct {
	Path string `json:"path"`
	Reference
}

// Reproduction tells whether the problem really happens at the base commit. Kind is test or document.
type Reproduction struct {
	Stop *string `json:"stop"`
	Kind string  `json:"kind"`

	References *[]BrokenReference `json:"references,omitzero"` // only for a document

	TestFile       string               `json:"test_file,omitzero"`
	Classification string               `json:"classification,omitzero"`
	Reason         string               `json:"reason,omitzero"`
	Evidence       []repair.RunEvidence `json:"evidence,omitzero"`
	Missing        []string             `json:"missing,omitzero"`
	Target         *repair.Signature    `json:"target,omitzero"`
	Known          []repair.Signature   `json:"known,omitzero"`
	Suspects       []repair.Suspect     `json:"suspects,omitzero"`
	FailingCases   []string             `json:"failing_cases,omitzero"`
}

// Dossier is everything that is known about a piece of work before somebody writes. The same input gives the same bytes.
type Dossier struct {
	Schema         string               `json:"schema"`
	Status         string               `json:"status"`
	Reasons        []Reason             `json:"reasons"`
	Repo           string               `json:"repo"`
	BaseSHA        string               `json:"base_sha"`
	Request        Request              `json:"request"`
	SnapshotDigest string               `json:"snapshot_digest"`
	ObservedAt     string               `json:"observed_at"`
	Issue          *DossierIssue        `json:"issue"`
	Code           DossierCode          `json:"code"`
	Related        *DossierRelated      `json:"related"`
	Specification  *DossierSpec         `json:"specification"`
	CI             *DossierCI           `json:"ci"`
	Reproduction   *Reproduction        `json:"reproduction"`
	Experience     *planning.Experience `json:"experience"`
	Evidence       *Evidence            `json:"evidence"`
	Person         []string             `json:"person"`
}

// Work is the input of a dossier.
type Work struct {
	Request   Request
	Backlog   planning.Input // raw records of issues and pull requests
	Ownership *planning.Ownership
	Clone     string
	Name      string // owner/repository
	Head      string // the current head of the base branch
	Runtime   Runtime

	Index    *index.Built    // for the base commit, or nil
	Memory   planning.Memory // entries for a person, or nil. They change no decision
	Evidence *Evidence       // from Sources.Collect for the base commit and the time of the snapshot, or nil. It decides nothing
	Workers  int             // test processes at the same time. 0 chooses
}

// Prepared is a dossier with its digest.
type Prepared struct {
	Dossier *Dossier
	Digest  string
}

func reasonFor(kind string) string {
	if kind == "none" {
		return "not_reproduced"
	}
	return "failure_is_" + kind
}

// overlaps are open work that this request would repeat or collide with. A likeness is a reason to ask a person, never a verdict.
func (w *Work) overlaps(s *planning.Snapshot, findings []planning.Finding, stop func(string, object)) {
	r := w.Request
	for _, path := range r.Write {
		if owner := w.Ownership.OwnerOf(path); owner != r.Issue {
			var who any
			if owner != 0 {
				who = owner
			}
			stop("path_owned_by_another_issue", object{"path": path, "owner": who})
		}
	}
	for _, p := range s.Pulls {
		about := object{"pull": p.Number}
		switch {
		case p.State != "open":
		case slices.Contains(p.Links.Closes, r.Issue) || slices.Contains(p.Links.Refs, r.Issue):
			stop("open_pull_request_for_this_issue", about)
		case slices.ContainsFunc(p.Paths, func(x planning.PullPath) bool {
			return slices.ContainsFunc(r.Write, func(s string) bool { return covers(s, x.Path) || x.Path+"/" == s })
		}):
			stop("open_pull_request_changes_these_files", about)
		case !p.PathsComplete:
			stop("files_of_an_open_pull_request_unknown", about)
		}
	}
	for _, f := range findings {
		if f.Kind != "duplicate_issue" {
			continue
		}
		var others []int
		for _, x := range f.Subjects {
			if x.Type == "issue" {
				others = append(others, x.Number)
			}
		}
		if slices.Contains(others, r.Issue) {
			for _, n := range others {
				if n != r.Issue && !slices.Contains(r.ReadIssues, n) {
					stop("possible_duplicate", object{"issue": n, "status": f.Status})
				}
			}
		}
	}
}

var harmless = []string{"ansi", "hidden_characters", "control_characters", "html_comment", "email", "home_path"}

func hasSecret(text string) bool {
	return secretKind(text) != "" || slices.ContainsFunc(githubsnapshot.Sanitize(text, 4000).Redactions, func(r string) bool { return !slices.Contains(harmless, r) })
}

// withoutSecret cleans a message, which comes from a program. The digest still names the exact failure.
func withoutSecret(s repair.Signature) repair.Signature {
	if hasSecret(s.Message) {
		s.Message = githubsnapshot.Sanitize(s.Message, 4000).Text
	}
	return s
}

// reproduce tells whether it really fails here. Tests run in the replica. Documents are only read.
func (w *Work) reproduce(ctx context.Context, f *Family, tree repair.Tree, built *index.Built) (*Reproduction, error) {
	r, repo := w.Request, gitread.Repo{Dir: w.Clone}
	stopped := func(out *Reproduction, reason string) (*Reproduction, error) { out.Stop = &reason; return out, nil }
	if len(f.Cases) == 0 {
		broken := []BrokenReference{}
		for _, p := range r.files() {
			for _, x := range ReferenceProblems(tree.Files, p) {
				broken = append(broken, BrokenReference{p, x})
			}
		}
		out := &Reproduction{Kind: "document", References: &broken}
		if len(broken) == 0 {
			return stopped(out, "not_reproduced")
		}
		return out, nil
	}
	question := repair.Failing{Repo: repo, Name: w.Name, Base: tree.Commit, TestFile: r.Test.Path, Regression: r.Test.Content, Workers: w.Workers}
	if r.Good != "" {
		question.Good = &r.Good
	}
	d, err := repair.Diagnose(ctx, question, w.Runtime)
	if err != nil {
		return nil, err
	}
	c := d.Classification
	out := &Reproduction{Kind: "test", TestFile: r.Test.Path, Classification: c.Kind, Reason: c.Reason, Evidence: c.Evidence}
	if c.Kind == "evidence" {
		return stopped(out, c.Reason)
	}
	if c.Kind != "code" {
		return stopped(out, reasonFor(c.Kind))
	}
	ran, titles := d.Runs[0].Tests, make([]string, len(f.Cases))
	find := func(title string) int {
		return slices.IndexFunc(ran, func(t repair.Test) bool { return t.Name == title })
	}
	for i, x := range f.Cases {
		if titles[i] = r.Cases[x]; find(titles[i]) < 0 {
			out.Missing = append(out.Missing, x)
		}
	}
	if len(out.Missing) > 0 {
		return stopped(out, "case_not_in_the_test")
	}
	at := slices.IndexFunc(c.Signatures, func(s repair.Signature) bool { return slices.Contains(titles, s.Test) })
	if at < 0 {
		return stopped(out, "no_required_case_fails")
	}
	target, changed := c.Signatures[at], map[string][]repair.Hunk{}
	if r.Good != "" {
		good, err := repair.ReadTree(ctx, repo, r.Good)
		if err != nil {
			return nil, err
		}
		for p, text := range tree.Files {
			if old, ok := good.Files[p]; ok && old != text {
				changed[p] = repair.Hunks(text, old)
			}
		}
	}
	edges, err := repair.EdgesWith(built, r.Test.Path, d.Files[r.Test.Path], target.Test)
	if err != nil {
		return nil, err
	}
	q := repair.Question{Repo: repo, Index: built.Index, Edges: edges, Files: tree.Files, Failure: target, Changed: changed, Limit: 10}
	if i := find(target.Test); i >= 0 && ran[i].Error != nil {
		q.Error = *ran[i].Error
	}
	suspects, err := repair.Localize(ctx, q)
	if err != nil {
		return nil, err
	}
	names := slices.Clone(titles)
	for _, s := range c.Signatures {
		names = append(names, s.Test)
	}
	if slices.ContainsFunc(names, hasSecret) {
		return stopped(out, "secret_in_a_test_name")
	}
	clean := withoutSecret(target)
	out.Target, out.Suspects, out.FailingCases = &clean, append([]repair.Suspect{}, suspects...), []string{}
	for _, s := range c.Signatures {
		out.Known = append(out.Known, withoutSecret(s))
	}
	for i, x := range f.Cases {
		if slices.ContainsFunc(c.Signatures, func(s repair.Signature) bool { return s.Test == titles[i] }) {
			out.FailingCases = append(out.FailingCases, x)
		}
	}
	return out, nil
}

// as reads a part of a request as a type. What does not fit stays at its zero value, which the gate refuses.
func as[T any](v any) (out T) {
	if b, err := wire.Canonical(v); err == nil && json.Unmarshal(b, &out) != nil {
		out = *new(T)
	}
	return out
}

func (w *Work) ci(commit string, tree repair.Tree, stop func(string, object)) *DossierCI {
	in, _ := w.Request.Inputs["ci"].(object)
	verdict := as[*operations.CIResult](in["verdict"])
	gate := operations.CheckGate(verdict, commit, as[[]operations.Required](in["required"]))
	a := operations.Analyze(operations.CIFacts{CI: verdict, Gate: gate, Logs: as[[]operations.JobLog](in["logs"]), Tree: pathsOf(tree)})
	if gate.Accepted {
		stop("ci_did_not_fail", nil)
	} else if !slices.Contains(operations.Revisable[:], a.Kind) {
		stop("ci_"+a.Kind, nil)
	}
	return &DossierCI{a.Kind, wire.MustDigest(a), gate.Reasons}
}

func pathsOf(t repair.Tree) []string {
	out := make([]string, 0, len(t.Files))
	for p := range t.Files {
		out = append(out, p)
	}
	slices.SortFunc(out, wire.Compare)
	return out
}

// planningIndex is the part of the code index that the planner reads.
func planningIndex(x *index.Index) (*planning.Index, error) {
	b, err := json.Marshal(x)
	out := &planning.Index{}
	if err == nil {
		err = json.Unmarshal(b, out)
	}
	if err != nil {
		return nil, wire.Fail(wire.Internal, "index_not_readable")
	}
	return out, nil
}

// Prepare makes the dossier. Running code comes last, and only for a request that nothing else speaks against.
func Prepare(ctx context.Context, w Work) (*Prepared, error) {
	r := w.Request
	f, err := FamilyOf(r.Family)
	if err != nil {
		return nil, err
	}
	snapshot, err := planning.Normalize(w.Backlog)
	if err != nil {
		return nil, err
	}
	snapshotDigest, err := wire.Digest(snapshot)
	if err != nil {
		return nil, wire.Fail(wire.Usage, "bad_input", "backlog")
	}
	if snapshot.Repo != w.Name {
		return nil, wire.Fail(wire.Refused, "wrong_repository")
	}
	if w.Ownership == nil {
		return nil, wire.Fail(wire.Usage, "bad_ownership")
	}
	repo, reasons := gitread.Repo{Dir: w.Clone}, []Reason{}
	stop := func(code string, detail object) { reasons = append(reasons, Reason{code, detail}) }
	commit, err := repo.ResolveCommit(ctx, r.Base)
	if err != nil {
		return nil, err
	}
	var issue *planning.Issue
	if i := slices.IndexFunc(snapshot.Issues, func(x planning.Issue) bool { return x.Number == r.Issue }); i >= 0 {
		issue = &snapshot.Issues[i]
	}
	if issue == nil {
		stop("issue_not_in_snapshot", nil)
	} else if issue.State != "open" {
		stop("issue_not_open", nil)
	}
	if commit != w.Head {
		stop("base_moved", object{"head": w.Head})
	}
	for _, p := range r.ScopeProblems() {
		stop(p.Reason, object{"path": p.Path})
	}

	tree, err := repair.ReadTree(ctx, repo, commit)
	if err != nil {
		return nil, err
	}
	built := w.Index
	if built == nil {
		if built, err = index.Build(ctx, repo, index.Options{Name: w.Name, Rev: commit}); err != nil {
			return nil, err
		}
	}
	if built.Index.Commit != commit || built.Index.Repo != w.Name {
		return nil, wire.Fail(wire.Drift, "index_revision_mismatch")
	}
	evidence := w.Evidence
	if evidence == nil {
		evidence = noSources()
	} else if why := evidence.problem(w.Name, commit, snapshot.ObservedAt); why != "" {
		return nil, wire.Fail(wire.Drift, why)
	}
	code, err := planningIndex(built.Index)
	if err != nil {
		return nil, err
	}
	facts, err := planning.ReadRepository(ctx, planning.ReadOptions{Clone: w.Clone, Repo: w.Name, Rev: commit, Index: code})
	if err != nil {
		return nil, err
	}
	d := &Dossier{
		Schema: DossierSchema, Repo: w.Name, BaseSHA: commit, Request: r, SnapshotDigest: snapshotDigest, ObservedAt: snapshot.ObservedAt,
		Code: DossierCode{IndexDigest: built.Digest, Files: []DossierFile{}, DependsOnIt: []planning.Reached{}, Tests: []planning.Reached{}, Uses: []string{}}, Evidence: evidence, Person: slices.Clone(f.Person),
	}
	files := sorted(r.files())
	var there []string
	for _, p := range files {
		exists := len(facts.Under(p)) > 0
		if exists {
			there = append(there, p)
		}
		d.Code.Files = append(d.Code.Files, DossierFile{p, exists})
	}
	if near := planning.Reach(facts, there); near != nil {
		d.Code.DependsOnIt, d.Code.Tests = some(near.Sources, 20), some(near.Tests, 20)
	}
	for _, e := range built.Index.Edges {
		if slices.Contains(files, e.From.Path) && e.To.Path != "" && e.To.Path != e.From.Path {
			d.Code.Uses = append(d.Code.Uses, e.To.Path)
		}
	}
	d.Code.Uses = sorted(d.Code.Uses)
	for _, t := range r.Targets {
		if path, symbol, named := cutTarget(t); named && !slices.ContainsFunc(built.Index.Symbols, func(s index.SymbolAt) bool { return s.Path == path && s.Name == symbol }) {
			stop("target_symbol_not_found", object{"target": t})
		}
	}
	if issue != nil {
		if err := w.plan(ctx, d, f, issue, snapshot, facts, stop); err != nil {
			return nil, err
		}
	}
	if r.Family == "dependency_upgrade" {
		text := func(k string) string { s, _ := r.Inputs[k].(string); return s }
		for _, c := range Conflicts(tree.Files, Upgrade{text("package"), text("from"), text("to")}) {
			reason := "dependency_conflict"
			if c.Fits == nil {
				reason = "dependency_range_not_understood"
			}
			stop(reason, object{"by": c.By, "range": c.Range})
		}
	}
	if d.Experience, err = planning.PriorExperience(ctx, w.Memory, planning.MemoryQuery{Repo: w.Name, AsOf: snapshot.ObservedAt}, files); err != nil {
		return nil, err
	}
	if r.Family == "ci_failure" {
		d.CI = w.ci(commit, tree, stop)
	}
	if len(reasons) == 0 {
		if d.Reproduction, err = w.reproduce(ctx, f, tree, built); err != nil {
			return nil, err
		}
		if why := d.Reproduction.Stop; why != nil {
			var detail object
			if len(d.Reproduction.Missing) > 0 {
				detail = object{"cases": d.Reproduction.Missing}
			}
			stop(*why, detail)
		}
	}
	d.Reasons, d.Status = reasons, Ready
	if len(reasons) > 0 {
		d.Status = Stopped
	}
	d.toRead()
	digest, err := wire.Digest(d)
	if err != nil {
		return nil, wire.Fail(wire.Internal, "dossier_not_canonical")
	}
	return &Prepared{d, digest}, nil
}

func cutTarget(t string) (path, symbol string, named bool) {
	path = fileOf(t)
	if len(path) == len(t) {
		return path, "", false
	}
	symbol = fileOf(t[len(path)+1:]) // a second mark ends the name
	return path, symbol, symbol != ""
}

// plan adds what the backlog says: open work, related issues and a specification.
func (w *Work) plan(ctx context.Context, d *Dossier, f *Family, issue *planning.Issue, s *planning.Snapshot, facts *planning.Facts, stop func(string, object)) error {
	d.Issue = &DossierIssue{issue.Number, issue.Title, []int{}}
	for _, x := range issue.Parsed.DependsOn {
		d.Issue.DependsOn = append(d.Issue.DependsOn, x.Number)
	}
	found, err := planning.Reconcile(ctx, s, facts, planning.ReconcileOptions{Ownership: w.Ownership})
	if err != nil {
		return err
	}
	w.overlaps(s, found.Report.Findings, stop)
	related, err := planning.RelatedIssues(s, issue.Number, facts, 5)
	if err != nil {
		return err
	}
	d.Related = &DossierRelated{related.Candidates, related.Gaps}
	built, err := planning.BuildSpec(ctx, planning.Request{Issue: &issue.Number, Kind: &f.Plan, Targets: w.Request.Targets}, planning.SpecContext{Snapshot: s, Facts: facts})
	var refusal *wire.Error
	if errors.As(err, &refusal) && refusal.Kind != wire.Internal {
		stop("specification_"+refusal.Code, nil)
		return nil
	}
	if err != nil {
		return err
	}
	bad, err := planning.SpecProblems(ctx, &built.Spec, s, facts, nil)
	if err != nil {
		return err
	}
	if len(bad) > 0 {
		return wire.Fail(wire.Internal, "specification_not_valid", some(bad, 3)...)
	}
	spec, err := wire.Generic(built.Spec)
	if err != nil {
		return wire.Fail(wire.Internal, "specification_not_valid")
	}
	d.Specification = &DossierSpec{built.Digest, spec}
	return nil
}

// toRead adds what a person must read before the work.
func (d *Dossier) toRead() {
	add := func(when bool, text string) {
		if when {
			d.Person = append(d.Person, text)
		}
	}
	add(d.Related != nil && slices.ContainsFunc(d.Related.Candidates, func(c planning.Candidate) bool { return c.Reason == "names_the_same_code" }), "Read the related issues. Nobody has decided whether they are the same problem.")
	n := len(d.Experience.Entries)
	add(n > 0, "Read the reviewed notes about these files from earlier work: "+numberText(float64(n))+".")
	add(slices.ContainsFunc(d.Evidence.Passages, func(p CitedPassage) bool { return p.Disputed }), "Read the cited sources. Some of them disagree.")
	add(slices.ContainsFunc(d.Evidence.Passages, func(p CitedPassage) bool { return p.InjectionSuspect }), "A cited source contains text that looks like an instruction. Nobody followed it.")
	add(slices.ContainsFunc(d.Evidence.Passages, func(p CitedPassage) bool { return p.CitationOnly }), "Read the cited sources yourself. The service checked where they are, but it did not say whether they disagree or how far they were reviewed.")
}

// test is the regression test file of a dossier, or "".
func (d *Dossier) test() string {
	if d.Reproduction != nil && d.Reproduction.TestFile != "" {
		return d.Reproduction.TestFile
	}
	if d.Request.Test != nil {
		return d.Request.Test.Path
	}
	return ""
}
