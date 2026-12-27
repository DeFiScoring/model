package orchestration

import (
	"context"
	"errors"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// The operations that need a grant.
const (
	// OpWrite is the work of a writer in its worktree.
	OpWrite = "worktree_write"
	// OpEffect is a write to anything else. The policy of the authority (#114) has no such operation, so the real service refuses every one.
	OpEffect = "task_effect"
)

// PurposeWork is why a writer asks, in the words of the policy.
const PurposeWork = "implement"

// stepBytes is reserved for what one step writes. Nobody measures it, so all of it is charged.
const stepBytes = 1 << 20

// gate stands before every consequential step. It passes an action only with a grant for exactly this action that has not ended,
// and a write lease only for exactly this worktree. No answer, a late answer and a stopped authority are refusals.
type gate struct {
	authority bridge.Authority
	leases    bridge.Leases
	clock     func() int64
	timeout   time.Duration
}

func newGate(a bridge.Authority, l bridge.Leases, clock func() int64, timeout time.Duration) gate {
	if a == nil {
		a = bridge.None{}
	}
	if l == nil {
		l = bridge.None{}
	}
	if timeout == 0 {
		timeout = 10 * time.Second
	}
	return gate{a, l, clock, timeout}
}

type answered[T any] struct {
	v   T
	err error
}

// ask bounds the wait for the authority, also for one that ignores its context.
func ask[T any](ctx context.Context, g gate, fn func(context.Context) (T, error)) (T, error) {
	var none T
	ctx, cancel := context.WithTimeout(ctx, g.timeout)
	defer cancel()
	got := make(chan answered[T], 1)
	go func() {
		defer func() {
			if recover() != nil {
				got <- answered[T]{none, wire.Fail(wire.Unavailable, "authority_failed")}
			}
		}()
		v, err := fn(ctx)
		got <- answered[T]{v, err}
	}()
	select {
	case r := <-got:
		// An answer that comes after the end of the wait does not count.
		if ctx.Err() == nil {
			if r.err != nil {
				return none, known(r.err)
			}
			return r.v, nil
		}
	case <-ctx.Done():
	}
	return none, unanswered(ctx)
}

// known gives an error without a type the type of a failed authority.
func known(err error) error {
	var typed *wire.Error
	if errors.As(err, &typed) {
		return err
	}
	return wire.Fail(wire.Unavailable, "authority_failed")
}

// unanswered is why the wait for an answer ended.
func unanswered(ctx context.Context) error {
	if errors.Is(context.Cause(ctx), context.DeadlineExceeded) {
		return wire.Fail(wire.Unavailable, "authority_timeout")
	}
	return stopCause(ctx)
}

// halted is a code when the authority stopped all work or does not answer, or else "".
func (g gate) halted(ctx context.Context) string {
	stopped, err := ask(ctx, g, g.authority.Halted)
	switch {
	case ctx.Err() != nil:
		return "" // the caller sees the end of its own context
	case err != nil:
		return "authority_silent"
	case stopped:
		return "halted"
	}
	return ""
}

func (g gate) valid(grant bridge.Grant, a bridge.Action) error {
	want, err := wire.Digest(a)
	if err != nil || grant.ID == "" || grant.ActionDigest != want {
		return wire.Fail(wire.Refused, "grant_for_something_else")
	}
	if g.clock() >= grant.ExpiresAt {
		return wire.Fail(wire.Refused, "grant_expired")
	}
	return nil
}

// allow asks for a grant for this action, and checks the answer again, whoever gave it. A stopped authority grants nothing, so there is
// no question before this one.
func (g gate) allow(ctx context.Context, a bridge.Action) (bridge.Grant, error) {
	grant, err := ask(ctx, g, func(ctx context.Context) (bridge.Grant, error) { return g.authority.Authorize(ctx, a) })
	if err == nil {
		err = g.valid(grant, a)
	}
	if err != nil {
		return bridge.Grant{}, err
	}
	return grant, nil
}

// open asks for a session of one actor for one task. Everything that this actor does for the task needs it.
func (g gate) open(ctx context.Context, o bridge.Opening) (bridge.Session, error) {
	s, err := ask(ctx, g, func(ctx context.Context) (bridge.Session, error) { return g.authority.Open(ctx, o) })
	if err != nil {
		return bridge.Session{}, err
	}
	if s.Token == "" || s.Actor != o.Actor || s.Task != o.Task || s.Purpose != o.Purpose {
		return bridge.Session{}, wire.Fail(wire.Refused, "session_for_something_else")
	}
	return s, nil
}

func (g gate) check(ctx context.Context, grant bridge.Grant) error {
	_, err := ask(ctx, g, func(ctx context.Context) (struct{}, error) { return struct{}{}, g.authority.Check(ctx, grant) })
	return err
}

func (g gate) settle(ctx context.Context, grant bridge.Grant, u bridge.Usage) error {
	_, err := ask(ctx, g, func(ctx context.Context) (struct{}, error) { return struct{}{}, g.authority.Settle(ctx, grant, u) })
	return err
}

// current checks a write lease that the authority gave: this worktree, this token when one is known, and time left.
func (g gate) current(l bridge.WriteLease, worktree string, token int64) error {
	if l.Worktree != worktree || l.Token < 1 || token != 0 && l.Token != token {
		return wire.Fail(wire.Refused, "lease_for_something_else")
	}
	if g.clock() >= l.ExpiresAt {
		return wire.Fail(wire.Refused, "lease_expired")
	}
	return nil
}

// acquire does not use ask, because a lease that comes too late must be given back.
func (g gate) acquire(ctx context.Context, q bridge.LeaseRequest) (bridge.WriteLease, error) {
	ctx, cancel := context.WithTimeout(ctx, g.timeout)
	defer cancel()
	l, err := bridge.Take(ctx, g.leases, q)
	switch {
	case err != nil && ctx.Err() != nil:
		return bridge.WriteLease{}, unanswered(ctx)
	case err != nil:
		return bridge.WriteLease{}, known(err)
	}
	if err := g.current(l, q.Worktree, 0); err != nil {
		return bridge.WriteLease{}, err
	}
	return l, nil
}

// renew also asks whether work is halted, so a halt ends a step that is running, at the next heartbeat.
func (g gate) renew(ctx context.Context, l bridge.WriteLease, ttlMS int64) (bridge.WriteLease, error) {
	if why := g.halted(ctx); why != "" {
		return bridge.WriteLease{}, wire.Fail(wire.Refused, why)
	}
	next, err := ask(ctx, g, func(ctx context.Context) (bridge.WriteLease, error) { return g.leases.Renew(ctx, l, ttlMS) })
	if err == nil {
		err = g.current(next, l.Worktree, l.Token)
	}
	if err != nil {
		return bridge.WriteLease{}, err
	}
	return next, nil
}

// accept is the last question before output is taken over.
func (g gate) accept(ctx context.Context, l bridge.WriteLease) error {
	if err := g.current(l, l.Worktree, l.Token); err != nil {
		return err
	}
	_, err := ask(ctx, g, func(ctx context.Context) (struct{}, error) { return struct{}{}, g.leases.Accept(ctx, l) })
	if err == nil {
		err = g.current(l, l.Worktree, l.Token) // the answer took time
	}
	return err
}

func (g gate) release(ctx context.Context, l bridge.WriteLease) error {
	_, err := ask(ctx, g, func(ctx context.Context) (struct{}, error) { return struct{}{}, g.leases.Release(ctx, l) })
	return err
}

// stopCause is the typed reason why a context ended.
func stopCause(ctx context.Context) error {
	var typed *wire.Error
	if errors.As(context.Cause(ctx), &typed) {
		return typed
	}
	return cancelled()
}
