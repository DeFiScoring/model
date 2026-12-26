package bridge

import (
	"context"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Action is one attempt of one consequential step. Every field is part of what the authority decides on.
type Action struct {
	Operation   string `json:"operation"`
	Actor       string `json:"actor"`
	Subject     string `json:"subject"` // task or workflow ID
	Key         string `json:"key"`     // idempotency key of the step
	Attempt     int    `json:"attempt"`
	InputDigest string `json:"input_digest"` // digest of everything that the step depends on
	Revision    string `json:"revision"`     // exact commit
	Epoch       int64  `json:"epoch"`        // epoch of the caller's own store
}

// Grant allows exactly one Action once. ActionDigest ties it to that action.
type Grant struct {
	ID           string `json:"id"`
	ActionDigest string `json:"action_digest"`
	ExpiresAt    string `json:"expires_at"`
}

// Question asks whether a signed approval holds for exactly this. The authority opens the envelope, not Go.
type Question struct {
	Kind        string `json:"kind"` // review or human-approval
	SubjectKind string `json:"subject_kind"`
	Subject     string `json:"subject"` // digest
	Actor       string `json:"actor"`
	About       any    `json:"about"`
	Exclude     string `json:"exclude"` // an author who cannot approve, or ""
	Epoch       int64  `json:"epoch"`
	Historic    bool   `json:"historic"`
	Envelope    any    `json:"envelope"`
}

// Ruling is the answer to a Question. Reason is "" only when the approval holds.
// A ticket is set when the approval was used up. Settle must follow.
type Ruling struct {
	Reason    string `json:"reason"`
	DecidedBy string `json:"decided_by"`
	Outcome   string `json:"outcome"`
	Ticket    string `json:"ticket"`
}

// Authority is the Rust service (#114). It alone verifies signatures, revocations and grants.
type Authority interface {
	Authorize(ctx context.Context, a Action) (Grant, error)
	Verify(ctx context.Context, q Question) (Ruling, error)
	Settle(ctx context.Context, ticket string, recorded bool) error
	Halted(ctx context.Context) (bool, error)
}

// None refuses everything. It is what a program has when nobody configured an authority.
type None struct{}

// Authorize refuses.
func (None) Authorize(context.Context, Action) (Grant, error) { return Grant{}, ErrNoAuthority }

// Verify refuses.
func (None) Verify(context.Context, Question) (Ruling, error) { return Ruling{}, ErrNoAuthority }

// Settle refuses.
func (None) Settle(context.Context, string, bool) error { return ErrNoAuthority }

// Halted counts as stopped.
func (None) Halted(context.Context) (bool, error) { return true, nil }

// Remote asks the authority service through a Caller.
type Remote struct {
	Caller Caller
	Now    func() int64 // milliseconds
}

// Authorize returns a grant only when it names this very action and has not expired.
func (r Remote) Authorize(ctx context.Context, a Action) (Grant, error) {
	var g Grant
	if err := r.Caller.Call(ctx, "authority.authorize", a, &g); err != nil {
		return Grant{}, err
	}
	end, ok := wire.UTCMillis(g.ExpiresAt)
	want, err := wire.Digest(a)
	if err != nil || g.ID == "" || g.ActionDigest != want {
		return Grant{}, wire.Fail(wire.Refused, "grant_for_something_else")
	}
	if !ok || r.Now() >= end {
		return Grant{}, wire.Fail(wire.Refused, "grant_expired")
	}
	return g, nil
}

// Verify passes the envelope on and never reads it.
func (r Remote) Verify(ctx context.Context, q Question) (Ruling, error) {
	var out Ruling
	if err := r.Caller.Call(ctx, "authority.verify", q, &out); err != nil {
		return Ruling{}, err
	}
	if out.Reason != "" && !wire.IsReason(out.Reason) || out.Reason == "" && (out.DecidedBy == "" || out.Outcome == "") {
		return Ruling{}, bad("answer_malformed")
	}
	return out, nil
}

// Settle tells the authority whether the step that used an approval was recorded.
func (r Remote) Settle(ctx context.Context, ticket string, recorded bool) error {
	var out struct{}
	return r.Caller.Call(ctx, "authority.settle", map[string]any{"ticket": ticket, "recorded": recorded}, &out)
}

// Halted is true when the authority stopped all work, and also when it does not answer.
func (r Remote) Halted(ctx context.Context) (bool, error) {
	var out struct {
		Halted *bool `json:"halted"`
	}
	if err := r.Caller.Call(ctx, "authority.status", map[string]any{}, &out); err != nil {
		return true, err
	}
	if out.Halted == nil {
		return true, bad("answer_malformed")
	}
	return *out.Halted, nil
}
