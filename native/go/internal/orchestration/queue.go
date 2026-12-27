package orchestration

import (
	"context"
	"math"
	"slices"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Refusals that end by themselves when another task finishes. Everything else is an answer.
var waitFor = []string{"worktree_is_leased", "worktree_is_awaited", "scope_has_a_writer", "no_free_slot", "token_reserve_exhausted", "profile_is_busy"}

func passes(err error) bool { return slices.Contains(waitFor, wire.CodeOf(err)) }

const (
	pauseFirst  = 2 * time.Millisecond
	pauseLast   = 100 * time.Millisecond
	defaultHold = 3 * time.Second
)

// pause is the time until the next look: longer for each task ahead and after each look without a change.
func pause(ahead, looks int64) time.Duration {
	return time.Duration(min(float64(pauseLast), float64(pauseFirst)*float64(1+2*ahead)*math.Pow(1.4, float64(min(looks, 20)))))
}

// Line says how to wait for a worktree.
type Line struct {
	Clock func() int64 // milliseconds for the store. The limit of the wait uses real time
	Wait  time.Duration
	Hold  time.Duration // a waiter that crashed keeps its place this long at most. 0 is 3 seconds
	// Stopped gives a code such as "halted", or "". It is asked before every look and directly before the grant.
	Stopped func(context.Context) string
	// Before is asked directly before each attempt to take the lease. Its error ends the wait.
	Before func(context.Context) error
}

func (l Line) stop(ctx context.Context) error {
	if l.Stopped != nil {
		if why := l.Stopped(ctx); why != "" {
			return wire.Fail(wire.Refused, why)
		}
	}
	if ctx.Err() != nil {
		return wire.Fail(wire.Refused, "wait_canceled")
	}
	return nil
}

// LeaseWhenFree waits in order for a worktree. The line decides who asks first. Only Lease grants, in one transaction.
// The end of the context ends the wait. A task that is canceled in the store ends it too.
func LeaseWhenFree(ctx context.Context, s *Store, id string, w Want, l Line) (Lease, error) {
	if l.Hold == 0 {
		l.Hold = defaultHold
	}
	if l.Wait < 0 || l.Hold < 100*time.Millisecond {
		return Lease{}, wire.Fail(wire.Usage, "bad_wait")
	}
	end := time.Now().Add(l.Wait)
	rest := func(d time.Duration, wake <-chan struct{}) { nap(ctx, max(0, min(d, time.Until(end))), wake) }
	timedOut := func() error {
		if time.Now().Before(end) {
			return nil
		}
		return wire.Fail(wire.Unavailable, "wait_timed_out")
	}
	join := func() (int64, error) {
		for {
			if err := l.stop(ctx); err != nil {
				return 0, err
			}
			ticket, err := s.Enqueue(ctx, id, w.Worktree, w.Actor, l.Hold.Milliseconds(), l.Clock())
			if wire.CodeOf(err) != "store_is_busy" && ctx.Err() == nil {
				return ticket, err
			}
			if err == nil {
				return ticket, nil
			}
			if err := timedOut(); err != nil {
				return 0, err
			}
			rest(time.Millisecond, nil)
		}
	}
	var err error
	if w.Ticket, err = join(); err != nil {
		return Lease{}, err
	}
	defer func() {
		if w.Ticket != 0 {
			_ = s.Leave(context.WithoutCancel(ctx), w.Ticket) // otherwise it ends by itself after Hold
		}
	}()
	kept, looks, before := time.Now(), int64(0), int64(-1)
	for {
		if err := l.stop(ctx); err != nil {
			return Lease{}, err
		}
		changed := s.Changed()
		seen, err := s.Turn(ctx, id, w, l.Clock())
		if err != nil {
			if ctx.Err() != nil {
				continue // the reason of the stop
			}
			return Lease{}, err
		}
		if seen.Refusal == nil {
			if err := l.stop(ctx); err != nil {
				return Lease{}, err
			}
			if l.Before != nil {
				if err := l.Before(ctx); err != nil {
					return Lease{}, err
				}
			}
			// Another process can still be faster. Then this one keeps its place.
			lease, err := s.Lease(ctx, id, w, l.Clock())
			if err == nil {
				w.Ticket = 0
				return lease, nil
			}
			if ctx.Err() == nil && !passes(err) {
				return Lease{}, err
			}
		} else if !passes(seen.Refusal) {
			return Lease{}, seen.Refusal
		}
		if err := timedOut(); err != nil {
			return Lease{}, err
		}
		if time.Since(kept) > l.Hold/3 {
			// A place that ran out is lost. The task queues again at the end.
			if ok, err := s.Stay(ctx, w.Ticket, l.Hold.Milliseconds(), l.Clock()); err == nil && !ok {
				if w.Ticket, err = join(); err != nil {
					return Lease{}, err
				}
			}
			kept = time.Now()
		}
		if looks++; seen.Ahead != before {
			looks = 0
		}
		before = seen.Ahead
		if seen.Ahead > 0 {
			changed = nil // only the first in line has to know at once
		}
		rest(pause(seen.Ahead, looks), changed)
	}
}
