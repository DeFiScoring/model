package operations

import (
	"context"
	"errors"
	"fmt"
	"regexp"
	"slices"
	"strings"
	"sync"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

const hour = int64(3_600_000)

// How long a workflow waits in one state before a person looks, in milliseconds.
const (
	WaitDependency = 24 * hour
	WaitReview     = 8 * hour
	WaitCI         = 2 * hour
	WaitDecision   = 48 * hour
)

const leaseMS = hour / 2

func prefixOf(wf string) string { return "dsi/" + strings.TrimPrefix(wf, "wf.") + "/" }

// PatchDigest covers repository, base, paths, modes and bytes of a candidate.
func PatchDigest(repo, baseSHA string, files []FileChange) (string, error) {
	files = slices.Clone(files)
	if files == nil {
		files = []FileChange{}
	}
	slices.SortStableFunc(files, func(a, b FileChange) int { return wire.Compare(a.Path, b.Path) })
	return wire.Digest(struct {
		Schema  string       `json:"schema"`
		Repo    string       `json:"repo"`
		BaseSHA string       `json:"base_sha"`
		Files   []FileChange `json:"files"`
	}{"dsi.candidate.v1", repo, baseSHA, files})
}

// Tools stand for the writer and the verifier. Their output is checked, not trusted. Both must return when the context ends.
type Tools struct {
	// Prepare gives the files of the next candidate, or none when the writer has no idea.
	Prepare func(ctx context.Context, v *View) ([]FileChange, error)
	// Verify runs the tests of the current candidate. Nil means that there is no receipt.
	Verify func(ctx context.Context, v *View) (*Receipt, error)
}

// Notes are what the writer has to say about a release. The release builder checks which of them are needed.
type Notes struct {
	DependencyNotes []DependencyNote
	MigrationPlan   *MigrationPlan
	Compatibility   []string
	Limitations     []string
	Rollback        []string
	// Authority says for the person who decides how far the authority behind the approvals is qualified.
	Authority string
}

// EngineOptions are what an engine works with.
type EngineOptions struct {
	Ledger    *Ledger
	Service   Service
	Authority Authority
	Clock     Clock
	Actor     Actor
	Holder    string // name of this worker
	Tools     Tools
	// Registry lists reviewers and verifiers, each with the person behind the account.
	Registry []Account
	Required []Required
	// Ownership gives the issue that owns a path, or 0.
	Ownership func(path string) int64
	Tree      []string
	Notes     Notes
	Hook      Hook
}

// Engine drives workflows from one state to the next. It keeps nothing between steps except its own fences: every step reads the ledger and
// the service again, so a new process can go on wherever the last one stopped. An inbound event is only a reason to look. Its content is
// never believed.
//
// One engine may drive many workflows at the same time. Calls for the same workflow wait for each other.
type Engine struct {
	o    EngineOptions
	exec *Executor

	mu     sync.Mutex
	fences map[string]int64
	locks  map[string]*sync.Mutex
}

// NewEngine checks the registry. Without the person behind an account, or with one ID twice, nobody can tell whether the author verifies or
// reviews their own work.
func NewEngine(o EngineOptions) (*Engine, error) {
	o.Registry = clone(o.Registry) // a later change of the list does not count
	ids := map[string]bool{}
	for _, a := range o.Registry {
		if Plain(a.ID) == "" || Plain(a.Person) == "" || Plain(a.Role) == "" {
			return nil, wire.Fail(wire.Usage, "registry_not_valid")
		}
		ids[Plain(a.ID)] = true
	}
	if o.Registry == nil {
		return nil, wire.Fail(wire.Usage, "registry_not_valid")
	}
	if len(ids) != len(o.Registry) {
		return nil, wire.Fail(wire.Usage, "registry_has_an_id_twice")
	}
	if o.Hook == nil {
		o.Hook = func(string, string) error { return nil }
	}
	x, err := NewExecutor(ExecutorOptions{o.Ledger, o.Service, o.Authority, o.Clock, o.Actor, o.Hook})
	if err != nil {
		return nil, err
	}
	if o.Holder == "" || o.Tools.Prepare == nil || o.Tools.Verify == nil || o.Ownership == nil {
		return nil, wire.Fail(wire.Usage, "engine_not_configured")
	}
	return &Engine{o: o, exec: x, fences: map[string]int64{}, locks: map[string]*sync.Mutex{}}, nil
}

// Options is a copy of what the engine works with, for a second worker on the same ledger.
func (e *Engine) Options() EngineOptions { return e.o }

func (e *Engine) lock(wf string) func() {
	e.mu.Lock()
	m := e.locks[wf]
	if m == nil {
		m = &sync.Mutex{}
		e.locks[wf] = m
	}
	e.mu.Unlock()
	m.Lock()
	return m.Unlock
}

// StepResult is what a step did. Status is advanced, waiting or stopped.
type StepResult struct {
	Status string
	State  string
	// Incident is set by a step that stopped the workflow.
	Incident *Incident
	// Incomplete says why a rollback could not remove everything.
	Incomplete string
}

func stopped(state string) StepResult { return StepResult{Status: "stopped", State: state} }

// Start records a new workflow for a task of an issue.
func (e *Engine) Start(ctx context.Context, wf string, p Proposal) error {
	if len(wire.Problems("task", p.Task)) > 0 {
		return wire.Fail(wire.Usage, "invalid_task")
	}
	if p.Task.Target.Repo != e.o.Service.Repo() {
		return wire.Fail(wire.Refused, "wrong_repository")
	}
	p.Repo, p.BaseSHA, p.BaseBranch = p.Task.Target.Repo, p.Task.Target.BaseSHA, e.o.Service.BaseBranch()
	return e.o.Ledger.Create(ctx, wf, p, e.o.Clock.Now())
}

func (e *Engine) fence(ctx context.Context, wf string) (int64, error) {
	now := e.o.Clock.Now()
	v, err := e.o.Ledger.View(ctx, wf)
	if err != nil {
		return 0, err
	}
	e.mu.Lock()
	mine, known := e.fences[wf]
	e.mu.Unlock()
	l := v.Lease
	// Another worker with the same name is another process: a fence that this one did not get is not its own.
	if l != nil && known && mine == l.Fence && now <= l.ExpiresAt-leaseMS/2 {
		return mine, nil
	}
	if l != nil && known && mine != l.Fence {
		return 0, wire.Fail(wire.Drift, "lease_lost")
	}
	fence, err := e.o.Ledger.Acquire(ctx, wf, e.o.Holder, leaseMS, now)
	if err != nil {
		return 0, err
	}
	e.mu.Lock()
	e.fences[wf] = fence
	e.mu.Unlock()
	return fence, nil
}

func (e *Engine) move(ctx context.Context, wf, event string, f Facts, signed *Signed) (StepResult, error) {
	fence, err := e.fence(ctx, wf)
	if err != nil {
		return StepResult{}, err
	}
	var said Said
	if f.Verdict != nil && f.Verdict.Status == "approved" {
		v, err := e.o.Ledger.View(ctx, wf)
		if err != nil {
			return StepResult{}, err
		}
		said = e.said(v.Pull)
	}
	to, err := e.o.Ledger.Transition(ctx, wf, fence, event, f, e.o.Clock.Now(), signed, said)
	if err != nil {
		return StepResult{}, err
	}
	if ModeOf(to) == Open {
		return StepResult{Status: "advanced", State: to}, nil
	}
	return stopped(to), nil
}

func (e *Engine) do(ctx context.Context, wf string, kind Kind, args Args) (Done, error) {
	fence, err := e.fence(ctx, wf)
	if err != nil {
		return Done{}, err
	}
	return e.exec.Perform(ctx, wf, fence, kind, args)
}

// said is what reviewers left on the pull request.
func (e *Engine) said(pull int64) Said {
	s := Said{Envelopes: e.o.Service.Reviews(pull), Threads: []Thread{{ID: "pull_request_gone"}}}
	if p := e.o.Service.Pull(pull); p != nil {
		s.Threads = append([]Thread{}, p.Threads...)
	}
	return s
}

func (e *Engine) judge(ctx context.Context, v *View) (*Verdict, error) {
	s, err := e.o.Ledger.Status(ctx)
	if err != nil {
		return nil, err
	}
	said := e.said(v.Pull)
	out, err := Judge(ctx, Hearing{v, said.Envelopes, said.Threads, e.o.Authority, e.o.Actor.ID, s.Generation, e.o.Clock.Now()})
	return &out, err
}

func (e *Engine) gate(v *View) *Gate {
	g := CheckGate(e.o.Service.Checks(v.Head, e.o.Required), v.Head, e.o.Required)
	return &g
}

// Deliver notes that an event arrived. It is false for a repeat. Either way nothing is taken from its payload.
func (e *Engine) Deliver(ctx context.Context, wf, delivery, kind string, payload any) (bool, error) {
	d, err := wire.Digest(payload)
	if err != nil {
		return false, wire.Fail(wire.Usage, "invalid_payload")
	}
	return e.o.Ledger.Observe(ctx, wf, Delivery{delivery, kind, d}, e.o.Clock.Now())
}

// Incident is what a person needs after a stop: the recorded facts, the open questions and no guess about the cause.
func (e *Engine) Incident(ctx context.Context, wf string) (*Incident, error) {
	return BuildIncident(ctx, e.o.Ledger, wf, Findings{}, e.o.Clock.Now())
}

// Step does one step. A step that stops the workflow also returns an incident.
func (e *Engine) Step(ctx context.Context, wf string) (StepResult, error) {
	defer e.lock(wf)()
	v, err := e.o.Ledger.View(ctx, wf)
	if err != nil {
		return StepResult{}, err
	}
	if ModeOf(v.State) != Open {
		return stopped(v.State), nil
	}
	if s, err := e.o.Ledger.Status(ctx); err != nil {
		return StepResult{}, err
	} else if s.Halted {
		return stopped(v.State), nil
	}
	r, err := e.next(ctx, v)
	var up *Escalation
	switch {
	case err == nil:
		return r, nil
	case errors.As(err, &up):
		if r, err = e.move(ctx, wf, "escalate", Facts{Reason: up.Reason}, nil); err != nil {
			return StepResult{}, err
		}
		r.Incident, err = e.Incident(ctx, wf)
		return r, err
	case wire.CodeOf(err) == "emergency_stop":
		return stopped(v.State), nil
	}
	return StepResult{}, err
}

// Run steps until the workflow stops or waits. After a wait it goes on when idle says so. No workflow needs more than max steps.
func (e *Engine) Run(ctx context.Context, wf string, steps int, idle func(*View) bool) (StepResult, error) {
	for range steps {
		r, err := e.Step(ctx, wf)
		if err != nil || r.Status == "stopped" {
			return r, err
		}
		if r.Status == "waiting" {
			v, err := e.o.Ledger.View(ctx, wf)
			if err != nil || idle == nil || !idle(v) {
				return r, err
			}
		}
	}
	return StepResult{}, wire.Fail(wire.Internal, "workflow_does_not_settle")
}

func (e *Engine) next(ctx context.Context, v *View) (StepResult, error) {
	if _, err := e.fence(ctx, v.ID); err != nil {
		return StepResult{}, err
	}
	if err := e.guardRemote(v); err != nil {
		return StepResult{}, err
	}
	step := map[string]func(context.Context, *View) (StepResult, error){
		"task_proposed": e.taskProposed, "scope_verified": e.scopeVerified, "ownership_verified": e.ownershipVerified, "dependency_ready": e.dependencyReady,
		"branch_proposed": e.branchProposed, "commit_prepared": e.startTests, "revised_candidate": e.startTests, "tests_running": e.testsRunning,
		"tests_failed": e.testsFailed, "changes_requested": e.changesRequested, "tests_passed": e.testsPassed, "draft_pr_prepared": e.draftPrepared,
		"review_requested": e.reviewRequested, "ci_pending": e.ciPending, "ci_failed": e.ciFailed, "ci_accepted": e.ciAccepted,
		"release_prepared": e.releasePrepared, "decision_pending": e.decisionPending,
	}[v.State]
	if step == nil {
		return StepResult{}, wire.Fail(wire.Internal, "state_without_step")
	}
	return step(ctx, v)
}

type leftover struct {
	releases, pulls []int64
	branches        []string
}

func (l leftover) n() int { return len(l.releases) + len(l.pulls) + len(l.branches) }

// left is what this workflow left on the service. A branch counts only if it was or may have been made here, or if a restore lost that record.
func (e *Engine) left(v *View) leftover {
	t := e.o.Service.Traces(v.ID, prefixOf(v.ID), e.o.Actor.ID)
	out := leftover{releases: t.Releases, pulls: t.Pulls}
	for _, b := range t.Branches {
		if v.HistoryLost || slices.ContainsFunc(v.Ops, func(o *Operation) bool {
			return o.Kind == CreateBranch && (o.Ambiguous || o.State != "rejected") && o.Args.Branch == b
		}) {
			out.branches = append(out.branches, b)
		}
	}
	return out
}

func (e *Engine) abort(ctx context.Context, v *View, reason string) (StepResult, error) {
	n := e.left(v).n()
	return e.move(ctx, v.ID, "abort", Facts{Reason: reason, RemoteLeft: &n}, nil)
}

// guardGround checks what else must still hold when a release is prepared and when it is decided.
func (e *Engine) guardGround(v *View) error {
	if slices.ContainsFunc(e.dependencies(v), func(d Dependency) bool { return d.State != "done" }) {
		return escalate("dependency_disappeared")
	}
	if i := e.o.Service.Issue(v.Issue); i == nil || i.State != "open" {
		return escalate("issue_not_open")
	}
	if e.o.Service.BranchHead(v.BaseBranch) != v.BaseSHA {
		return escalate("base_moved")
	}
	if len(e.competing(v)) > 0 {
		return escalate("competing_pull_request")
	}
	return nil
}

// guardRemote: the branch and the pull request must be as this workflow left them. Somebody else's change is never overwritten.
func (e *Engine) guardRemote(v *View) error {
	if v.Branch == "" {
		return nil
	}
	head := e.o.Service.BranchHead(v.Branch)
	// Our own commit whose transition was not recorded before a crash.
	pending := slices.ContainsFunc(v.Ops, func(o *Operation) bool {
		return o.Kind == PushCommit && o.Args.SHA == head && o.Args.ExpectedHead == v.Head
	})
	if head == "" {
		return escalate("branch_disappeared")
	}
	if head != v.Head && !pending {
		return escalate("branch_head_moved")
	}
	if v.Pull != 0 {
		if p := e.o.Service.Pull(v.Pull); p == nil || p.State != "open" {
			return escalate("pull_request_closed_by_someone")
		}
	}
	return nil
}

func (e *Engine) waiting(v *View, limit int64, reason string) (StepResult, error) {
	if e.o.Clock.Now()-v.EnteredAt >= limit {
		return StepResult{}, escalate(reason)
	}
	return StepResult{Status: "waiting", State: v.State}, nil
}

func (e *Engine) taskProposed(ctx context.Context, v *View) (StepResult, error) {
	issue, base := e.o.Service.Issue(v.Issue), e.o.Service.BranchHead(v.BaseBranch)
	// Nothing exists yet, so a task that is out of date simply ends.
	if issue == nil || issue.State != "open" {
		return e.abort(ctx, v, "issue_not_open")
	}
	if base != v.BaseSHA {
		return e.abort(ctx, v, "base_moved")
	}
	return e.move(ctx, v.ID, "verify_scope", Facts{Task: &v.Task, IssueOpen: true, BaseHead: base, SnapshotDigest: wire.MustDigest(map[string]any{"issue": issue, "base_head": base})}, nil)
}

var nameless = regexp.MustCompile(`^[./\s]*$`)

// competing lists other open pull requests for this issue or these files. One that does not say what it changes can touch anything.
func (e *Engine) competing(v *View) []int64 {
	dir := func(p string) string { return strings.TrimRight(p, "/") + "/" }
	// A pull request can name a directory above or below a path of this one, with or without the last slash.
	touches := func(p string) bool {
		return nameless.MatchString(p) || slices.ContainsFunc(v.Task.Scope.Write, func(w string) bool {
			return strings.HasPrefix(dir(p), dir(w)) || strings.HasPrefix(dir(w), dir(p))
		})
	}
	out := []int64{}
	for _, p := range e.o.Service.OpenPulls() {
		if p.Number != v.Pull && (p.Issue == v.Issue || p.Paths == nil || slices.ContainsFunc(p.Paths, touches)) {
			out = append(out, p.Number)
		}
	}
	return out
}

func (e *Engine) scopeVerified(ctx context.Context, v *View) (StepResult, error) {
	owners := []Owner{}
	for _, p := range v.Task.Scope.Write {
		owners = append(owners, Owner{p, e.o.Ownership(p)})
	}
	competing := e.competing(v)
	if slices.ContainsFunc(owners, func(o Owner) bool { return o.Issue != v.Issue }) {
		return StepResult{}, escalate("path_owned_by_another_issue")
	}
	if len(competing) > 0 {
		return StepResult{}, escalate("competing_pull_request")
	}
	return e.move(ctx, v.ID, "verify_ownership", Facts{Owners: owners, Competing: competing, OwnershipDigest: wire.MustDigest(owners)}, nil)
}

func (e *Engine) dependencies(v *View) []Dependency {
	out := []Dependency{}
	for _, n := range v.Dependencies {
		out = append(out, Dependency{n, e.o.Service.Dependency(n)})
	}
	return out
}

func (e *Engine) ownershipVerified(ctx context.Context, v *View) (StepResult, error) {
	d := e.dependencies(v)
	if slices.ContainsFunc(d, func(d Dependency) bool { return d.State == "missing" }) {
		return StepResult{}, escalate("dependency_disappeared")
	}
	if slices.ContainsFunc(d, func(d Dependency) bool { return d.State != "done" }) {
		return e.waiting(v, WaitDependency, "dependency_not_ready")
	}
	return e.move(ctx, v.ID, "ready_dependencies", Facts{Dependencies: d}, nil)
}

func (e *Engine) dependencyReady(ctx context.Context, v *View) (StepResult, error) {
	if e.o.Service.BranchHead(v.BaseBranch) != v.BaseSHA && len(v.Ops) == 0 {
		return e.abort(ctx, v, "base_moved")
	}
	branch := prefixOf(v.ID) + "work"
	d, err := e.do(ctx, v.ID, CreateBranch, Args{Branch: branch, SHA: v.BaseSHA})
	if err != nil {
		return StepResult{}, err
	}
	return e.move(ctx, v.ID, "propose_branch", Facts{Operation: d.Operation, Branch: branch}, nil)
}

// candidate asks the writer for a candidate and pushes it on the head that this workflow knows.
func (e *Engine) candidate(ctx context.Context, v *View) (Facts, error) {
	var files []FileChange
	// A commit that was announced before a crash is finished first. Asking the writer again could give another one.
	begun := slices.IndexFunc(v.Ops, func(o *Operation) bool { return o.Kind == PushCommit && o.Args.ExpectedHead == v.Head })
	if begun >= 0 {
		files = v.Ops[begun].Args.Files
	} else {
		var err error
		if files, err = e.o.Tools.Prepare(ctx, clone(v)); err != nil {
			return Facts{}, err
		}
	}
	if len(files) == 0 {
		return Facts{}, escalate("writer_has_no_candidate")
	}
	if int64(len(files)) > v.Task.Budget.MaxFiles {
		return Facts{}, escalate("candidate_too_large")
	}
	patch, err := PatchDigest(v.Repo, v.BaseSHA, files)
	if err != nil {
		return Facts{}, escalate("writer_has_no_candidate")
	}
	if slices.Contains(v.Candidates, patch) {
		return Facts{}, escalate("writer_repeats_itself")
	}
	// The scope is checked before anything leaves, not only by the transition afterwards.
	if !filesInScope(v, files) {
		return Facts{}, escalate("candidate_outside_scope")
	}
	head := wire.MustDigest(map[string]any{"parent": v.Head, "patch_digest": patch})[:40]
	d, err := e.do(ctx, v.ID, PushCommit, Args{Branch: v.Branch, ExpectedHead: v.Head, SHA: head, PatchDigest: patch, Files: files})
	return Facts{Operation: d.Operation, Head: head, PatchDigest: patch, Files: files}, err
}

func (e *Engine) branchProposed(ctx context.Context, v *View) (StepResult, error) {
	f, err := e.candidate(ctx, v)
	if err != nil {
		return StepResult{}, err
	}
	return e.move(ctx, v.ID, "prepare_commit", f, nil)
}

func (e *Engine) startTests(ctx context.Context, v *View) (StepResult, error) {
	return e.move(ctx, v.ID, "start_tests", Facts{Head: e.o.Service.BranchHead(v.Branch)}, nil)
}

func (e *Engine) verifier(r *Receipt) *Account {
	if r == nil {
		return nil
	}
	if i := slices.IndexFunc(e.o.Registry, func(a Account) bool { return Same(a.ID, r.Verifier.ID) }); i >= 0 {
		return &e.o.Registry[i]
	}
	return nil
}

func (e *Engine) testsRunning(ctx context.Context, v *View) (StepResult, error) {
	if err := e.o.Hook("during_verification", "verify"); err != nil {
		return StepResult{}, err
	}
	r, err := e.o.Tools.Verify(ctx, clone(v))
	if err != nil {
		return StepResult{}, err
	}
	// One person can have two accounts, so an account that nobody registered is not accepted. The author's own ID fails with the receipt.
	known := e.verifier(r)
	if known != nil && Same(known.Person, v.AuthorPerson) {
		return StepResult{}, escalate("verifier_is_the_author")
	}
	if r != nil && r.Verifier.ID != "" && known == nil && !Same(r.Verifier.ID, v.Author.ID) {
		return StepResult{}, escalate("verifier_not_registered")
	}
	// A run that could not finish says nothing about the candidate.
	if r != nil && r.Result == "incomplete" {
		return StepResult{}, escalate("verification_incomplete")
	}
	event := "fail_tests"
	if r != nil && r.Result == "passed" {
		event = "pass_tests"
	}
	out, err := e.move(ctx, v.ID, event, Facts{Receipt: r}, nil)
	if c := wire.CodeOf(err); err != nil && (strings.HasPrefix(c, "receipt_") || strings.HasPrefix(c, "evidence_missing")) {
		return StepResult{}, escalate("verification_not_valid")
	}
	return out, err
}

func (e *Engine) revise(ctx context.Context, v *View, answers []string) (StepResult, error) {
	if v.Round >= MaxRounds {
		return StepResult{}, escalate("rounds_exhausted")
	}
	f, err := e.candidate(ctx, v)
	if err != nil {
		return StepResult{}, err
	}
	if v.Pull != 0 {
		short := make([]string, len(answers))
		for i, a := range answers {
			short[i] = a[:min(12, len(a))]
		}
		list := strings.Join(short, ", ")
		if list == "" {
			list = "none"
		}
		if _, err := e.do(ctx, v.ID, CreateComment, Args{Pull: v.Pull, Body: fmt.Sprintf("Revision %d at %s. Earlier reviews no longer count. Answers: %s", v.Round+1, f.Head, list)}); err != nil {
			return StepResult{}, err
		}
	}
	f.Answers = answers
	return e.move(ctx, v.ID, "revise", f, nil)
}

func (e *Engine) testsFailed(ctx context.Context, v *View) (StepResult, error) {
	return e.revise(ctx, v, []string{wire.MustDigest(v.Receipt)})
}

func (e *Engine) changesRequested(ctx context.Context, v *View) (StepResult, error) {
	answers := []string{}
	for _, o := range v.Verdict.Objections {
		answers = append(answers, o.Digest)
	}
	return e.revise(ctx, v, answers)
}

var titleMarks = strings.NewReplacer("@", " ", "#", " ", "<", " ", ">", " ", "`", " ")

func (e *Engine) testsPassed(ctx context.Context, v *View) (StepResult, error) {
	d, err := e.do(ctx, v.ID, CreateDraftPull, Args{
		Branch: v.Branch, Base: v.BaseBranch, Title: cutUnits(titleMarks.Replace(v.Task.Title), 120),
		Body: fmt.Sprintf("Simulated draft for issue %d. A person must review and merge it.", v.Issue),
	})
	if err != nil {
		return StepResult{}, err
	}
	return e.move(ctx, v.ID, "open_draft", Facts{Operation: d.Operation, Pull: d.Number}, nil)
}

func (e *Engine) reviewers(ctx context.Context, v *View, without []string) ([]Reviewer, error) {
	excluded := slices.Clone(without)
	// Who ran the tests does not review as well.
	if tested := e.verifier(v.Receipt); tested != nil {
		excluded = append(excluded, tested.Person)
	}
	s := Selection{Registry: e.o.Registry, AuthorID: v.Author.ID, AuthorName: v.AuthorPerson, Excluded: excluded}
	for _, f := range v.Files {
		s.Paths = append(s.Paths, f.Path)
	}
	for _, r := range v.Reviewers {
		s.Keep = append(s.Keep, r.ID)
	}
	status, err := e.o.Ledger.Status(ctx)
	if err != nil {
		return nil, err
	}
	s.Revoked = func(id string) (bool, error) {
		return revoked(ctx, e.o.Authority, e.o.Actor.ID, id, status.Generation)
	}
	chosen, missing, err := SelectReviewers(s)
	if err == nil && len(missing) > 0 {
		err = escalate("reviewer_missing")
	}
	return chosen, err
}

func (e *Engine) askReviewers(ctx context.Context, v *View, event string, without []string) (StepResult, error) {
	chosen, err := e.reviewers(ctx, v, without)
	if err != nil {
		return StepResult{}, err
	}
	ids := make([]string, len(chosen))
	for i, r := range chosen {
		ids[i] = r.ID
	}
	slices.SortFunc(ids, wire.Compare)
	d, err := e.do(ctx, v.ID, RequestReviewers, Args{Pull: v.Pull, Reviewers: ids})
	if err != nil {
		return StepResult{}, err
	}
	return e.move(ctx, v.ID, event, Facts{Operation: d.Operation, Reviewers: chosen}, nil)
}

func (e *Engine) draftPrepared(ctx context.Context, v *View) (StepResult, error) {
	return e.askReviewers(ctx, v, "request_review", nil)
}

func (e *Engine) reviewRequested(ctx context.Context, v *View) (StepResult, error) {
	verdict, err := e.judge(ctx, v)
	if err != nil {
		return StepResult{}, err
	}
	switch verdict.Status {
	case "approved":
		return e.move(ctx, v.ID, "accept_review", Facts{Verdict: verdict}, nil)
	case "rejected":
		return StepResult{}, escalate("review_rejected")
	case "changes_requested":
		return e.move(ctx, v.ID, "request_changes", Facts{Verdict: verdict}, nil)
	}
	status, err := e.o.Ledger.Status(ctx)
	if err != nil {
		return StepResult{}, err
	}
	// Replace a reviewer who abstained, lost the right to review or never answered.
	late := e.o.Clock.Now()-v.EnteredAt >= WaitReview
	var gone []string
	for _, w := range verdict.Waiting {
		out := w.Abstained || late
		if !out {
			if out, err = revoked(ctx, e.o.Authority, e.o.Actor.ID, w.By, status.Generation); err != nil {
				return StepResult{}, err
			}
		}
		if i := slices.IndexFunc(v.Reviewers, func(r Reviewer) bool { return r.ID == w.By }); out && i >= 0 {
			gone = append(gone, v.Reviewers[i].Person)
		}
	}
	if len(gone) == 0 {
		return e.waiting(v, WaitReview, "threads_not_resolved")
	}
	// Everybody who was ever asked and is not in the current pair has already been replaced once.
	for _, r := range e.o.Registry {
		asked := slices.ContainsFunc(v.Ops, func(o *Operation) bool {
			return o.Kind == RequestReviewers && slices.Contains(o.Args.Reviewers, r.ID)
		})
		if asked && !slices.ContainsFunc(v.Reviewers, func(x Reviewer) bool { return x.ID == r.ID }) {
			gone = append(gone, r.Person)
		}
	}
	return e.askReviewers(ctx, v, "replace_reviewers", gone)
}

// stillApproved is asked before every promotion. When the review is no longer good, moved is what the workflow did about it.
func (e *Engine) stillApproved(ctx context.Context, v *View) (verdict *Verdict, moved *StepResult, err error) {
	if verdict, err = e.judge(ctx, v); err != nil || verdict.Status == "approved" {
		return verdict, nil, err
	}
	if v.Reopened >= MaxReopenings {
		return nil, nil, escalate("review_keeps_lapsing")
	}
	r, err := e.move(ctx, v.ID, "reopen_review", Facts{Verdict: verdict}, nil)
	return nil, &r, err
}

func (e *Engine) ciPending(ctx context.Context, v *View) (StepResult, error) {
	if _, moved, err := e.stillApproved(ctx, v); err != nil || moved != nil {
		return orNone(moved), err
	}
	ci := e.o.Service.Checks(v.Head, e.o.Required)
	g := CheckGate(ci, v.Head, e.o.Required)
	if g.Accepted {
		return e.move(ctx, v.ID, "accept_ci", Facts{CI: &g}, nil)
	}
	waited := e.o.Clock.Now()-v.EnteredAt >= WaitCI
	if g.Pending && !waited {
		return StepResult{Status: "waiting", State: v.State}, nil
	}
	var logs []JobLog
	for _, c := range g.Checks {
		if c.Attempt != nil {
			logs = append(logs, JobLog{c.Name, c.Workflow, e.o.Service.Log(v.Head, c.Workflow, c.Name, *c.Attempt)})
		}
	}
	a := Analyze(CIFacts{CI: ci, Gate: g, Logs: logs, Tree: e.o.Tree, Waited: waited})
	return e.move(ctx, v.ID, "fail_ci", Facts{CI: &g, Analysis: &a}, nil)
}

func orNone(r *StepResult) StepResult {
	if r == nil {
		return StepResult{}
	}
	return *r
}

func (e *Engine) ciFailed(ctx context.Context, v *View) (StepResult, error) {
	if v.Analysis.Next == "new_candidate" {
		return e.revise(ctx, v, []string{wire.MustDigest(v.Analysis)})
	}
	if v.Analysis.Next != "rerun_once" {
		return StepResult{}, escalate("ci_" + v.Analysis.Kind)
	}
	if v.Reruns >= MaxReruns {
		return StepResult{}, escalate("ci_failed_again")
	}
	d, err := e.do(ctx, v.ID, RerunChecks, Args{SHA: v.Head, AfterAttempt: int64(v.Reruns) + 1})
	if err != nil {
		return StepResult{}, err
	}
	return e.move(ctx, v.ID, "rerun_ci", Facts{Operation: d.Operation}, nil)
}

func (e *Engine) releaseParts(v *View, ci *Gate, verdict *Verdict) Parts {
	n := e.o.Notes
	if n.Authority == "" {
		n.Authority = "This bundle does not show whether the authority behind the approvals is qualified."
	}
	parts := Parts{
		View: v, Receipt: v.Receipt, CI: ci, Verdict: verdict, Candidate: v.Releases + 1, DependencyNotes: n.DependencyNotes, MigrationPlan: n.MigrationPlan, Compatibility: n.Compatibility,
		Limitations: append([]string{"Simulated GitHub, CI, reviewers and approvals. No real service was used.", n.Authority}, n.Limitations...),
		Rollback:    append([]string{"Delete the draft release.", "Close the draft pull request.", "Delete the branch at " + v.Head + ".", "Comments and reviewer requests stay visible."}, n.Rollback...),
	}
	if v.Release != nil {
		parts.Supersedes = v.Release.ReleaseDigest
	}
	return parts
}

func releaseArgs(v *View, release Release) Args {
	return Args{Tag: fmt.Sprintf("%s-rc.%d", strings.TrimPrefix(v.ID, "wf."), release.Version.Candidate), SHA: v.Head, Body: "Release candidate " + release.ReleaseDigest + ". Draft in a simulation."}
}

func (e *Engine) ciAccepted(ctx context.Context, v *View) (StepResult, error) {
	verdict, moved, err := e.stillApproved(ctx, v)
	if err != nil || moved != nil {
		return orNone(moved), err
	}
	if err := e.guardGround(v); err != nil {
		return StepResult{}, err
	}
	ci := e.gate(v)
	if !ci.Accepted {
		return StepResult{}, escalate("ci_changed_after_acceptance")
	}
	release := BuildRelease(e.releaseParts(v, ci, verdict))
	if len(release.Blockers) > 0 {
		return StepResult{}, escalate("release_" + release.Blockers[0])
	}
	if !release.Ready {
		return StepResult{}, wire.Fail(wire.Internal, "release_without_digest")
	}
	args := releaseArgs(v, release)
	if err := e.dropDrafts(ctx, v, args); err != nil {
		return StepResult{}, err
	}
	d, err := e.do(ctx, v.ID, CreateDraftRelease, args)
	if err != nil {
		return StepResult{}, err
	}
	return e.move(ctx, v.ID, "prepare_release", Facts{Operation: d.Operation, Release: &release, Verdict: verdict, CI: ci}, nil)
}

// dropDrafts keeps one draft at a time: an earlier candidate that a new review replaced is removed first. They are found on the service,
// because a restored ledger may not know them.
func (e *Engine) dropDrafts(ctx context.Context, v *View, next Args) error {
	key, err := OperationKey(v.ID, CreateDraftRelease, next)
	if err != nil {
		return err
	}
	// A process that died after it removed a draft left the record open. The draft is gone, so the loop below would not see it, and a person
	// could never complete the workflow.
	for _, o := range v.Ops {
		if o.Kind == DeleteDraftRelease && o.State == "pending" {
			if _, err := e.do(ctx, v.ID, o.Kind, o.Args); err != nil {
				return err
			}
		}
	}
	mark, drafts := Marker(v.ID, key), e.o.Service.Releases()
	for _, id := range e.left(v).releases {
		if slices.ContainsFunc(drafts, func(r DraftRelease) bool { return r.ID == id && strings.Contains(r.Body, mark) }) {
			continue
		}
		if _, err := e.do(ctx, v.ID, DeleteDraftRelease, Args{Release: id}); err != nil {
			return err
		}
	}
	return nil
}

func (e *Engine) releasePrepared(ctx context.Context, v *View) (StepResult, error) {
	if _, moved, err := e.stillApproved(ctx, v); err != nil || moved != nil {
		return orNone(moved), err
	}
	return e.move(ctx, v.ID, "await_decision", Facts{ReleaseDigest: v.ReleaseDigest}, nil)
}

// guardPreparedRelease checks the packet that was actually presented. A newer
// passing run or a fresh approval can support a new packet, not the old one.
func (e *Engine) guardPreparedRelease(v *View, ci *Gate, verdict *Verdict) error {
	if !ci.Accepted {
		return escalate("ci_changed_after_acceptance")
	}
	r := v.Release
	if r == nil || r.ReleaseDigest != v.ReleaseDigest {
		return escalate("release_evidence_changed")
	}
	parts := e.releaseParts(v, ci, verdict)
	parts.Candidate, parts.Supersedes = r.Version.Candidate, value(r.Version.Supersedes)
	if !ReleaseMatches(*r, parts) {
		return escalate("release_evidence_changed")
	}
	args := releaseArgs(v, *r)
	key, err := OperationKey(v.ID, CreateDraftRelease, args)
	if err != nil {
		return err
	}
	body := args.Body + "\n\n" + Marker(v.ID, key)
	if !slices.ContainsFunc(e.o.Service.Releases(), func(d DraftRelease) bool {
		return d.Draft && d.By == e.o.Actor.ID && d.Tag == args.Tag && d.SHA == args.SHA && d.Body == body
	}) {
		return escalate("release_evidence_changed")
	}
	return nil
}

func (e *Engine) decisionExpired(v *View) bool {
	return v.AskedAt == nil || e.o.Clock.Now()-*v.AskedAt >= WaitDecision
}

func (e *Engine) decisionPending(ctx context.Context, v *View) (StepResult, error) {
	if e.decisionExpired(v) {
		return StepResult{}, escalate("no_human_decision")
	}
	verdict, moved, err := e.stillApproved(ctx, v)
	if err != nil || moved != nil {
		return orNone(moved), err
	}
	if err := e.guardGround(v); err != nil {
		return StepResult{}, err
	}
	if err := e.guardPreparedRelease(v, e.gate(v), verdict); err != nil {
		return StepResult{}, err
	}
	return StepResult{Status: "waiting", State: v.State}, nil
}

// Decide records the decision of a person about the release. "deny" stops the workflow. Undoing it is a separate decision.
func (e *Engine) Decide(ctx context.Context, wf string, envelope any) (StepResult, error) {
	defer e.lock(wf)()
	v, err := e.o.Ledger.View(ctx, wf)
	if err != nil {
		return StepResult{}, err
	}
	if v.State != "decision_pending" {
		return StepResult{}, wire.Fail(wire.Refused, "transition_not_allowed")
	}
	if e.decisionExpired(v) {
		return e.move(ctx, wf, "escalate", Facts{Reason: "no_human_decision"}, nil)
	}
	signed := &Signed{envelope, "release"}
	if s, ok := readSigned(envelope); !ok || s.outcome != "allow" {
		return e.move(ctx, wf, "escalate", Facts{Reason: "person_declined_release"}, signed)
	}
	err = e.guardRemote(v)
	if err == nil {
		err = e.guardGround(v)
	}
	var up *Escalation
	if errors.As(err, &up) {
		// Something changed since the last step. The approval is not used, and a person looks again.
		return e.move(ctx, wf, "escalate", Facts{Reason: up.Reason}, nil)
	}
	if err != nil {
		return StepResult{}, err
	}
	verdict, err := e.judge(ctx, v)
	if err != nil {
		return StepResult{}, err
	}
	ci := e.gate(v)
	if err := e.guardPreparedRelease(v, ci, verdict); errors.As(err, &up) {
		return e.move(ctx, wf, "escalate", Facts{Reason: up.Reason}, nil)
	} else if err != nil {
		return StepResult{}, err
	}
	return e.move(ctx, wf, "complete", Facts{Verdict: verdict, CI: ci, ReleaseDigest: v.ReleaseDigest}, signed)
}

// Inspect finds out what really happened to every unclear operation, before a person decides about a stopped workflow.
func (e *Engine) Inspect(ctx context.Context, wf string) (*View, error) {
	defer e.lock(wf)()
	v, err := e.o.Ledger.View(ctx, wf)
	if err != nil {
		return nil, err
	}
	if v.State != "escalated" {
		return nil, wire.Fail(wire.Refused, "transition_not_allowed")
	}
	if err := e.exec.FinalLook(ctx, wf); err != nil {
		return nil, err
	}
	return e.o.Ledger.View(ctx, wf)
}

// Resolve moves a stopped workflow as a person decided: "resume", "rollback", or "close" if nothing was left behind. A rollback that was
// interrupted needs no second approval.
func (e *Engine) Resolve(ctx context.Context, wf, action string, envelope any) (StepResult, error) {
	defer e.lock(wf)()
	v, err := e.o.Ledger.View(ctx, wf)
	if err != nil {
		return StepResult{}, err
	}
	if v.State != "escalated" {
		return StepResult{}, wire.Fail(wire.Refused, "transition_not_allowed")
	}
	switch action {
	case "rollback":
		if v.RollingBack == nil {
			fence, err := e.fence(ctx, wf)
			if err != nil {
				return StepResult{}, err
			}
			if err := e.o.Ledger.StartRollback(ctx, wf, fence, envelope, e.o.Clock.Now()); err != nil {
				return StepResult{}, err
			}
		}
		r, err := e.rollBack(ctx, wf)
		var up *Escalation
		if errors.As(err, &up) {
			return StepResult{Status: "stopped", State: "escalated", Incomplete: up.Reason}, nil
		}
		return r, err
	case "close":
		n := e.left(v).n()
		return e.move(ctx, wf, "close", Facts{RemoteLeft: &n}, &Signed{envelope, action})
	case "resume":
		return e.move(ctx, wf, "resume", Facts{}, &Signed{envelope, action})
	}
	return StepResult{}, wire.Fail(wire.Usage, "unknown_action")
}

// rollBack undoes in reverse order whatever this workflow left behind, also effects that a restored ledger no longer knows.
func (e *Engine) rollBack(ctx context.Context, wf string) (StepResult, error) {
	if err := e.exec.FinalLook(ctx, wf); err != nil {
		return StepResult{}, err
	}
	v, err := e.o.Ledger.View(ctx, wf)
	if err != nil {
		return StepResult{}, err
	}
	known := map[string]bool{v.Head: true, v.BaseSHA: true}
	for _, o := range v.Ops {
		if o.Kind == PushCommit {
			known[o.Args.SHA] = true
		}
	}
	// A request that timed out and was sent again can still arrive. While its first copy is there, the service refuses the second one, so
	// nothing is removed before the time for it is over.
	var wait int64
	for _, o := range v.Ops {
		if o.Ambiguous && o.Attempts > 1 && o.State == "confirmed" && specs[o.Kind].ReversedBy != "" {
			wait = max(wait, o.AnnouncedAt+SettledMS-e.o.Clock.Now())
		}
	}
	if wait > 0 {
		if err := e.o.Clock.Sleep(ctx, wait); err != nil {
			return StepResult{}, err
		}
	}
	// Twice, because a request that timed out can still arrive after the first pass.
	for pass := range 2 {
		if v, err = e.o.Ledger.View(ctx, wf); err != nil {
			return StepResult{}, err
		}
		if pass > 0 && e.left(v).n() == 0 {
			break
		}
		if err := e.undo(ctx, v, known); err != nil {
			return StepResult{}, err
		}
		if err := e.exec.FinalLook(ctx, wf); err != nil {
			return StepResult{}, err
		}
	}
	if v, err = e.o.Ledger.View(ctx, wf); err != nil {
		return StepResult{}, err
	}
	n := e.left(v).n()
	if n > 0 || len(v.Live) > 0 {
		return StepResult{}, escalate("effects_left")
	}
	residue := []string{}
	for _, r := range v.Residue {
		residue = append(residue, string(r.Kind))
	}
	return e.move(ctx, wf, "roll_back", Facts{RemoteLeft: &n, Residue: residue}, nil)
}

func (e *Engine) undo(ctx context.Context, v *View, known map[string]bool) error {
	do := func(k Kind, a Args) error { _, err := e.do(ctx, v.ID, k, a); return err }
	// Each list is read right before its use, because a late request can arrive meanwhile.
	for _, id := range e.left(v).releases {
		if err := do(DeleteDraftRelease, Args{Release: id}); err != nil {
			return err
		}
	}
	for _, n := range e.left(v).pulls {
		if err := do(ClosePull, Args{Pull: n}); err != nil {
			return err
		}
	}
	for _, b := range e.left(v).branches {
		head := e.o.Service.BranchHead(b)
		// A commit that this workflow did not make belongs to somebody else. A person has to look at it.
		if c := e.o.Service.Commit(head); !known[head] && (c == nil || c.Workflow != v.ID) {
			return escalate("branch_has_foreign_commits")
		}
		if err := do(DeleteBranch, Args{Branch: b, ExpectedHead: head}); err != nil {
			return err
		}
	}
	// Something that this workflow made and somebody else already removed: record that it is gone.
	now, err := e.o.Ledger.View(ctx, v.ID)
	if err != nil {
		return err
	}
	for _, x := range now.Live {
		_, id, _ := strings.Cut(x.Target, ":")
		n, _ := atoi(id)
		switch x.Kind {
		case CreateDraftRelease:
			err = do(DeleteDraftRelease, Args{Release: n})
		case CreateDraftPull:
			err = do(ClosePull, Args{Pull: n})
		case CreateBranch:
			err = do(DeleteBranch, Args{Branch: id, ExpectedHead: v.Head})
		}
		if err != nil {
			return err
		}
	}
	return nil
}
