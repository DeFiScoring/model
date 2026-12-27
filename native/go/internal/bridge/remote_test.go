package bridge

import (
	"context"
	"errors"
	"maps"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// What Remote sends and what it takes from the service. The answers are made up, in the form that the source of the service (#114) gives
// them. The tests with the build tag authority ask the real program.

type object = map[string]any

const morning = int64(1767225600000) // 2026-01-01T00:00:00Z

// played answers one command after another, and keeps what was asked.
type played struct {
	t       *testing.T
	answers map[string]func(in object) object
	asked   []string
	last    map[string]object
}

func (p *played) Call(_ context.Context, command string, input, out any) error {
	p.t.Helper()
	v, err := wire.Generic(input)
	if err != nil {
		p.t.Fatal(err)
	}
	in := v.(object)
	p.asked = append(p.asked, command)
	p.last[command] = in
	answer := p.answers[command]
	if answer == nil {
		return wire.Fail(wire.Usage, "unknown_command")
	}
	return decode(answer(in), out)
}

func ruling(q object) object {
	subject := q["subject"]
	return object{"reviewer": "reviewer.one", "keyid": "key-1", "assurance": "software", "expires_at": morning + 1000, "decision": object{
		"schema": "dsi.decision.v1", "id": "decision.one", "kind": "review", "subject": subject, "outcome": "allow", "reason": "checks_passed", "decided_by": object{"id": "reviewer.one", "role": "security-reviewer", "kind": "tool"},
		"policy_digest": nil, "evidence_ids": []any{}, "decided_at": "2026-01-01T00:00:00Z", "expires_at": "2026-01-01T00:00:01Z",
	}}
}

var opKey = strings.Repeat("e", 64)

// good is a service that says yes to everything.
func good() map[string]func(object) object {
	word := func(o object) func(object) object { return func(object) object { return maps.Clone(o) } }
	held := func(in object) object {
		return object{"worktree_id": in["worktree_id"], "holder": "actor.one", "base_sha": in["base_sha"], "fencing_token": 7, "epoch": 3, "expires_at": morning + 1000, "audit_id": "audit.1"}
	}
	return map[string]func(object) object{
		"status":       word(object{"halted": false, "stopping": false, "epoch": 3, "trust_epoch": 1, "trust_digest": opKey, "policy_digest": opKey, "environment": "test"}),
		"session.open": word(object{"session": "token-of-the-session", "session_ref": "ref.1", "epoch": 3, "audit_id": "audit.1"}),
		"authorize": func(in object) object {
			p := in["request"].(object)["permission"].(object)
			d := ruling(object{"subject": object{"kind": "permission", "digest": wire.MustDigest(p)}})["decision"].(object)
			d["kind"], d["policy_digest"] = "permission", opKey
			return object{"grant": object{"grant_id": "grant.1", "operation": p["operation"], "binding": opKey, "expires_at": morning + 1000, "epoch": 3}, "decision": d, "audit_id": "audit.1"}
		},
		"redeem": func(in object) object {
			return object{"operation": in["request"].(object)["permission"].(object)["operation"], "audit_id": "audit.1"}
		},
		"check":           word(object{"active": true}),
		"settle":          word(object{"charged": object{"calls": 1, "bytes": 2, "tokens": 0, "wall_ms": 3}, "audit_id": "audit.1"}),
		"lease.acquire":   held,
		"lease.renew":     word(object{"expires_at": morning + 2000, "audit_id": "audit.1"}),
		"lease.accept":    word(object{"accepted": true, "audit_id": "audit.1"}),
		"lease.release":   word(object{"released": true, "audit_id": "audit.1"}),
		"decision.verify": func(in object) object { return ruling(in["request"].(object)) },
		"decision.objection": func(in object) object {
			return changed(ruling(in["request"].(object)), []string{"decision", "outcome"}, func(o object, k string) { o[k] = "deny" })
		},
		"reviewer.standing": func(in object) object { return object{"reviewer": in["reviewer"], "active": true, "trust_epoch": 1} },
		"operation.begin": func(in object) object {
			return object{"state": "started", "ticket": object{"op_key": opKey, "attempt": 1, "token": "t", "deadline": morning + 1000}, "accepted": ruling(in["request"].(object))}
		},
		"operation.confirm":   word(object{"confirmed": true}),
		"operation.check":     word(object{"active": true}),
		"operation.finish":    func(in object) object { return object{"state": in["state"]} },
		"operation.outcome":   word(object{"op_key": opKey, "state": "unknown", "attempt": 1}),
		"operation.standing":  word(object{"standing": true}),
		"operation.reconcile": func(in object) object { return object{"state": in["found"], "wait": false} },
	}
}

func remote(t *testing.T, change func(map[string]func(object) object)) (Remote, *played) {
	t.Helper()
	p := &played{t: t, answers: good(), last: map[string]object{}}
	if change != nil {
		change(p.answers)
	}
	sign := func(_ context.Context, kind string, statement any) (any, error) {
		return object{"payloadType": kind, "statement": statement}, nil
	}
	return Remote{Caller: p, Now: func() int64 { return morning }, Sign: sign, Tools: map[string]Tool{"worktree_write": {"worktree-editor", "1", opKey}}}, p
}

var (
	actor   = Actor{"actor.one", "python-ml-engineer", "model"}
	opening = Opening{actor, "implement", "task.one", 60000}
	session = Session{"token-of-the-session", actor, "implement", "task.one", 3}
	right   = WriteLease{session, "wt.1", 7, morning + 1000}
	leased  = LeaseRequest{session, "wt.1", strings.Repeat("a", 40), 1000}
	action  = Action{Session: session, Operation: "worktree_write", Subject: "task.one", Key: "k", Attempt: 1, InputDigest: opKey, Revision: strings.Repeat("a", 40), Epoch: 1, Paths: []string{"worktree/src/"}, Lease: &right, Limits: Limits{10, 2, 40, 5000}}
	grant   = Grant{"grant.1", wire.MustDigest(action), morning + 1000}
	ticket  = Ticket{opKey, 1, "t", morning + 1000}
	patch   = strings.Repeat("d", 64)
	wanted  = DecisionRequest{"task_review", "scheduler", "delivery", "host.one", "task.one", 7, "example/synthetic", strings.Repeat("a", 40), opKey, &patch, Subject{"patch", patch}, []string{"actor.one"}}
)

// every asks each command of the service once, by the method that uses it.
var every = map[string]func(context.Context, Remote) error{
	"status":          func(ctx context.Context, r Remote) error { _, err := r.Halted(ctx); return err },
	"session.open":    func(ctx context.Context, r Remote) error { _, err := r.Open(ctx, opening); return err },
	"authorize":       func(ctx context.Context, r Remote) error { _, err := r.Authorize(ctx, action); return err },
	"redeem":          func(ctx context.Context, r Remote) error { _, err := r.Authorize(ctx, action); return err },
	"check":           func(ctx context.Context, r Remote) error { return r.Check(ctx, grant) },
	"settle":          func(ctx context.Context, r Remote) error { return r.Settle(ctx, grant, Usage{1, 2, 0, 3}) },
	"lease.acquire":   func(ctx context.Context, r Remote) error { _, err := r.Acquire(ctx, leased); return err },
	"lease.renew":     func(ctx context.Context, r Remote) error { _, err := r.Renew(ctx, right, 2000); return err },
	"lease.accept":    func(ctx context.Context, r Remote) error { return r.Accept(ctx, right) },
	"lease.release":   func(ctx context.Context, r Remote) error { return r.Release(ctx, right) },
	"decision.verify": func(ctx context.Context, r Remote) error { _, err := r.Verify(ctx, wanted, object{}); return err },
	"decision.objection": func(ctx context.Context, r Remote) error {
		_, err := r.Objection(ctx, wanted, object{})
		return err
	},
	"reviewer.standing":  func(ctx context.Context, r Remote) error { return r.Reviewer(ctx, "reviewer.one") },
	"operation.begin":    func(ctx context.Context, r Remote) error { _, err := r.Begin(ctx, wanted, object{}); return err },
	"operation.confirm":  func(ctx context.Context, r Remote) error { return r.Ready(ctx, ticket) },
	"operation.check":    func(ctx context.Context, r Remote) error { return r.Ready(ctx, ticket) },
	"operation.finish":   func(ctx context.Context, r Remote) error { _, err := r.Finish(ctx, ticket, Done); return err },
	"operation.outcome":  func(ctx context.Context, r Remote) error { _, _, err := r.Outcome(ctx, wanted); return err },
	"operation.standing": func(ctx context.Context, r Remote) error { return r.Standing(ctx, wanted) },
	"operation.reconcile": func(ctx context.Context, r Remote) error {
		_, err := r.Reconcile(ctx, opKey, Done, "host.one")
		return err
	},
}

// paths lists every member of an answer, also inside others. A decision is checked by its contract instead.
func paths(o object, before []string) (out [][]string) {
	for k, v := range o {
		p := append(append([]string{}, before...), k)
		out = append(out, p)
		if inner, ok := v.(object); ok && k != "decision" {
			out = append(out, paths(inner, p)...)
		}
	}
	return out
}

func changed(o object, path []string, f func(object, string)) object {
	o = maps.Clone(o)
	if len(path) == 1 {
		f(o, path[0])
	} else {
		o[path[0]] = changed(o[path[0]].(object), path[1:], f)
	}
	return o
}

func TestAnAnswerWithAnotherFormIsNoAnswer(t *testing.T) {
	t.Parallel()
	mayBeNull := map[string]bool{"operation.outcome state": true, "operation.outcome attempt": true}
	for command, ask := range every {
		r, p := remote(t, nil)
		if err := ask(t.Context(), r); err != nil {
			t.Errorf("%s: %v", command, err)
			continue
		}
		answer := p.answers[command](p.last[command])
		ways := map[string]func(object, string){
			"missing": func(o object, k string) { delete(o, k) },
			"null":    func(o object, k string) { o[k] = nil },
			"list":    func(o object, k string) { o[k] = []any{} },
			"more":    func(o object, _ string) { o["more"] = 1 },
		}
		for _, path := range paths(answer, nil) {
			for way, f := range ways {
				name := command + " " + strings.Join(path, ".")
				if way == "null" && mayBeNull[name] {
					continue
				}
				r, p := remote(t, nil)
				old := p.answers[command]
				p.answers[command] = func(in object) object { return changed(old(in), path, f) }
				if err := ask(t.Context(), r); err == nil {
					t.Errorf("%s, %s: taken for an answer", name, way)
				}
			}
		}
		r, _ = remote(t, func(m map[string]func(object) object) { delete(m, command) })
		if err := ask(t.Context(), r); wire.CodeOf(err) != "unknown_command" {
			t.Errorf("%s: %v", command, err)
		}
	}
}

func code(err error) string {
	if err == nil {
		return ""
	}
	return wire.CodeOf(err)
}

func TestAnAnswerAboutSomethingElseIsARefusal(t *testing.T) {
	t.Parallel()
	for _, x := range []struct {
		command, member string
		v               any
		want            string
	}{
		{"authorize", "grant.operation", "sandbox_execute", "grant_for_something_else"}, {"authorize", "grant.expires_at", morning, "grant_expired"}, {"authorize", "decision.outcome", "deny", "grant_for_something_else"},
		{"authorize", "decision.subject", object{"kind": "permission", "digest": opKey}, "grant_for_something_else"}, {"redeem", "operation", "sandbox_execute", "grant_for_something_else"},
		{"lease.acquire", "worktree_id", "wt.2", "lease_for_something_else"}, {"lease.acquire", "holder", "actor.two", "lease_for_something_else"}, {"lease.acquire", "base_sha", strings.Repeat("b", 40), "lease_for_something_else"},
		{"lease.acquire", "fencing_token", 0, "lease_for_something_else"}, {"lease.acquire", "expires_at", morning, "lease_expired"}, {"lease.renew", "expires_at", morning, "lease_expired"},
		{"lease.accept", "accepted", false, "answer_malformed"}, {"check", "active", false, "answer_malformed"}, {"operation.confirm", "confirmed", false, "answer_malformed"},
		{"decision.verify", "decision.subject", object{"kind": "patch", "digest": opKey}, "ruling_for_something_else"}, {"decision.verify", "reviewer", "reviewer.two", "ruling_for_something_else"},
		{"decision.objection", "decision.outcome", "allow", "ruling_for_something_else"}, {"decision.objection", "reviewer", "reviewer.two", "ruling_for_something_else"},
		{"reviewer.standing", "reviewer", "reviewer.two", "ruling_for_something_else"}, {"reviewer.standing", "active", false, "answer_malformed"},
		{"operation.begin", "accepted.reviewer", "reviewer.two", "ruling_for_something_else"}, {"operation.begin", "state", "granted", "answer_malformed"}, {"operation.reconcile", "wait", true, "answer_malformed"},
	} {
		r, p := remote(t, nil)
		old := p.answers[x.command]
		p.answers[x.command] = func(in object) object {
			return changed(old(in), strings.Split(x.member, "."), func(o object, k string) { o[k] = x.v })
		}
		if err := every[x.command](t.Context(), r); code(err) != x.want {
			t.Errorf("%s %s: %v, want %s", x.command, x.member, err, x.want)
		}
	}
}

func TestStoppingAndSilenceCountAsHalted(t *testing.T) {
	t.Parallel()
	for _, x := range []struct {
		halted, stopping any
		want             bool
	}{{false, false, false}, {true, false, true}, {false, true, true}, {true, true, true}, {nil, false, true}, {false, nil, true}, {"false", false, true}} {
		r, p := remote(t, nil)
		old := p.answers["status"]
		p.answers["status"] = func(in object) object { o := old(in); o["halted"], o["stopping"] = x.halted, x.stopping; return o }
		if got, _ := r.Halted(t.Context()); got != x.want {
			t.Errorf("%v: %t", x, got)
		}
	}
	r, _ := remote(t, func(m map[string]func(object) object) { delete(m, "status") })
	if got, err := r.Halted(t.Context()); !got || err == nil {
		t.Error("a silent authority runs")
	}
}

func same(t *testing.T, got, want any) {
	t.Helper()
	if wire.MustDigest(got) != wire.MustDigest(want) {
		a, _ := wire.Canonical(got)
		b, _ := wire.Canonical(want)
		t.Errorf("got %s\nwant %s", a, b)
	}
}

// The inputs have exactly the members that the service knows. It refuses every other one.
func TestWhatTheServiceIsAsked(t *testing.T) {
	t.Parallel()
	r, p := remote(t, nil)
	if s, err := r.Open(t.Context(), opening); err != nil || s != session {
		t.Fatal(s, err)
	}
	envelope := p.last["session.open"]["envelope"].(object)
	statement := envelope["statement"].(object)
	nonce := statement["nonce"].(string)
	same(t, envelope, object{"payloadType": "application/vnd.dsi.session-request.v1+json", "statement": object{
		"schema": "dsi.session-request.v1", "actor": "actor.one", "role": "python-ml-engineer", "purpose": "implement", "task_id": "task.one", "ttl_ms": 60000, "nonce": nonce, "issued_at": "2026-01-01T00:00:00.000Z", "authority_epoch": 3,
	}})
	if _, err := r.Open(t.Context(), opening); err != nil || len(nonce) != 64 || p.last["session.open"]["envelope"].(object)["statement"].(object)["nonce"] == nonce {
		t.Error("the nonce is not new", err)
	}

	if g, err := r.Authorize(t.Context(), action); err != nil || g != grant {
		t.Fatal(g, err)
	}
	request := p.last["authorize"]["request"].(object)
	permission := request["permission"].(object)
	same(t, p.last["authorize"], object{"request": object{"session": "token-of-the-session", "lease": object{"worktree_id": "wt.1", "fencing_token": 7}, "approval": nil, "permission": object{
		"schema": "dsi.permission.v1", "id": permission["id"], "actor": actor, "task_id": "task.one", "purpose": "implement", "operation": "worktree_write", "tool": Tool{"worktree-editor", "1", opKey},
		"inputs": []any{object{"digest": wire.MustDigest(action), "classification": "internal", "bytes": 0}}, "paths": []any{"worktree/src/"}, "host": nil, "max_bytes": 10,
		"budget": object{"max_steps": 1, "max_wall_ms": 5000, "max_tokens": 0, "max_files": 2, "max_changed_lines": 40}, "approval_digest": nil, "requested_at": "2026-01-01T00:00:00.000Z", "expires_at": "2026-01-01T00:00:35.000Z",
	}}})
	same(t, p.last["redeem"], object{"grant_id": "grant.1", "request": request})
	if bad := wire.Problems("permission", permission); len(bad) > 0 {
		t.Error(bad)
	}

	unknown := action
	unknown.Operation, unknown.Lease, unknown.Paths = "task_effect", nil, nil
	if _, err := r.Authorize(t.Context(), unknown); err != nil {
		t.Fatal(err)
	}
	request = p.last["authorize"]["request"].(object)
	same(t, []any{request["lease"], request["permission"].(object)["tool"], request["permission"].(object)["paths"]}, []any{nil, unregistered, []any{}})

	for command, ask := range every {
		if err := ask(t.Context(), r); err != nil {
			t.Error(command, err)
		}
	}
	held := object{"session": "token-of-the-session", "worktree_id": "wt.1", "fencing_token": 7}
	for command, want := range map[string]object{
		"status": {}, "check": {"grant_id": "grant.1"}, "settle": {"grant_id": "grant.1", "usage": object{"calls": 1, "bytes": 2, "tokens": 0, "wall_ms": 3}},
		"lease.acquire": {"session": "token-of-the-session", "worktree_id": "wt.1", "base_sha": strings.Repeat("a", 40), "ttl_ms": 1000}, "lease.accept": held, "lease.release": held,
		"lease.renew":     {"session": "token-of-the-session", "worktree_id": "wt.1", "fencing_token": 7, "ttl_ms": 2000},
		"decision.verify": {"request": wanted, "envelope": object{}}, "decision.objection": {"request": wanted, "envelope": object{}}, "reviewer.standing": {"reviewer": "reviewer.one"}, "operation.begin": {"request": wanted, "envelope": object{}, "asks": true},
		"operation.confirm": {"ticket": ticket}, "operation.check": {"ticket": ticket}, "operation.finish": {"ticket": ticket, "state": "done", "result_digest": nil, "code": nil},
		"operation.outcome": {"request": wanted}, "operation.standing": {"request": wanted}, "operation.reconcile": {"op_key": opKey, "found": "done", "by": "host.one"},
	} {
		same(t, p.last[command], want)
	}
}

func TestOnlyStartedAllowsAnEffect(t *testing.T) {
	t.Parallel()
	for state, answer := range map[string]object{
		Already: {"state": Already, "op_key": opKey, "result_digest": nil}, InProgress: {"state": InProgress, "op_key": opKey}, Unknown: {"state": Unknown, "op_key": opKey},
	} {
		r, _ := remote(t, func(m map[string]func(object) object) { m["operation.begin"] = func(object) object { return answer } })
		b, err := r.Begin(t.Context(), wanted, object{})
		if err != nil || b.State != state || b.OpKey != opKey || b.Ticket != (Ticket{}) {
			t.Errorf("%s: %+v %v", state, b, err)
		}
	}
	r, _ := remote(t, func(m map[string]func(object) object) {
		m["operation.reconcile"] = func(object) object { return object{"state": nil, "wait": true} }
		m["operation.outcome"] = func(object) object { return object{"op_key": opKey, "state": nil, "attempt": nil} }
	})
	if state, err := r.Reconcile(t.Context(), opKey, NotDone, "host.one"); state != "" || err != nil {
		t.Error("too early", state, err)
	}
	if key, state, err := r.Outcome(t.Context(), wanted); key != opKey || state != "" || err != nil {
		t.Error("nobody began it", key, state, err)
	}
}

func TestATokenIsNeverShown(t *testing.T) {
	t.Parallel()
	b, err := wire.Canonical([]any{session, action, right, leased})
	if err != nil {
		t.Fatal(err)
	}
	if text := string(b) + session.String() + session.GoString(); strings.Contains(text, session.Token) {
		t.Error("the token of a session is in the text")
	}
	r, _ := remote(t, nil)
	r.Sign = nil
	if _, err := r.Open(t.Context(), opening); code(err) != "signer_not_connected" {
		t.Error(err)
	}
}

func TestWithoutAnAuthorityNothingIsAllowed(t *testing.T) {
	t.Parallel()
	ctx, n := t.Context(), None{}
	_, open := n.Open(ctx, opening)
	_, authorize := n.Authorize(ctx, action)
	_, acquire := n.Acquire(ctx, leased)
	_, renew := n.Renew(ctx, right, 1)
	_, verify := n.Verify(ctx, wanted, nil)
	_, objection := n.Objection(ctx, wanted, nil)
	_, begin := n.Begin(ctx, wanted, nil)
	_, finish := n.Finish(ctx, ticket, Done)
	_, _, outcome := n.Outcome(ctx, wanted)
	_, reconcile := n.Reconcile(ctx, opKey, Done, "host.one")
	for i, err := range []error{open, authorize, acquire, renew, verify, objection, n.Reviewer(ctx, "reviewer.one"), begin, finish, outcome, reconcile, n.Check(ctx, grant), n.Settle(ctx, grant, Usage{}), n.Accept(ctx, right), n.Release(ctx, right), n.Ready(ctx, ticket)} {
		if !errors.Is(err, ErrNoAuthority) {
			t.Error(i, err)
		}
	}
	if halted, _ := n.Halted(ctx); !halted {
		t.Error("no authority, and work goes on")
	}
	if !IsRefusal(ErrNoAuthority) || IsRefusal(errors.New("x")) || IsRefusal(bad("deadline_exceeded")) {
		t.Error("refusals")
	}
	// A program that crashes is no answer either.
	if halted, err := (Remote{Caller: service(t, "crash")}).Halted(ctx); !halted || err == nil {
		t.Error("an authority that crashed counts as stopped")
	}
}
