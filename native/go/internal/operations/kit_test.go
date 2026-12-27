package operations_test

import (
	"database/sql"
	"encoding/json/v2"
	"errors"
	"io"
	"os"
	"path/filepath"
	"reflect"
	"slices"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/operations/evaluation"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

const (
	minute = int64(60_000)
	hour   = 60 * minute
	codeR  = operations.CodeReviewer
	secR   = operations.SecurityReviewer
)

type plan = map[string]string

// kit is one world, one ledger in a temporary directory and one engine.
type kit struct {
	t                 *testing.T
	root, dir, anchor string
	w                 *evaluation.World
	wf                string
}

func setup(t *testing.T, s evaluation.Scenario) *kit { return setupAs(t, s, 0, false) }

func setupAs(t *testing.T, s evaluation.Scenario, seed int, strict bool) *kit {
	t.Helper()
	if s.ID == "" {
		s.ID = "kit"
	}
	w, err := evaluation.NewWorld(s, seed, strict)
	must(t, err)
	root := t.TempDir()
	return &kit{t, root, filepath.Join(root, "ledger"), filepath.Join(root, "anchor"), w, w.Workflow}
}

func (k *kit) file() string { return filepath.Join(k.dir, "operations.sqlite") }

func (k *kit) open() (*operations.Ledger, error) {
	return operations.OpenLedger(k.t.Context(), operations.LedgerOptions{Dir: k.dir, AnchorDir: k.anchor, Authority: k.w.Authority, Actor: k.w.Engine.ID})
}

func (k *kit) ledger() *operations.Ledger {
	k.t.Helper()
	l, err := k.open()
	must(k.t, err)
	k.t.Cleanup(func() { _ = l.Close() })
	return l
}

type change = func(*operations.EngineOptions)

func (k *kit) options(l *operations.Ledger, changes ...change) operations.EngineOptions {
	o := k.w.Options(l, "worker.1")
	for _, f := range changes {
		f(&o)
	}
	return o
}

func (k *kit) engine(l *operations.Ledger, changes ...change) *operations.Engine {
	k.t.Helper()
	e, err := operations.NewEngine(k.options(l, changes...))
	must(k.t, err)
	return e
}

func holder(name string) change { return func(o *operations.EngineOptions) { o.Holder = name } }

func hook(f operations.Hook) change { return func(o *operations.EngineOptions) { o.Hook = f } }

func (k *kit) start(e *operations.Engine) {
	k.t.Helper()
	must(k.t, e.Start(k.t.Context(), k.wf, k.w.Proposal()))
}

func (k *kit) view(l *operations.Ledger) *operations.View {
	k.t.Helper()
	v, err := l.View(k.t.Context(), k.wf)
	must(k.t, err)
	return v
}

func (k *kit) step(e *operations.Engine) operations.StepResult {
	k.t.Helper()
	r, err := e.Step(k.t.Context(), k.wf)
	must(k.t, err)
	return r
}

// until steps until the workflow is in a state. People and CI answer as the script says.
func (k *kit) until(e *operations.Engine, state string) *operations.View {
	k.t.Helper()
	for range 100 {
		v := k.view(e.Options().Ledger)
		switch v.State {
		case state:
			return v
		case "review_requested":
			k.w.Review(v)
		case "ci_pending":
			k.w.CI(v)
		}
		r := k.step(e)
		if r.Status == "waiting" {
			k.w.Clock.Advance(30 * minute)
		}
		if r.Status == "stopped" && r.State != state {
			k.t.Fatalf("stopped in %s: %s", r.State, k.view(e.Options().Ledger).Reason)
		}
	}
	k.t.Fatal("state not reached: " + state)
	return nil
}

// ready is a workflow that came to a state, with its ledger and engine.
func ready(t *testing.T, s evaluation.Scenario, state string, changes ...change) (*kit, *operations.Ledger, *operations.Engine, *operations.View) {
	t.Helper()
	k := setup(t, s)
	l := k.ledger()
	e := k.engine(l, changes...)
	k.start(e)
	return k, l, e, k.until(e, state)
}

func (k *kit) resolve(e *operations.Engine, action string, envelope any) operations.StepResult {
	k.t.Helper()
	r, err := e.Resolve(k.t.Context(), k.wf, action, envelope)
	must(k.t, err)
	return r
}

func (k *kit) inspect(e *operations.Engine) *operations.View {
	k.t.Helper()
	v, err := e.Inspect(k.t.Context(), k.wf)
	must(k.t, err)
	return v
}

// rollBack lets the owner approve a rollback of what is there now.
func (k *kit) rollBack(e *operations.Engine) operations.StepResult {
	k.t.Helper()
	return k.resolve(e, "rollback", k.w.Resolution(k.inspect(e), "rollback"))
}

func (k *kit) decide(e *operations.Engine, envelope any) operations.StepResult {
	k.t.Helper()
	r, err := e.Decide(k.t.Context(), k.wf, envelope)
	must(k.t, err)
	return r
}

func (k *kit) audit(l *operations.Ledger) operations.AuditResult {
	k.t.Helper()
	a, err := operations.Audit(k.t.Context(), l, k.w.GitHub, k.w.Authority.Grants())
	must(k.t, err)
	return a
}

func (k *kit) clean(l *operations.Ledger) {
	k.t.Helper()
	if a := k.audit(l); !a.Clean() || len(a.Unrecorded) > 0 {
		k.t.Fatalf("audit: %+v", a)
	}
}

func (k *kit) halt(l *operations.Ledger) {
	k.t.Helper()
	must(k.t, l.Halt(k.t.Context(), "x", "x", k.w.Clock.Now()))
}

func (k *kit) stopSubject(l *operations.Ledger) string {
	k.t.Helper()
	s, err := l.StopSubject(k.t.Context())
	must(k.t, err)
	return s
}

func (k *kit) adoptionSubject(l *operations.Ledger) string {
	k.t.Helper()
	s, err := l.AdoptionSubject(k.t.Context())
	must(k.t, err)
	return s
}

func whole(epoch int64) evaluation.Statement { return evaluation.Statement{Whole: true, Epoch: epoch} }

func (k *kit) resumeAll(l *operations.Ledger, epoch int64) {
	k.t.Helper()
	must(k.t, l.ResumeAll(k.t.Context(), k.w.Approve("task", k.stopSubject(l), "", whole(epoch)), k.w.Clock.Now()))
}

func (k *kit) adopt(l *operations.Ledger, epoch int64) []string {
	k.t.Helper()
	open, err := l.Adopt(k.t.Context(), k.w.Approve("task", k.adoptionSubject(l), "", whole(epoch)), k.w.Clock.Now())
	must(k.t, err)
	return open
}

func (k *kit) fault(kind operations.Kind, names ...string) {
	k.t.Helper()
	for _, n := range names {
		must(k.t, k.w.GitHub.Outside().Fault(kind, n, 0))
	}
}

func (k *kit) count(kind operations.Kind) (n int) {
	for _, x := range k.w.GitHub.Effects() {
		if x.Kind == kind {
			n++
		}
	}
	return n
}

func (k *kit) copyFile(from, to string) {
	k.t.Helper()
	in, err := os.Open(from)
	must(k.t, err)
	defer func() { _ = in.Close() }()
	out, err := os.OpenFile(to, os.O_CREATE|os.O_TRUNC|os.O_WRONLY, 0o600)
	must(k.t, err)
	_, err = io.Copy(out, in)
	must(k.t, errors.Join(err, out.Close()))
}

// save keeps a copy of the closed ledger file.
func (k *kit) save() (restore func()) {
	k.t.Helper()
	copied := filepath.Join(k.root, "copy")
	k.copyFile(k.file(), copied)
	return func() { k.t.Helper(); k.copyFile(copied, k.file()) }
}

// database opens the file behind the back of the ledger.
func database(t *testing.T, file string) *sql.DB {
	t.Helper()
	db, err := sql.Open("sqlite3", "file:"+file)
	must(t, err)
	db.SetMaxOpenConns(1)
	t.Cleanup(func() { _ = db.Close() })
	return db
}

func ops(v *operations.View, kind operations.Kind) *operations.Operation {
	for _, o := range v.Ops {
		if o.Kind == kind {
			return o
		}
	}
	return nil
}

func must(t testing.TB, err error) {
	t.Helper()
	if err != nil {
		t.Fatal(err)
	}
}

// refused fails unless the error has exactly this code.
func refused(t testing.TB, err error, code string) {
	t.Helper()
	if err == nil {
		t.Fatalf("allowed, want %s", code)
	}
	if got := wire.CodeOf(err); got != code {
		t.Fatalf("got %s (%v), want %s", got, err, code)
	}
}

func kindOf(err error) wire.Kind {
	var e *wire.Error
	if errors.As(err, &e) {
		return e.Kind
	}
	return ""
}

func equal(t testing.TB, got, want any, note ...any) {
	t.Helper()
	if !reflect.DeepEqual(got, want) {
		t.Fatalf("%v\n got %+v\nwant %+v", note, got, want)
	}
}

func text(t testing.TB, v any) string {
	t.Helper()
	b, err := wire.Canonical(v)
	must(t, err)
	return string(b)
}

func ptr[T any](v T) *T { return &v }

func ids[T any](xs []T, f func(T) string) []string {
	out := make([]string, len(xs))
	for i, x := range xs {
		out[i] = f(x)
	}
	return out
}

func scenario(t testing.TB, id string) evaluation.Scenario {
	t.Helper()
	all := evaluation.Scenarios()
	i := slices.IndexFunc(all, func(s evaluation.Scenario) bool { return s.ID == id })
	if i < 0 {
		t.Fatal("no scenario " + id)
	}
	return all[i]
}

const oracleRevision = "09abcca2056b20285e76b4fd2d9b312228d3aca9"

// vectors reads what the first implementation answered.
func vectors(t testing.TB, name string, into any) {
	t.Helper()
	b, err := os.ReadFile(filepath.Join("testdata", name+".json"))
	must(t, err)
	var head struct {
		Source string `json:"source"`
	}
	must(t, json.Unmarshal(b, &head))
	if head.Source != oracleRevision {
		t.Fatal("vectors of another revision")
	}
	must(t, json.Unmarshal(b, into))
}

func short(t testing.TB, v any) string {
	t.Helper()
	d, err := wire.Digest(v)
	must(t, err)
	return d[:16]
}

var long = strings.Repeat
