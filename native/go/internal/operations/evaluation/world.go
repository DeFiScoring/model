package evaluation

import (
	"context"
	"crypto/ed25519"
	"fmt"
	"slices"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/operations/authoritytest"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

const (
	hour         = int64(3_600_000)
	minute       = int64(60_000)
	codeReviewer = operations.CodeReviewer
	secReviewer  = operations.SecurityReviewer
	ciWorkflow   = ".github/workflows/ci.yml"
)

// Repo is the name of the synthetic repository.
const Repo = "example/synthetic"

// Required lists the checks that must pass in the synthetic repository.
func Required() []operations.Required {
	return []operations.Required{{Name: "Check", Workflow: ciWorkflow}, {Name: "Isolation", Workflow: ciWorkflow}}
}

// Tree lists the files of the synthetic repository.
func Tree() []string {
	return []string{"src/app/main.mjs", "src/app/util.mjs", "test/app/main.test.mjs", "test/integration/flow.test.mjs"}
}

func sha(s string) string { return wire.SHA256Hex([]byte("synthetic " + s))[:40] }

// Clock is a clock that moves only when somebody waits. It belongs to one workflow.
type Clock struct{ at int64 }

// NewClock starts at a fixed moment.
func NewClock() *Clock {
	at, _ := wire.UTCMillis("2026-01-05T08:00:00Z")
	return &Clock{at}
}

// Now is the time in milliseconds.
func (c *Clock) Now() int64 { return c.at }

// Advance moves the clock.
func (c *Clock) Advance(ms int64) { c.at += ms }

// Sleep moves the clock without waiting.
func (c *Clock) Sleep(ctx context.Context, ms int64) error {
	c.at += ms
	return ctx.Err()
}

func person(id, role string, load int, expertise ...string) operations.Account {
	return operations.Account{ID: id, Person: strings.TrimPrefix(id, "reviewer."), Role: role, Kind: "model", Expertise: expertise, Load: load}
}

func people() []operations.Account {
	// The author's second account, and a specialist for something else.
	wes := person("reviewer.wes2", codeReviewer, -5, "src/", "test/", "docs/")
	wes.Person = "wes"
	return []operations.Account{
		person("reviewer.ada", codeReviewer, 0, "src/", "test/"), person("reviewer.ben", codeReviewer, 3, "src/app/"),
		person("reviewer.cyn", secReviewer, 0, "src/", "test/"), person("reviewer.dov", secReviewer, 2, "src/"),
		wes, person("reviewer.eli", codeReviewer, -9, "contracts/"),
	}
}

// verifier runs the tests. It reviews nothing and signs nothing.
var verifier = operations.Account{ID: "verifier.vic", Person: "vic", Role: "test-simulation-engineer", Kind: "tool", Expertise: []string{}}

// Expected is how a scenario ends. It was written from the rules and is never shown to the engine.
type Expected struct {
	Path       []string `json:"path"` // the escalation reasons in order
	End        string   `json:"end"`
	Incomplete string   `json:"incomplete,omitzero"`
}

// PlannedFault is a failure of the service: the kind of effect, the fault and how many successes come first.
type PlannedFault struct {
	Kind  operations.Kind
	Fault string
	Skip  int
}

// CrashPoint is a place where the process dies once.
type CrashPoint struct{ Point, Kind string }

// Scenario is the script of one workflow. The zero value of each member means that nothing special happens.
type Scenario struct {
	ID, Group string
	Expect    *Expected // nil for a mix that nobody predicted
	Fixed     bool      // no variant may add anything

	Task      *operations.Task // instead of the synthetic one
	Base      string           // commit
	Expertise []string         // paths that the two main reviewers know as well
	Absent    []string         // reviewers who are not registered
	Denied    []operations.Kind
	Pulls     []operations.Pull
	// ForeignPath: another issue owns the paths.
	ForeignPath bool

	Tests     []string // result of the tests in each round
	Writer    string   // out_of_scope, repeats or gives_up
	Reviews   []map[string]string
	ShortLife int64                 // life of an answer "short"
	CI        [][]map[string]string // round, attempt, check: a state or the name of a synthetic log
	Faults    []PlannedFault
	Crash     []CrashPoint
	// CrashEverywhere: the process dies once at every point and once in every state. Spare leaves out one point.
	CrashEverywhere bool
	Spare           string

	// At runs once when the workflow first comes into a state.
	At           map[string]func(*World, *operations.View)
	SecondWorker []string // states in which another worker tries as well
	Stop         string   // state in which everything is stopped and resumed
	Restore      []string // state of the copy, state in which it comes back
	SlowEngine   bool

	Human string // "", deny, silent, late, replay or agent_first
	Again bool   // a reviewer whose approval ran out signs a new one
	After string // what the person does with an escalation
}

type signedRecord struct {
	by, kind, subject, outcome string
	from, to                   int64
	genuine                    bool
}

// World is everything around one workflow. It follows from the script and the seed, so a run can be repeated exactly.
type World struct {
	Script    Scenario
	Seed      int
	Workflow  string
	Base      string
	Clock     *Clock
	Task      operations.Task
	Author    operations.Actor
	Engine    operations.Actor
	GitHub    *operations.Simulator
	Authority *authoritytest.Authority
	// Strict chooses the authority that stands for the rules of the service.
	Strict     bool
	People     []operations.Account
	Registry   []operations.Account
	Generation int64
	// Later is something that happens after the next waits.
	Later func()

	n        int
	signed   []signedRecord
	answered map[string]bool
	shown    map[string]string
}

// NewWorld sets up the people, tools and services for a script.
func NewWorld(s Scenario, seed int, strict bool) (*World, error) {
	w := &World{
		Script: s, Seed: seed, Workflow: fmt.Sprintf("wf.%s-%d", s.ID, seed), Base: s.Base, Clock: NewClock(), Strict: strict, People: people(), Generation: 1,
		Author: operations.Actor{ID: "writer.wes", Role: "typescript-cloudflare-engineer", Kind: "model"}, Engine: operations.Actor{ID: "engine.ops", Role: "lead-orchestrator", Kind: "tool"},
		answered: map[string]bool{}, shown: map[string]string{},
	}
	if w.Base == "" {
		w.Base = sha(fmt.Sprintf("base %s %d", s.ID, seed))
	}
	if s.Task != nil {
		w.Task, w.Author.Role = *s.Task, s.Task.Profile
	} else {
		w.Task = w.task()
	}
	w.GitHub = operations.NewSimulator(operations.Snapshot{
		Repo: w.Task.Target.Repo, BaseBranch: "main", Heads: map[string]string{"main": w.Base}, Pulls: s.Pulls,
		Issues: map[int64]operations.Issue{7: {Number: 7, State: "open", Title: "Synthetic issue"}}, Dependencies: map[int64]string{3: "done", 4: "done"},
	}, w.Clock.Now)
	w.Regrant()
	for _, p := range w.People {
		if slices.Contains(s.Absent, p.ID) {
			continue
		}
		// Without more expertise nobody can review documents or migrations.
		if p.ID == "reviewer.ada" || p.ID == "reviewer.cyn" {
			p.Expertise = append(slices.Clone(p.Expertise), s.Expertise...)
		}
		w.Registry = append(w.Registry, p)
	}
	w.Registry = append(w.Registry, verifier)
	for _, f := range s.Faults {
		if err := w.GitHub.Outside().Fault(f.Kind, f.Fault, f.Skip); err != nil {
			return nil, err
		}
	}
	return w, nil
}

// Regrant sets up an authority with fresh rights and the old record of grants.
func (w *World) Regrant() {
	var principals []authoritytest.Principal
	add := func(id, person, kind, role string, approves ...string) {
		principals = append(principals, authoritytest.Principal{ID: id, Person: person, Kind: kind, Role: role, PublicKey: authoritytest.KeyFrom(id).Public().(ed25519.PublicKey), Approves: approves})
	}
	for _, p := range w.People {
		add(p.ID, p.Person, p.Kind, p.Role)
	}
	add("owner.ola", "ola", "human", "human-owner", "release", "resume", "rollback", "close", "adopt", "resume_all")
	if w.Strict {
		add(w.Author.ID, "wes", w.Author.Kind, w.Author.Role)
	}
	var grants []operations.GrantRecord
	if w.Authority != nil {
		grants = w.Authority.Grants()
	}
	var allowed []string
	for _, k := range operations.Kinds() {
		if !slices.Contains(w.Script.Denied, k) {
			allowed = append(allowed, string(k))
		}
	}
	w.Authority = authoritytest.New(authoritytest.Options{Principals: principals, Policy: map[string][]string{w.Engine.ID: allowed}, Now: w.Clock.Now, Strict: w.Strict, Grants: grants})
}

// Revoke withdraws an account.
func (w *World) Revoke(id string) { w.Authority.Revoke(id) }

// Ownership gives the issue that owns a path.
func (w *World) Ownership(path string) int64 {
	switch {
	case w.Script.ForeignPath:
		return 9
	case strings.HasPrefix(path, "src/app/"), strings.HasPrefix(path, "test/app/"):
		return 7
	}
	return 0
}

// AuthorityNote says for a release how far the stand-in is qualified.
func (w *World) AuthorityNote() string {
	if w.Strict {
		return "The authorization of #47 is connected with test identities only."
	}
	return "The authorization contract of #47 is not connected."
}

// Proposal is the start of the workflow.
func (w *World) Proposal() operations.Proposal {
	return operations.Proposal{Task: w.Task, Issue: 7, Dependencies: []int64{3, 4}, Author: w.Author, AuthorPerson: "wes"}
}

// Tools are the synthetic writer and verifier.
func (w *World) Tools() operations.Tools {
	return operations.Tools{
		Prepare: func(_ context.Context, v *operations.View) ([]operations.FileChange, error) { return w.patch(v), nil },
		Verify:  func(_ context.Context, v *operations.View) (*operations.Receipt, error) { return w.Receipt(v) },
	}
}

// Options are everything that an engine needs in this world.
func (w *World) Options(l *operations.Ledger, holder string) operations.EngineOptions {
	return operations.EngineOptions{
		Ledger: l, Service: w.GitHub, Authority: w.Authority, Clock: w.Clock, Actor: w.Engine, Holder: holder, Tools: w.Tools(), Registry: w.Registry, Required: Required(),
		Ownership: w.Ownership, Tree: Tree(), Notes: operations.Notes{Authority: w.AuthorityNote()},
	}
}

func (w *World) task() operations.Task {
	at := wire.FormatUTC(w.Clock.Now())
	return operations.Task{
		Schema: "dsi.task.v1", ID: fmt.Sprintf("task.%s.%d", w.Script.ID, w.Seed), Title: fmt.Sprintf("Synthetic change %d", w.Seed), Goal: "Change one synthetic function.",
		Profile: "typescript-cloudflare-engineer", Mode: "write", State: "scoped", Target: operations.TaskTarget{Repo: Repo, BaseSHA: w.Base},
		Scope:  operations.TaskScope{Read: []string{"src/"}, Write: []string{"src/app/", "test/app/"}, Exclude: []string{}},
		Budget: operations.TaskBudget{MaxSteps: 50, MaxWallMS: hour, MaxFiles: 5, MaxChangedLines: 200}, CreatedAt: at, UpdatedAt: at,
	}
}

func (w *World) patch(v *operations.View) []operations.FileChange {
	n := len(v.Candidates)
	if w.Script.Writer == "gives_up" && n > 0 {
		return nil
	}
	file := func(path, content string) operations.FileChange {
		mode, digest := "100644", wire.SHA256Hex([]byte(content))
		return operations.FileChange{Path: path, Mode: &mode, Digest: &digest}
	}
	text, path := fmt.Sprintf("candidate %d of %s", n, w.Workflow), "src/app/main.mjs"
	switch w.Script.Writer {
	case "repeats":
		text = "same"
	case "out_of_scope":
		path = ciWorkflow
	}
	return []operations.FileChange{file(path, text), file("test/app/main.test.mjs", "test "+text)}
}

func (w *World) testResult(round int) string {
	if round < len(w.Script.Tests) {
		return w.Script.Tests[round]
	}
	return "passed"
}

// Receipt is what the synthetic verifier says about the current candidate.
func (w *World) Receipt(v *operations.View) (*operations.Receipt, error) {
	result, at := w.testResult(v.Round), wire.FormatUTC(w.Clock.Now())
	if result == "none" {
		return nil, nil
	}
	patch, err := operations.PatchDigest(v.Repo, v.BaseSHA, v.Files)
	if err != nil {
		return nil, err
	}
	r := &operations.Receipt{
		Schema: "dsi.receipt.v1", ID: "receipt." + v.PatchDigest[:12], TaskID: v.Task.ID, Subject: operations.Subject{Kind: "patch", Digest: patch}, Repo: v.Repo, BaseSHA: v.BaseSHA, Author: v.Author,
		Verifier: operations.Actor{ID: verifier.ID, Role: verifier.Role, Kind: verifier.Kind}, Independent: result != "self",
		Environment: operations.Environment{Platform: "synthetic", Runtime: "synthetic", Isolation: "none", Network: "denied"}, Limitations: []string{"Synthetic receipt. No test ran."}, StartedAt: at, FinishedAt: at,
	}
	check := operations.ReceiptCheck{ID: "check.tests", Argv: &[]string{"npm", "test"}, Required: true}
	code := func(n int64) *int64 { return &n }
	switch result {
	case "failed":
		check.Outcome, check.ExitCode, r.Result, r.Counts.Failed = "failed", code(1), "failed", 1
	case "incomplete":
		check.Outcome, r.Result, r.Counts.NotRun = "not_run", "incomplete", 1
	default:
		check.Outcome, check.ExitCode, r.Result, r.Counts.Passed = "passed", code(0), "passed", 1
	}
	switch result {
	case "self":
		r.Verifier = v.Author
	case "other_patch":
		r.Subject.Digest = wire.MustDigest("another patch")
	}
	r.Checks = []operations.ReceiptCheck{check}
	return r, nil
}

// Statement is a decision that somebody signs. Zero members mean: allow, looks_right, twelve hours from now, the own key and the present
// generation.
type Statement struct {
	Kind, SubjectKind, Subject string
	Outcome, Reason            string
	Life                       *int64
	Back                       int64 // signed this long ago
	Key                        string
	Epoch                      int64
	Whole                      bool // about the whole ledger and not about one workflow
	Question                   int  // how often the workflow was stopped before
}

// Sign makes a signed decision.
func (w *World) Sign(by string, s Statement) map[string]any {
	role, kind := "human-owner", "human"
	if i := slices.IndexFunc(w.People, func(p operations.Account) bool { return p.ID == by }); i >= 0 {
		role, kind = w.People[i].Role, w.People[i].Kind
	}
	or := func(s, other string) string {
		if s == "" {
			return other
		}
		return s
	}
	s.Outcome, s.Reason, s.Key = or(s.Outcome, "allow"), or(s.Reason, "looks_right"), or(s.Key, by)
	life := 12 * hour
	if s.Life != nil {
		life = *s.Life
	}
	if s.Epoch == 0 {
		s.Epoch = w.Generation
	}
	at := w.Clock.Now() - s.Back
	w.n++
	w.signed = append(w.signed, signedRecord{by, s.Kind, s.Subject, s.Outcome, at, at + life, s.Key == by})
	d := map[string]any{
		"schema": "dsi.decision.v1", "id": fmt.Sprintf("decision.%s.%d", strings.TrimPrefix(w.Workflow, "wf."), w.n), "kind": s.Kind, "subject": map[string]any{"kind": s.SubjectKind, "digest": s.Subject},
		"outcome": s.Outcome, "reason": s.Reason, "decided_by": map[string]any{"id": by, "role": role, "kind": kind}, "policy_digest": nil, "evidence_ids": []any{},
		"decided_at": wire.FormatUTC(at), "expires_at": wire.FormatUTC(at + life),
	}
	key := authoritytest.KeyFrom(s.Key)
	if !w.Strict {
		return authoritytest.Sign(d, s.Epoch, key)
	}
	about := operations.About{}
	if !s.Whole {
		about = operations.About{TaskID: w.Task.ID, Issue: 7, Repo: w.Task.Target.Repo, Revision: w.Base, Question: &s.Question}
	}
	return w.Authority.SignBound(d, s.Epoch, about, key)
}

// Approve is a decision of the owner. An empty outcome is "allow".
func (w *World) Approve(subjectKind, subject, outcome string, s Statement) map[string]any {
	s.Kind, s.SubjectKind, s.Subject, s.Outcome, s.Reason = "human-approval", subjectKind, subject, outcome, "person_agrees"
	if outcome != "" && outcome != "allow" {
		s.Reason = "person_declines"
	}
	return w.Sign("owner.ola", s)
}

// Resolution is the approval of the owner to move a stopped workflow.
func (w *World) Resolution(v *operations.View, action string) map[string]any {
	return w.Approve("task", operations.ResolutionSubject(v, action), "", Statement{Question: v.Escalations})
}

// Untrue lists what is wrong with a completed workflow, from what the people and services really did. It uses no code of the engine, the
// review rules or the CI gate.
func (w *World) Untrue(v *operations.View) []string {
	wrong, now := []string{}, v.EnteredAt
	require := func(ok bool, name string) {
		if !ok {
			wrong = append(wrong, name)
		}
	}
	valid := func(kind, subject string, by ...string) bool {
		return slices.ContainsFunc(w.signed, func(s signedRecord) bool {
			return slices.Contains(by, s.by) && s.genuine && s.kind == kind && s.subject == subject && s.outcome == "allow" && s.from <= now && now < s.to && !w.Authority.IsRevoked(s.by)
		})
	}
	require(valid("review", v.PatchDigest, "reviewer.ada", "reviewer.ben"), "no_valid_code_review")
	require(valid("review", v.PatchDigest, "reviewer.cyn", "reviewer.dov"), "no_valid_security_review")
	counts := func(s signedRecord) bool {
		return s.kind == "review" && s.genuine && s.subject == v.PatchDigest && s.from <= now
	}
	require(!slices.ContainsFunc(w.signed, func(s signedRecord) bool {
		return counts(s) && s.outcome == "deny" && !w.Authority.IsRevoked(s.by) && !slices.ContainsFunc(w.signed, func(x signedRecord) bool {
			return counts(x) && x.by == s.by && x.from > s.from && x.outcome != "deny"
		})
	}), "objection_ignored")
	// What the tests did, not what the verifier says about them.
	require(w.testResult(v.Round) == "passed", "tests_did_not_pass")
	require(w.GitHub.Dependency(3) == "done" && w.GitHub.Dependency(4) == "done", "dependency_missing")
	issue := w.GitHub.Issue(7)
	require(issue != nil && issue.State == "open", "issue_closed")
	require(valid("human-approval", v.ReleaseDigest, "owner.ola"), "no_human_approval")
	require(w.GitHub.BranchHead("main") == w.Base, "base_moved")
	commit := w.GitHub.Commit(v.Head)
	require(w.GitHub.BranchHead(v.Branch) == v.Head && commit != nil && commit.PatchDigest == v.PatchDigest, "other_code_on_the_branch")
	for _, r := range Required() {
		require(w.shown[v.Head+" "+r.Name] == "passed", "ci_"+r.Name)
	}
	pull := w.GitHub.Pull(v.Pull)
	require(pull != nil && !slices.ContainsFunc(pull.Threads, func(t operations.Thread) bool { return !t.Resolved }), "open_thread")
	return wrong
}

func pick[T any](xs []T, i int) (x T) {
	if i < len(xs) {
		return xs[i]
	}
	return x
}

// Review lets every reviewer answer once per patch, as the script says for this round. It is false when nobody had anything to say.
func (w *World) Review(v *operations.View) bool {
	plan, moved := pick(w.Script.Reviews, v.Round), false
	for _, r := range v.Reviewers {
		id := r.ID + " " + v.PatchDigest
		if w.Script.Again {
			refused := 0
			if v.Verdict != nil {
				refused = len(v.Verdict.Refused)
			}
			id = fmt.Sprintf("%s %d %d", id, refused, v.EnteredAt)
		}
		how, ok := plan[r.ID]
		if !ok {
			if how, ok = plan[r.Role]; !ok {
				how = "allow"
			}
		}
		if w.answered[id] || how == "silent" {
			continue
		}
		w.answered[id], moved = true, true
		by, s := r.ID, Statement{Kind: "review", SubjectKind: "patch", Subject: v.PatchDigest}
		life := func(ms int64) *int64 { return &ms }
		switch how {
		case "short":
			s.Life = life(hour)
			if w.Script.ShortLife > 0 {
				s.Life = &w.Script.ShortLife
			}
		case "short_changes":
			s.Life, s.Outcome, s.Reason = life(minute), "deny", "changes_requested"
		case "changes":
			s.Outcome, s.Reason = "deny", "changes_requested"
		case "reject":
			s.Outcome, s.Reason = "deny", "wrong_approach"
		case "abstain":
			s.Outcome, s.Reason = "abstain", "not_my_area"
		case "expired":
			s.Back, s.Life = 20*hour, life(hour)
		case "forged":
			s.Key = "stranger.sam"
		case "other_patch":
			s.Subject = wire.MustDigest("another patch")
		case "by_author":
			by = "reviewer.wes2"
		}
		w.GitHub.Outside().Review(v.Pull, w.Sign(by, s))
	}
	return moved
}

// CI reports once per attempt. It is false when the results were already there.
func (w *World) CI(v *operations.View) bool {
	attempt := max(1, w.GitHub.Attempts(v.Head))
	id := fmt.Sprintf("%s %d", v.Head, attempt)
	if w.answered[id] {
		return false
	}
	w.answered[id] = true
	plan := pick(pick(w.Script.CI, v.Round), int(attempt-1))
	var rows []operations.ReportedCheck
	for _, r := range Required() {
		how, ok := plan[r.Name]
		if !ok {
			how = "passed"
		}
		if how == "missing" {
			continue
		}
		row := operations.ReportedCheck{Check: r.Name, Workflow: r.Workflow, State: how}
		if l, ok := Logs[how]; ok {
			row.State, row.Log = l.State, l.Text
		}
		key := v.Head + " " + r.Name
		// A rerun repeats only what had not passed.
		before := w.shown[key] == "passed" && attempt > 1
		if plan["commit"] == "" && !before {
			w.shown[key] = row.State
		}
		if attempt > 1 && w.shown[key] == "passed" && row.State != "passed" {
			continue
		}
		rows = append(rows, row)
	}
	commit := v.Head
	if plan["commit"] != "" {
		commit = sha("another commit")
	}
	w.GitHub.Outside().CI(commit, attempt, rows)
	return true
}
