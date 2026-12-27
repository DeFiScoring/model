package engineering_test

import (
	"context"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync"
	"sync/atomic"
	"testing"

	. "github.com/DeFiScoring/model/native/go/internal/engineering"
	"github.com/DeFiScoring/model/native/go/internal/engineering/evaluation"
	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

var host = sync.OnceValues(func() (evaluation.Host, error) {
	return evaluation.NewHost(context.Background(), os.Getenv, 4)
})

// hostOf is the Node of this machine. Where DSI_REQUIRE_NODE=1 is set, a missing one is a failure and not a skipped test.
func hostOf(t testing.TB) evaluation.Host {
	t.Helper()
	h, err := host()
	if err == nil {
		return h
	}
	if os.Getenv("DSI_REQUIRE_NODE") == "1" {
		t.Fatal("no Node program: ", err)
	}
	t.Skip("no Node program on this machine")
	return h
}

func must[T any](t testing.TB) func(T, error) T {
	return func(v T, err error) T {
		t.Helper()
		if err != nil {
			t.Fatal(err)
		}
		return v
	}
}

// setup is a synthetic repository with everything that the intake needs.
func setup(t testing.TB, family string, changes ...func(*evaluation.Scenario)) *evaluation.Setup {
	t.Helper()
	s := evaluation.Scenario{Family: family}
	for _, c := range changes {
		c(&s)
	}
	return must[*evaluation.Setup](t)(evaluation.NewSetup(t.Context(), filepath.Join(t.TempDir(), "repo"), s, hostOf(t)))
}

func prepared(t testing.TB, w Work) *Prepared {
	t.Helper()
	return must[*Prepared](t)(Prepare(t.Context(), w))
}

func codesOf(d *Dossier) (out []string) {
	for _, r := range d.Reasons {
		out = append(out, r.Code)
	}
	return out
}

func text(v any) string {
	b, err := wire.Canonical(v)
	if err != nil {
		return fmt.Sprint(err)
	}
	return string(b)
}

func equal(t testing.TB, got, want any) {
	t.Helper()
	if text(got) != text(want) {
		t.Errorf("\n got %s\nwant %s", text(got), text(want))
	}
}

func gitIn(t testing.TB, dir, input string, args ...string) string {
	t.Helper()
	c := exec.CommandContext(t.Context(), "git", append([]string{"-C", dir}, args...)...)
	if input != "" {
		c.Stdin = strings.NewReader(input)
	}
	out, err := c.Output()
	if err != nil {
		t.Fatal(err)
	}
	return strings.TrimSpace(string(out))
}

// service plays the Python services. Its answers take the same way as real ones: as JSON, and a member that is not known is refused.
type service map[string]func(question any) (any, error)

func (s service) Call(_ context.Context, method string, in, out any) error {
	f := s[method]
	if f == nil {
		return wire.Fail(wire.Unavailable, "service_failed")
	}
	v, err := f(in)
	if err != nil {
		return err
	}
	b, err := wire.Canonical(v)
	if err != nil {
		return err
	}
	if wire.Decode(b, out) != nil {
		return wire.Fail(wire.Unavailable, "answer_malformed")
	}
	return nil
}

func stuckWith(t testing.TB, err error, reason string) {
	t.Helper()
	var e *operations.Escalation
	if !errors.As(err, &e) || e.Reason != reason {
		t.Errorf("got %v, want the escalation %s", err, reason)
	}
}

type clock struct{ at atomic.Int64 }

const morning = 1767600000000 // 2026-01-05T08:00:00Z

func newClock() *clock {
	c := &clock{}
	c.at.Store(morning)
	return c
}

func (c *clock) now() int64 { return c.at.Load() }

var errDied = errors.New("died")

// place is a prepared piece of work with a directory for workbenches.
type place struct {
	t        testing.TB
	x        *evaluation.Setup
	ready    *Prepared
	clock    *clock
	dir      string
	fixture  evaluation.Fixture
	writes   *evaluation.WriteAuthority
	tokens   int64
	defaults []func(*WorkbenchOptions)
}

func placeFor(t testing.TB, family string, changes ...func(*evaluation.Scenario)) *place {
	t.Helper()
	p := &place{t: t, x: setup(t, family, changes...), clock: newClock(), dir: t.TempDir(), fixture: evaluation.FixtureOf(family)}
	p.ready = prepared(t, p.x.Work)
	w := evaluation.NewWriteAuthority("writer.wes", p.clock.now)
	p.writes = &w
	return p
}

func (p *place) options(changes ...func(*WorkbenchOptions)) WorkbenchOptions {
	o := WorkbenchOptions{
		Dir: filepath.Join(p.dir, "bench"), AnchorDir: filepath.Join(p.dir, "anchor"), Clone: p.x.Work.Clone, Actors: evaluation.Actors("typescript-cloudflare-engineer"),
		Writer: Proposals([]map[string]string{p.fixture.Good}), Runtime: p.x.Work.Runtime, Authority: p.writes, Leases: p.writes, Clock: p.clock.now,
	}
	for _, c := range append(p.defaults, changes...) {
		c(&o)
	}
	return o
}

func (p *place) open(changes ...func(*WorkbenchOptions)) *Workbench {
	p.t.Helper()
	b := must[*Workbench](p.t)(OpenWorkbench(p.t.Context(), p.options(changes...)))
	p.t.Cleanup(func() { _ = b.Close() })
	if err := b.Save(p.ready); err != nil {
		p.t.Fatal(err)
	}
	return b
}

// view is what the lifecycle passes to its tools: only the members that they read.
func (p *place) view(wf string) *operations.View {
	p.t.Helper()
	task := must[operations.Task](p.t)(TaskFor(p.ready, wf, wire.FormatUTC(p.clock.now()), p.tokens))
	return &operations.View{ID: wf, Proposal: operations.Proposal{Task: task, Repo: task.Target.Repo, BaseSHA: task.Target.BaseSHA, Author: operations.Actor{ID: "writer.wes", Role: "typescript-cloudflare-engineer", Kind: "model"}}}
}

// sealed is the view after the lifecycle recorded a candidate.
func sealed(t testing.TB, v *operations.View, files []operations.FileChange) *operations.View {
	t.Helper()
	out := *v
	out.Files, out.PatchDigest = files, must[string](t)(operations.PatchDigest(v.Repo, v.BaseSHA, files))
	out.Candidates = append(append([]string{}, v.Candidates...), out.PatchDigest)
	return &out
}

// both writes and verifies one candidate.
func both(t testing.TB, b *Workbench, v *operations.View) (*operations.View, *operations.Receipt) {
	t.Helper()
	done := sealed(t, v, must[[]operations.FileChange](t)(b.Tools().Prepare(t.Context(), v)))
	return done, must[*operations.Receipt](t)(b.Tools().Verify(t.Context(), done))
}

func outcomeOf(r *operations.Receipt, id string) string {
	for _, c := range r.Checks {
		if c.ID == id {
			return c.Outcome
		}
	}
	return "missing"
}
