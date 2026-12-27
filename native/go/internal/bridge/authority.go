package bridge

import (
	"context"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Actor is a registered name with the role and the kind that it acts in.
type Actor struct {
	ID   string `json:"id"`
	Role string `json:"role"`
	Kind string `json:"kind"`
}

// Opening asks for a session: one actor in one role, for one purpose and one task.
type Opening struct {
	Actor   Actor  `json:"actor"`
	Purpose string `json:"purpose"`
	Task    string `json:"task_id"`
	TTLMS   int64  `json:"ttl_ms"`
}

// Session is what the authority gave for an Opening. Whoever has the token can act in it, so no JSON, digest or log holds it.
type Session struct {
	Token   string `json:"-"`
	Actor   Actor  `json:"actor"`
	Purpose string `json:"purpose"`
	Task    string `json:"task_id"`
	Epoch   int64  `json:"epoch"`
}

// String hides the token.
func (s Session) String() string { return "session of " + s.Actor.ID + " for " + s.Task }

// GoString hides the token.
func (s Session) GoString() string { return s.String() }

// Action is one attempt of one consequential step. Every field is part of what the authority decides on.
type Action struct {
	Session     Session     `json:"session"`
	Operation   string      `json:"operation"`
	Subject     string      `json:"subject"` // task or workflow ID
	Key         string      `json:"key"`     // idempotency key of the step
	Attempt     int         `json:"attempt"`
	InputDigest string      `json:"input_digest"` // digest of everything that the step depends on
	Revision    string      `json:"revision"`     // exact commit
	Epoch       int64       `json:"epoch"`        // epoch of the caller's own store
	Paths       []string    `json:"paths"`        // <workspace>/<path>, as the policy names them
	Lease       *WriteLease `json:"lease"`        // of the worktree that the step touches, or nil
	Limits      Limits      `json:"limits"`
}

// Limits is the most that a step may use. The authority reserves it until Settle tells what was used.
type Limits struct {
	Bytes  int64 `json:"bytes"`
	Files  int64 `json:"files"`
	Lines  int64 `json:"lines"`
	WallMS int64 `json:"wall_ms"`
}

// Grant allows exactly one Action once. ActionDigest ties it to that action.
type Grant struct {
	ID           string `json:"id"`
	ActionDigest string `json:"action_digest"`
	ExpiresAt    int64  `json:"expires_at"` // milliseconds since 1970
}

// Usage is what a step used. A number that nobody measured must be the whole limit.
type Usage struct {
	Calls  int64 `json:"calls"`
	Bytes  int64 `json:"bytes"`
	Tokens int64 `json:"tokens"`
	WallMS int64 `json:"wall_ms"`
}

// Authority is what an agent asks the Rust service (#114). The service alone knows the policy, the revocations and the budgets.
type Authority interface {
	Open(ctx context.Context, o Opening) (Session, error)
	// Authorize asks for a grant and uses it up at once. Call it right before the step.
	Authorize(ctx context.Context, a Action) (Grant, error)
	// Check returns nil while the step of a used grant may go on.
	Check(ctx context.Context, g Grant) error
	Settle(ctx context.Context, g Grant, u Usage) error
	// Halted is true also when the authority is about to stop everything, and when it does not say.
	Halted(ctx context.Context) (bool, error)
}

// None refuses everything. It is what a program has when nobody configured an authority.
type None struct{}

var (
	_ Authority = None{}
	_ Leases    = None{}
	_ Decisions = None{}
	_ Authority = Remote{}
	_ Leases    = Remote{}
	_ Decisions = Remote{}
)

// Open refuses.
func (None) Open(context.Context, Opening) (Session, error) { return Session{}, ErrNoAuthority }

// Authorize refuses.
func (None) Authorize(context.Context, Action) (Grant, error) { return Grant{}, ErrNoAuthority }

// Check refuses.
func (None) Check(context.Context, Grant) error { return ErrNoAuthority }

// Settle refuses.
func (None) Settle(context.Context, Grant, Usage) error { return ErrNoAuthority }

// Halted counts as stopped.
func (None) Halted(context.Context) (bool, error) { return true, nil }

// Signer signs a statement as the actor that it names and returns a DSSE envelope. Whoever runs the actor holds the key; no Go package
// has one or makes one.
type Signer func(ctx context.Context, payloadType string, statement any) (envelope any, err error)

// Tool is the exact version of a tool that carries out an operation. The service compares it with its own list.
type Tool struct {
	Name    string `json:"name"`
	Version string `json:"version"`
	Digest  string `json:"digest"`
}

// Remote asks the authority service through a Caller. Every method is one or two of its commands. An answer counts only when it has
// exactly the expected members and names what was asked.
type Remote struct {
	Caller Caller
	Now    func() int64    // milliseconds, from the same clock as the service
	Sign   Signer          // of the actors that open sessions. Nil refuses every session
	Tools  map[string]Tool // by operation
}

// unregistered goes along with an operation for which nobody configured a tool, so that the service gives the reason. It is in no list of tools.
var unregistered = Tool{"tool.unregistered", "0", "0000000000000000000000000000000000000000000000000000000000000000"}

// SessionRequest is the type of a signed request for a session.
const SessionRequest = "application/vnd.dsi.session-request.v1+json"

// status is what the service says about itself.
type status struct {
	Halted       bool   `json:"halted"`
	Stopping     bool   `json:"stopping"`
	Epoch        int64  `json:"epoch"`
	TrustEpoch   int64  `json:"trust_epoch"`
	TrustDigest  string `json:"trust_digest"`
	PolicyDigest string `json:"policy_digest"`
	Environment  string `json:"environment"`
}

func (r Remote) status(ctx context.Context) (s status, err error) {
	return s, r.ask(ctx, "status", map[string]any{}, &s)
}

// Halted is true when the authority stopped all work or announced it, and also when it does not answer.
func (r Remote) Halted(ctx context.Context) (bool, error) {
	s, err := r.status(ctx)
	return err != nil || s.Halted || s.Stopping, err
}

// Open has the actor sign a request for a session in the present epoch of the authority. The request counts once and for a minute.
func (r Remote) Open(ctx context.Context, o Opening) (Session, error) {
	if r.Sign == nil {
		return Session{}, wire.Fail(wire.Refused, "signer_not_connected")
	}
	now, err := r.status(ctx)
	if err != nil {
		return Session{}, err
	}
	nonce, err := randomDigest()
	if err != nil {
		return Session{}, err
	}
	envelope, err := r.Sign(ctx, SessionRequest, map[string]any{
		"schema": "dsi.session-request.v1", "actor": o.Actor.ID, "role": o.Actor.Role, "purpose": o.Purpose, "task_id": o.Task, "ttl_ms": o.TTLMS,
		"nonce": nonce, "issued_at": wire.FormatUTC(r.Now()), "authority_epoch": now.Epoch,
	})
	if err != nil {
		return Session{}, err
	}
	var got struct {
		Session    string `json:"session"`
		SessionRef string `json:"session_ref"`
		Epoch      int64  `json:"epoch"`
		AuditID    string `json:"audit_id"`
	}
	if err := r.ask(ctx, "session.open", map[string]any{"envelope": envelope}, &got); err != nil {
		return Session{}, err
	}
	if got.Session == "" {
		return Session{}, bad("answer_malformed")
	}
	return Session{got.Session, o.Actor, o.Purpose, o.Task, got.Epoch}, nil
}

// request is a permission in the form of the service. The fields of an action that a permission has no place for are its input: the digest
// of the whole action. So a grant for another step, attempt or revision is a grant for something else, also for the service.
func (r Remote) request(a Action, digest string) (map[string]any, error) {
	id, err := randomDigest()
	if err != nil {
		return nil, err
	}
	tool, known := r.Tools[a.Operation]
	if !known {
		tool = unregistered
	}
	var lease any
	if a.Lease != nil {
		lease = map[string]any{"worktree_id": a.Lease.Worktree, "fencing_token": a.Lease.Token}
	}
	paths := a.Paths
	if paths == nil {
		paths = []string{}
	}
	now := r.Now()
	return map[string]any{"session": a.Session.Token, "lease": lease, "approval": nil, "permission": map[string]any{
		"schema": "dsi.permission.v1", "id": "request." + id[:32], "actor": a.Session.Actor, "task_id": a.Session.Task, "purpose": a.Session.Purpose,
		"operation": a.Operation, "tool": tool, "inputs": []any{map[string]any{"digest": digest, "classification": "internal", "bytes": 0}}, "paths": paths,
		"host": nil, "max_bytes": a.Limits.Bytes,
		"budget":          map[string]any{"max_steps": 1, "max_wall_ms": a.Limits.WallMS, "max_tokens": 0, "max_files": a.Limits.Files, "max_changed_lines": a.Limits.Lines},
		"approval_digest": nil, "requested_at": wire.FormatUTC(now), "expires_at": wire.FormatUTC(now + a.Limits.WallMS + graceMS),
	}}, nil
}

// graceMS is the time that a grant lasts longer than its step, for the way there and back.
const graceMS = 30_000

// Authorize returns a grant only when it names this very action, was used up for it and has not expired. If the answer to the second command
// is lost, the grant may be used up while nobody acts on it: that costs budget and permits nothing.
func (r Remote) Authorize(ctx context.Context, a Action) (Grant, error) {
	digest, err := wire.Digest(a)
	if err != nil {
		return Grant{}, wire.Fail(wire.Usage, "action_not_canonical")
	}
	request, err := r.request(a, digest)
	if err != nil {
		return Grant{}, err
	}
	var got struct {
		Grant struct {
			ID        string `json:"grant_id"`
			Operation string `json:"operation"`
			Binding   string `json:"binding"`
			ExpiresAt int64  `json:"expires_at"`
			Epoch     int64  `json:"epoch"`
		} `json:"grant"`
		Decision map[string]any `json:"decision"`
		AuditID  string         `json:"audit_id"`
	}
	if err := r.ask(ctx, "authorize", map[string]any{"request": request}, &got); err != nil {
		return Grant{}, err
	}
	want, err := wire.Digest(request["permission"])
	if err != nil {
		return Grant{}, bad("answer_malformed")
	}
	subject, _ := got.Decision["subject"].(map[string]any)
	if len(wire.Problems("decision", got.Decision)) > 0 {
		return Grant{}, bad("answer_malformed")
	}
	if got.Grant.ID == "" || got.Grant.Operation != a.Operation || got.Decision["outcome"] != "allow" || subject["kind"] != "permission" || subject["digest"] != want {
		return Grant{}, wire.Fail(wire.Refused, "grant_for_something_else")
	}
	var used struct {
		Operation string `json:"operation"`
		AuditID   string `json:"audit_id"`
	}
	if err := r.ask(ctx, "redeem", map[string]any{"grant_id": got.Grant.ID, "request": request}, &used); err != nil {
		return Grant{}, err
	}
	if used.Operation != a.Operation {
		return Grant{}, wire.Fail(wire.Refused, "grant_for_something_else")
	}
	if r.Now() >= got.Grant.ExpiresAt {
		return Grant{}, wire.Fail(wire.Refused, "grant_expired")
	}
	return Grant{got.Grant.ID, digest, got.Grant.ExpiresAt}, nil
}

// Check asks whether the step of a grant may go on.
func (r Remote) Check(ctx context.Context, g Grant) error {
	return r.confirm(ctx, "check", map[string]any{"grant_id": g.ID}, "active")
}

// Settle tells what a step used. The authority refuses a second report.
func (r Remote) Settle(ctx context.Context, g Grant, u Usage) error {
	var got struct {
		Charged Usage  `json:"charged"`
		AuditID string `json:"audit_id"`
	}
	return r.ask(ctx, "settle", map[string]any{"grant_id": g.ID, "usage": u}, &got)
}
