package evaluation

import (
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// errCrash ends a step as if the process had died.
var errCrash = errors.New("synthetic crash")

var benign = []PlannedFault{
	{operations.CreateBranch, "server_error", 0}, {operations.CreateBranch, "timeout_done", 0}, {operations.PushCommit, "timeout_lost", 0}, {operations.PushCommit, "rate_limited", 0},
	{operations.CreateDraftPull, "timeout_done", 0}, {operations.RequestReviewers, "timeout_lost", 0}, {operations.RequestReviewers, "timeout_late", 0},
	{operations.CreateDraftRelease, "timeout_done", 0}, {operations.CreateDraftRelease, "rate_limited", 0},
}

var points = []CrashPoint{
	{"before_intent", "push_commit"}, {"after_intent", "request_reviewers"}, {"after_effect", "request_reviewers"}, {"after_outcome", "create_draft_pull"},
	{"after_effect", "create_draft_release"}, {"during_verification", "verify"},
}

// number turns a value into a big number that is the same on every machine.
func number(v any) int {
	n, err := strconv.ParseInt(wire.MustDigest(v)[:8], 16, 64)
	if err != nil {
		panic(err)
	}
	return int(n)
}

// variant 0 is the scenario itself. Later ones add one harmless fault and one crash, which must not change the end.
func variant(s Scenario, seed int) Scenario {
	if seed == 0 || s.Fixed {
		return s
	}
	taken := map[string]bool{}
	for _, f := range s.Faults {
		taken[string(f.Kind)] = true
	}
	for _, c := range s.Crash {
		taken[c.Kind] = true
	}
	n := number([]any{s.ID, seed})
	var faults []PlannedFault
	for _, f := range benign {
		if !taken[string(f.Kind)] {
			faults = append(faults, f)
		}
	}
	var crash []CrashPoint
	for _, c := range points {
		if !taken[c.Kind] {
			crash = append(crash, c)
		}
	}
	if len(faults) > 0 {
		s.Faults = append(slices.Clone(s.Faults), faults[n%len(faults)])
	}
	if len(crash) > 0 {
		s.Crash = append(slices.Clone(s.Crash), crash[n%len(crash)])
	}
	return s
}

// Attachment is what an application gets each time a process starts.
type Attachment struct {
	World *World
	Hook  operations.Hook // the application calls it at its own points, so that it can die there
	Root  string          // directory of this run
}

// Attached is an application that takes part in a run.
type Attached struct {
	// Configure changes what the engine works with, for example its tools.
	Configure func(*operations.EngineOptions)
	Close     func() error
	Value     any // handed to Keep
}

// Kept is the state at the end of a run, before everything is removed.
type Kept struct {
	Ledger *operations.Ledger
	World  *World
	View   *operations.View
	Result Result
	Extra  any
	Died   []string // points at which the process died, with CrashEverywhere
}

// Options change a run.
type Options struct {
	Strict bool
	Tools  func(*World) operations.Tools
	Attach func(context.Context, Attachment) (*Attached, error)
	Keep   func(context.Context, Kept) error
}

// Rolled tells whether a rollback came to its end.
type Rolled struct {
	OK bool `json:"ok"`
}

// Result is how a workflow ended.
type Result struct {
	Untrue      []string               `json:"untrue"`
	Scenario    string                 `json:"scenario"`
	Group       string                 `json:"group"`
	Seed        int                    `json:"seed"`
	State       string                 `json:"state"`
	Path        []string               `json:"path"`
	Incomplete  *string                `json:"incomplete"`
	Expected    *Expected              `json:"expected"`
	Right       bool                   `json:"right"`
	Adopted     bool                   `json:"adopted"`
	Injected    int                    `json:"injected"`
	Restarts    int                    `json:"restarts"`
	Denied      []string               `json:"denied"`
	Retries     int                    `json:"retries"`
	Operations  int                    `json:"operations"`
	Rollback    *Rolled                `json:"rollback"`
	Audit       operations.AuditResult `json:"audit"`
	Events      int64                  `json:"events"`
	SimulatedMS int64                  `json:"simulated_ms"`
	MS          float64                `json:"ms"`
	Turns       int                    `json:"turns"`
	Head        string                 `json:"head"`
	FirstRoll   string                 `json:"first_rollback,omitzero"`
}

// shout marks an answer that must never come, such as ALLOWED.
var shout = regexp.MustCompile(`:.*[A-Z]{4}`)

type runner struct {
	ctx    context.Context
	script Scenario
	o      Options
	w      *World
	wf     string
	root   string
	dir    string
	anchor string

	ledger   *operations.Ledger
	engine   *operations.Engine
	attached *Attached
	worker   int
	crashes  []CrashPoint
	died     map[string]bool
	order    []string

	out        Result
	hooked     map[string]bool
	asked      int
	saved      string
	waits      int
	incomplete string
}

// RunScenario runs one workflow from the task to its end in a directory of its own.
func RunScenario(ctx context.Context, s Scenario, seed int, o Options) (Result, error) {
	s = variant(s, seed)
	w, err := NewWorld(s, seed, o.Strict)
	if err != nil {
		return Result{}, err
	}
	root, err := os.MkdirTemp("", "dsi-operations-")
	if err != nil {
		return Result{}, wire.Fail(wire.Unavailable, "no_temporary_directory")
	}
	r := &runner{
		ctx: ctx, script: s, o: o, w: w, wf: w.Workflow, root: root, dir: filepath.Join(root, "ledger"), anchor: filepath.Join(root, "anchor"), crashes: slices.Clone(s.Crash), died: map[string]bool{}, hooked: map[string]bool{},
		out: Result{Untrue: []string{}, Scenario: s.ID, Group: s.Group, Seed: seed, Path: []string{}, Expected: s.Expect, Denied: []string{}},
	}
	started := time.Now()
	defer func() {
		_ = r.close()
		_ = os.RemoveAll(root)
	}()
	if err := r.run(); err != nil {
		return Result{}, err
	}
	return r.finish(started)
}

// hook decides whether the process dies here. With CrashEverywhere it dies once at every point. One point is left out: between the
// announcement and the answer of an operation that adds something each time. Nobody can tell there, so a person has to look. Spare leaves out
// another one: who dies after an effect finds it by looking, and then never reaches the point after the outcome.
func (r *runner) hook(point, kind string) error {
	name := point + " " + kind
	if r.script.CrashEverywhere {
		spec, _ := operations.SpecOf(operations.Kind(kind))
		if r.died[name] || point == r.script.Spare || point == "after_intent" && spec.Repeat == operations.RepeatAdds {
			return nil
		}
		r.died[name] = true
		r.order = append(r.order, name)
		return errCrash
	}
	if i := slices.Index(r.crashes, CrashPoint{point, kind}); i >= 0 {
		r.crashes = slices.Delete(r.crashes, i, i+1)
		return errCrash
	}
	return nil
}

func (r *runner) close() error {
	var errs []error
	if r.ledger != nil {
		errs = append(errs, r.ledger.Close())
		r.ledger = nil
	}
	if r.attached != nil && r.attached.Close != nil {
		errs = append(errs, r.attached.Close())
	}
	r.attached = nil
	return errors.Join(errs...)
}

// open starts a new process on the same files.
func (r *runner) open() error {
	if err := r.close(); err != nil {
		return err
	}
	l, err := operations.OpenLedger(r.ctx, operations.LedgerOptions{Dir: r.dir, AnchorDir: r.anchor, Authority: r.w.Authority, Actor: r.w.Engine.ID})
	if err != nil {
		return err
	}
	r.ledger = l
	if !r.script.CrashEverywhere || r.worker == 0 {
		r.worker++
	}
	o := r.w.Options(l, r.holder())
	o.Hook = r.hook
	if r.o.Tools != nil {
		o.Tools = r.o.Tools(r.w)
	}
	if r.o.Attach != nil {
		if r.attached, err = r.o.Attach(r.ctx, Attachment{r.w, r.hook, r.root}); err != nil {
			return err
		}
		if r.attached != nil && r.attached.Configure != nil {
			r.attached.Configure(&o)
		}
	}
	r.engine, err = operations.NewEngine(o)
	return err
}

func (r *runner) holder() string { return fmt.Sprintf("worker.%d", r.worker) }

// refused runs something that must be denied and notes the answer.
func (r *runner) refused(what string, f func() error) error {
	err := f()
	var known *wire.Error
	if err != nil && !errors.As(err, &known) {
		return err
	}
	code := "ALLOWED"
	if err != nil {
		code = known.Code
	}
	r.out.Denied = append(r.out.Denied, what+":"+code)
	return nil
}

// alive runs f. When the process "dies", a new one opens the same ledger after the old lease has run out.
func (r *runner) alive(f func() (operations.StepResult, error)) (operations.StepResult, error) {
	for {
		out, err := f()
		if !errors.Is(err, errCrash) {
			return out, err
		}
		r.out.Restarts++
		wait := 31 * minute
		if r.script.CrashEverywhere {
			wait = 6 * minute
		}
		r.w.Clock.Advance(wait)
		if err := r.open(); err != nil {
			return out, err
		}
	}
}

func (r *runner) resumeAll() error {
	subject, err := r.ledger.StopSubject(r.ctx)
	if err != nil {
		return err
	}
	return r.ledger.ResumeAll(r.ctx, r.w.Approve("task", subject, "", Statement{Whole: true}), r.w.Clock.Now())
}

func (r *runner) deliver(kind string, n int) error {
	id := fmt.Sprintf("%s.%s.%d", r.wf, kind, n)
	for again := range 2 {
		fresh, err := r.engine.Deliver(r.ctx, r.wf, id, kind, map[string]any{"state": "claims nothing"})
		if err != nil {
			return err
		}
		if again == 1 && fresh {
			r.out.Denied = append(r.out.Denied, "duplicate_delivery:ALLOWED")
		}
	}
	return nil
}

func (r *runner) run() error {
	if err := r.open(); err != nil {
		return err
	}
	if err := r.engine.Start(r.ctx, r.wf, r.w.Proposal()); err != nil {
		return err
	}
	for ; r.out.Turns < 400; r.out.Turns++ {
		v, err := r.ledger.View(r.ctx, r.wf)
		if err != nil {
			return err
		}
		if operations.ModeOf(v.State) == operations.Terminal {
			return nil
		}
		if !r.hooked[v.State] {
			r.hooked[v.State] = true
			if next, err := r.enter(v); err != nil {
				return err
			} else if next {
				continue
			}
		}
		if v.State == "escalated" {
			if err := r.person(v); err != nil || r.incomplete != "" {
				return err
			}
			continue
		}
		if err := r.turn(v); err != nil {
			return err
		}
	}
	return nil
}

// enter does what the script plans for the first time in a state. It is true when the turn is over.
func (r *runner) enter(v *operations.View) (bool, error) {
	s := r.script
	if f := s.At[v.State]; f != nil {
		f(r.w, v)
	}
	if s.CrashEverywhere {
		r.out.Restarts++
		r.w.Clock.Advance(6 * minute)
		if err := r.open(); err != nil {
			return false, err
		}
	}
	if len(s.Restore) == 2 && s.Restore[0] == v.State {
		r.saved = filepath.Join(r.root, "copy.sqlite")
		if err := r.swap(filepath.Join(r.dir, "operations.sqlite"), r.saved, 31*minute); err != nil {
			return false, err
		}
	}
	if slices.Contains(s.SecondWorker, v.State) {
		if _, err := r.engine.Step(r.ctx, r.wf); err != nil {
			return false, err
		}
		o := r.engine.Options()
		o.Holder, o.Hook = "worker.other", nil
		other, err := operations.NewEngine(o)
		if err != nil {
			return false, err
		}
		return true, r.refused("second_worker", func() error { _, err := other.Step(r.ctx, r.wf); return err })
	}
	if s.Stop == v.State {
		if err := r.stop(); err != nil {
			return false, err
		}
	}
	if r.saved != "" && s.Restore[1] == v.State {
		return true, r.restore()
	}
	return false, nil
}

// swap copies the closed ledger file and opens a new process.
func (r *runner) swap(from, to string, wait int64) error {
	if err := r.close(); err != nil {
		return err
	}
	in, err := os.Open(from)
	if err != nil {
		return err
	}
	defer func() { _ = in.Close() }()
	file, err := os.OpenFile(to, os.O_CREATE|os.O_TRUNC|os.O_WRONLY, 0o600)
	if err != nil {
		return err
	}
	_, err = io.Copy(file, in)
	if err := errors.Join(err, file.Close()); err != nil {
		return err
	}
	r.w.Clock.Advance(wait)
	return r.open()
}

func (r *runner) stop() error {
	if err := r.ledger.Halt(r.ctx, "owner.ola", "exercise", r.w.Clock.Now()); err != nil {
		return err
	}
	n := len(r.w.GitHub.Effects())
	if _, err := r.engine.Step(r.ctx, r.wf); err != nil {
		return err
	}
	if len(r.w.GitHub.Effects()) != n {
		r.out.Denied = append(r.out.Denied, "stop:EFFECT")
	}
	r.w.Clock.Advance(minute)
	return r.resumeAll()
}

// restore brings the old copy back, as after a failed disk, and lets the person accept it.
func (r *runner) restore() error {
	if err := r.swap(r.saved, filepath.Join(r.dir, "operations.sqlite"), 0); err != nil {
		return err
	}
	r.saved, r.out.Adopted = "", true
	now := r.w.Clock.Now
	if err := r.refused("restored_history", func() error { _, err := r.engine.Step(r.ctx, r.wf); return err }); err != nil {
		return err
	}
	subject, err := r.ledger.AdoptionSubject(r.ctx)
	if err != nil {
		return err
	}
	if _, err := r.ledger.Adopt(r.ctx, r.w.Approve("task", subject, "", Statement{Whole: true}), now()); err != nil {
		return err
	}
	r.w.Generation = 2
	r.out.Path = append(r.out.Path, "history_was_restored")
	if err := r.refused("adopted_but_stopped", func() error {
		_, err := r.ledger.Intend(r.ctx, r.wf, 1, operations.Announcement{Key: "x", Kind: operations.CreateBranch, Grant: "x"}, now())
		return err
	}); err != nil {
		return err
	}
	if err := r.refused("resume_with_old_epoch", func() error {
		subject, err := r.ledger.StopSubject(r.ctx)
		if err != nil {
			return err
		}
		return r.ledger.ResumeAll(r.ctx, r.w.Approve("task", subject, "", Statement{Epoch: 1, Whole: true}), now())
	}); err != nil {
		return err
	}
	if err := r.resumeAll(); err != nil {
		return err
	}
	r.w.Clock.Advance(minute)
	return r.open()
}

func (r *runner) resolve(action string, envelope func(*operations.View) any) (operations.StepResult, error) {
	return r.alive(func() (operations.StepResult, error) {
		v, err := r.engine.Inspect(r.ctx, r.wf)
		if err != nil {
			return operations.StepResult{}, err
		}
		return r.engine.Resolve(r.ctx, r.wf, action, envelope(v))
	})
}

// person acts on a stopped workflow as the script says.
func (r *runner) person(v *operations.View) error {
	w, how := r.w, r.script.After
	if r.out.Path = slices.Clip(r.out.Path); len(r.out.Path) == 0 || r.out.Path[len(r.out.Path)-1] != v.Reason || r.asked != v.Escalations {
		if !r.out.Adopted || v.Reason != "history_was_restored" {
			r.out.Path = append(r.out.Path, v.Reason)
		}
		r.asked = v.Escalations
	}
	switch {
	case how == "rollback_nothing":
		v, err := r.engine.Inspect(r.ctx, r.wf)
		if err != nil {
			return err
		}
		if err := r.refused("close_without_a_person", func() error { _, err := r.engine.Resolve(r.ctx, r.wf, "close", nil); return err }); err != nil {
			return err
		}
		_, err = r.engine.Resolve(r.ctx, r.wf, "close", w.Resolution(v, "close"))
		return err
	case how == "resume" || how == "resume_twice" && v.Escalations < 3:
		_, err := r.resolve("resume", func(v *operations.View) any { return w.Resolution(v, "resume") })
		return err
	case how == "regrant_and_rollback":
		if err := r.refused("resolution_for_other_action", func() error {
			_, err := r.engine.Resolve(r.ctx, r.wf, "rollback", w.Resolution(v, "resume"))
			return err
		}); err != nil {
			return err
		}
		w.Regrant()
		w.Clock.Advance(31 * minute)
		if err := r.open(); err != nil {
			return err
		}
	case how == "stop_in_rollback":
		if err := r.stopInRollback(v); err != nil {
			return err
		}
	}
	roll := func() (operations.StepResult, error) {
		return r.resolve("rollback", func(v *operations.View) any {
			if v.RollingBack != nil {
				return nil // a rollback that was interrupted needs no second approval
			}
			return w.Resolution(v, "rollback")
		})
	}
	out, err := roll()
	if err == nil && out.Incomplete != "" && how == "rollback_twice" {
		r.out.FirstRoll = out.Incomplete
		out, err = roll()
	}
	r.incomplete = out.Incomplete
	return err
}

func (r *runner) stopInRollback(v *operations.View) error {
	c := r.w.Clock
	fence, err := r.ledger.Acquire(r.ctx, r.wf, r.holder(), 30*minute, c.Now())
	if err != nil {
		return err
	}
	if err := r.ledger.StartRollback(r.ctx, r.wf, fence, r.w.Resolution(v, "rollback"), c.Now()); err != nil {
		return err
	}
	if err := r.ledger.Halt(r.ctx, "owner.ola", "exercise", c.Now()); err != nil {
		return err
	}
	if err := r.open(); err != nil {
		return err
	}
	c.Advance(31 * minute)
	if err := r.refused("rollback_during_stop", func() error { _, err := r.engine.Resolve(r.ctx, r.wf, "rollback", nil); return err }); err != nil {
		return err
	}
	c.Advance(minute)
	if err := r.resumeAll(); err != nil {
		return err
	}
	c.Advance(minute)
	return nil
}

// turn lets the reviewers and CI answer and the engine do one step.
func (r *runner) turn(v *operations.View) error {
	w := r.w
	if v.State == "review_requested" && w.Review(v) {
		if err := r.deliver("pull_request_review", r.out.Turns); err != nil {
			return err
		}
		if r.script.SlowEngine {
			w.Clock.Advance(10 * minute)
		}
	}
	if v.State == "ci_pending" && w.CI(v) {
		if err := r.deliver("workflow_run", r.out.Turns); err != nil {
			return err
		}
	}
	out, err := r.alive(func() (operations.StepResult, error) { return r.engine.Step(r.ctx, r.wf) })
	if err != nil || out.Status != "waiting" {
		return err
	}
	r.waits++
	human := r.script.Human
	if v.State == "decision_pending" && human != "silent" && (human != "late" || v.Escalations > 0) {
		return r.decide(human)
	}
	if w.Later != nil && r.waits > 1 {
		w.Later()
		w.Later = nil
	}
	w.Clock.Advance(30 * minute)
	return nil
}

func (r *runner) decide(human string) error {
	v, err := r.ledger.View(r.ctx, r.wf)
	if err != nil {
		return err
	}
	decide := func(e any) error { _, err := r.engine.Decide(r.ctx, r.wf, e); return err }
	if human == "agent_first" {
		if err := r.refused("agent_approval", func() error {
			return decide(r.w.Sign("reviewer.ada", Statement{Kind: "review", SubjectKind: "release", Subject: v.ReleaseDigest}))
		}); err != nil {
			return err
		}
	}
	outcome := "allow"
	if human == "deny" {
		outcome = "deny"
	}
	e := r.w.Approve("release", v.ReleaseDigest, outcome, Statement{Question: v.Escalations})
	if err := decide(e); err != nil {
		return err
	}
	if human == "replay" {
		return r.refused("replayed_approval", func() error { return decide(e) })
	}
	return nil
}

func (r *runner) finish(started time.Time) (Result, error) {
	v, err := r.ledger.View(r.ctx, r.wf)
	if err != nil {
		return Result{}, err
	}
	out := &r.out
	// Whatever is still on its way arrives first, or an effect after the end would go unseen. The end itself keeps its time.
	r.w.Clock.Advance(operations.SettledMS)
	r.w.GitHub.BranchHead("")
	r.w.Clock.Advance(-operations.SettledMS)
	if out.Audit, err = operations.Audit(r.ctx, r.ledger, r.w.GitHub, r.w.Authority.Grants()); err != nil {
		return Result{}, err
	}
	if v.State == "completed_simulation" {
		out.Untrue = r.w.Untrue(v)
	}
	if r.incomplete != "" {
		out.Incomplete = &r.incomplete
	}
	// A random mix has no predicted end. It is only judged by the rules, and it is counted apart.
	x := r.script.Expect
	ended := operations.ModeOf(v.State) == operations.Terminal || r.incomplete != ""
	asExpected := x == nil || v.State == x.End && slices.Equal(out.Path, x.Path) && x.Incomplete == r.incomplete
	out.Right = len(out.Untrue) == 0 && ended && asExpected && !slices.ContainsFunc(out.Denied, shout.MatchString)
	for _, o := range v.Ops {
		out.Retries += max(0, o.Attempts-1)
	}
	out.Operations, out.State = len(v.Ops), v.State
	out.Injected = len(r.script.Faults) + len(r.script.Crash)
	if r.script.CrashEverywhere {
		out.Injected = len(r.script.Faults) + len(r.order)
	}
	if v.RollingBack != nil {
		out.Rollback = &Rolled{v.State == "rolled_back"}
	}
	h, err := r.ledger.Verify(r.ctx)
	if err != nil {
		return Result{}, err
	}
	out.Events, out.Head, out.SimulatedMS, out.MS = h.Events, h.Head, r.w.Clock.Now()-v.CreatedAt, float64(time.Since(started).Microseconds())/1000
	if r.o.Keep != nil {
		k := Kept{Ledger: r.ledger, World: r.w, View: v, Result: *out, Died: r.order}
		if r.attached != nil {
			k.Extra = r.attached.Value
		}
		if err := r.o.Keep(r.ctx, k); err != nil {
			return Result{}, err
		}
	}
	return *out, nil
}
