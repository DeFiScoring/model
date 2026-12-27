package bridge

import (
	"context"
	"errors"
	"testing"
	"testing/synctest"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// slow gives a lease after a while, or an error when its context ends before that, as a real process does.
type slow struct {
	None
	after    time.Duration
	lease    WriteLease
	err      error
	panics   bool
	released []int64
	asked    int
}

func (s *slow) Acquire(ctx context.Context, _ LeaseRequest) (WriteLease, error) {
	s.asked++
	select {
	case <-ctx.Done():
		return WriteLease{}, bad("call_cancelled")
	case <-time.After(s.after):
	}
	if s.panics {
		panic("synthetic")
	}
	return s.lease, s.err
}

func (s *slow) Release(ctx context.Context, l WriteLease) error {
	if ctx.Err() == nil {
		s.released = append(s.released, l.Token)
	}
	return nil
}

func TestALeaseThatNobodyWaitsForIsGivenBack(t *testing.T) {
	t.Parallel()
	given := WriteLease{Worktree: "wt.1", Token: 7}
	for name, x := range map[string]struct {
		s        slow
		cancel   bool // the caller stops after a second, or else its time ends then
		token    int64
		code     string
		released int
	}{
		"in time":           {s: slow{lease: given}, token: 7},
		"late":              {s: slow{lease: given, after: 5 * time.Second}, code: "deadline_exceeded", released: 1},
		"late after a stop": {s: slow{lease: given, after: 5 * time.Second}, cancel: true, code: "call_cancelled", released: 1},
		"a late refusal":    {s: slow{err: wire.Fail(wire.Refused, "synthetic"), after: 5 * time.Second}, code: "deadline_exceeded"},
		"a late panic":      {s: slow{panics: true, after: 5 * time.Second}, code: "deadline_exceeded"},
		"never":             {s: slow{lease: given, after: time.Hour}, code: "deadline_exceeded"},
		"a refusal":         {s: slow{err: wire.Fail(wire.Refused, "synthetic")}, code: "synthetic"},
		"a panic":           {s: slow{panics: true}, code: "untyped"},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			synctest.Test(t, func(t *testing.T) {
				ctx, cancel := context.WithTimeout(t.Context(), time.Second)
				if x.cancel {
					ctx, cancel = context.WithCancel(t.Context())
					time.AfterFunc(time.Second, cancel)
				}
				defer cancel()
				from := time.Now()
				l, err := Take(ctx, &x.s, LeaseRequest{Worktree: "wt.1"})
				code := ""
				var typed *wire.Error
				if errors.As(err, &typed) {
					code = typed.Code
				} else if err != nil {
					code = "untyped"
				}
				if code != x.code || l.Token != x.token || time.Since(from) > time.Second {
					t.Error(code, l.Token, time.Since(from))
				}
				cancel() // the end of the caller changes nothing for a lease that it has
				time.Sleep(2 * lateLease)
				synctest.Wait()
				if len(x.s.released) != x.released || x.released == 1 && x.s.released[0] != given.Token {
					t.Error("released", x.s.released)
				}
			}) // synctest fails when a goroutine stays
		})
	}
}

func TestACallerThatStoppedAsksForNoLease(t *testing.T) {
	t.Parallel()
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	s := &slow{}
	if _, err := Take(ctx, s, LeaseRequest{}); err == nil || s.asked != 0 {
		t.Error(err, s.asked)
	}
}
