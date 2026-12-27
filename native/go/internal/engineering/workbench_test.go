package engineering_test

import (
	"context"
	"errors"
	"maps"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	. "github.com/DeFiScoring/model/native/go/internal/engineering"
	"github.com/DeFiScoring/model/native/go/internal/engineering/evaluation"
	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/orchestration"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

func noDuplicates(t *testing.T, b *Workbench) {
	t.Helper()
	if d := evaluation.DuplicateWriters(must[[]evaluation.LeaseEvent](t)(evaluation.LeaseEvents(t.Context(), b.Store()))); len(d) != 0 {
		t.Errorf("two writers at the same time: %v", d)
	}
}

func dieAt(point string) func(*WorkbenchOptions) {
	return func(o *WorkbenchOptions) {
		o.Hook = func(p, _ string) error {
			if p == point {
				return errDied
			}
			return nil
		}
	}
}

func TestOneDigestNamesThePatchEverywhere(t *testing.T) {
	t.Parallel()
	p := placeFor(t, "financial_calculation")
	b := p.open()
	v, r := both(t, b, p.view("wf.one"))
	c := must[*orchestration.Candidate](t)(b.Store().Candidate(t.Context(), "task.one.r0"))
	if c.Digest != v.PatchDigest || r.Result != "passed" || r.Subject.Digest != v.PatchDigest || r.TaskID != "task.one" || !r.Independent {
		t.Errorf("%s %s", c.Digest, text(r))
	}
	for _, id := range []string{"check.case-reference-values", "check.case-parts-add-up", "check.case-limits", "check.rule-no-binary-fractions", "check.security-scan"} {
		if outcomeOf(r, id) != "passed" {
			t.Errorf("%s: %s", id, outcomeOf(r, id))
		}
	}
	if x := must[orchestration.Task](t)(b.Store().Get(t.Context(), "task.one.r0")); x.State != orchestration.Verified {
		t.Error(x.State)
	}
	// Asked again, the same receipt comes back.
	equal(t, must[*operations.Receipt](t)(b.Tools().Verify(t.Context(), v)), r)
}

func TestTwoWorkflowsForTheSameFilesNeverWriteAtTheSameTime(t *testing.T) {
	t.Parallel()
	p := placeFor(t, "kv_cache")
	var writing, most atomic.Int64
	b := p.open(func(o *WorkbenchOptions) {
		o.Wait = 2 * time.Minute // the last one waits for two verifications, which are slow on a busy machine
		o.Writer = func(context.Context, Assignment) (*Made, error) {
			n := writing.Add(1)
			defer writing.Add(-1)
			most.Store(max(most.Load(), n))
			time.Sleep(20 * time.Millisecond)
			return &Made{Method: "supplied", Changes: p.fixture.Good}, nil
		}
	})
	names := []string{"wf.one", "wf.two", "wf.three"}
	errs, results := make([]error, len(names)), make([]string, len(names))
	var wg sync.WaitGroup
	for i, name := range names {
		v := p.view(name)
		wg.Go(func() {
			files, err := b.Tools().Prepare(t.Context(), v)
			if errs[i] = err; err != nil {
				return
			}
			done := *v
			done.PatchDigest, errs[i] = operations.PatchDigest(v.Repo, v.BaseSHA, files)
			done.Candidates = []string{done.PatchDigest}
			if errs[i] != nil {
				return
			}
			r, err := b.Tools().Verify(t.Context(), &done)
			if errs[i] = err; err == nil {
				results[i] = r.Result
			}
		})
	}
	wg.Wait()
	if err := errors.Join(errs...); err != nil {
		t.Fatal(err)
	}
	if !slices.Equal(results, []string{"passed", "passed", "passed"}) || most.Load() != 1 {
		t.Errorf("%v with %d writers", results, most.Load())
	}
	noDuplicates(t, b)
}

func TestASecondProcessWaitsForTheLeaseOfAWriterThatDied(t *testing.T) {
	t.Parallel()
	p := placeFor(t, "queue_job")
	dies := p.open(dieAt("while_writing"))
	if _, err := dies.Tools().Prepare(t.Context(), p.view("wf.one")); !errors.Is(err, errDied) {
		t.Fatal(err)
	}
	_ = dies.Close()
	next := p.open()
	_, err := next.Tools().Prepare(t.Context(), p.view("wf.one"))
	hasCode(t, err, "writer_is_active")
	p.clock.at.Add(6 * 60_000)
	if _, r := both(t, next, p.view("wf.one")); r.Result != "passed" {
		t.Error(text(r))
	}
	noDuplicates(t, next)
}

func TestASealedCandidateSurvivesACrash(t *testing.T) {
	t.Parallel()
	p, calls := placeFor(t, "node_service"), 0
	writer := func(o *WorkbenchOptions) {
		o.Writer = func(context.Context, Assignment) (*Made, error) {
			calls++
			return &Made{Method: "supplied", Changes: p.fixture.Good}, nil
		}
	}
	dies := p.open(writer, dieAt("after_sealing"))
	if _, err := dies.Tools().Prepare(t.Context(), p.view("wf.one")); !errors.Is(err, errDied) {
		t.Fatal(err)
	}
	_ = dies.Close()
	files := must[[]operations.FileChange](t)(p.open(writer).Tools().Prepare(t.Context(), p.view("wf.one")))
	if calls != 1 || len(files) != 2 || files[0].Path != "src/server.mjs" || files[1].Path != evaluation.Regression {
		t.Errorf("%d calls, %s", calls, text(files))
	}
}

// nothing checks that a refused writer left no candidate and never ran.
func nothing(t *testing.T, p *place, why string, change func(*WorkbenchOptions)) {
	t.Helper()
	ran := false
	b := p.open(func(o *WorkbenchOptions) {
		o.Dir, o.AnchorDir, o.Wait = filepath.Join(p.dir, why), filepath.Join(p.dir, why+"-anchor"), 50*time.Millisecond
		o.Writer = func(context.Context, Assignment) (*Made, error) {
			ran = true
			return &Made{Method: "supplied", Changes: p.fixture.Good}, nil
		}
		change(o)
	})
	_, err := b.Tools().Prepare(t.Context(), p.view("wf.one"))
	hasCode(t, err, why)
	if c := must[*orchestration.Candidate](t)(b.Store().Candidate(t.Context(), "task.one.r0")); c != nil || ran && why != "lease_lost" && why != "grant_revoked" {
		t.Errorf("%s: ran %t, candidate %v", why, ran, c)
	}
}

func TestAStopGivesNoLease(t *testing.T) {
	t.Parallel()
	nothing(t, placeFor(t, "api_contract"), "emergency_stop", func(o *WorkbenchOptions) {
		o.Stopped = func(context.Context) string { return "emergency_stop" }
	})
}

// authority changes the answers of the real test authority.
type authority struct {
	bridge.Authority
	authorize func(bridge.Grant, error) (bridge.Grant, error)
	halted    func() (bool, error)
	check     error
}

func (a authority) Check(ctx context.Context, g bridge.Grant) error {
	if a.check != nil {
		return a.check
	}
	return a.Authority.Check(ctx, g)
}

func (a authority) Authorize(ctx context.Context, x bridge.Action) (bridge.Grant, error) {
	g, err := a.Authority.Authorize(ctx, x)
	if a.authorize != nil {
		return a.authorize(g, err)
	}
	return g, err
}

func (a authority) Halted(ctx context.Context) (bool, error) {
	if a.halted != nil {
		return a.halted()
	}
	return a.Authority.Halted(ctx)
}

type lost struct{ bridge.Leases }

func (lost) Accept(context.Context, bridge.WriteLease) error {
	return wire.Fail(wire.Refused, "lease_lost")
}

type foreign struct{ bridge.Leases }

func (l foreign) Acquire(ctx context.Context, q bridge.LeaseRequest) (bridge.WriteLease, error) {
	q.Worktree = "replica.other"
	return l.Leases.Acquire(ctx, q)
}

func TestWithoutTheAuthorityNobodyWrites(t *testing.T) {
	t.Parallel()
	p := placeFor(t, "api_contract")
	stranger := evaluation.NewWriteAuthority("somebody.else", p.clock.now)
	for why, change := range map[string]func(*WorkbenchOptions){
		"authority_not_connected": func(o *WorkbenchOptions) { o.Authority, o.Leases = nil, nil },
		"halted": func(o *WorkbenchOptions) {
			o.Authority = authority{Authority: p.writes, halted: func() (bool, error) { return true, nil }}
		},
		"authority_silent": func(o *WorkbenchOptions) {
			o.Authority = authority{Authority: p.writes, halted: func() (bool, error) { return false, wire.Fail(wire.Unavailable, "timeout") }}
		},
		"operation_not_allowed": func(o *WorkbenchOptions) { o.Authority = stranger },
		"grant_for_something_else": func(o *WorkbenchOptions) {
			o.Authority = authority{Authority: p.writes, authorize: func(g bridge.Grant, err error) (bridge.Grant, error) {
				g.ActionDigest = strings.Repeat("0", 64)
				return g, err
			}}
		},
		"grant_expired": func(o *WorkbenchOptions) {
			o.Authority = authority{Authority: p.writes, authorize: func(g bridge.Grant, err error) (bridge.Grant, error) {
				g.ExpiresAt = morning
				return g, err
			}}
		},
		"lease_for_something_else": func(o *WorkbenchOptions) { o.Leases = foreign{p.writes} },
		// The writer ran, but its grant was withdrawn meanwhile.
		"grant_revoked": func(o *WorkbenchOptions) {
			o.Authority = authority{Authority: p.writes, check: wire.Fail(wire.Refused, "grant_revoked")}
		},
		// The writer ran, but its lease ended meanwhile, so its output is lost.
		"lease_lost": func(o *WorkbenchOptions) { o.Leases = lost{p.writes} },
	} {
		nothing(t, p, why, change)
	}
	// A lease of the authority that nobody gives.
	nothing(t, p, "grant_missing_lease", func(o *WorkbenchOptions) { o.Leases = refusing{} })
}

type refusing struct{ bridge.None }

func (refusing) Acquire(context.Context, bridge.LeaseRequest) (bridge.WriteLease, error) {
	return bridge.WriteLease{}, wire.Fail(wire.Refused, "grant_missing_lease")
}

func TestOnlyTheSealedCandidateCanBeVerified(t *testing.T) {
	t.Parallel()
	p := placeFor(t, "kv_cache")
	b, v := p.open(), p.view("wf.one")
	must[[]operations.FileChange](t)(b.Tools().Prepare(t.Context(), v))
	other := *v
	other.PatchDigest = strings.Repeat("0", 64)
	other.Candidates = []string{other.PatchDigest}
	_, err := b.Tools().Verify(t.Context(), &other)
	stuckWith(t, err, "candidate_not_sealed")
	_, err = b.Tools().Verify(t.Context(), v)
	stuckWith(t, err, "candidate_not_sealed")
}

func TestAChangedDossierIsFound(t *testing.T) {
	t.Parallel()
	p := placeFor(t, "kv_cache")
	b := p.open()
	changed := *p.ready.Dossier
	changed.Person = []string{}
	hasCode(t, b.Save(&Prepared{Dossier: &changed, Digest: p.ready.Digest}), "dossier_digest_mismatch")
	file := filepath.Join(p.dir, "bench", "dossiers", p.ready.Digest+".json")
	old := must[[]byte](t)(os.ReadFile(file))
	if err := os.WriteFile(file, []byte(strings.Replace(string(old), "src/settings.mjs", "src/names.mjs", 1)), 0o600); err != nil {
		t.Fatal(err)
	}
	_, err := b.Tools().Prepare(t.Context(), p.view("wf.one"))
	hasCode(t, err, "dossier_digest_mismatch")
	_ = os.Remove(file)
	_, err = p.open(func(o *WorkbenchOptions) { o.Dir = filepath.Join(p.dir, "second") }).Tools().Verify(t.Context(), p.view("wf.one"))
	stuckWith(t, err, "candidate_not_sealed")
}

func TestAStoppedDossierNeverBecomesATask(t *testing.T) {
	t.Parallel()
	x := setup(t, "node_service", func(s *evaluation.Scenario) { s.Backlog.State = "closed" })
	_, err := TaskFor(prepared(t, x.Work), "wf.one", "2026-01-05T08:00:00Z", 0)
	hasCode(t, err, "dossier_not_ready")
}

func TestTheWriterGetsNoEvaluationContent(t *testing.T) {
	t.Parallel()
	p := placeFor(t, "kv_cache", func(s *evaluation.Scenario) {
		s.Files = map[string]string{"evaluation/answers.json": "[1]\n", "test/evaluation/key.mjs": "export const key = 1;\n"}
	})
	var given Assignment
	b := p.open(func(o *WorkbenchOptions) {
		o.Writer = func(_ context.Context, a Assignment) (*Made, error) {
			given = a
			return &Made{Method: "supplied", Changes: p.fixture.Good}, nil
		}
	})
	v := p.view("wf.one")
	must[[]operations.FileChange](t)(b.Tools().Prepare(t.Context(), v))
	for _, m := range []map[string]string{given.Tree.Files, given.Tree.Blobs, given.Files} {
		if len(m) <= 3 || slices.ContainsFunc(slices.Collect(maps.Keys(m)), func(p string) bool { return strings.Contains(p, "evaluation/") }) {
			t.Errorf("the writer sees %v", slices.Sorted(maps.Keys(m)))
		}
	}
	_, tree, _, err := b.EngineParts(t.Context(), v.Task)
	if err != nil || !slices.Contains(tree, "evaluation/answers.json") {
		t.Error("the verifier does not see it:", err)
	}
}

func TestAWriterCannotChangeTheFactsOrBeItsOwnVerifier(t *testing.T) {
	t.Parallel()
	p := placeFor(t, "kv_cache")
	for _, same := range []string{"writer.wes", "Writer.WES", ""} {
		_, err := OpenWorkbench(t.Context(), p.options(func(o *WorkbenchOptions) { o.Actors.Verifier.ID = same }))
		hasCode(t, err, "writer_and_verifier_must_differ")
	}
	b := p.open(func(o *WorkbenchOptions) {
		o.Writer = func(_ context.Context, a Assignment) (*Made, error) {
			a.Dossier.Request.Cases, *a.Dossier.Request.Test.Content = nil, ""
			clear(a.Tree.Files)
			clear(a.Files)
			a.Scope.Write[0] = "package.json"
			return &Made{Method: "supplied", Changes: map[string]string{"src/settings.mjs": "export const readSetting = 1;\n"}}, nil
		}
	})
	_, r := both(t, b, p.view("wf.one"))
	if r.Result != "failed" || !slices.ContainsFunc(r.Checks, func(c operations.ReceiptCheck) bool {
		return strings.HasPrefix(c.ID, "check.case-") && c.Outcome == "failed"
	}) {
		t.Error(text(r))
	}
}

// A cancelled writer gives its lease back, and nothing of it is sealed.
func TestACancelledWriterLeavesNothing(t *testing.T) {
	t.Parallel()
	p := placeFor(t, "kv_cache")
	ctx, stop := context.WithCancel(t.Context())
	b := p.open(func(o *WorkbenchOptions) {
		o.Writer = func(ctx context.Context, _ Assignment) (*Made, error) {
			stop()
			<-ctx.Done()
			return nil, ctx.Err()
		}
	})
	_, err := b.Tools().Prepare(ctx, p.view("wf.one"))
	hasCode(t, err, "cancelled")
	if x := must[orchestration.Task](t)(b.Store().Get(t.Context(), "task.one.r0")); x.State != orchestration.Scoped || x.Lease != nil {
		t.Error(text(x))
	}
	p.clock.at.Add(10 * 60_000) // the store waits before it tries again
	if _, r := both(t, p.open(), p.view("wf.one")); r.Result != "passed" {
		t.Error(text(r))
	}
}
