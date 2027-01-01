package orchestration

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"io/fs"
	"log/slog"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"syscall"
	"testing"
	"time"

	json "encoding/json/v2"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/orchestration/authoritytest"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

type work = func(context.Context, *Job) (any, error)

func patch(context.Context, *Job) (any, error) { return doc{"patch": 1}, nil }

// ready makes a store with one accepted task and a run that would pass.
func ready(t testing.TB, w work) (*opened, *authoritytest.Fake, Run) {
	t.Helper()
	o := open(t, Limits{BackoffMS: 1, MaxAttempts: 20})
	add(t, o.s, task("a"))
	fake := authoritytest.New(wall)
	return o, fake, Run{Store: o.s, Authority: fake, Leases: fake, ID: "task.a", Actor: writer, Worktree: "wt.1", Clock: wall, Steps: reviewed(w)}
}

// again waits for the end of the pause between two attempts.
func again(r Run) (Outcome, error) { time.Sleep(50 * time.Millisecond); return RunTask(bg, r) }

func TestADeterministicToolAvoidsTheSpecialistButNotTheReview(t *testing.T) {
	t.Parallel()
	called := 0
	_, _, r := ready(t, func(context.Context, *Job) (any, error) { called++; return nil, nil })
	seen, v, s := []string{}, r.Steps.Verify.Review, r.Steps.Security.Review
	r.Steps.Verify.Review = func(ctx context.Context, c Case) (Given, error) { seen = append(seen, "v"); return v(ctx, c) }
	r.Steps.Security.Review = func(ctx context.Context, c Case) (Given, error) { seen = append(seen, "s"); return s(ctx, c) }
	r.Steps.Tools = []Tool{
		{"scan", func(context.Context, View) (Found, error) { return Found{Facts: doc{"hits": 1}}, nil }},
		{"codemod", func(_ context.Context, x View) (Found, error) {
			return Found{Resolved: doc{"patch": fmt.Sprint("from ", x.Facts[0]["hits"])}}, nil
		}},
	}
	out := must(RunTask(bg, r))(t)
	equal(t, []any{out.Task.State, out.SpecialistCalled, called, seen}, []any{Verified, false, 0, []string{"v", "s"}})
}

func TestAReviewerCannotChangeTheCandidate(t *testing.T) {
	t.Parallel()
	body := doc{"files": []any{"src/a/x.mjs"}}
	o, _, r := ready(t, func(context.Context, *Job) (any, error) { return body, nil })
	sum, v, s := "", r.Steps.Verify.Review, r.Steps.Security.Review
	r.Steps.Verify.Review = func(ctx context.Context, c Case) (Given, error) {
		g, err := v(ctx, c)
		c.Body.(map[string]any)["files"], c.Task.Scope.Write[0], sum = []any{"b"}, "/", c.Digest // only its own copy
		return g, err
	}
	r.Steps.Security.Review = func(ctx context.Context, c Case) (Given, error) {
		equal(t, []any{c.Body, c.Digest, c.Task.Scope.Write[0]}, []any{body, sum, "src/a/"})
		if text, _ := wire.Canonical([]any{c.Task, c.Body, c.Facts}); strings.Contains(string(text), "decision") {
			t.Error("the second reviewer sees the first review")
		}
		return s(ctx, c)
	}
	equal(t, must(RunTask(bg, r))(t).Task.State, Verified)
	equal(t, must(o.s.Candidate(bg, "task.a"))(t).Body, body)
}

func TestACrashDuringReviewResumesTheMissingReviewOnly(t *testing.T) {
	t.Parallel()
	count := map[string]int{}
	o, _, r := ready(t, func(context.Context, *Job) (any, error) { count["write"]++; return doc{"p": 1}, nil })
	fail, v, s := true, r.Steps.Verify.Review, r.Steps.Security.Review
	r.Steps.Verify.Review = func(ctx context.Context, c Case) (Given, error) { count["verify"]++; return v(ctx, c) }
	r.Steps.Security.Review = func(ctx context.Context, c Case) (Given, error) {
		if count["security"]++; fail {
			return Given{}, errors.New("synthetic crash")
		}
		return s(ctx, c)
	}
	if _, err := RunTask(bg, r); err == nil || err.Error() != "synthetic crash" {
		t.Error(err)
	}
	equal(t, get(t, o.s, "task.a").State, Running)
	fail = false
	equal(t, must(RunTask(bg, r))(t).Task.State, Verified)
	equal(t, count, doc{"write": 1, "verify": 1, "security": 2})
}

func TestAFailedWriterGivesTheLeaseBackAndAnEffectRunsOnce(t *testing.T) {
	t.Parallel()
	writes, first := 0, true
	o, fake, r := ready(t, func(ctx context.Context, j *Job) (any, error) {
		out, err := j.Effect(ctx, "file", doc{"a": 1}, func(context.Context) (any, error) { writes++; return doc{"n": writes}, nil })
		if first {
			first = false
			return nil, errors.New("synthetic failure")
		}
		return out, err
	})
	if _, err := RunTask(bg, r); err == nil || err.Error() != "synthetic failure" {
		t.Error(err)
	}
	equal(t, get(t, o.s, "task.a").State, Scoped)
	equal(t, len(fake.Calls("release")), 1)
	equal(t, must(again(r))(t).Task.State, Verified)
	equal(t, writes, 1)
	equal(t, must(o.s.Candidate(bg, "task.a"))(t).Body, doc{"n": 1})
}

func TestMissingAndSharedReviewersAndAnEmptyCandidateAreRefused(t *testing.T) {
	t.Parallel()
	o, _, r := ready(t, func(context.Context, *Job) (any, error) { return nil, nil })
	for _, x := range []struct {
		verify, security Reviewer
		code             string
	}{
		{Reviewer{writer.ID, r.Steps.Verify.Review}, r.Steps.Security, "reviewers_must_be_separate"}, {r.Steps.Verify, Reviewer{"actor.VERIFIER", r.Steps.Security.Review}, "reviewers_must_be_separate"},
		{r.Steps.Verify, Reviewer{}, "reviewer_missing"}, {Reviewer{ID: verifier.ID}, r.Steps.Security, "reviewer_missing"},
	} {
		y := r
		y.Steps.Verify, y.Steps.Security = x.verify, x.security
		fails[Outcome](t, x.code)(RunTask(bg, y))
	}
	equal(t, get(t, o.s, "task.a").State, Scoped)
	_, err := RunTask(bg, r)
	equal(t, kindCode(err), "abstained:no_candidate")
}

func TestARunTakesOverWhatADeadWorkerLeft(t *testing.T) {
	t.Parallel()
	o := open(t, Limits{})
	add(t, o.s, task("a"))
	k := must(lease(o.s, "task.a", "wt.1", writer, 10000, at(1)))(t)
	must(o.s.Start(bg, "task.a", writer, k, at(1)))(t)
	run := func(now int64) (Outcome, error) {
		clock := func() int64 { return now }
		fake := authoritytest.New(clock)
		return RunTask(bg, Run{Store: o.s, Authority: fake, Leases: fake, ID: "task.a", Actor: writer2, Worktree: "wt.1", Clock: clock, Steps: reviewedFor(writer2, func(context.Context, *Job) (any, error) { return doc{"files": []any{"src/a/new.mjs"}}, nil })})
	}
	fails[Outcome](t, "wrong_state")(run(at(5)))
	equal(t, get(t, o.s, "task.a").Lease.Holder, writer.ID) // the worker may still be alive
	equal(t, reason(must(run(at(45)))(t).Task), "reviews_passed")
	fails[string](t, "wrong_state")(o.s.Submit(bg, "task.a", writer, k, doc{"files": []any{"late"}}, nil, at(46)))
}

func TestAStopDuringTheWriteEndsTheRunBeforeTheSeal(t *testing.T) {
	t.Parallel()
	var fake *authoritytest.Fake
	o, f, r := ready(t, func(context.Context, *Job) (any, error) { fake.Halt(true); return doc{"files": []any{}}, nil })
	fake = f
	r.Steps.Verify.Review = func(context.Context, Case) (Given, error) { t.Error("a review during a stop"); return Given{}, nil }
	fails[Outcome](t, "halted")(RunTask(bg, r))
	equal(t, get(t, o.s, "task.a").State, Scoped)
	if must(o.s.Candidate(bg, "task.a"))(t) != nil {
		t.Error("a candidate was sealed")
	}
}

func TestAReadOnlyTaskHasOneReviewAndNoLease(t *testing.T) {
	t.Parallel()
	o, fake, r := ready(t, nil)
	add(t, o.s, readTask("r"))
	fails[Outcome](t, "read_task_required")(RunReadTask(bg, r))
	r.ID, r.Actor = "task.r", analyst("1")
	r.Steps = reviewedFor(r.Actor, func(ctx context.Context, j *Job) (any, error) {
		_, err := j.Effect(ctx, "w", nil, func(context.Context) (any, error) { t.Error("a write of a read-only task"); return nil, nil })
		refused(t, err, "read_only_task_cannot_write")
		return doc{"answer": 1}, nil
	})
	fails[Outcome](t, "write_task_required")(RunTask(bg, r))
	equal(t, must(RunReadTask(bg, r))(t).Task.State, Verified)
	equal(t, len(fake.Calls("acquire")), 0)
}

// ---- the authority

func names(calls []authoritytest.Call) (out []string) {
	for _, c := range calls {
		out = append(out, c.Name)
	}
	return out
}

// writing does one effect and seals. It counts the writes.
func writing(n *atomic.Int64) work {
	return func(ctx context.Context, j *Job) (any, error) {
		return j.Effect(ctx, "file", doc{"a": 1}, func(context.Context) (any, error) { return doc{"n": n.Add(1)}, nil })
	}
}

func TestTheAuthorityIsAskedBeforeEachStepAndAcceptIsTheLastQuestion(t *testing.T) {
	t.Parallel()
	var n atomic.Int64
	var seen Task
	o, fake, r := ready(t, func(ctx context.Context, j *Job) (any, error) { seen = j.Task; return writing(&n)(ctx, j) })
	fake.On = func(_ context.Context, c authoritytest.Call) error {
		if c.Name == "accept" && must(o.s.Candidate(bg, "task.a"))(t) != nil {
			t.Error("sealed before the last question")
		}
		if c.Name == "acquire" && get(t, o.s, "task.a").Lease == nil {
			t.Error("the right to write was taken without a lease in the store")
		}
		return nil
	}
	st := must(o.s.Status(bg, "task.a"))(t)
	equal(t, must(RunTask(bg, r))(t).Task.State, Verified)
	equal(t, names(fake.Calls("")), strings.Fields("halted open acquire authorize authorize accept settle settle halted accept release halted halted"))
	session := bridge.Session{Token: "session.1", Actor: bridge.Actor(writer), Purpose: "implement", Task: "task.a", Epoch: 1}
	equal(t, fake.Calls("open")[0].Open, bridge.Opening{Actor: session.Actor, Purpose: "implement", Task: "task.a", TTLMS: 720000})
	equal(t, fake.Calls("acquire")[0].Asked, bridge.LeaseRequest{Session: session, Worktree: "wt.1", BaseSHA: st.Task.Target.BaseSHA, TTLMS: 60000})
	work, effect := fake.Calls("authorize")[0].Action, fake.Calls("authorize")[1].Action
	right := fake.Calls("accept")[0].Lease
	limits := bridge.Limits{Bytes: 1 << 20, Files: st.Task.Budget.MaxFiles, Lines: st.Task.Budget.MaxChangedLines, WallMS: 600000}
	input := func(key string, input any) string {
		return wire.MustDigest(doc{"input": input, "key": key, "task": "task.a", "token": 1, "worktree": "wt.1"})
	}
	view := View{Task: seen, Facts: []map[string]any{}}
	equal(t, work, bridge.Action{Session: session, Operation: "worktree_write", Subject: "task.a", Key: "work", Attempt: 1, InputDigest: input("work", view), Revision: st.Task.Target.BaseSHA, Epoch: st.Epoch, Paths: []string{"worktree/src/a/"}, Lease: &right, Limits: limits})
	equal(t, effect, bridge.Action{Session: session, Operation: "task_effect", Subject: "task.a", Key: "file", Attempt: 1, InputDigest: input("file", wire.MustDigest(doc{"a": 1})), Revision: st.Task.Target.BaseSHA, Epoch: st.Epoch, Lease: &right, Limits: limits})
}

func TestNoAuthorityMeansNoWork(t *testing.T) {
	t.Parallel()
	_, fake, r := ready(t, func(context.Context, *Job) (any, error) { t.Error("it worked"); return nil, nil })
	for _, x := range []struct {
		a    bridge.Authority
		l    bridge.Leases
		code string
	}{{nil, nil, "halted"}, {bridge.None{}, fake, "halted"}, {fake, nil, "authority_not_connected"}, {fake, bridge.None{}, "authority_not_connected"}} {
		r.Authority, r.Leases = x.a, x.l
		fails[Outcome](t, x.code)(again(r))
	}
}

// Every question fails in every way, one at a time. Nothing after the failed question may happen.
func TestAFailedQuestionStopsTheStep(t *testing.T) {
	t.Parallel()
	ways := map[string]struct {
		on   func(context.Context) error
		code string
	}{
		"refuses": {func(context.Context) error { return wire.Fail(wire.Refused, "synthetic_denial") }, "synthetic_denial"},
		"dies":    {func(context.Context) error { return errors.New("connection reset") }, "authority_failed"},
		"panics":  {func(context.Context) error { panic("synthetic") }, "authority_failed"},
		"silent":  {func(ctx context.Context) error { <-ctx.Done(); return ctx.Err() }, "authority_timeout"},
		// It ignores its context and says yes, but too late.
		"late": {func(context.Context) error { time.Sleep(4 * time.Second); return nil }, "authority_timeout"},
	}
	for _, q := range []struct {
		name           string
		n              int
		writes, sealed bool
	}{
		{"halted", 1, false, false}, {"open", 1, false, false}, {"acquire", 1, false, false}, {"authorize", 1, false, false}, {"authorize", 2, false, false},
		{"accept", 1, true, false}, {"halted", 2, true, false}, {"accept", 2, true, false}, {"halted", 3, true, true}, {"halted", 4, true, true},
	} {
		for way, x := range ways {
			t.Run(q.name+strconv.Itoa(q.n)+"-"+way, func(t *testing.T) {
				t.Parallel()
				var n atomic.Int64
				o, fake, r := ready(t, writing(&n))
				r.AuthorityTimeout = 2 * time.Second
				var failed atomic.Bool
				fake.On = func(ctx context.Context, c authoritytest.Call) error {
					if c.Name == q.name && c.N == q.n {
						failed.Store(true)
						return x.on(ctx)
					}
					return nil
				}
				_, err := RunTask(bg, r)
				if !failed.Load() {
					t.Fatal("the question was not asked")
				}
				want := x.code
				if q.name == "halted" {
					want = "authority_silent"
				}
				refused(t, err, want)
				equal(t, n.Load() == 1, q.writes)
				equal(t, must(o.s.Candidate(bg, "task.a"))(t) != nil, q.sealed)
				if s := get(t, o.s, "task.a").State; q.sealed && s != Running || !q.sealed && s != Scoped {
					t.Errorf("state %s", s)
				}
				if q.name == "acquire" && way == "late" {
					// The lease came after all. It is given back, so the next writer does not wait until it expires.
					eventually(t, "the late lease is given back", func() bool { return len(fake.Held()) == 0 && len(fake.Calls("release")) == 1 })
				}
				fake.Change(func() { fake.On = nil })
				_, err = again(r)
				if q.name == "accept" && q.n == 1 {
					// Nobody knows whether the write counts. A person decides, and it is not repeated.
					refused(t, err, "effect_uncertain")
					equal(t, get(t, o.s, "task.a").State, AwaitingHuman)
				} else {
					check(t, err)
					equal(t, get(t, o.s, "task.a").State, Verified)
				}
				equal(t, n.Load(), 1)
			})
		}
	}
}

// The report of what a step used is not a permission. Without it the authority charges the whole limit.
func TestALostSettlementStopsNothing(t *testing.T) {
	t.Parallel()
	var n atomic.Int64
	_, fake, r := ready(t, writing(&n))
	on(fake, "settle", func(context.Context) error { return errors.New("reset") })
	equal(t, must(RunTask(bg, r))(t).Task.State, Verified)
	equal(t, []int64{n.Load(), int64(len(fake.Calls("settle")))}, []int64{1, 2})
}

func TestAnAnswerForSomethingElseStopsTheStep(t *testing.T) {
	t.Parallel()
	past := wall() - 1
	for name, x := range map[string]struct {
		change func(*authoritytest.Fake)
		code   string
	}{
		"session without token": {func(f *authoritytest.Fake) {
			f.Session = func(s bridge.Session) bridge.Session { s.Token = ""; return s }
		}, "session_for_something_else"},
		"session of another actor": {func(f *authoritytest.Fake) {
			f.Session = func(s bridge.Session) bridge.Session { s.Actor.ID = "actor.other"; return s }
		}, "session_for_something_else"},
		"session for another task": {func(f *authoritytest.Fake) {
			f.Session = func(s bridge.Session) bridge.Session { s.Task = "task.other"; return s }
		}, "session_for_something_else"},
		"session for another purpose": {func(f *authoritytest.Fake) {
			f.Session = func(s bridge.Session) bridge.Session { s.Purpose = "other"; return s }
		}, "session_for_something_else"},
		"other action": {func(f *authoritytest.Fake) {
			f.Grant = func(g bridge.Grant) bridge.Grant { g.ActionDigest = sha('0'); return g }
		}, "grant_for_something_else"},
		"no id": {func(f *authoritytest.Fake) { f.Grant = func(g bridge.Grant) bridge.Grant { g.ID = ""; return g } }, "grant_for_something_else"},
		"old grant": {func(f *authoritytest.Fake) {
			f.Grant = func(g bridge.Grant) bridge.Grant { g.ExpiresAt = past; return g }
		}, "grant_expired"},
		"endless grant": {func(f *authoritytest.Fake) {
			f.Grant = func(g bridge.Grant) bridge.Grant { g.ExpiresAt = 0; return g }
		}, "grant_expired"},
		"other worktree": {func(f *authoritytest.Fake) {
			f.Lease = func(_ authoritytest.Call, l bridge.WriteLease) bridge.WriteLease { l.Worktree = "wt.2"; return l }
		}, "lease_for_something_else"},
		"no token": {func(f *authoritytest.Fake) {
			f.Lease = func(_ authoritytest.Call, l bridge.WriteLease) bridge.WriteLease { l.Token = 0; return l }
		}, "lease_for_something_else"},
		"old lease": {func(f *authoritytest.Fake) {
			f.Lease = func(_ authoritytest.Call, l bridge.WriteLease) bridge.WriteLease { l.ExpiresAt = past; return l }
		}, "lease_expired"},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			_, fake, r := ready(t, func(context.Context, *Job) (any, error) { t.Error("it worked"); return nil, nil })
			x.change(fake)
			fails[Outcome](t, x.code)(RunTask(bg, r))
		})
	}
}

// The heartbeat keeps both leases. When one cannot be renewed, the worker stops before it writes, and nothing is taken over.
func TestALostLeaseStopsTheWorkerBeforeItWrites(t *testing.T) {
	t.Parallel()
	const ttl = 4500 * time.Millisecond
	for name, x := range map[string]struct {
		change func(*testing.T, *opened, *authoritytest.Fake)
		code   string
	}{
		"refused": {func(_ *testing.T, _ *opened, f *authoritytest.Fake) {
			on(f, "renew", func(context.Context) error { return wire.Fail(wire.Refused, "synthetic_denial") })
		}, "synthetic_denial"},
		"dies": {func(_ *testing.T, _ *opened, f *authoritytest.Fake) {
			on(f, "renew", func(context.Context) error { return errors.New("reset") })
		}, "authority_failed"},
		"silent": {func(_ *testing.T, _ *opened, f *authoritytest.Fake) {
			on(f, "renew", func(ctx context.Context) error { <-ctx.Done(); return nil })
		}, "authority_timeout"},
		"grant withdrawn": {func(_ *testing.T, _ *opened, f *authoritytest.Fake) {
			on(f, "check", func(context.Context) error { return wire.Fail(wire.Refused, "grant_revoked") })
		}, "grant_revoked"},
		"other token": {func(_ *testing.T, _ *opened, f *authoritytest.Fake) {
			f.Change(func() {
				f.Lease = func(c authoritytest.Call, l bridge.WriteLease) bridge.WriteLease {
					if c.Name == "renew" {
						l.Token++
					}
					return l
				}
			})
		}, "lease_for_something_else"},
		"expired": {func(_ *testing.T, _ *opened, f *authoritytest.Fake) {
			f.Change(func() {
				f.Lease = func(c authoritytest.Call, l bridge.WriteLease) bridge.WriteLease {
					if c.Name == "renew" {
						l.ExpiresAt = wall()
					}
					return l
				}
			})
		}, "lease_expired"},
		"store canceled": {func(t *testing.T, o *opened, _ *authoritytest.Fake) { must(o.s.Cancel(bg, "task.a", lead, wall()))(t) }, "wrong_state"},
		"store does not answer": {func(t *testing.T, o *opened, _ *authoritytest.Fake) {
			other := openDB(o.file)
			c := must(other.Conn(bg))(t)
			must(c.ExecContext(bg, "BEGIN EXCLUSIVE"))(t)
			t.Cleanup(func() { _ = other.Close() })
			time.AfterFunc(3*ttl/2, func() { _, _ = c.ExecContext(bg, "ROLLBACK"); _ = c.Close() })
		}, "lease_lost"},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			var o *opened
			var fake *authoritytest.Fake
			var r Run
			done := make(chan struct{})
			o, fake, r = ready(t, func(ctx context.Context, j *Job) (any, error) {
				defer close(done)
				x.change(t, o, fake)
				from := time.Now()
				<-ctx.Done()
				if time.Since(from) > ttl+500*time.Millisecond {
					t.Errorf("stopped only after %s", time.Since(from))
				}
				// A worker that goes on anyway does not get through.
				_, err := j.Effect(context.WithoutCancel(ctx), "file", nil, func(context.Context) (any, error) { t.Error("it wrote"); return nil, nil })
				refused(t, err, x.code)
				refused(t, j.Checkpoint(context.WithoutCancel(ctx), 1, sha('d')), x.code)
				return doc{"patch": "late"}, nil
			})
			r.TTL, r.AuthorityTimeout = ttl, 1500*time.Millisecond
			fails[Outcome](t, x.code)(RunTask(bg, r))
			<-done
			if must(o.s.Candidate(bg, "task.a"))(t) != nil {
				t.Error("something was taken over")
			}
		})
	}
}

// The lease ends in the moment between the announcement of a write and the write. The write stays open for a person.
func TestAWriteDoesNotStartWhenTheLeaseEndsAfterItsAnnouncement(t *testing.T) {
	t.Parallel()
	var wrote atomic.Bool
	var held context.Context
	ended := make(chan struct{})
	o, fake, r := ready(t, func(ctx context.Context, j *Job) (any, error) {
		held = j.held
		defer close(ended) // the run does not wait for a step that lost its lease
		return j.Effect(ctx, "file", doc{"a": 1}, func(context.Context) (any, error) { wrote.Store(true); return doc{}, nil })
	})
	r.TTL = 6 * time.Second
	fake.On = func(_ context.Context, c authoritytest.Call) error {
		if c.Name == "renew" {
			return wire.Fail(wire.Refused, "synthetic_denial")
		}
		return nil
	}
	o.s.hook = func(point string) {
		if point == "effect_announced" {
			<-held.Done()
		}
	}
	fails[Outcome](t, "synthetic_denial")(RunTask(bg, r))
	<-ended
	if wrote.Load() {
		t.Error("it wrote without a lease")
	}
	e := must(o.s.EffectKnown(bg, "task.a", "file"))(t)
	equal(t, e, true)
}

func on(f *authoritytest.Fake, name string, fn func(context.Context) error) {
	f.Change(func() {
		f.On = func(ctx context.Context, c authoritytest.Call) error {
			if c.Name == name {
				return fn(ctx)
			}
			return nil
		}
	})
}

func TestTheHeartbeatKeepsBothLeasesOfALongStep(t *testing.T) {
	t.Parallel()
	const ttl = 4500 * time.Millisecond
	_, fake, r := ready(t, func(ctx context.Context, j *Job) (any, error) {
		select {
		case <-time.After(2 * ttl):
		case <-ctx.Done():
		}
		return doc{"patch": j.WriteLease().Token}, ctx.Err()
	})
	r.TTL = ttl
	equal(t, must(RunTask(bg, r))(t).Task.State, Verified)
	if n := len(fake.Calls("renew")); n < 3 {
		t.Errorf("%d renewals", n)
	}
}

func TestAStepHasATimeLimitAndALateAnswerDoesNotCount(t *testing.T) {
	t.Parallel()
	for name, w := range map[string]work{
		"polite": func(ctx context.Context, _ *Job) (any, error) { <-ctx.Done(); return doc{"patch": 1}, nil },
		"ignores": func(context.Context, *Job) (any, error) {
			time.Sleep(400 * time.Millisecond)
			return doc{"patch": 1}, nil
		},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			o, _, r := ready(t, w)
			r.StepTimeout = 100 * time.Millisecond
			fails[Outcome](t, "step_timeout")(RunTask(bg, r))
			equal(t, get(t, o.s, "task.a").State, Scoped)
		})
	}
	_, _, r := ready(t, func(context.Context, *Job) (any, error) { panic("synthetic input") })
	_, err := RunTask(bg, r)
	equal(t, kindCode(err), "internal:step_panicked")
	if strings.Contains(err.Error(), "synthetic") {
		t.Error("the error shows the text")
	}
}

func TestTheCallerCanStopARun(t *testing.T) {
	t.Parallel()
	ctx, stop := context.WithCancelCause(bg)
	o, fake, r := ready(t, func(ctx context.Context, _ *Job) (any, error) {
		stop(wire.Fail(wire.Refused, "synthetic_stop"))
		<-ctx.Done()
		return doc{"patch": 1}, nil
	})
	fails[Outcome](t, "synthetic_stop")(RunTask(ctx, r))
	equal(t, get(t, o.s, "task.a").State, Scoped)
	equal(t, last(names(fake.Calls(""))), "release")
}

func TestTheSteadyClockNeverGoesBack(t *testing.T) {
	t.Parallel()
	now := at(100)
	monotonic := time.Now()
	clock := steadyClock(func() int64 { return now }, func() time.Time { return monotonic })
	a := clock()
	now = at(0) // the clock of the machine jumps back
	monotonic = monotonic.Add(20 * time.Millisecond)
	b := clock()
	now = at(200)
	if c := clock(); a != at(100) || b != a+20 || c != at(200) {
		t.Error(a, b, c)
	}
	// Another process still has the old clock. Nothing is written with it.
	s := open(t, Limits{}).s
	add(t, s, task("a"))
	k := begin(t, s, "task.a", "wt.1", writer, 60000, clock())
	fails[*Lease](t, "clock_moved_back")(s.Renew(bg, "task.a", writer, k, 60000, at(150)))
	must(s.Renew(bg, "task.a", writer, k, 60000, clock()))(t)
}

func TestEachTransitionIsOneRecordWithoutInput(t *testing.T) {
	t.Parallel()
	var n atomic.Int64
	_, _, r := ready(t, func(ctx context.Context, j *Job) (any, error) {
		_, err := j.Effect(ctx, "file", "SYNTHETIC-INPUT", func(context.Context) (any, error) { n.Add(1); return "SYNTHETIC-RESULT", nil })
		return doc{"text": "SYNTHETIC-CANDIDATE"}, err
	})
	var mu sync.Mutex
	var seen []Transition
	var text bytes.Buffer
	log := LogTransitions(slog.New(slog.NewJSONHandler(&text, nil)))
	r.Observe = func(x Transition) { mu.Lock(); defer mu.Unlock(); seen = append(seen, x); log(x) }
	must(RunTask(bg, r))(t)
	steps := []string{}
	for _, x := range seen {
		steps = append(steps, x.Step)
		if x.Task != "task.a" || x.Attempt != 1 || x.Trace != seen[0].Trace || x.Outcome != "ok" || x.Step != "open_session" && x.Token != 1 {
			t.Errorf("%+v", x)
		}
	}
	equal(t, steps, strings.Fields("open_session lease start acquire_right authorize_work authorize_effect accept settle_effect effect work settle_work accept seal release_right verification record_verification security record_security"))
	if strings.Contains(text.String(), "SYNTHETIC") || strings.Count(text.String(), "\n") != len(seen) {
		t.Error("wrong log")
	}
	var one map[string]any
	check(t, json.Unmarshal([]byte(strings.SplitN(text.String(), "\n", 2)[0]), &one))
	for _, k := range []string{"at", "task", "trace", "attempt", "token", "step", "outcome", "code", "duration_ms"} {
		if _, ok := one[k]; !ok {
			t.Errorf("no %s", k)
		}
	}
}

// ---- kill -9 at every point

// appends one line for each write, outside of the store.
func logged(file string) work {
	return func(ctx context.Context, j *Job) (any, error) {
		for _, key := range []string{"one", "two"} {
			if _, err := j.Effect(ctx, key, doc{"key": key}, func(context.Context) (any, error) {
				f, err := os.OpenFile(file, os.O_APPEND|os.O_CREATE|os.O_WRONLY, 0o600)
				if err != nil {
					return nil, err
				}
				_, err = fmt.Fprintln(f, key)
				return doc{"wrote": key}, errors.Join(err, f.Close())
			}); err != nil {
				return nil, err
			}
		}
		if err := j.Checkpoint(ctx, 1, sha('d')); err != nil && wire.CodeOf(err) != "checkpoint_out_of_order" {
			return nil, err
		}
		return doc{"patch": 1}, nil
	}
}

func killable(file, anchor string) (*Store, error) {
	return Open(bg, file, Options{Anchor: anchor, Authenticate: asGiven, Limits: Limits{BackoffMS: 1, MaxAttempts: 20}})
}

// A heartbeat adds points. With this lease none comes before the end, so each run has the same points, on a slow machine too.
const killedTTL = 10 * time.Second

// killChild runs a task and kills itself at the n-th point.
func killChild(a []string) error {
	s, err := killable(a[0], a[1])
	if err != nil {
		return err
	}
	var seen atomic.Int64
	s.hook = func(string) {
		if seen.Add(1) == number(a[3]) {
			_ = syscall.Kill(os.Getpid(), syscall.SIGKILL)
			select {}
		}
	}
	fake := authoritytest.New(wall)
	if _, err := RunTask(bg, Run{Store: s, Authority: fake, Leases: fake, ID: "task.a", Actor: writer, Worktree: "wt.1", Clock: wall, TTL: killedTTL, Steps: reviewed(logged(a[2]))}); err != nil {
		return err
	}
	fmt.Println("points", seen.Load())
	return nil
}

func TestAKillAtEveryPointLosesNothingAndRepeatsNoWrite(t *testing.T) {
	t.Parallel()
	setup := func(t *testing.T) (file, anchor, wrote string) {
		dir := t.TempDir()
		file, anchor, wrote = filepath.Join(dir, "db", "t.sqlite"), filepath.Join(dir, "anchor.json"), filepath.Join(dir, "wrote")
		check(t, os.Mkdir(filepath.Dir(file), 0o700))
		s := must(killable(file, anchor))(t)
		add(t, s, task("a"))
		check(t, s.Close())
		return file, anchor, wrote
	}
	file, anchor, wrote := setup(t)
	p := launch(t, "kill", file, anchor, wrote, "0")
	points := number(strings.TrimPrefix(p.line(), "points "))
	check(t, p.wait())
	if points < 20 {
		t.Fatalf("only %d points", points)
	}
	t.Logf("%d points", points)
	limit := make(chan struct{}, 6)
	for n := int64(1); n <= points; n++ {
		t.Run(strconv.FormatInt(n, 10), func(t *testing.T) {
			t.Parallel()
			limit <- struct{}{}
			defer func() { <-limit }()
			file, anchor, wrote := setup(t)
			p := launch(t, "kill", file, anchor, wrote, strconv.FormatInt(n, 10))
			if s := p.line(); s != "" || p.wait() == nil {
				t.Fatalf("not killed: %s", s)
			}
			s := must(killable(file, anchor))(t)
			defer func() { _ = s.Close() }()
			lines := func() string {
				b, err := os.ReadFile(wrote)
				if err != nil && !errors.Is(err, fs.ErrNotExist) {
					t.Fatal(err)
				}
				return string(b)
			}
			clock := func() int64 { return wall() + killedTTL.Milliseconds() + 2000 } // after the lease of the dead process
			fake := authoritytest.New(clock)
			run := func() (Outcome, error) {
				time.Sleep(30 * time.Millisecond)
				return RunTask(bg, Run{Store: s, Authority: fake, Leases: fake, ID: "task.a", Actor: writer, Worktree: "wt.1", Clock: clock, Steps: reviewed(logged(wrote))})
			}
			if get(t, s, "task.a").State != Verified {
				_, err := run()
				for i := 0; wire.CodeOf(err) == "effect_uncertain" && i < 3; i++ {
					// The person looks at what happened outside.
					effects := map[string]any{}
					for _, key := range []string{"one", "two"} {
						open := must(count(s, "SELECT COUNT(*) FROM effects WHERE key = ? AND result IS NULL", key))(t)
						if open == 1 && strings.Contains(lines(), key) {
							effects[key] = doc{"done": true, "result": doc{"wrote": key}}
						} else if open == 1 {
							effects[key] = doc{"done": false}
						}
					}
					must(s.Resolve(bg, "task.a", with(human(ReturnSubject(get(t, s, "task.a"), effects), "allow", "task"), doc{"expires_at": "2099-01-01T00:00:00Z"}), effects, clock()))(t)
					_, err = run()
				}
				check(t, err)
			}
			equal(t, get(t, s, "task.a").State, Verified)
			equal(t, lines(), "one\ntwo\n")
		})
	}
}
