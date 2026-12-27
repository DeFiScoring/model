// Package authoritytest is an authority for tests only. It grants what the test lets it grant.
//
// No other package may import it outside of its tests. A test of package orchestration checks that.
package authoritytest

import (
	"context"
	"strconv"
	"sync"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Call is one question to the fake.
type Call struct {
	Name   string // authorize, halted, acquire, renew, accept, release, verify or settle
	N      int    // how often this name was asked, from 1
	Action bridge.Action
	Lease  bridge.WriteLease
	Asked  bridge.LeaseRequest
	// Of verify and settle.
	Question bridge.Question
	Ticket   string
	Used     bool
}

type held struct {
	token int64
	end   int64
}

// Fake is bridge.Authority and bridge.Leases. Its zero value with a clock grants everything that the rules of a lease allow.
type Fake struct {
	Clock func() int64
	// On runs before each answer, outside of the lock. It can refuse, wait, panic or count. An error is the answer.
	On func(ctx context.Context, c Call) error
	// Grant and Lease change an answer.
	Grant func(bridge.Grant) bridge.Grant
	Lease func(c Call, l bridge.WriteLease) bridge.WriteLease
	// Rule answers Verify. Without it nothing is signed.
	Rule func(q bridge.Question) bridge.Ruling

	mu     sync.Mutex
	calls  []Call
	count  map[string]int
	halted bool
	held   map[string]held
	tokens map[string]int64
}

// Change runs fn while no question is answered. Use it to change a field while others ask.
func (f *Fake) Change(fn func()) {
	f.mu.Lock()
	defer f.mu.Unlock()
	fn()
}

// New returns a fake that grants.
func New(clock func() int64) *Fake { return &Fake{Clock: clock} }

// Halt stops or allows all work.
func (f *Fake) Halt(on bool) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.halted = on
}

// Calls returns all questions with this name, or all of them for "".
func (f *Fake) Calls(name string) (out []Call) {
	f.mu.Lock()
	defer f.mu.Unlock()
	for _, c := range f.calls {
		if name == "" || c.Name == name {
			out = append(out, c)
		}
	}
	return out
}

func (f *Fake) ask(ctx context.Context, c Call) (Call, error) {
	f.mu.Lock()
	if f.count == nil {
		f.count, f.held, f.tokens = map[string]int{}, map[string]held{}, map[string]int64{}
	}
	f.count[c.Name]++
	c.N = f.count[c.Name]
	f.calls = append(f.calls, c)
	on := f.On
	f.mu.Unlock()
	if on != nil {
		return c, on(ctx, c)
	}
	return c, nil
}

// Authorize grants an action for one minute.
func (f *Fake) Authorize(ctx context.Context, a bridge.Action) (bridge.Grant, error) {
	c, err := f.ask(ctx, Call{Name: "authorize", Action: a})
	if err != nil {
		return bridge.Grant{}, err
	}
	g := bridge.Grant{ID: "grant." + strconv.Itoa(c.N), ActionDigest: wire.MustDigest(a), ExpiresAt: wire.FormatUTC(f.Clock() + 60000)}
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.Grant != nil {
		g = f.Grant(g)
	}
	return g, nil
}

// Verify answers with Rule.
func (f *Fake) Verify(ctx context.Context, q bridge.Question) (bridge.Ruling, error) {
	if _, err := f.ask(ctx, Call{Name: "verify", Question: q}); err != nil {
		return bridge.Ruling{}, err
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.Rule == nil {
		return bridge.Ruling{}, wire.Fail(wire.Refused, "not_signed")
	}
	return f.Rule(q), nil
}

// Settle records whether a ticket was used.
func (f *Fake) Settle(ctx context.Context, ticket string, used bool) error {
	_, err := f.ask(ctx, Call{Name: "settle", Ticket: ticket, Used: used})
	return err
}

// Halted answers what Halt set.
func (f *Fake) Halted(ctx context.Context) (bool, error) {
	if _, err := f.ask(ctx, Call{Name: "halted"}); err != nil {
		return false, err
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.halted, nil
}

func (f *Fake) answer(c Call, l bridge.WriteLease) bridge.WriteLease {
	if f.Lease != nil {
		return f.Lease(c, l)
	}
	return l
}

// Acquire gives a worktree to one writer, with a higher token each time.
func (f *Fake) Acquire(ctx context.Context, q bridge.LeaseRequest) (bridge.WriteLease, error) {
	c, err := f.ask(ctx, Call{Name: "acquire", Asked: q})
	if err != nil {
		return bridge.WriteLease{}, err
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	now := f.Clock()
	if h, there := f.held[q.Worktree]; there && now < h.end {
		return bridge.WriteLease{}, wire.Fail(wire.Refused, "worktree_has_a_writer")
	}
	f.tokens[q.Worktree]++
	h := held{f.tokens[q.Worktree], now + q.TTLMS}
	f.held[q.Worktree] = h
	return f.answer(c, bridge.WriteLease{Worktree: q.Worktree, Token: h.token, ExpiresAt: wire.FormatUTC(h.end)}), nil
}

func (f *Fake) current(l bridge.WriteLease) error {
	if h, there := f.held[l.Worktree]; !there || h.token != l.Token || f.Clock() >= h.end {
		return wire.Fail(wire.Refused, "stale_token")
	}
	return nil
}

// Renew moves the end of a lease that is current.
func (f *Fake) Renew(ctx context.Context, l bridge.WriteLease, ttlMS int64) (bridge.WriteLease, error) {
	c, err := f.ask(ctx, Call{Name: "renew", Lease: l})
	if err != nil {
		return bridge.WriteLease{}, err
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	if err := f.current(l); err != nil {
		return bridge.WriteLease{}, err
	}
	h := held{l.Token, f.Clock() + ttlMS}
	f.held[l.Worktree] = h
	l.ExpiresAt = wire.FormatUTC(h.end)
	return f.answer(c, l), nil
}

// Accept refuses output of a lease that is not current.
func (f *Fake) Accept(ctx context.Context, l bridge.WriteLease) error {
	if _, err := f.ask(ctx, Call{Name: "accept", Lease: l}); err != nil {
		return err
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.current(l)
}

// Release ends a lease.
func (f *Fake) Release(ctx context.Context, l bridge.WriteLease) error {
	if _, err := f.ask(ctx, Call{Name: "release", Lease: l}); err != nil {
		return err
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	if err := f.current(l); err != nil {
		return err
	}
	delete(f.held, l.Worktree)
	return nil
}
