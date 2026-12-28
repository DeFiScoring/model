package bridge

import (
	"context"
	"errors"
	"time"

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

// lateLease is how long a question for a lease goes on after its caller stopped waiting, and how long giving that lease back may take.
const lateLease = 30 * time.Second

// Take asks for a lease and waits until ctx ends. The authority may still give the lease after that, and it would then keep every other
// writer out until it expires. So the question goes on in the background, and a lease that nobody waits for is given back with its own token.
// A lease that comes after the end of ctx is never returned. If this process ends first, the lease ends by itself.
func Take(ctx context.Context, leases Leases, q LeaseRequest) (WriteLease, error) {
	if ctx.Err() != nil {
		return WriteLease{}, bad("peer_not_asked")
	}
	type answer struct {
		l   WriteLease
		err error
	}
	always, stop := context.WithCancel(context.WithoutCancel(ctx))
	got := make(chan answer) // without a buffer: either the caller has the answer, or this function still owns it
	go func() {
		defer stop()
		var a answer
		func() {
			defer func() {
				if recover() != nil {
					a = answer{err: errors.New("the authority failed")}
				}
			}()
			a.l, a.err = leases.Acquire(always, q)
		}()
		if ctx.Err() == nil {
			select {
			case got <- a:
				return
			case <-ctx.Done():
			}
		}
		if a.err == nil && a.l.Token > 0 {
			end, done := context.WithTimeout(context.WithoutCancel(ctx), lateLease)
			defer done()
			defer func() { _ = recover() }()
			_ = leases.Release(end, a.l)
		}
	}()
	select {
	case a := <-got:
		return a.l, a.err
	case <-ctx.Done():
	}
	time.AfterFunc(lateLease, stop)
	if errors.Is(ctx.Err(), context.DeadlineExceeded) {
		return WriteLease{}, bad("deadline_exceeded")
	}
	return WriteLease{}, bad("call_cancelled")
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
