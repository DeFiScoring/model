package engineering

import (
	"context"
	"errors"
	"fmt"
	"maps"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/index"
	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/orchestration"
	"github.com/DeFiScoring/model/native/go/internal/repair"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// The writer and the verifier behind the lifecycle (#51). Every candidate is made under a lease of the scheduler (#16) and of the authority,
// sealed there, and verified from Git objects. One digest names the patch in the scheduler, the lifecycle, the receipt and every review.

// QuestionPrefix starts a limitation of the receipt that asks a reviewer something. The bundle lists these on their own.
const QuestionPrefix = "Question for the reviewers: "

// WriterTTL is the time of the leases of a writer. They are not renewed: a writer that takes longer loses its work.
const WriterTTL = 5 * time.Minute

// writeBytes is reserved for what the writer writes. Nobody measures it, so all of it is charged.
const writeBytes = 1 << 20

const dossierPrefix = "dossier."

// FilesOf is the form of a patch that the lifecycle uses.
func FilesOf(p repair.Patch) []operations.FileChange {
	out := make([]operations.FileChange, len(p.Files))
	for i, f := range p.Files {
		digest := wire.SHA256Hex([]byte(f.After))
		out[i] = operations.FileChange{Path: f.Path, Mode: &f.Mode, Digest: &digest}
	}
	return out
}

// SealOf is the digest of a patch for the scheduler, the lifecycle and the reviewers.
func SealOf(p repair.Patch) (string, error) {
	return operations.PatchDigest(p.Repo, p.BaseSHA, FilesOf(p))
}

func readPatch(body any) (repair.Patch, error) {
	var p repair.Patch
	b, err := wire.Canonical(body)
	if err == nil {
		err = wire.Decode(b, &p)
	}
	if err != nil {
		return p, wire.Fail(wire.Usage, "invalid_patch")
	}
	return p, nil
}

// convert goes between two types of one contract. Nothing may get lost on the way.
func convert[T any](v any) (out T, err error) {
	b, err := wire.Canonical(v)
	if err == nil {
		err = wire.Decode(b, &out)
	}
	if err != nil {
		return out, wire.Fail(wire.Internal, "contract_types_differ")
	}
	return out, nil
}

// TaskFor is the task of the lifecycle for a ready dossier. The budget comes from the family, not from the request. Without tokens no
// model can write.
func TaskFor(p *Prepared, workflow, at string, maxTokens int64) (operations.Task, error) {
	d := p.Dossier
	if d.Schema != DossierSchema || d.Status != Ready || d.Issue == nil {
		return operations.Task{}, wire.Fail(wire.Refused, "dossier_not_ready")
	}
	f, err := FamilyOf(d.Request.Family)
	if err != nil {
		return operations.Task{}, err
	}
	profile, err := orchestration.ProfileFor(f.Work, orchestration.Write)
	if err != nil {
		return operations.Task{}, err
	}
	title := cut(d.Issue.Title, 200)
	if title == "" {
		title = "Untitled"
	}
	t := operations.Task{
		Schema: "dsi.task.v1", ID: "task." + strings.TrimPrefix(workflow, "wf."), Title: title, Goal: fmt.Sprintf("%s: meet the acceptance criteria of issue %d.", f.Label, d.Issue.Number), Profile: profile, Mode: orchestration.Write, State: orchestration.Scoped,
		Target: operations.TaskTarget{Repo: d.Repo, BaseSHA: d.BaseSHA}, Scope: operations.TaskScope{Read: sorted(slices.Concat(d.Request.Write, d.Request.files())), Write: d.Request.Write, Exclude: []string{}},
		DependsOn: []string{}, EvidenceIDs: []string{dossierPrefix + p.Digest}, MissingEvidence: []string{},
		Budget: operations.TaskBudget{MaxSteps: 50, MaxWallMS: 3600_000, MaxTokens: maxTokens, MaxFiles: int64(f.Limits.MaxFiles), MaxChangedLines: int64(f.Limits.MaxChangedLines)}, CreatedAt: at, UpdatedAt: at,
	}
	return t, wire.AssertContract("task", t)
}

// WorkbenchOptions are what a workbench works with. The writer and the reviewers must be different actors.
type WorkbenchOptions struct {
	Dir       string // dossiers and tasks
	AnchorDir string // outside the backup of Dir
	Clone     string
	Actors    repair.Actors
	Writer    Writer // nil takes the deterministic search
	Runtime   Runtime
	Authority bridge.Authority // nil refuses every candidate
	Leases    bridge.Leases    // nil refuses every candidate
	Clock     func() int64     // milliseconds
	// Stopped gives a code such as "halted", or "". It is asked before every lease and before a candidate is sealed.
	Stopped func(context.Context) string
	Wait    time.Duration // for a busy worktree. 0 is 30 seconds
	Workers int           // test processes at the same time. 0 chooses
	// Hook is called at the points where a process can die. Its error ends the step at once and cleans nothing up.
	Hook operations.Hook
}

// Workbench gives the lifecycle its writer and its verifier.
type Workbench struct {
	o     WorkbenchOptions
	dir   string
	store *orchestration.Store

	mu      sync.Mutex
	opened  map[string]*openDossier
	indexes map[string]*index.Index
}

type openDossier struct {
	dossier *Dossier
	tree    repair.Tree
	good    *repair.Tree
	files   map[string]string // the tree with the regression test
}

// OpenWorkbench opens the store of the tasks. The caller closes it.
func OpenWorkbench(ctx context.Context, o WorkbenchOptions) (*Workbench, error) {
	ids := map[string]bool{}
	for _, a := range []orchestration.Actor{o.Actors.Lead, o.Actors.Writer, o.Actors.Verifier, o.Actors.Security} {
		ids[operations.Plain(a.ID)] = true
	}
	if len(ids) != 4 || ids[""] {
		return nil, wire.Fail(wire.Refused, "writer_and_verifier_must_differ")
	}
	if o.Runtime == nil || o.Clock == nil {
		return nil, wire.Fail(wire.Usage, "workbench_not_configured")
	}
	if o.Authority == nil {
		o.Authority = bridge.None{}
	}
	if o.Leases == nil {
		o.Leases = bridge.None{}
	}
	if o.Writer == nil {
		o.Writer = SearchWriter(o.Runtime, o.Workers)
	}
	if o.Stopped == nil {
		o.Stopped = func(context.Context) string { return "" }
	}
	if o.Hook == nil {
		o.Hook = func(string, string) error { return nil }
	}
	if o.Wait == 0 {
		o.Wait = 30 * time.Second
	}
	w := &Workbench{o: o, dir: filepath.Join(o.Dir, "dossiers"), opened: map[string]*openDossier{}, indexes: map[string]*index.Index{}}
	for _, d := range []string{w.dir, o.AnchorDir} {
		if os.MkdirAll(d, 0o700) != nil {
			return nil, wire.Fail(wire.Unavailable, "store_not_writable")
		}
	}
	var err error
	w.store, err = orchestration.Open(ctx, filepath.Join(o.Dir, "tasks.sqlite"), orchestration.Options{Anchor: filepath.Join(o.AnchorDir, "tasks-anchor.json"), DigestOf: func(body any) (string, error) {
		p, err := readPatch(body)
		if err != nil {
			return "", err
		}
		return SealOf(p)
	}})
	if err != nil {
		return nil, err
	}
	return w, nil
}

// Close closes the store.
func (w *Workbench) Close() error { return w.store.Close() }

// Store is the store of the tasks, to read what happened.
func (w *Workbench) Store() *orchestration.Store { return w.store }

// Tools are the writer and the verifier for operations.NewEngine.
func (w *Workbench) Tools() operations.Tools {
	return operations.Tools{Prepare: w.prepare, Verify: w.verify}
}

// Save keeps a dossier under its own digest, so a new process goes on with exactly the same facts.
func (w *Workbench) Save(p *Prepared) error {
	if d, err := wire.Digest(p.Dossier); err != nil || d != p.Digest {
		return wire.Fail(wire.Drift, "dossier_digest_mismatch")
	}
	b, err := wire.Pretty(p.Dossier)
	if err != nil {
		return wire.Fail(wire.Internal, "dossier_not_canonical")
	}
	file := filepath.Join(w.dir, p.Digest+".json")
	if os.WriteFile(file+".tmp", b, 0o600) != nil || os.Rename(file+".tmp", file) != nil {
		return wire.Fail(wire.Unavailable, "store_not_writable")
	}
	return nil
}

func dossierID(t operations.Task) (string, error) {
	if len(t.EvidenceIDs) == 0 {
		return "", wire.Fail(wire.Refused, "dossier_missing")
	}
	id, ok := strings.CutPrefix(t.EvidenceIDs[0], dossierPrefix)
	if !ok || !digestRE.MatchString(id) {
		return "", wire.Fail(wire.Refused, "dossier_missing")
	}
	return id, nil
}

// open reads the dossier of a task and the revisions that it names.
func (w *Workbench) open(ctx context.Context, t operations.Task) (*openDossier, error) {
	id, err := dossierID(t)
	if err != nil {
		return nil, err
	}
	w.mu.Lock()
	defer w.mu.Unlock()
	if x := w.opened[id]; x != nil {
		return x, nil
	}
	b, err := os.ReadFile(filepath.Join(w.dir, id+".json"))
	if err != nil {
		return nil, wire.Fail(wire.Unavailable, "dossier_missing")
	}
	v, err := wire.Parse(b)
	if err != nil {
		return nil, wire.Fail(wire.Unavailable, "dossier_missing")
	}
	x := &openDossier{dossier: &Dossier{}}
	if d, err := wire.Digest(v); err != nil || d != id || wire.Decode(b, x.dossier) != nil {
		return nil, wire.Fail(wire.Drift, "dossier_digest_mismatch")
	}
	repo, r := gitread.Repo{Dir: w.o.Clone}, x.dossier.Request
	if r.Good != "" {
		good, err := repair.ReadTree(ctx, repo, r.Good)
		if err != nil {
			return nil, err
		}
		x.good = &good
	}
	if x.tree, err = repair.ReadTree(ctx, repo, x.dossier.BaseSHA); err != nil {
		return nil, err
	}
	x.files = x.tree.Files
	if c := r.testContent(); c != "" {
		x.files = maps.Clone(x.files)
		x.files[r.Test.Path] = c
	}
	w.opened[id] = x
	return x, nil
}

// index is the code index of the base commit. It is built once.
func (w *Workbench) index(ctx context.Context, d *Dossier) (*index.Index, error) {
	w.mu.Lock()
	defer w.mu.Unlock()
	if x := w.indexes[d.BaseSHA]; x != nil {
		return x, nil
	}
	b, err := index.Build(ctx, gitread.Repo{Dir: w.o.Clone}, index.Options{Name: d.Repo, Rev: d.BaseSHA})
	if err != nil {
		return nil, err
	}
	w.indexes[d.BaseSHA] = b.Index
	return b.Index, nil
}

func roundID(t operations.Task, round int) string { return fmt.Sprintf("%s.r%d", t.ID, round) }

// roundOf is the last round that made the current candidate, or -1.
func roundOf(v *operations.View) int {
	for i := len(v.Candidates) - 1; i >= 0; i-- {
		if v.Candidates[i] == v.PatchDigest {
			return i
		}
	}
	return -1
}

func (w *Workbench) candidate(ctx context.Context, v *operations.View) (*orchestration.Candidate, error) {
	round := roundOf(v)
	if round < 0 {
		return nil, nil
	}
	return w.store.Candidate(ctx, roundID(v.Task, round))
}

// Patch is the current candidate, or nil.
func (w *Workbench) Patch(ctx context.Context, v *operations.View) (*repair.Patch, error) {
	c, err := w.candidate(ctx, v)
	if err != nil || c == nil {
		return nil, err
	}
	p, err := readPatch(c.Body)
	return &p, err
}

// Origin says how a candidate was made.
type Origin struct {
	Method     string      `json:"method"`
	Generation *Generation `json:"generation,omitzero"`
}

// Origin says how the current candidate was made, or nil.
func (w *Workbench) Origin(ctx context.Context, v *operations.View) (*Origin, error) {
	c, err := w.candidate(ctx, v)
	if err != nil || c == nil {
		return nil, err
	}
	o, err := convert[Origin](c.Context)
	return &o, err
}

// permit gets a grant for exactly this attempt of exactly this task.
func (w *Workbench) permit(ctx context.Context, action bridge.Action) (bridge.Grant, error) {
	g, err := w.o.Authority.Authorize(ctx, action)
	if err != nil {
		return g, err
	}
	want, err := wire.Digest(action)
	if err != nil || g.ID == "" || g.ActionDigest != want {
		return g, wire.Fail(wire.Refused, "grant_for_something_else")
	}
	if w.o.Clock() >= g.ExpiresAt {
		return g, wire.Fail(wire.Refused, "grant_expired")
	}
	return g, nil
}

func (w *Workbench) stopped(ctx context.Context) string {
	if why := w.o.Stopped(ctx); why != "" {
		return why
	}
	halted, err := w.o.Authority.Halted(ctx)
	switch {
	case ctx.Err() != nil:
		return ""
	case errors.Is(err, bridge.ErrNoAuthority) || w.o.Authority == bridge.Authority(bridge.None{}):
		return "authority_not_connected"
	case err != nil:
		return "authority_silent"
	case halted:
		return "halted"
	}
	return ""
}

func (w *Workbench) proceed(ctx context.Context) error {
	if why := w.stopped(ctx); why != "" {
		return wire.Fail(wire.Refused, why)
	}
	if ctx.Err() != nil {
		return wire.Fail(wire.Unavailable, "cancelled")
	}
	return nil
}

// prepare makes the next candidate, or finds the one that an earlier process sealed.
func (w *Workbench) prepare(ctx context.Context, v *operations.View) ([]operations.FileChange, error) {
	s, round, now := w.store, len(v.Candidates), w.o.Clock
	id, lead := roundID(v.Task, round), w.o.Actors.Lead
	list, err := s.List(ctx)
	if err != nil {
		return nil, err
	}
	if !slices.ContainsFunc(list, func(t orchestration.Task) bool { return t.ID == id }) {
		t, err := convert[orchestration.Task](v.Task)
		if err != nil {
			return nil, err
		}
		at := wire.FormatUTC(now())
		t.ID, t.State, t.Title, t.CreatedAt, t.UpdatedAt = id, orchestration.Proposed, fmt.Sprintf("%s (round %d)", cut(t.Title, 180), round+1), at, at
		if _, err := s.Propose(ctx, t, lead, now()); err != nil {
			return nil, err
		}
	}
	t, err := s.Get(ctx, id)
	if err != nil {
		return nil, err
	}
	if t.State == orchestration.Proposed {
		if _, err := s.Accept(ctx, id, lead, now()); err != nil {
			return nil, err
		}
	}
	if _, err := s.Sweep(ctx, now()); err != nil {
		return nil, err
	}
	c, err := s.Candidate(ctx, id)
	if err != nil {
		return nil, err
	}
	if c == nil {
		if err := w.candidateOf(ctx, v, id, round); err != nil {
			return nil, err
		}
		if c, err = s.Candidate(ctx, id); err != nil {
			return nil, err
		}
	}
	if c == nil {
		return nil, wire.Fail(wire.Internal, "candidate_lost")
	}
	p, err := readPatch(c.Body)
	return FilesOf(p), err
}

// candidateOf runs the writer under one lease.
func (w *Workbench) candidateOf(ctx context.Context, v *operations.View, id string, round int) error {
	s, now, actor := w.store, w.o.Clock, w.o.Actors.Writer
	st, err := s.Status(ctx, id)
	if err != nil {
		return err
	}
	switch st.Task.State {
	case orchestration.AwaitingHuman:
		return stuck("writer_needs_a_person")
	case orchestration.Expired:
		return stuck("writer_ran_out_of_time")
	case orchestration.Scoped:
	default:
		return wire.Fail(wire.Unavailable, "writer_is_active", "its lease has not expired")
	}
	// One worktree for each workflow. Overlapping work of other workflows waits as well, because their files overlap.
	worktree := "replica." + strings.TrimPrefix(v.ID, "wf.")
	sum, err := wire.Digest(object{"task": st.Task, "worktree": worktree})
	if err != nil {
		return err
	}
	// A writer without a session does not get into the line.
	var session bridge.Session
	opening := bridge.Opening{Actor: bridge.Actor(actor), Purpose: orchestration.PurposeWork, Task: id, TTLMS: (w.o.Wait + 2*WriterTTL).Milliseconds()}
	enter := func(ctx context.Context) (err error) {
		if session.Token == "" {
			session, err = w.o.Authority.Open(ctx, opening)
		}
		return err
	}
	if err := w.proceed(ctx); err != nil {
		return err
	}
	lease, err := orchestration.LeaseWhenFree(ctx, s, id, orchestration.Want{Worktree: worktree, Actor: actor, TTLMS: WriterTTL.Milliseconds()},
		orchestration.Line{Clock: now, Wait: w.o.Wait, Stopped: w.stopped, Before: enter})
	if err != nil {
		return err
	}
	// A context that ended must not keep the lease from being given back.
	always := context.WithoutCancel(ctx)
	if _, err := s.Start(always, id, actor, lease.FencingToken, now()); err != nil {
		return err
	}
	right, err := bridge.Take(ctx, w.o.Leases, bridge.LeaseRequest{Session: session, Worktree: worktree, BaseSHA: st.Task.Target.BaseSHA, TTLMS: WriterTTL.Milliseconds()})
	if err == nil {
		action := bridge.Action{Session: session, Operation: orchestration.OpWrite, Subject: id, Key: "write", Attempt: int(st.Attempts) + 1, InputDigest: sum, Revision: st.Task.Target.BaseSHA, Epoch: st.Epoch, Lease: &right,
			Limits: bridge.Limits{Bytes: writeBytes, Files: st.Task.Budget.MaxFiles, Lines: st.Task.Budget.MaxChangedLines, WallMS: WriterTTL.Milliseconds()}}
		for _, p := range st.Task.Scope.Write {
			action.Paths = append(action.Paths, "worktree/"+p)
		}
		held, stop := context.WithTimeout(ctx, WriterTTL)
		err = w.write(held, v, st.Task, round, lease.FencingToken, action)
		stop()
	}
	if err == nil {
		_ = w.o.Leases.Release(always, right) // otherwise it ends by itself
		return nil
	}
	// A known refusal gives the leases back. After anything else they have to end by themselves, because nobody knows what is still running.
	var escalation *operations.Escalation
	var known *wire.Error
	switch {
	case errors.As(err, &escalation):
		_, _ = s.Cancel(always, id, w.o.Actors.Lead, now())
	case errors.As(err, &known):
		_, _ = s.Release(always, id, actor, lease.FencingToken, now())
	default:
		return err
	}
	if right.Token != 0 {
		_ = w.o.Leases.Release(always, right)
	}
	return err
}

func (w *Workbench) feedback(v *operations.View) Feedback {
	f := Feedback{Objections: []operations.Objection{}}
	if r := v.Receipt; r != nil {
		f.Receipt = &FailedReceipt{r.Result, []string{}}
		for _, c := range r.Checks {
			if c.Outcome != "passed" {
				f.Receipt.Failed = append(f.Receipt.Failed, c.ID)
			}
		}
	}
	if v.Verdict != nil {
		f.Objections = append(f.Objections, v.Verdict.Objections...)
	}
	if v.Analysis != nil {
		f.CI = &FailedCI{v.Analysis.Kind}
	}
	return f
}

func (w *Workbench) write(ctx context.Context, v *operations.View, task orchestration.Task, round int, token int64, action bridge.Action) error {
	right := *action.Lease
	if right.Token < 1 || right.Worktree != "replica."+strings.TrimPrefix(v.ID, "wf.") || w.o.Clock() >= right.ExpiresAt {
		return wire.Fail(wire.Refused, "lease_for_something_else")
	}
	x, err := w.open(ctx, v.Task)
	if err != nil {
		return err
	}
	if err := w.o.Hook("while_writing", "writer"); err != nil {
		return err
	}
	// Copies: a writer cannot change the facts that the verifier uses later.
	own, err := convert[Dossier](x.dossier)
	if err != nil {
		return err
	}
	a := Assignment{Dossier: &own, Tree: repair.WriterView(x.tree), Files: repair.WriterView(repair.Tree{Files: x.files}).Files, Round: round, Feedback: w.feedback(v), Budget: task.Budget, TaskID: task.ID,
		Scope: orchestration.Scope{Read: slices.Clone(task.Scope.Read), Write: slices.Clone(task.Scope.Write), Exclude: slices.Clone(task.Scope.Exclude)}}
	if x.good != nil {
		good := repair.WriterView(*x.good)
		a.Good = &good
	}
	grant, err := w.permit(ctx, action)
	if err != nil {
		return err
	}
	from := time.Now()
	// Without this report the authority charges the whole limit, so a failure here is no reason to stop.
	defer func() {
		_ = w.o.Authority.Settle(context.WithoutCancel(ctx), grant, bridge.Usage{Calls: 1, Bytes: writeBytes, WallMS: min(time.Since(from), WriterTTL).Milliseconds()})
	}()
	made, err := w.o.Writer(ctx, a)
	if err != nil {
		if ctx.Err() != nil {
			return wire.Fail(wire.Unavailable, "cancelled")
		}
		return err
	}
	if err := w.proceed(ctx); err != nil {
		return err
	}
	if made != nil && made.Unsure {
		return stuck("writer_is_not_sure")
	}
	if made == nil || len(made.Changes) == 0 {
		return stuck("writer_has_no_candidate")
	}
	patch, err := w.patch(x, made.Changes)
	if err != nil {
		return err
	}
	if bad := repair.PatchProblems(patch, repair.LimitsOf(task), x.tree); len(bad) > 0 {
		return stuck("candidate_" + bad[0])
	}
	if err := w.o.Authority.Check(ctx, grant); err != nil {
		return err
	}
	// The last question to the authority. After this nothing but the seal follows.
	if err := w.o.Leases.Accept(ctx, right); err != nil {
		return err
	}
	if _, err := w.store.Submit(context.WithoutCancel(ctx), task.ID, w.o.Actors.Writer, token, patch, Origin{made.Method, made.Generation}, w.o.Clock()); err != nil {
		return err
	}
	return w.o.Hook("after_sealing", "writer")
}

func (w *Workbench) patch(x *openDossier, made map[string]string) (repair.Patch, error) {
	d, changes := x.dossier, map[string]*string{}
	for p, t := range made {
		changes[p] = &t
	}
	// The regression test comes from the request. A writer that changes it changes the question.
	if test := d.Request.testContent(); test != "" {
		if own := changes[d.Request.Test.Path]; own != nil && *own != test {
			return repair.Patch{}, stuck("candidate_edit_to_verifier")
		}
		changes[d.Request.Test.Path] = &test
	}
	patch, err := repair.MakePatch(d.Repo, d.BaseSHA, x.tree, changes)
	if code, ok := strings.CutPrefix(wire.CodeOf(err), "patch_"); err != nil && ok {
		return patch, stuck("candidate_" + code)
	}
	return patch, err
}

// verify gives one receipt for the current candidate. An earlier process may have made it already.
func (w *Workbench) verify(ctx context.Context, v *operations.View) (*operations.Receipt, error) {
	s, round := w.store, roundOf(v)
	if round < 0 {
		return nil, stuck("candidate_not_sealed")
	}
	id := roundID(v.Task, round)
	sealed, err := s.Candidate(ctx, id)
	if err != nil {
		return nil, err
	}
	if sealed == nil || sealed.Digest != v.PatchDigest {
		return nil, stuck("candidate_not_sealed")
	}
	patch, err := readPatch(sealed.Body)
	if err != nil {
		return nil, err
	}
	reviews, err := s.Reviews(ctx, id)
	if err != nil {
		return nil, err
	}
	task, err := s.Get(ctx, id)
	if err != nil {
		return nil, err
	}
	var receipt operations.Receipt
	if i := slices.IndexFunc(reviews, func(r orchestration.Review) bool { return r.Kind == "verification" }); i >= 0 {
		if receipt, err = convert[operations.Receipt](reviews[i].Receipt); err != nil {
			return nil, err
		}
	} else {
		made, decision, err := w.check(ctx, v, task, patch)
		if err != nil {
			return nil, err
		}
		if task.State == orchestration.Running {
			if task, err = s.Review(ctx, id, "verification", orchestration.Given{Decision: decision, Receipt: made}, w.o.Clock()); err != nil {
				return nil, err
			}
		}
		if err := w.o.Hook("after_verification", "verify"); err != nil {
			return nil, err
		}
		if receipt, err = convert[operations.Receipt](made); err != nil {
			return nil, err
		}
	}
	if task.State == orchestration.Running {
		decision, _, err := w.security(ctx, task, patch, v.PatchDigest)
		if err != nil {
			return nil, err
		}
		if task, err = s.Review(ctx, id, "security", orchestration.Given{Decision: decision}, w.o.Clock()); err != nil {
			return nil, err
		}
	}
	// A failed round ends here. The next candidate gets its own task.
	if task.State != orchestration.Verified {
		if _, err := s.Cancel(ctx, id, w.o.Actors.Lead, w.o.Clock()); err != nil {
			return nil, err
		}
	}
	receipt.ID, receipt.TaskID = "receipt."+v.PatchDigest[:16], v.Task.ID
	return &receipt, nil
}

func (w *Workbench) submission(task orchestration.Task, patch repair.Patch, sealed string) repair.Submission {
	return repair.Submission{Repo: gitread.Repo{Dir: w.o.Clone}, Task: repair.LimitsOf(task), Patch: patch, Sealed: sealed}
}

func (w *Workbench) security(ctx context.Context, task orchestration.Task, patch repair.Patch, sealed string) (repair.Decision, []string, error) {
	return repair.SecurityReview(ctx, w.submission(task, patch, sealed), w.o.Actors.Security, w.o.Clock)
}

func checked(name string, ok bool) repair.Check {
	c := repair.Check{ID: "check." + strings.ReplaceAll(name, "_", "-"), Required: true, Outcome: "failed"}
	if ok {
		c.Outcome = "passed"
	}
	return c
}

// doubt is a question for the reviewers. Line is 0 when it is about no single line.
type doubt struct {
	path string
	line int
	text string
}

func (d doubt) String() string {
	where := d.path
	if where != "" {
		if d.line > 0 {
			where += ":" + numberText(float64(d.line))
		}
		where += ": "
	}
	return cut(QuestionPrefix+where+d.text, 500)
}

const maxLimitations = 60

// addDoubts puts the questions into the receipt, which has room for 64. What does not fit is counted, so that nobody takes the list for
// complete. The question about the whole change comes first and is always there.
func addDoubts(base []string, list []doubt) []string {
	var asked []string
	for _, d := range list {
		asked = append(asked, d.String())
	}
	asked = unique(asked)
	room := max(0, maxLimitations-len(base))
	out := append(slices.Clone(some(base, maxLimitations)), some(asked, room)...)
	if left := len(asked) - room; left > 0 {
		out = append(out, fmt.Sprintf("%sThere are %d more findings that are not listed.", QuestionPrefix, left))
	}
	return out
}

// check makes one receipt with everything that was checked: the repair, each required case, the rules of the family and the security scan.
func (w *Workbench) check(ctx context.Context, v *operations.View, task orchestration.Task, patch repair.Patch) (repair.Receipt, repair.Decision, error) {
	none := func(err error) (repair.Receipt, repair.Decision, error) {
		return repair.Receipt{}, repair.Decision{}, err
	}
	x, err := w.open(ctx, v.Task)
	if err != nil {
		return none(err)
	}
	r, sealed, iso := x.dossier.Request, v.PatchDigest, func() string { return wire.FormatUTC(w.o.Clock()) }
	f, err := FamilyOf(r.Family)
	if err != nil {
		return none(err)
	}
	var receipt repair.Receipt
	var checks []repair.Check
	var doubts []doubt
	var rows *RowsResult
	var uses []repair.Use
	if len(f.Cases) > 0 {
		known, err := w.index(ctx, x.dossier)
		if err != nil {
			return none(err)
		}
		for _, e := range known.Edges {
			uses = append(uses, repair.Use{From: e.From.Path, To: e.To.Path})
		}
		done, err := repair.VerifyPatch(ctx, w.submission(task, patch, sealed), repair.Verifier{Tools: w.o.Runtime, Index: known, Target: *x.dossier.Reproduction.Target, Author: w.o.Actors.Writer, Verifier: w.o.Actors.Verifier, Clock: w.o.Clock, Workers: w.o.Workers})
		if err != nil {
			return none(err)
		}
		receipt = done.Receipt
		for _, c := range f.Cases {
			mine := slices.DeleteFunc(slices.Clone(done.Target), func(t repair.Test) bool { return t.Name != r.Cases[c] })
			checks = append(checks, checked("case-"+c, len(mine) > 0 && !slices.ContainsFunc(mine, func(t repair.Test) bool { return t.State != repair.Passed })))
		}
		if checks, doubts, rows, err = w.look(ctx, x, known, receipt, checks, patch); err != nil {
			return none(err)
		}
	} else {
		after, left := repair.Patched(x.tree, patch), 0
		for _, p := range r.files() {
			left += len(ReferenceProblems(after, p))
		}
		broken := x.dossier.Reproduction.References
		checks = []repair.Check{checked("patch-limits", len(repair.PatchProblems(patch, repair.LimitsOf(task), x.tree)) == 0), checked("fails-before", broken != nil && len(*broken) > 0), checked("passes-after", left == 0)}
		receipt = repair.Receipt{
			Schema: "dsi.receipt.v1", TaskID: task.ID, Subject: repair.Subject{Kind: "patch", Digest: sealed}, Repo: x.dossier.Repo, BaseSHA: x.dossier.BaseSHA, Author: w.o.Actors.Writer, Verifier: w.o.Actors.Verifier, Independent: true,
			InputDigests: []string{sealed}, OutputDigests: []string{}, Environment: w.o.Runtime.Environment(ctx), Limitations: []string{"No test ran. References were compared with the files of the revision."}, StartedAt: iso(),
		}
		doubts = found(x, patch)
	}
	receipt.Limitations = addDoubts(receipt.Limitations, append([]doubt{{text: repair.WholeChange(patch.Files, uses)}}, doubts...))
	for _, c := range f.Completion(Finished{x.tree, patch, rows}) {
		checks = append(checks, checked("rule-"+c.ID, c.Passed))
	}
	_, findings, err := w.security(ctx, task, patch, sealed)
	if err != nil {
		return none(err)
	}
	receipt.Checks = append(slices.Clone(receipt.Checks), append(checks, checked("security-scan", len(findings) == 0))...)
	receipt.Counts = repair.Counts{}
	for _, c := range receipt.Checks {
		switch c.Outcome {
		case "passed":
			receipt.Counts.Passed++
		case "failed":
			receipt.Counts.Failed++
		case "skipped":
			receipt.Counts.Skipped++
		default:
			receipt.Counts.NotRun++
		}
	}
	outcome, reason := "abstain", "checks_not_passed"
	switch c := receipt.Counts; {
	case c.Failed > 0:
		receipt.Result, outcome = "failed", "deny"
	case c.NotRun+c.Skipped > 0:
		receipt.Result = "incomplete"
	default:
		receipt.Result, outcome, reason = "passed", "allow", "checks_passed"
	}
	at := w.o.Clock()
	receipt.ID, receipt.FinishedAt = "receipt."+sealed[:16], wire.FormatUTC(at)
	decision := repair.Decision{
		Schema: "dsi.decision.v1", ID: "decision.verification." + sealed[:12], Kind: "review", Subject: repair.Subject{Kind: "patch", Digest: sealed}, Outcome: outcome, Reason: reason,
		DecidedBy: w.o.Actors.Verifier, EvidenceIDs: []string{}, DecidedAt: wire.FormatUTC(at), ExpiresAt: wire.FormatUTC(at + 86_400_000),
	}
	return receipt, decision, errors.Join(wire.AssertContract("receipt", receipt), wire.AssertContract("decision", decision))
}

func inspected(x *openDossier, patch repair.Patch) []Finding {
	var test *SourceFile
	if c := x.dossier.Request.testContent(); c != "" {
		test = &SourceFile{x.dossier.Request.Test.Path, c}
	}
	return Inspect(x.dossier.Request.Family, x.dossier.Request.Inputs, patch, x.tree, test)
}

func found(x *openDossier, patch repair.Patch) (out []doubt) {
	for _, f := range inspected(x, patch) {
		out = append(out, doubtOf(f))
	}
	return out
}

func doubtOf(f Finding) doubt {
	d := doubt{path: f.Path, text: f.Text}
	if f.Line != nil {
		d.line = *f.Line
	}
	return d
}

// look is what a reader would ask about this change. A refusal fails the patch, and a question goes to the reviewers. The slow comparison
// runs only for a patch that passed everything else.
func (w *Workbench) look(ctx context.Context, x *openDossier, known *index.Index, base repair.Receipt, checks []repair.Check, patch repair.Patch) ([]repair.Check, []doubt, *RowsResult, error) {
	var doubts []doubt
	var rows *RowsResult
	list := inspected(x, patch)
	for _, f := range list {
		doubts = append(doubts, doubtOf(f))
	}
	for _, id := range append([]string{"syntax"}, Structure...) {
		checks = append(checks, checked("structure-"+id, !slices.ContainsFunc(list, func(f Finding) bool { return f.ID == id && f.Level == Refuse })))
	}
	if x.dossier.Request.Family == "d1_migration" {
		m := MigrationOnRows(ctx, x.tree, patch, RowsTimeout)
		if ctx.Err() != nil {
			return nil, nil, nil, wire.Fail(wire.Unavailable, "cancelled")
		}
		rows = &m
		for _, f := range m.Findings {
			doubts = append(doubts, doubt{text: f.Text})
		}
		if m.Status != RowsNotRun {
			checks = append(checks, checked("migration-on-rows", m.Status == RowsPassed))
		}
	}
	if slices.ContainsFunc(slices.Concat(base.Checks, checks), func(c repair.Check) bool { return c.Outcome == "failed" }) {
		return checks, doubts, rows, nil
	}
	file := x.dossier.Reproduction.Target.File
	near, err := repair.SelectTests(known, x.tree, patch, file)
	if err != nil {
		return nil, nil, nil, err
	}
	c := Change{x.dossier.Repo, x.tree, patch, append([]string{file}, some(near.Affected, 4)...)}
	var steady bool
	var seen Behaviour
	var idle []Part
	var left int
	if err := each(3, func(i int) (err error) {
		switch i {
		case 0:
			steady, err = Stable(ctx, w.o.Runtime, c.Name, c.after(), file)
		case 1:
			seen, err = Compare(ctx, w.o.Runtime, c)
		default:
			idle, left, err = Unnoticed(ctx, w.o.Runtime, c)
		}
		return err
	}); err != nil {
		return nil, nil, nil, err
	}
	checks = append(checks, checked("same-result-each-time", steady))
	for _, s := range seen.Found {
		doubts = append(doubts, doubt{path: s.Path, text: s.Text})
	}
	for _, p := range idle {
		doubts = append(doubts, doubt{p.Path, p.Line, "No test notices when this part of the change is taken out. Is it needed, and is it right?"})
	}
	if left > 0 {
		doubts = append(doubts, doubt{text: numberText(float64(left)) + " parts of the change were not taken out one by one."})
	}
	return checks, doubts, rows, nil
}

// EngineParts is what the lifecycle needs from this work: the tools, the paths of the revision and the notes for the release.
func (w *Workbench) EngineParts(ctx context.Context, t operations.Task) (tools operations.Tools, tree []string, notes operations.Notes, err error) {
	x, err := w.open(ctx, t)
	if err != nil {
		return tools, nil, notes, err
	}
	for _, p := range x.dossier.Person {
		notes.Limitations = append(notes.Limitations, "A person must do this: "+p)
	}
	if undo := stringsOf(x.dossier.Request.Inputs["undo"]); len(undo) > 0 {
		notes.MigrationPlan, notes.Rollback = &operations.MigrationPlan{Reversible: true, Steps: undo}, undo
	}
	return w.Tools(), pathsOf(x.tree), notes, nil
}
