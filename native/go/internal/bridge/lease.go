package bridge

import (
	"context"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// LeaseRequest asks for the right to write in one worktree, for the actor of a session.
type LeaseRequest struct {
	Session  Session `json:"session"`
	Worktree string  `json:"worktree_id"`
	BaseSHA  string  `json:"base_sha"`
	TTLMS    int64   `json:"ttl_ms"`
}

// WriteLease is the right to write in one worktree until ExpiresAt. The authority gives the token, and it only grows.
type WriteLease struct {
	Session   Session `json:"-"` // only its holder can renew, use or return the lease
	Worktree  string  `json:"worktree_id"`
	Token     int64   `json:"fencing_token"`
	ExpiresAt int64   `json:"expires_at"` // milliseconds since 1970
}

// Leases is the write lease of the authority (#114). It is the only truth about who may write.
// Go keeps the waiting line and the worktree itself, and a lease in its own store can only be stricter.
type Leases interface {
	Acquire(ctx context.Context, r LeaseRequest) (WriteLease, error)
	Renew(ctx context.Context, l WriteLease, ttlMS int64) (WriteLease, error)
	// Accept must be the last question before output is taken over. An error means that the output is lost.
	Accept(ctx context.Context, l WriteLease) error
	Release(ctx context.Context, l WriteLease) error
}

// Acquire refuses.
func (None) Acquire(context.Context, LeaseRequest) (WriteLease, error) {
	return WriteLease{}, ErrNoAuthority
}

// Renew refuses.
func (None) Renew(context.Context, WriteLease, int64) (WriteLease, error) {
	return WriteLease{}, ErrNoAuthority
}

// Accept refuses.
func (None) Accept(context.Context, WriteLease) error { return ErrNoAuthority }

// Release refuses.
func (None) Release(context.Context, WriteLease) error { return ErrNoAuthority }

func (r Remote) current(l WriteLease) (WriteLease, error) {
	if r.Now() >= l.ExpiresAt {
		return WriteLease{}, wire.Fail(wire.Refused, "lease_expired")
	}
	return l, nil
}

// Acquire returns a lease only for the actor, the worktree and the commit that were asked for.
func (r Remote) Acquire(ctx context.Context, q LeaseRequest) (WriteLease, error) {
	var l struct {
		Worktree  string `json:"worktree_id"`
		Holder    string `json:"holder"`
		BaseSHA   string `json:"base_sha"`
		Token     int64  `json:"fencing_token"`
		Epoch     int64  `json:"epoch"`
		ExpiresAt int64  `json:"expires_at"`
		AuditID   string `json:"audit_id"`
	}
	if err := r.ask(ctx, "lease.acquire", map[string]any{"session": q.Session.Token, "worktree_id": q.Worktree, "base_sha": q.BaseSHA, "ttl_ms": q.TTLMS}, &l); err != nil {
		return WriteLease{}, err
	}
	if l.Worktree != q.Worktree || l.Holder != q.Session.Actor.ID || l.BaseSHA != q.BaseSHA || l.Token < 1 {
		return WriteLease{}, wire.Fail(wire.Refused, "lease_for_something_else")
	}
	return r.current(WriteLease{q.Session, l.Worktree, l.Token, l.ExpiresAt})
}

func held(l WriteLease) map[string]any {
	return map[string]any{"session": l.Session.Token, "worktree_id": l.Worktree, "fencing_token": l.Token}
}

// Renew moves the end of a lease. The token stays.
func (r Remote) Renew(ctx context.Context, l WriteLease, ttlMS int64) (WriteLease, error) {
	var got struct {
		ExpiresAt int64  `json:"expires_at"`
		AuditID   string `json:"audit_id"`
	}
	input := held(l)
	input["ttl_ms"] = ttlMS
	if err := r.ask(ctx, "lease.renew", input, &got); err != nil {
		return WriteLease{}, err
	}
	l.ExpiresAt = got.ExpiresAt
	return r.current(l)
}

// Accept asks whether the lease still holds.
func (r Remote) Accept(ctx context.Context, l WriteLease) error {
	return r.audited(ctx, "lease.accept", held(l), "accepted")
}

// Release gives the worktree back.
func (r Remote) Release(ctx context.Context, l WriteLease) error {
	return r.audited(ctx, "lease.release", held(l), "released")
}
