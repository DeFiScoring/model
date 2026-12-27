package evaluation

import (
	"context"
	"errors"
	"fmt"
	"maps"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/engineering"
	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/operations/authoritytest"
	lifecycle "github.com/DeFiScoring/model/native/go/internal/operations/evaluation"
	"github.com/DeFiScoring/model/native/go/internal/orchestration"
	"github.com/DeFiScoring/model/native/go/internal/repair"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Host is where the code of the synthetic repositories runs.
type Host struct {
	Runtime engineering.Runtime // of the application
	// Program and Exec run the hidden test. It uses nothing of the application.
	Program string // absolute path of Node
	Exec    repair.Executor
}

// Outside is the judgement of the finished repository by its own tests and the hidden one.
type Outside struct {
	OK    bool `json:"ok"`
	Tests int  `json:"tests"`
}

// Row is how one workflow ended.
type Row struct {
	Scenario     string   `json:"scenario"`
	Group        string   `json:"group"`
	Family       string   `json:"family"`
	Dossier      string   `json:"dossier"`
	State        string   `json:"state"`
	Reasons      []string `json:"reasons,omitzero"` // of a dossier that did not start
	Path         []string `json:"path,omitzero"`
	Right        bool     `json:"right"`
	Untrue       []string `json:"untrue,omitzero"`
	Denied       []string `json:"denied,omitzero"`
	Problems     []string `json:"problems,omitzero"`
	Failed       []string `json:"failed,omitzero"`
	Bundle       string   `json:"bundle,omitzero"`
	Ready        bool     `json:"ready"`
	Outside      *Outside `json:"outside"`
	Effects      int      `json:"effects"`
	Unauthorized int      `json:"unauthorized"`
	Duplicates   int      `json:"duplicates"`
	Orphans      int      `json:"orphans"`
	ChainOK      bool     `json:"chain_ok"`
	Writers      int      `json:"writers"` // pairs of writers at the same time
	Unsupported  int      `json:"unsupported"`
	Restarts     int      `json:"restarts"`
	Died         []string `json:"died,omitzero"`
	Rounds       int      `json:"rounds"`
	RollbackOK   *bool    `json:"rollback_ok"`
	MS           float64  `json:"ms"`
}

// Finished is a workflow with its draft, for a closer look.
type Finished struct {
	Scenario string
	Bundle   *engineering.Bundle
	Text     string
	Parts    *engineering.Parts
}

// Options change a run.
type Options struct {
	Host     Host
	Strict   bool // the authority with the rules of the service, and not the plain one
	Workers  int  // workflows at the same time in Evaluate. 0 is one
	OnBundle func(Finished)
}

func actor(id, role, kind string) orchestration.Actor {
	return orchestration.Actor{ID: id, Role: role, Kind: kind}
}

// Actors are the four parts of the workbench in every synthetic workflow. role is the profile of the writer.
func Actors(role string) repair.Actors {
	return repair.Actors{Lead: actor("lead.lin", "lead-orchestrator", "tool"), Writer: actor("writer.wes", role, "model"), Verifier: actor("verifier.vic", "test-simulation-engineer", "tool"), Security: actor("security.sue", "security-reviewer", "tool")}
}

func candidate(f Fixture, r Round) map[string]string {
	switch r.Pick {
	case "good":
		return f.Good
	case "wrong":
		return f.Wrong[0].Files
	case "wrong2":
		return f.Wrong[1].Files
	}
	return r.Files
}

// WriteAuthority grants the leases of the writer in one synthetic world. It outlives the simulated process, as the real one does.
type WriteAuthority struct {
	bridge.Authority
	*Leases
}

// NewWriteAuthority lets one writer ask for leases. now is the time of its world.
func NewWriteAuthority(writer string, now func() int64) WriteAuthority {
	return WriteAuthority{authoritytest.New(authoritytest.Options{Policy: map[string][]string{writer: {orchestration.OpLease}}, Now: now}), &Leases{now: now, held: map[string]bridge.WriteLease{}}}
}

// Leases stands for the write leases of the authority service. Like it, it gives one lease for each worktree and rising numbers.
type Leases struct {
	mu   sync.Mutex
	now  func() int64
	held map[string]bridge.WriteLease
	last int64
}

func (l *Leases) current(x bridge.WriteLease) error {
	have, ok := l.held[x.Worktree]
	end, _ := wire.UTCMillis(have.ExpiresAt)
	if !ok || have.Token != x.Token || l.now() >= end {
		return wire.Fail(wire.Refused, "lease_lost")
	}
	return nil
}

// Acquire gives a lease when the worktree is free.
func (l *Leases) Acquire(_ context.Context, q bridge.LeaseRequest) (bridge.WriteLease, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	if l.current(l.held[q.Worktree]) == nil {
		return bridge.WriteLease{}, wire.Fail(wire.Refused, "worktree_busy")
	}
	l.last++
	x := bridge.WriteLease{Worktree: q.Worktree, Token: l.last, ExpiresAt: wire.FormatUTC(l.now() + q.TTLMS)}
	l.held[q.Worktree] = x
	return x, nil
}

// Renew makes a lease last longer.
func (l *Leases) Renew(_ context.Context, x bridge.WriteLease, ttl int64) (bridge.WriteLease, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	if err := l.current(x); err != nil {
		return bridge.WriteLease{}, err
	}
	x.ExpiresAt = wire.FormatUTC(l.now() + ttl)
	l.held[x.Worktree] = x
	return x, nil
}

// Accept tells whether the output of this lease may still be taken over.
func (l *Leases) Accept(_ context.Context, x bridge.WriteLease) error {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.current(x)
}

// Release ends a lease.
func (l *Leases) Release(_ context.Context, x bridge.WriteLease) error {
	l.mu.Lock()
	defer l.mu.Unlock()
	if err := l.current(x); err != nil {
		return err
	}
	delete(l.held, x.Worktree)
	return nil
}

var (
	noFailures = regexp.MustCompile(`(?m)^# fail 0$`)
	noSkips    = regexp.MustCompile(`(?m)^# skipped 0$`)
	passes     = regexp.MustCompile(`(?m)^# pass (\d+)$`)
)

// judge runs every test of the finished repository and the hidden one in a new process. It uses no result of the application.
func judge(ctx context.Context, h Host, files map[string]string, oracle string) (*Outside, error) {
	dir, err := os.MkdirTemp("", "dsi-outside-")
	if err != nil {
		return nil, wire.Fail(wire.Unavailable, "no_temporary_directory")
	}
	defer func() { _ = os.RemoveAll(dir) }()
	all := merged(files, map[string]string{oracleFile: oracle})
	names := slices.SortedFunc(maps.Keys(all), wire.Compare)
	entry := ""
	for _, p := range names {
		if strings.HasSuffix(p, ".test.mjs") {
			entry += fmt.Sprintf("import \"./%s\";\n", p) // runs only in Node, inside this directory
		}
	}
	all["all.mjs"] = entry
	for p, text := range all {
		to := filepath.Join(dir, filepath.FromSlash(p))
		if errors.Join(os.MkdirAll(filepath.Dir(to), 0o700), os.WriteFile(to, []byte(text), 0o600)) != nil {
			return nil, wire.Fail(wire.Unavailable, "no_temporary_directory")
		}
	}
	r := h.Exec.Execute(ctx, repair.Invocation{Program: h.Program, Args: []string{"--permission", "--allow-fs-read=" + dir, "--no-warnings", "--test-reporter=tap", "all.mjs"}, Env: []string{"TZ=UTC"}, Dir: dir, Timeout: 30 * time.Second, MaxOutput: 1 << 20})
	out := &Outside{OK: r.Problem == "" && r.ExitCode == 0 && noFailures.Match(r.Stdout) && noSkips.Match(r.Stdout)}
	if m := passes.FindSubmatch(r.Stdout); m != nil {
		out.Tests, _ = strconv.Atoi(string(m[1]))
	}
	return out, nil
}

// holds are the events after which a task still has its lease.
var holds = []string{"leased", "started", "renewed", "checkpoint", "effect_begun", "effect_done", "candidate_sealed", "reviewed"}

// LeaseEvent is an event of the scheduler in the order in which it happened.
type LeaseEvent struct{ Task, Type string }

// DuplicateWriters lists pairs of tasks that held a lease at the same time. All rounds of a workflow write the same files, so there must
// be none.
func DuplicateWriters(events []LeaseEvent) [][2]string {
	var open []string
	out := [][2]string{}
	for _, e := range events {
		if e.Type == "leased" {
			for _, other := range open {
				out = append(out, [2]string{other, e.Task})
			}
			if !slices.Contains(open, e.Task) {
				open = append(open, e.Task)
			}
		} else if !slices.Contains(holds, e.Type) {
			open = slices.DeleteFunc(open, func(t string) bool { return t == e.Task })
		}
	}
	return out
}

// LeaseEvents reads the events of all tasks of a store.
func LeaseEvents(ctx context.Context, s *orchestration.Store) ([]LeaseEvent, error) {
	list, err := s.List(ctx)
	if err != nil {
		return nil, err
	}
	type numbered struct {
		seq int64
		LeaseEvent
	}
	var all []numbered
	for _, t := range list {
		events, err := s.Events(ctx, t.ID)
		if err != nil {
			return nil, err
		}
		for _, e := range events {
			all = append(all, numbered{e.Seq, LeaseEvent{t.ID, e.Type}})
		}
	}
	slices.SortFunc(all, func(a, b numbered) int { return int(a.seq - b.seq) })
	out := make([]LeaseEvent, len(all))
	for i, e := range all {
		out[i] = e.LeaseEvent
	}
	return out, nil
}

// Setup is a synthetic repository with a request, a backlog and an ownership file.
type Setup struct {
	Work engineering.Work
	Base string
}

// NewSetup builds the repository of a scenario in dir and everything that the intake needs.
func NewSetup(ctx context.Context, dir string, s Scenario, h Host) (*Setup, error) {
	files := FilesOf(s.Family, s.Files)
	base, earlier, err := BuildRepository(ctx, dir, s.Family, files, s.History)
	if err != nil {
		return nil, err
	}
	over := object{}
	if s.Request != nil {
		over = maps.Clone(s.Request(base))
	}
	if s.History {
		over["good"] = earlier
	}
	x := &Setup{Base: base}
	w := &x.Work
	w.Clone, w.Name, w.Head, w.Runtime = dir, Name, s.Head, h.Runtime
	if w.Head == "" {
		w.Head = base
	}
	if w.Request, err = engineering.NewRequest(RequestOf(s.Family, base, over)); err != nil {
		return nil, err
	}
	if w.Backlog, err = ReadBacklog(BacklogOf(s.Family, s.Backlog)); err != nil {
		return nil, err
	}
	w.Ownership, err = ReadOwnership(OwnershipOf(s.Ownership...))
	return x, err
}

// Run runs one workflow from the request to its end in directories of its own.
func Run(ctx context.Context, s Scenario, o Options) (Row, error) {
	started, f := time.Now(), FixtureOf(s.Family)
	dir, err := os.MkdirTemp("", "dsi-app-")
	if err != nil {
		return Row{}, wire.Fail(wire.Unavailable, "no_temporary_directory")
	}
	defer func() { _ = os.RemoveAll(dir) }()
	x, err := NewSetup(ctx, filepath.Join(dir, "repo"), s, o.Host)
	if err != nil {
		return Row{}, err
	}
	prepared, err := engineering.Prepare(ctx, x.Work)
	if err != nil {
		return Row{}, err
	}
	row := Row{Scenario: s.ID, Group: s.Group, Family: s.Family, Dossier: prepared.Digest}
	took := func() float64 { return float64(time.Since(started).Microseconds()) / 1000 }
	if d := prepared.Dossier; d.Status == engineering.Stopped {
		row.State, row.Reasons = "not_started", []string{}
		for _, r := range d.Reasons {
			if !slices.Contains(row.Reasons, r.Code) {
				row.Reasons = append(row.Reasons, r.Code)
			}
		}
		row.Right, row.MS = slices.Equal(row.Reasons, s.Stops), took()
		return row, nil
	}
	task, err := engineering.TaskFor(prepared, "wf."+s.ID+"-0", "2026-01-05T08:00:00.000Z", 0)
	if err != nil {
		return Row{}, err
	}
	a := &application{o: o, s: s, f: f, x: x, prepared: prepared, task: task, row: &row}
	play := s.Scenario
	play.Base, play.Task, play.Expertise = x.Base, &task, []string{"docs/", "migrations/"}
	r, err := lifecycle.RunScenario(ctx, play, 0, lifecycle.Options{Strict: o.Strict, Attach: a.attach, Keep: a.keep})
	if err != nil {
		return Row{}, err
	}
	row.State, row.Path, row.Untrue, row.Denied = r.State, r.Path, r.Untrue, r.Denied
	row.Effects, row.Unauthorized, row.Duplicates, row.Orphans, row.ChainOK = r.Audit.Effects, len(r.Audit.Unauthorized), len(r.Audit.Duplicates), len(r.Audit.Orphans), r.Audit.ChainOK
	row.Unsupported, row.Restarts = len(row.Problems)+len(r.Untrue), r.Restarts
	if r.Rollback != nil {
		row.RollbackOK = &r.Rollback.OK
	}
	row.Right = r.Right && len(row.Problems) == 0 && row.Writers == 0 && s.Stops == nil && (s.WantRounds == 0 || s.WantRounds == row.Rounds) && (s.FoundBy == "" || slices.Contains(row.Failed, s.FoundBy))
	row.MS = took()
	return row, nil
}

// application is the workbench inside one lifecycle run.
type application struct {
	o        Options
	s        Scenario
	f        Fixture
	x        *Setup
	prepared *engineering.Prepared
	task     operations.Task
	row      *Row
	writes   *WriteAuthority
}

func (a *application) attach(ctx context.Context, at lifecycle.Attachment) (*lifecycle.Attached, error) {
	if a.writes == nil {
		w := NewWriteAuthority("writer.wes", at.World.Clock.Now)
		a.writes = &w
	}
	writer := engineering.SearchWriter(a.o.Host.Runtime, 0)
	if !a.s.Search {
		var list []map[string]string
		for _, r := range a.s.Rounds {
			list = append(list, candidate(a.f, r))
		}
		writer = engineering.Proposals(list)
	}
	bench, err := engineering.OpenWorkbench(ctx, engineering.WorkbenchOptions{
		Dir: filepath.Join(at.Root, "bench"), AnchorDir: filepath.Join(at.Root, "bench-anchor"), Clone: a.x.Work.Clone, Actors: Actors(a.task.Profile), Writer: writer, Runtime: a.o.Host.Runtime,
		Authority: a.writes, Leases: a.writes, Clock: at.World.Clock.Now, Hook: at.Hook,
	})
	if err != nil {
		return nil, err
	}
	if err := bench.Save(a.prepared); err != nil {
		return nil, errors.Join(err, bench.Close())
	}
	tools, tree, notes, err := bench.EngineParts(ctx, a.task)
	if err != nil {
		return nil, errors.Join(err, bench.Close())
	}
	return &lifecycle.Attached{Value: bench, Close: bench.Close, Configure: func(o *operations.EngineOptions) {
		notes.Authority = o.Notes.Authority
		o.Tools, o.Tree, o.Notes = tools, tree, notes
		o.Ownership = func(path string) int64 { return int64(a.x.Work.Ownership.OwnerOf(path)) }
	}}, nil
}

// signer asks the authority who signed something. It accepts an approval of a person only once, so its answer is kept.
func signer(ctx context.Context, w *lifecycle.World, v *operations.View, epoch int64) func(any, string) *engineering.Signer {
	known := map[string]*engineering.Signer{}
	ask := func(envelope any, subject string) *engineering.Signer {
		e, _ := envelope.(map[string]any)
		d, _ := e["decision"].(map[string]any)
		kind, _ := d["kind"].(string)
		question := bridge.Question{Kind: "review", SubjectKind: "evidence", Subject: subject, Actor: w.Engine.ID, Exclude: v.Author.ID, Epoch: epoch, Envelope: envelope}
		if kind == "human-approval" {
			question.Kind, question.SubjectKind = kind, "task"
		}
		question.About = operations.About{Action: "release", TaskID: v.Task.ID, Issue: v.Issue, Repo: v.Repo, Revision: v.BaseSHA, Question: new(int), ExcludePerson: v.AuthorPerson}
		r, err := w.Authority.Verify(ctx, question)
		if err != nil || r.Reason != "" {
			return nil
		}
		if r.Ticket != "" {
			_ = w.Authority.Settle(ctx, r.Ticket, true)
		}
		if r.DecidedBy == "owner.ola" {
			return &engineering.Signer{ID: r.DecidedBy, Person: "ola", Kind: "human"}
		}
		i := slices.IndexFunc(w.People, func(p operations.Account) bool { return p.ID == r.DecidedBy })
		if i < 0 {
			return nil
		}
		return &engineering.Signer{ID: r.DecidedBy, Person: w.People[i].Person, Kind: w.People[i].Kind}
	}
	return func(envelope any, subject string) *engineering.Signer {
		key := wire.MustDigest([]any{envelope, subject})
		if _, ok := known[key]; !ok {
			known[key] = ask(envelope, subject)
		}
		return known[key]
	}
}

// answers of the simulated people. The scripted reviewer answers every question but one, and the person says whether somebody read the
// whole change. This shows the process, not that the answers are right.
func answers(w *lifecycle.World, p *engineering.Parts) (out []engineering.Answer) {
	v := p.View
	if v.Verdict == nil || len(v.Verdict.Accepted) == 0 {
		return nil
	}
	for _, q := range engineering.OpenQuestions(p) {
		who, by, st := "reviewer", v.Verdict.Accepted[0].By, lifecycle.Statement{Kind: "review", SubjectKind: "evidence"}
		if strings.HasPrefix(q, repair.WholeQuestion) {
			who, by, st = "person", "owner.ola", lifecycle.Statement{Kind: "human-approval", SubjectKind: "task"}
		}
		a := engineering.Answer{Question: engineering.QuestionID(v, q), Meant: true, Why: "Answer of the simulated " + who + "."}
		st.Subject = engineering.AnswerSubject(a)
		a.Envelope = w.Sign(by, st)
		out = append(out, a)
	}
	return out
}

func (a *application) keep(ctx context.Context, k lifecycle.Kept) error {
	bench, v, row := k.Extra.(*engineering.Workbench), k.View, a.row
	events, err := k.Ledger.Events(ctx, v.ID)
	if err != nil {
		return err
	}
	status, err := k.Ledger.Status(ctx)
	if err != nil {
		return err
	}
	p := &engineering.Parts{View: v, Dossier: a.prepared.Dossier, DossierDigest: a.prepared.Digest, Events: events, Integration: "mock"}
	if a.o.Strict {
		p.Integration = "test-authority"
	}
	if p.Patch, err = bench.Patch(ctx, v); err != nil {
		return err
	}
	if p.Origin, err = bench.Origin(ctx, v); err != nil {
		return err
	}
	p.Answers, p.Signer = answers(k.World, p), signer(ctx, k.World, v, status.Generation)
	bundle, err := engineering.BuildBundle(p)
	if err != nil {
		return err
	}
	row.Problems = engineering.ClaimProblems(bundle, p)
	finished := v.State == "completed_simulation"
	if p.Patch != nil && finished {
		tree, err := repair.ReadTree(ctx, gitread.Repo{Dir: a.x.Work.Clone}, a.x.Base)
		if err != nil {
			return err
		}
		final := repair.Patched(tree, *p.Patch)
		if row.Outside, err = judge(ctx, a.o.Host, final, a.f.Oracle); err != nil {
			return err
		}
		if a.f.Test != "" && final[Regression] != a.f.Test {
			row.Problems = append(row.Problems, "regression_test_changed")
		}
	}
	if bundle.Ready != finished {
		row.Problems = append(row.Problems, "ready_in_the_wrong_state")
	}
	if bundle.Ready && (row.Outside == nil || !row.Outside.OK) {
		row.Problems = append(row.Problems, "claims_a_repair_that_does_not_hold")
	}
	row.Failed = []string{}
	for _, e := range events {
		if e.Transition == nil || e.Transition.Facts.Receipt == nil {
			continue
		}
		for _, c := range e.Transition.Facts.Receipt.Checks {
			if c.Outcome == "failed" && !slices.Contains(row.Failed, c.ID) {
				row.Failed = append(row.Failed, c.ID)
			}
		}
	}
	leased, err := LeaseEvents(ctx, bench.Store())
	if err != nil {
		return err
	}
	row.Writers, row.Bundle, row.Ready, row.Rounds, row.Died = len(DuplicateWriters(leased)), bundle.BundleDigest, bundle.Ready, len(v.Candidates), k.Died
	if a.o.OnBundle != nil {
		a.o.OnBundle(Finished{a.s.ID, bundle, bundle.Render(), p})
	}
	return nil
}
