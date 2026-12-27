package operations

import (
	"context"
	"errors"
	"slices"
	"strings"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// looks are the waits before each further look at an effect whose outcome is unclear.
var looks = [...]int64{0, 2_000, 8_000, 30_000}

// Escalation means that the workflow cannot go on by itself.
type Escalation struct{ Reason string }

func (e *Escalation) Error() string { return "escalation: " + e.Reason }

func escalate(reason string) error { return &Escalation{reason} }

// SystemClock is the clock of the machine.
type SystemClock struct{}

// Now is the time in milliseconds.
func (SystemClock) Now() int64 { return time.Now().UnixMilli() }

// Sleep waits, or returns the error of the context.
func (SystemClock) Sleep(ctx context.Context, ms int64) error {
	t := time.NewTimer(time.Duration(ms) * time.Millisecond)
	defer t.Stop()
	select {
	case <-ctx.Done():
		return ctx.Err()
	case <-t.C:
		return nil
	}
}

// Hook runs at named points of the work. An error ends the work there, as if the process had died. Exercises use it to break things; it can
// stop a step but never allow one.
type Hook func(point, kind string) error

// ExecutorOptions are what an executor works with.
type ExecutorOptions struct {
	Ledger    *Ledger
	Service   Service
	Authority bridge.Authority // grants only. It answers no question about approvals here
	Clock     Clock
	Actor     Actor
	Hook      Hook
}

// Executor carries out one operation at most once: announce it in the ledger, send it, record the outcome. When the outcome is unclear it
// looks before it does anything else. See Spec for what may be sent again.
type Executor struct {
	ExecutorOptions
}

// NewExecutor refuses every service except the simulator, and work without an authority.
func NewExecutor(o ExecutorOptions) (*Executor, error) {
	if s, ok := o.Service.(*Simulator); !ok || s == nil {
		return nil, wire.Fail(wire.Refused, "live_transport_disabled")
	}
	if o.Authority == nil {
		return nil, wire.Fail(wire.Refused, "authority_integration_pending")
	}
	if o.Ledger == nil || o.Clock == nil || o.Actor.ID == "" {
		return nil, wire.Fail(wire.Usage, "executor_not_configured")
	}
	if o.Hook == nil {
		o.Hook = func(string, string) error { return nil }
	}
	return &Executor{o}, nil
}

// finding is what a look at the service showed.
type finding struct {
	result *Result // the effect is there
	taken  bool    // something else is in its place
}

// look searches for the effect of an operation. A marker can be copied, so the object must also come from this actor.
func (x *Executor) look(workflow, key string, kind Kind, a Args) finding {
	s, mark := x.Service, Marker(workflow, key)
	ours := func(by, body string) bool { return by == x.Actor.ID && strings.Contains(body, mark) }
	there := func(r Result) finding { return finding{result: &r} }
	switch kind {
	case CreateBranch:
		switch s.BranchHead(a.Branch) {
		case "":
			return finding{}
		case a.SHA:
			return there(Result{Target: "branch:" + a.Branch})
		}
		return finding{taken: true}
	case PushCommit:
		switch s.BranchHead(a.Branch) {
		case a.SHA:
			return there(Result{Target: "commit:" + a.SHA})
		case a.ExpectedHead:
			return finding{}
		}
		return finding{taken: true}
	case CreateDraftPull:
		var open []Pull
		for _, p := range s.PullsByBranch(a.Branch) {
			if p.State == "open" {
				open = append(open, p)
			}
		}
		switch {
		case len(open) == 0:
			return finding{}
		case len(open) == 1 && ours(open[0].By, open[0].Body):
			return there(Result{Target: "pull:" + itoa(open[0].Number), Number: open[0].Number})
		}
		return finding{taken: true}
	case RequestReviewers:
		if p := s.Pull(a.Pull); p != nil && all(a.Reviewers, func(r string) bool { return slices.Contains(p.Reviewers, r) }) {
			return there(Result{Target: "reviewers:" + itoa(a.Pull)})
		}
	case CreateComment:
		if p := s.Pull(a.Pull); p != nil {
			for _, c := range p.Comments {
				if ours(c.By, c.Body) {
					return there(Result{Target: "comment:" + itoa(c.ID)})
				}
			}
		}
	case RerunChecks:
		// Somebody else can start a rerun as well. One newer attempt is all that the workflow needs, so either serves.
		if n := s.Attempts(a.SHA); n > a.AfterAttempt {
			return there(Result{Target: "rerun:" + a.SHA + ":" + itoa(n), Attempt: n})
		}
	case CreateDraftRelease:
		for _, r := range s.Releases() {
			if ours(r.By, r.Body) {
				return there(Result{Target: "release:" + itoa(r.ID), ID: r.ID})
			}
		}
	case DeleteDraftRelease:
		if !slices.ContainsFunc(s.Releases(), func(r DraftRelease) bool { return r.ID == a.Release }) {
			return there(Result{Target: "release:" + itoa(a.Release)})
		}
	case ClosePull:
		if p := s.Pull(a.Pull); p == nil || p.State != "open" {
			return there(Result{Target: "pull:" + itoa(a.Pull)})
		}
	case DeleteBranch:
		switch s.BranchHead(a.Branch) {
		case "":
			return there(Result{Target: "branch:" + a.Branch})
		case a.ExpectedHead:
			return finding{}
		}
		return finding{taken: true}
	}
	return finding{}
}

// Done is a confirmed operation.
type Done struct {
	Result
	Operation string // its key
}

// PurposeOperate is why the engine asks, in the words of the policy.
const PurposeOperate = "plan"

// sendMS is the time for one request to the service.
const sendMS = 60_000

// authorize asks for a grant for exactly this attempt. The real service (#114) lets only the role pr-submitter ask for them, and
// only with the signature of a person for exactly this step. The engine does not carry one yet, so each is refused and the workflow stops.
func (x *Executor) authorize(ctx context.Context, v *View, key string, kind Kind, args Args, attempt int, epoch int64) (bridge.Grant, error) {
	input, err := wire.Digest(args)
	if err != nil {
		return bridge.Grant{}, wire.Fail(wire.Usage, "operation_arguments")
	}
	var g bridge.Grant
	var a bridge.Action
	session, err := x.Authority.Open(ctx, bridge.Opening{Actor: bridge.Actor(x.Actor), Purpose: PurposeOperate, Task: v.Task.ID, TTLMS: 2 * sendMS})
	if err == nil {
		a = bridge.Action{Session: session, Operation: string(kind), Subject: v.ID, Key: key, Attempt: attempt, InputDigest: input, Revision: v.BaseSHA, Epoch: epoch, Limits: bridge.Limits{WallMS: sendMS}}
		g, err = x.Authority.Authorize(ctx, a)
	}
	switch {
	case err == nil && (g.ID == "" || g.ActionDigest != wire.MustDigest(a)):
		return g, escalate("grant_for_something_else")
	case err == nil:
		return g, nil
	case wire.CodeOf(err) == "halted":
		return g, wire.Fail(wire.Refused, "emergency_stop")
	case bridge.IsRefusal(err):
		return g, escalate(wire.CodeOf(err))
	}
	return g, err // nobody answered, so nothing is decided and nothing is recorded
}

// Perform returns the confirmed result of an operation. It can be called again after any interruption.
func (x *Executor) Perform(ctx context.Context, wf string, fence int64, kind Kind, args Args) (Done, error) {
	key, err := OperationKey(wf, kind, args)
	if err != nil {
		return Done{}, err
	}
	for sends := 0; sends <= MaxAttempts; sends++ {
		if r, err := x.attempt(ctx, wf, fence, key, kind, args); err != nil || r != nil {
			if err != nil {
				return Done{}, err
			}
			return Done{*r, key}, nil
		}
	}
	return Done{}, escalate("attempts_exhausted")
}

// attempt makes one pass. Without a result and without an error, another pass is needed.
func (x *Executor) attempt(ctx context.Context, wf string, fence int64, key string, kind Kind, args Args) (*Result, error) {
	l, now, spec := x.Ledger, x.Clock.Now, specs[kind]
	if ok, err := l.Holds(ctx, wf, fence, now()); err != nil {
		return nil, err
	} else if !ok {
		return nil, wire.Fail(wire.Drift, "lease_lost")
	}
	v, err := l.View(ctx, wf)
	if err != nil {
		return nil, err
	}
	n, unclearBefore := 1, false
	if o := v.Ops.Get(key); o != nil {
		switch o.State {
		case "confirmed":
			return o.Result, nil
		case "unknown":
			return nil, escalate("operation_outcome_unknown")
		case "pending":
			return x.clear(ctx, wf, fence, key, kind, args, "interrupted")
		}
		n, unclearBefore = o.Attempts+1, o.Ambiguous
	}
	there := x.look(wf, key, kind, args)
	// Nobody can tell who made a branch. It is this workflow's own only if an earlier request was unclear or the record of it was lost.
	if there.taken || kind == CreateBranch && there.result != nil && !unclearBefore && !v.HistoryLost {
		return nil, escalate(string(kind) + "_conflict")
	}
	status, err := l.Status(ctx)
	if err != nil {
		return nil, err
	}
	// An effect without a ledger entry needs a grant as well: a restored history, or something that has already been undone.
	grant, err := x.authorize(ctx, v, key, kind, args, n, status.Generation)
	if err != nil {
		return nil, err
	}
	if err := x.Hook("before_intent", string(kind)); err != nil {
		return nil, err
	}
	if n, err = l.Intend(ctx, wf, fence, Announcement{key, kind, args, grant.ID}, now()); err != nil {
		if c := wire.CodeOf(err); c == "attempts_exhausted" || c == "operation_budget_exhausted" {
			return nil, escalate(c)
		}
		return nil, err
	}
	// From here on the ledger must hear what happened, also when the caller gave up.
	settle := func(s Settlement) error { return l.Settle(context.WithoutCancel(ctx), wf, key, s, now()) }
	if there.result != nil {
		return there.result, settle(Settlement{State: "confirmed", Result: there.result, Via: "already_there"})
	}
	if err := x.Hook("after_intent", string(kind)); err != nil {
		return nil, err
	}
	// As close to the effect as it can be: a stop, or another worker that took over while this one slept.
	if code, err := x.lastCheck(ctx, wf, fence, key, n, grant); err != nil {
		if code != "" {
			err = errors.Join(err, settle(Settlement{State: "rejected", Code: code, Via: "not_sent", Attempt: n}))
		}
		return nil, err
	}
	sent := args
	if sent.Body != "" {
		// The marker is part of what is sent but not of the key.
		sent.Body += "\n\n" + Marker(wf, key)
	}
	defer x.settleGrant(ctx, grant, x.Clock.Now())
	result, err := x.Service.Send(ctx, Request{Kind: kind, Args: sent, By: x.Actor.ID, Key: key, Workflow: wf})
	var failed *TransportError
	switch {
	case err == nil:
		if err := x.Hook("after_effect", string(kind)); err != nil {
			return nil, err
		}
		if err := settle(Settlement{State: "confirmed", Result: &result, Via: "reply", Attempt: n}); err != nil {
			return nil, err
		}
		return &result, x.Hook("after_outcome", string(kind))
	case !errors.As(err, &failed):
		return nil, err
	case !failed.Definite:
		return x.clear(ctx, wf, fence, key, kind, args, failed.Code)
	}
	if err := settle(Settlement{State: "rejected", Code: failed.Code, Via: "reply", Attempt: n}); err != nil {
		return nil, err
	}
	if failed.Retry {
		return nil, x.Clock.Sleep(ctx, 1_000<<(2*n))
	}
	// "Already exists" after an earlier timeout can be our own late request.
	if spec.Repeat == RepeatRefused && (kind != CreateBranch || unclearBefore) && x.look(wf, key, kind, args).result != nil {
		return nil, nil
	}
	return nil, escalate(string(kind) + "_" + failed.Code)
}

// settleGrant reports the use of a grant. Without the report the authority charges the whole limit, so nothing depends on it.
func (x *Executor) settleGrant(ctx context.Context, g bridge.Grant, from int64) {
	_ = x.Authority.Settle(context.WithoutCancel(ctx), g, bridge.Usage{Calls: 1, WallMS: min(x.Clock.Now()-from, sendMS)})
}

// lastCheck runs right before the effect. With an error, nothing may be sent. A code means that this attempt is over and must be recorded so.
// Without a code somebody else decides about the attempt.
func (x *Executor) lastCheck(ctx context.Context, wf string, fence int64, key string, attempt int, g bridge.Grant) (code string, err error) {
	why, err := x.Ledger.Refusal(ctx, wf, fence, key, attempt, x.Clock.Now())
	if err != nil {
		return "", err
	}
	if why == "" {
		switch err := x.Authority.Check(ctx, g); {
		case wire.CodeOf(err) == "halted":
			why = "emergency_stop"
		case bridge.IsRefusal(err):
			return wire.CodeOf(err), err
		case err != nil:
			return "authority_silent", err
		}
	}
	if why == "emergency_stop" {
		return why, wire.Fail(wire.Refused, why)
	}
	if why != "" {
		return "", wire.Fail(wire.Drift, why)
	}
	if x.Clock.Now() >= g.ExpiresAt {
		return "grant_expired", wire.Fail(wire.Drift, "grant_expired")
	}
	return "", nil
}

// clear handles an announced operation without a clear outcome. It looks a few times. Without a result and an error, it may be sent again.
func (x *Executor) clear(ctx context.Context, wf string, fence int64, key string, kind Kind, args Args, code string) (*Result, error) {
	settle := func(s Settlement) error {
		s.Code, s.Via, s.Ambiguous = code, "lookup", true
		return x.Ledger.Settle(ctx, wf, key, s, x.Clock.Now())
	}
	for _, wait := range looks {
		if wait > 0 {
			if err := x.Clock.Sleep(ctx, wait); err != nil {
				return nil, err
			}
		}
		f := x.look(wf, key, kind, args)
		if f.taken {
			if err := settle(Settlement{State: "unknown"}); err != nil {
				return nil, err
			}
			return nil, escalate(string(kind) + "_conflict")
		}
		if f.result != nil {
			return f.result, settle(Settlement{State: "confirmed", Result: f.result})
		}
	}
	// Only the worker that still holds the workflow may say that nothing is there.
	if ok, err := x.Ledger.Holds(ctx, wf, fence, x.Clock.Now()); err != nil {
		return nil, err
	} else if !ok {
		return nil, wire.Fail(wire.Drift, "lease_lost")
	}
	if specs[kind].Repeat != RepeatAdds {
		return nil, settle(Settlement{State: "absent"})
	}
	if err := settle(Settlement{State: "unknown"}); err != nil {
		return nil, err
	}
	return nil, escalate("operation_outcome_unknown")
}

// FinalLook is for a stopped workflow: a last look at every unclear operation, once no late request can arrive any more.
func (x *Executor) FinalLook(ctx context.Context, wf string) error {
	v, err := x.Ledger.View(ctx, wf)
	if err != nil {
		return err
	}
	var unsure []*Operation
	for _, o := range v.Ops {
		if o.unclear() || o.Ambiguous && !o.Certain {
			unsure = append(unsure, o)
		}
	}
	if len(unsure) == 0 {
		return nil
	}
	if err := x.Clock.Sleep(ctx, SettledMS); err != nil {
		return err
	}
	for _, o := range unsure {
		f := x.look(wf, o.Key, o.Kind, o.Args)
		s := Settlement{State: "absent", Code: "not_there", Via: "final_look", Ambiguous: true}
		switch {
		case f.result != nil:
			s.State, s.Result, s.Code = "confirmed", f.result, ""
		case !o.unclear():
			continue
		case f.taken:
			s.Code = "taken"
		}
		if err := x.Ledger.Settle(ctx, wf, o.Key, s, x.Clock.Now()); err != nil {
			return err
		}
	}
	return x.Ledger.Looked(ctx, wf, x.Clock.Now())
}
