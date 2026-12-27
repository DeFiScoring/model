//go:build authority

package bridge_test

import (
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/bridge/servicetest"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// The real service (#114) behind Remote, one new process for each command.

func want(t *testing.T, err error, code string) {
	t.Helper()
	got := ""
	if err != nil {
		got = wire.CodeOf(err)
	}
	if got != code {
		t.Errorf("got %q (%v), want %q", got, err, code)
	}
}

var sha = strings.Repeat("a", 40)

type agent struct {
	*testing.T
	w *servicetest.World
	r bridge.Remote
}

func newAgent(t *testing.T) agent {
	t.Parallel()
	w := servicetest.New(t)
	return agent{t, w, w.Remote("worker")}
}

func (a agent) open(who bridge.Actor, purpose string) bridge.Session {
	a.Helper()
	s, err := a.r.Open(a.Context(), bridge.Opening{Actor: who, Purpose: purpose, Task: "task.one", TTLMS: 600_000})
	want(a.T, err, "")
	return s
}

func (a agent) lease(s bridge.Session, ttl int64) bridge.WriteLease {
	a.Helper()
	l, err := a.r.Acquire(a.Context(), bridge.LeaseRequest{Session: s, Worktree: "wt.1", BaseSHA: sha, TTLMS: ttl})
	want(a.T, err, "")
	return l
}

func write(s bridge.Session, l *bridge.WriteLease) bridge.Action {
	return bridge.Action{Session: s, Operation: "worktree_write", Subject: "task.one", Key: "k", Attempt: 1, InputDigest: wire.MustDigest("x"), Revision: sha, Paths: []string{"worktree/src/"}, Lease: l, Limits: bridge.Limits{Bytes: 1000, Files: 2, Lines: 10, WallMS: 60_000}}
}

func TestTheRealServiceGrantsOneWrite(t *testing.T) {
	a := newAgent(t)
	ctx := t.Context()
	halted, err := a.r.Halted(ctx)
	if want(t, err, ""); halted {
		t.Fatal("a new authority is halted")
	}
	s := a.open(servicetest.Writer, "implement")
	l := a.lease(s, 60_000)
	action := write(s, &l)
	g, err := a.r.Authorize(ctx, action)
	want(t, err, "")
	want(t, a.r.Check(ctx, g), "")
	usage := bridge.Usage{Calls: 1, Bytes: 1000, WallMS: 5}
	want(t, a.r.Settle(ctx, g, usage), "")
	want(t, a.r.Check(ctx, g), "grant_not_active")
	if err := a.r.Settle(ctx, g, usage); err == nil {
		t.Error("settled twice")
	}
	longer, err := a.r.Renew(ctx, l, 120_000)
	want(t, err, "")
	if longer.Token != l.Token || longer.ExpiresAt <= l.ExpiresAt {
		t.Error(longer)
	}
	want(t, a.r.Accept(ctx, longer), "")
	want(t, a.r.Release(ctx, longer), "")
	want(t, a.r.Accept(ctx, longer), "lease_not_current")
}

func TestTheRealServiceRefusesWhatThePolicyDoesNotSay(t *testing.T) {
	a := newAgent(t)
	ctx := t.Context()
	s := a.open(servicetest.Writer, "implement")
	l := a.lease(s, 60_000)
	for name, x := range map[string]struct {
		change func(*bridge.Action)
		code   string
	}{
		"no lease":       {func(x *bridge.Action) { x.Lease = nil }, "lease_required"},
		"other token":    {func(x *bridge.Action) { y := l; y.Token++; x.Lease = &y }, "lease_not_current"},
		"other place":    {func(x *bridge.Action) { x.Paths = []string{"production/src/"} }, "workspace_not_allowed"},
		"no path":        {func(x *bridge.Action) { x.Paths = nil }, "path_required"},
		"too long":       {func(x *bridge.Action) { x.Limits.WallMS = 900_000 }, "request_lifetime"},
		"too many bytes": {func(x *bridge.Action) { x.Limits.Bytes = 1 << 30 }, "budget_exhausted"},
	} {
		y := write(s, &l)
		x.change(&y)
		if _, err := a.r.Authorize(ctx, y); wire.CodeOf(err) != x.code {
			t.Errorf("%s: %v, want %s", name, err, x.code)
		}
	}
	// The policy has no operation for the first three. Only the role that submits may ask for the others, the steps on GitHub, and a person
	// signs each one.
	host := a.open(servicetest.Host, "plan")
	for code, names := range map[string][]string{
		"operation_unknown":     {"task_lease", "task_effect", "task_resolve"},
		"operation_not_allowed": {"create_branch", "push_commit", "create_draft_pull", "request_reviewers", "create_comment", "rerun_checks", "create_draft_release", "delete_draft_release", "close_pull", "delete_branch"},
	} {
		for _, name := range names {
			for _, s := range []bridge.Session{s, host} {
				_, err := a.r.Authorize(ctx, bridge.Action{Session: s, Operation: name, Key: "k", Attempt: 1, Limits: bridge.Limits{WallMS: 1000}})
				want(t, err, code)
			}
		}
	}
	_, err := a.r.Acquire(ctx, bridge.LeaseRequest{Session: host, Worktree: "wt.2", BaseSHA: sha, TTLMS: 1000})
	want(t, err, "operation_not_allowed")
	_, err = a.r.Open(ctx, bridge.Opening{Actor: bridge.Actor{ID: "nobody", Role: servicetest.Writer.Role, Kind: "model"}, Purpose: "implement", Task: "task.one", TTLMS: 1000})
	if err == nil {
		t.Error("a session for somebody unknown")
	}
	other := servicetest.Writer
	other.Role = servicetest.Security.Role
	_, err = a.r.Open(ctx, bridge.Opening{Actor: other, Purpose: "review", Task: "task.one", TTLMS: 1000})
	want(t, err, "role_not_held")
	// A worker cannot act on decisions.
	_, err = a.r.Verify(ctx, bridge.DecisionRequest{Authors: []string{}}, servicetest.Object{})
	want(t, err, "unknown_command")
}

func TestAHaltAndARevocationEndARunningGrant(t *testing.T) {
	for name, x := range map[string]struct {
		end  func(*servicetest.World)
		code string
	}{
		"halt":      {(*servicetest.World).Halt, "halted"},
		"announced": {(*servicetest.World).Announce, "halted"},
		"revoked":   {func(w *servicetest.World) { w.Revoke("actor", servicetest.Writer.ID) }, "actor_revoked"},
	} {
		t.Run(name, func(t *testing.T) {
			a := newAgent(t)
			ctx := t.Context()
			s := a.open(servicetest.Writer, "implement")
			l := a.lease(s, 60_000)
			g, err := a.r.Authorize(ctx, write(s, &l))
			want(t, err, "")
			x.end(a.w)
			want(t, a.r.Check(ctx, g), x.code)
			want(t, a.r.Accept(ctx, l), x.code)
			_, err = a.r.Authorize(ctx, write(s, &l))
			want(t, err, x.code)
			_, err = a.r.Renew(ctx, l, 60_000)
			want(t, err, x.code)
			if halted, _ := a.r.Halted(ctx); halted != (x.code == "halted") {
				t.Error("halted", halted)
			}
		})
	}
}

// A withdrawn key opens no session any more.
func TestAWithdrawnKeyOpensNoSession(t *testing.T) {
	a := newAgent(t)
	a.open(servicetest.Writer, "implement")
	a.w.Revoke("signing-key", "key-"+servicetest.Writer.ID)
	_, err := a.r.Open(t.Context(), bridge.Opening{Actor: servicetest.Writer, Purpose: "implement", Task: "task.one", TTLMS: 1000})
	want(t, err, "session_signature")
	a.w.Halt()
	_, err = a.r.Open(t.Context(), bridge.Opening{Actor: servicetest.WriterTwo, Purpose: "implement", Task: "task.one", TTLMS: 1000})
	want(t, err, "halted")
	a.w.Resume()
	a.open(servicetest.WriterTwo, "implement")
}
