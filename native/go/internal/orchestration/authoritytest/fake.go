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
	Name   string // of the method in lower case: open, authorize, check, settle, halted, acquire, renew, accept, release, verify, begin, ready, finish, outcome or reconcile
	N      int    // how often this name was asked, from 1
	Open   bridge.Opening
	Action bridge.Action
	Lease  bridge.WriteLease
	Asked  bridge.LeaseRequest
	// Of the questions about decisions.
	Request bridge.DecisionRequest
	State   string // that finish or reconcile reports
}

type held struct {
	token int64
	end   int64
}

type used struct {
	state   string
	attempt int64
}

// Fake is bridge.Authority, bridge.Leases and bridge.Decisions. Its zero value with a clock grants everything that the rules of a lease
// allow, also operations that the real policy does not have. So a pass with it says nothing about the policy; the tests with the build tag
// authority ask the real service.
type Fake struct {
	Clock func() int64
	// On runs before each answer, outside of the lock. It can refuse, wait, panic or count. An error is the answer.
	On func(ctx context.Context, c Call) error
	// Session, Grant and Lease change an answer.
	Session func(bridge.Session) bridge.Session
	Grant   func(bridge.Grant) bridge.Grant
	Lease   func(c Call, l bridge.WriteLease) bridge.WriteLease
	// Rule accepts or refuses a decision. Without it nothing is signed.
	Rule func(q bridge.DecisionRequest, envelope any) (bridge.Ruling, error)

	mu     sync.Mutex
	calls  []Call
	count  map[string]int
	halted bool
	held   map[string]held
	tokens map[string]int64
	active map[string]bool // redeemed grants
	used   map[string]used // operations by key
}

var (
	_ bridge.Authority = (*Fake)(nil)
	_ bridge.Leases    = (*Fake)(nil)
	_ bridge.Decisions = (*Fake)(nil)
)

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
		f.count, f.held, f.tokens, f.active, f.used = map[string]int{}, map[string]held{}, map[string]int64{}, map[string]bool{}, map[string]used{}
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

func refuse(code string) error { return wire.Fail(wire.Refused, code) }

// Open gives a session to everybody.
func (f *Fake) Open(ctx context.Context, o bridge.Opening) (bridge.Session, error) {
	c, err := f.ask(ctx, Call{Name: "open", Open: o})
	if err != nil {
		return bridge.Session{}, err
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.halted {
		return bridge.Session{}, refuse("halted")
	}
	s := bridge.Session{Token: "session." + strconv.Itoa(c.N), Actor: o.Actor, Purpose: o.Purpose, Task: o.Task, Epoch: 1}
	if f.Session != nil {
		s = f.Session(s)
	}
	return s, nil
}

// Authorize grants an action for one minute.
func (f *Fake) Authorize(ctx context.Context, a bridge.Action) (bridge.Grant, error) {
	c, err := f.ask(ctx, Call{Name: "authorize", Action: a})
	if err != nil {
		return bridge.Grant{}, err
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	if f.halted {
		return bridge.Grant{}, refuse("halted")
	}
	g := bridge.Grant{ID: "grant." + strconv.Itoa(c.N), ActionDigest: wire.MustDigest(a), ExpiresAt: f.Clock() + 60000}
	f.active[g.ID] = true
	if f.Grant != nil {
		g = f.Grant(g)
	}
	return g, nil
}

// Check refuses a grant that was settled, and every grant after a halt.
func (f *Fake) Check(ctx context.Context, g bridge.Grant) error {
	if _, err := f.ask(ctx, Call{Name: "check"}); err != nil {
		return err
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	switch {
	case f.halted:
		return refuse("halted")
	case !f.active[g.ID]:
		return refuse("grant_not_active")
	}
	return nil
}

// Settle ends a grant.
func (f *Fake) Settle(ctx context.Context, g bridge.Grant, _ bridge.Usage) error {
	if _, err := f.ask(ctx, Call{Name: "settle"}); err != nil {
		return err
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	if !f.active[g.ID] {
		return refuse("grant_not_active")
	}
	delete(f.active, g.ID)
	return nil
}

func (f *Fake) rule(q bridge.DecisionRequest, envelope any) (bridge.Ruling, error) {
	switch {
	case f.halted:
		return bridge.Ruling{}, refuse("halted")
	case f.Rule == nil:
		return bridge.Ruling{}, refuse("not_signed")
	}
	return f.Rule(q, envelope)
}

// Verify answers with Rule.
func (f *Fake) Verify(ctx context.Context, q bridge.DecisionRequest, envelope any) (bridge.Ruling, error) {
	if _, err := f.ask(ctx, Call{Name: "verify", Request: q}); err != nil {
		return bridge.Ruling{}, err
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.rule(q, envelope)
}

// Reviewer accepts everybody.
func (f *Fake) Reviewer(context.Context, string) error { return nil }

// Objection answers with Rule.
func (f *Fake) Objection(ctx context.Context, q bridge.DecisionRequest, envelope any) (bridge.Ruling, error) {
	return f.Verify(ctx, q, envelope)
}

func keyOf(q bridge.DecisionRequest) string {
	return wire.MustDigest([]any{q.Operation, q.Task, q.Repo, q.Revision, q.InputDigest, q.PatchDigest})
}

// Begin answers with Rule, and starts each operation once.
func (f *Fake) Begin(ctx context.Context, q bridge.DecisionRequest, envelope any) (bridge.Begun, error) {
	if _, err := f.ask(ctx, Call{Name: "begin", Request: q}); err != nil {
		return bridge.Begun{}, err
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	ruling, err := f.rule(q, envelope)
	if err != nil {
		return bridge.Begun{}, err
	}
	key := keyOf(q)
	last := f.used[key]
	switch last.state {
	case bridge.Done:
		return bridge.Begun{State: bridge.Already, OpKey: key}, nil
	case bridge.Started:
		return bridge.Begun{State: bridge.InProgress, OpKey: key}, nil
	case bridge.Unknown:
		return bridge.Begun{State: bridge.Unknown, OpKey: key}, nil
	}
	f.used[key] = used{bridge.Started, last.attempt + 1}
	t := bridge.Ticket{OpKey: key, Attempt: last.attempt + 1, Token: "ticket", Deadline: f.Clock() + 60000}
	return bridge.Begun{State: bridge.Started, OpKey: key, Ticket: t, Ruling: ruling}, nil
}

// Ready refuses an operation that has ended, and every one after a halt.
func (f *Fake) Ready(ctx context.Context, t bridge.Ticket) error {
	if _, err := f.ask(ctx, Call{Name: "ready"}); err != nil {
		return err
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	switch {
	case f.halted:
		return refuse("halted")
	case f.used[t.OpKey] != used{bridge.Started, t.Attempt}:
		return refuse("operation_not_started")
	}
	return nil
}

func (f *Fake) end(key, state string) (string, error) {
	u, there := f.used[key]
	if !there {
		return "", refuse("operation_unknown")
	}
	if u.state != bridge.Done && (state == bridge.Done || u.state == bridge.Started) {
		u.state = state
		f.used[key] = u
	}
	return u.state, nil
}

// Finish records how an operation ended.
func (f *Fake) Finish(ctx context.Context, t bridge.Ticket, state string) (string, error) {
	if _, err := f.ask(ctx, Call{Name: "finish", State: state}); err != nil {
		return "", err
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.end(t.OpKey, state)
}

// Outcome is what Finish recorded.
func (f *Fake) Outcome(ctx context.Context, q bridge.DecisionRequest) (opKey, state string, err error) {
	if _, err := f.ask(ctx, Call{Name: "outcome", Request: q}); err != nil {
		return "", "", err
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	return keyOf(q), f.used[keyOf(q)].state, nil
}

// Reconcile believes what was found.
func (f *Fake) Reconcile(ctx context.Context, opKey, found, _ string) (string, error) {
	if _, err := f.ask(ctx, Call{Name: "reconcile", State: found}); err != nil {
		return "", err
	}
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.end(opKey, found)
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
		return bridge.WriteLease{}, refuse("worktree_has_a_writer")
	}
	f.tokens[q.Worktree]++
	h := held{f.tokens[q.Worktree], now + q.TTLMS}
	f.held[q.Worktree] = h
	return f.answer(c, bridge.WriteLease{Session: q.Session, Worktree: q.Worktree, Token: h.token, ExpiresAt: h.end}), nil
}

func (f *Fake) current(l bridge.WriteLease) error {
	if h, there := f.held[l.Worktree]; !there || h.token != l.Token || f.Clock() >= h.end {
		return refuse("stale_token")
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
	l.ExpiresAt = h.end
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

// Held returns the worktrees that have a writer.
func (f *Fake) Held() (out []string) {
	f.mu.Lock()
	defer f.mu.Unlock()
	for worktree, h := range f.held {
		if f.Clock() < h.end {
			out = append(out, worktree)
		}
	}
	return out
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
