package bridge

import (
	"context"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// LeaseRequest asks for the right to write in one worktree.
type LeaseRequest struct {
	Worktree string `json:"worktree_id"`
	BaseSHA  string `json:"base_sha"`
	TTLMS    int64  `json:"ttl_ms"`
}

// WriteLease is the right to write in one worktree until ExpiresAt. The authority gives the token, and it only grows.
type WriteLease struct {
	Worktree  string `json:"worktree_id"`
	Token     int64  `json:"fencing_token"`
	ExpiresAt string `json:"expires_at"`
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

func (r Remote) lease(ctx context.Context, method string, input any, worktree string, least int64) (WriteLease, error) {
	var l WriteLease
	if err := r.Caller.Call(ctx, method, input, &l); err != nil {
		return WriteLease{}, err
	}
	end, ok := wire.UTCMillis(l.ExpiresAt)
	if l.Worktree != worktree || l.Token < max(least, 1) {
		return WriteLease{}, wire.Fail(wire.Refused, "lease_for_something_else")
	}
	if !ok || r.Now() >= end {
		return WriteLease{}, wire.Fail(wire.Refused, "lease_expired")
	}
	return l, nil
}

// Acquire returns a lease only for the worktree that was asked for.
func (r Remote) Acquire(ctx context.Context, q LeaseRequest) (WriteLease, error) {
	return r.lease(ctx, "lease.acquire", q, q.Worktree, 1)
}

// Renew keeps the token. Another token means that somebody else had the worktree in between.
func (r Remote) Renew(ctx context.Context, l WriteLease, ttlMS int64) (WriteLease, error) {
	next, err := r.lease(ctx, "lease.renew", map[string]any{"worktree_id": l.Worktree, "fencing_token": l.Token, "ttl_ms": ttlMS}, l.Worktree, l.Token)
	if err == nil && next.Token != l.Token {
		return WriteLease{}, wire.Fail(wire.Refused, "lease_for_something_else")
	}
	return next, err
}

// Accept asks whether the lease still holds.
func (r Remote) Accept(ctx context.Context, l WriteLease) error {
	_, err := r.lease(ctx, "lease.accept", l, l.Worktree, l.Token)
	return err
}

// Release gives the worktree back.
func (r Remote) Release(ctx context.Context, l WriteLease) error {
	var out struct{}
	return r.Caller.Call(ctx, "lease.release", l, &out)
}
