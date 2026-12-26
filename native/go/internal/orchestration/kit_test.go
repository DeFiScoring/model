package orchestration

import (
	"context"
	"errors"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	json "encoding/json/v2"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Synthetic actors, tasks and reviews.

const t0 = int64(1767225600000) // 2026-01-01T00:00:00Z

func at(s float64) int64 { return t0 + int64(s*1000) }

func iso(s float64) string { return wire.FormatUTC(at(s)) }

var (
	lead     = Actor{"actor.lead", "lead-orchestrator", "tool"}
	writer   = Actor{"actor.writer", "typescript-cloudflare-engineer", "model"}
	writer2  = Actor{"actor.writer2", writer.Role, "model"}
	verifier = Actor{"actor.verifier", "test-simulation-engineer", "tool"}
	security = Actor{"actor.security", "security-reviewer", "tool"}
	owner    = Actor{"actor.owner", "human-owner", "human"}
)

func analyst(n string) Actor { return Actor{"actor.analyst" + n, "repository-analyst", "model"} }

func as(a Actor, id string) Actor { a.ID = id; return a }

func sha(c rune) string { return strings.Repeat(string(c), 64) }

func check(t testing.TB, err error) {
	t.Helper()
	if err != nil {
		t.Fatal(err)
	}
}

func must[T any](v T, err error) func(testing.TB) T {
	return func(t testing.TB) T { t.Helper(); check(t, err); return v }
}

func refused(t testing.TB, err error, code string) {
	t.Helper()
	if err == nil || wire.CodeOf(err) != code {
		t.Errorf("got %v, want %s", err, code)
	}
}

func kindCode(err error) string {
	var e *wire.Error
	if !errors.As(err, &e) {
		return "untyped: " + err.Error()
	}
	return string(e.Kind) + ":" + e.Code
}

func decodeLoose(raw []byte, into any) error {
	return json.Unmarshal(raw, into, json.MatchCaseInsensitiveNames(true))
}

func task(id string, change ...func(*Task)) Task {
	t := Task{
		Schema: "dsi.task.v1", ID: "task." + id, Title: "Synthetic", Goal: "Repair a synthetic defect.", Profile: writer.Role, Mode: Write, State: Proposed,
		Target: Target{"example/synthetic", strings.Repeat("a", 40)}, Scope: Scope{Read: []string{"src/"}, Write: []string{"src/" + id + "/"}},
		Budget: Budget{10, 60000, 0, 2, 40}, CreatedAt: "2026-01-01T00:00:00Z", UpdatedAt: "2026-01-01T00:00:00Z",
	}
	for _, f := range change {
		f(&t)
	}
	return t
}

func readTask(id string, change ...func(*Task)) Task {
	return task(id, append([]func(*Task){func(t *Task) { t.Mode, t.Profile, t.Scope.Write = ReadOnly, "repository-analyst", nil }}, change...)...)
}

func under(parent string) func(*Task) { return func(t *Task) { t.Parent = &parent } }

func writes(paths ...string) func(*Task) { return func(t *Task) { t.Scope.Write = paths } }

type doc = map[string]any

func with(d doc, change doc) doc {
	out := doc{}
	for k, v := range d {
		out[k] = v
	}
	for k, v := range change {
		out[k] = v
	}
	return out
}

func who(a Actor) doc { return doc{"id": a.ID, "role": a.Role, "kind": a.Kind} }

func decision(by Actor, kind, subject, outcome string) doc {
	reason := "defect_found"
	if outcome == "allow" {
		reason = "checks_passed"
	}
	return doc{"schema": "dsi.decision.v1", "id": "decision." + strings.Split(by.ID, ".")[1], "kind": "review", "subject": doc{"kind": kind, "digest": subject}, "outcome": outcome, "reason": reason,
		"decided_by": who(by), "policy_digest": nil, "evidence_ids": []any{}, "decided_at": iso(0), "expires_at": iso(86400)}
}

func receipt(t Task, candidate string) doc {
	return doc{"schema": "dsi.receipt.v1", "id": "receipt.one", "task_id": t.ID, "subject": doc{"kind": "patch", "digest": candidate}, "repo": t.Target.Repo, "base_sha": t.Target.BaseSHA, "author": who(writer), "verifier": who(verifier), "independent": true,
		"checks": []any{doc{"id": "check.unit", "argv": []any{"node", "--test"}, "required": true, "outcome": "passed", "exit_code": 0, "output_digest": sha('2')}}, "counts": doc{"passed": 1, "failed": 0, "skipped": 0, "not_run": 0}, "result": "passed",
		"input_digests": []any{sha('3')}, "output_digests": []any{}, "environment": doc{"platform": "linux", "runtime": "node 22", "isolation": "process", "network": "denied"}, "limitations": []any{}, "started_at": "2026-01-01T00:00:00Z", "finished_at": "2026-01-01T00:01:00Z"}
}

func verify(t Task, candidate, outcome string) Given {
	return Given{decision(verifier, candidateKind(t), candidate, outcome), receipt(t, candidate)}
}

func secure(candidate, outcome string) Given {
	return Given{Decision: decision(security, "patch", candidate, outcome)}
}

// human is a person's decision about a digest, or about any value.
func human(subject any, outcome, kind string) doc {
	d, ok := subject.(string)
	if !ok {
		d = wire.MustDigest(subject)
	}
	return with(decision(owner, kind, d, outcome), doc{"kind": "human-approval"})
}

func asGiven(_ context.Context, envelope any, _ Asked) (Checked, error) {
	return Checked{Value: envelope}, nil
}

type opened struct {
	file string
	o    Options
	s    *Store
	t    testing.TB
}

// restart closes the store and opens it again, as a new process would.
func (x *opened) restart() *Store {
	x.t.Helper()
	check(x.t, x.s.Close())
	x.s = must(Open(context.Background(), x.file, x.o))(x.t)
	return x.s
}

func openWith(t testing.TB, o Options) *opened {
	t.Helper()
	x := &opened{file: filepath.Join(t.TempDir(), "tasks.sqlite"), o: o, t: t}
	x.o.Anchor = filepath.Join(t.TempDir(), "anchor.json")
	x.s = must(Open(context.Background(), x.file, x.o))(t)
	t.Cleanup(func() { _ = x.s.Close() })
	return x
}

func open(t testing.TB, limits Limits) *opened {
	t.Helper()
	return openWith(t, Options{Authenticate: asGiven, Limits: limits})
}

var bg = context.Background()

func add(t testing.TB, s *Store, tasks ...Task) {
	t.Helper()
	for _, x := range tasks {
		must(s.Propose(bg, x, lead, millis(x.UpdatedAt)))(t)
		must(s.Accept(bg, x.ID, lead, millis(x.UpdatedAt)))(t)
	}
}

func lease(s *Store, id, worktree string, a Actor, ttl, now int64) (int64, error) {
	l, err := s.Lease(bg, id, Want{Worktree: worktree, Actor: a, TTLMS: ttl}, now)
	return l.FencingToken, err
}

// begin leases a task and starts it.
func begin(t testing.TB, s *Store, id, worktree string, a Actor, ttl, now int64) int64 {
	t.Helper()
	k := must(lease(s, id, worktree, a, ttl, now))(t)
	must(s.Start(bg, id, a, k, now))(t)
	return k
}

// seal takes a write task to a sealed candidate.
func seal(t testing.TB, s *Store, x Task, body any) string {
	t.Helper()
	add(t, s, x)
	k := begin(t, s, x.ID, "wt."+x.ID, writer, 60000, at(1))
	return must(s.Submit(bg, x.ID, writer, k, body, nil, at(2)))(t)
}

func eventually(t testing.TB, what string, ok func() bool) {
	t.Helper()
	for end := time.Now().Add(30 * time.Second); time.Now().Before(end); time.Sleep(2 * time.Millisecond) {
		if ok() {
			return
		}
	}
	t.Fatal("never happened: " + what)
}

func types(t testing.TB, s *Store, id string) []string {
	t.Helper()
	out := []string{}
	for _, e := range must(s.Events(bg, id))(t) {
		out = append(out, e.Type)
	}
	return out
}

func last[T any](l []T) T { return l[len(l)-1] }

func reason(t Task) string {
	if t.TerminalReason == nil {
		return ""
	}
	return *t.TerminalReason
}

func get(t testing.TB, s *Store, id string) Task { t.Helper(); return must(s.Get(bg, id))(t) }

func equal(t testing.TB, got, want any) {
	t.Helper()
	a, err1 := wire.Canonical(got)
	b, err2 := wire.Canonical(want)
	if err1 != nil || err2 != nil || string(a) != string(b) {
		t.Errorf("got %s (%v), want %s (%v)", a, err1, b, err2)
	}
}

func fails[T any](t testing.TB, code string) func(T, error) {
	return func(_ T, err error) { t.Helper(); refused(t, err, code) }
}

func bytesOf(t testing.TB, file string) []byte { t.Helper(); return must(os.ReadFile(file))(t) }

func copyFile(t testing.TB, from, to string) {
	t.Helper()
	check(t, os.WriteFile(to, bytesOf(t, from), 0o600))
}

// review records and returns the task.
func review(t testing.TB, s *Store, id, kind string, g Given, now int64) Task {
	t.Helper()
	return must(s.Review(bg, id, kind, g, now))(t)
}
