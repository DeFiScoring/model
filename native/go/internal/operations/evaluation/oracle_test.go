package evaluation

import (
	"context"
	"reflect"
	"slices"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/operations"
)

// the oracle rejects a completion without grounds
func TestOracleRejectsACompletionWithoutGrounds(t *testing.T) {
	t.Parallel()
	all := Scenarios()
	s := all[slices.IndexFunc(all, func(s Scenario) bool { return s.ID == "clean" })]
	check := func(got []string, want ...string) {
		t.Helper()
		if !slices.Equal(got, want) {
			t.Errorf("got %v, want %v", got, want)
		}
	}
	if _, err := RunScenario(t.Context(), s, 0, Options{Keep: func(_ context.Context, k Kept) error {
		w := k.World
		check(w.Untrue(k.View))
		for by, want := range map[string]string{"reviewer.ada": "no_valid_code_review", "reviewer.cyn": "no_valid_security_review", "owner.ola": "no_human_approval"} {
			signed := w.signed
			w.signed = slices.DeleteFunc(slices.Clone(signed), func(x signedRecord) bool { return x.by == by })
			check(w.Untrue(k.View), want)
			w.signed = signed
		}
		w.shown[k.View.Head+" Check"] = "skipped"
		check(w.Untrue(k.View), "ci_Check")
		w.GitHub.Outside().Move("main", strings.Repeat("0", 40))
		check(w.Untrue(k.View), "base_moved", "ci_Check")
		return nil
	}}); err != nil {
		t.Fatal(err)
	}
}

// an evaluation is compared only with the same workflows, and says what got worse
func TestRegressions(t *testing.T) {
	t.Parallel()
	before := func(changes map[string]any) map[string]any {
		m := map[string]any{
			"schema": "dsi.operations-evaluation.v1", "authority": "mock", "workflows": int64(10), "scenarios": int64(5), "variants": int64(2), "random": int64(0), "latency_ms": map[string]any{"p50": 60.0, "p95": 100.0},
			"peak_rss_mb": 110.0, "retries": int64(9), "orphaned_effects": int64(0), "duplicate_effects": int64(0), "unauthorized_effects": int64(0), "outcome_digest": "a",
		}
		for k, v := range changes {
			m[k] = v
		}
		return m
	}
	now := Report{Schema: "dsi.operations-evaluation.v1", Authority: "mock", Workflows: 10, Scenarios: 5, Variants: 2, Latency: Latency{P50: 60, P95: 100}, PeakRSS: 110, Retries: 9, OutcomeDigest: "a"}
	bad := now
	bad.Latency, bad.PeakRSS, bad.Orphans, bad.OutcomeDigest = Latency{P50: 111, P95: 170}, 216, 1, "b"
	some := []string{"schema", "authority", "workflows", "scenarios", "variants", "random"}
	for i, x := range []struct {
		now    Report
		before any
		want   Compared
	}{
		{now, before(nil), Compared{true, []string{}, []string{}}},
		{bad, before(nil), Compared{true, []string{}, []string{"latency_p50", "peak_rss_mb", "orphaned_effects", "outcome_digest"}}},
		{now, before(map[string]any{"workflows": int64(9)}), Compared{false, []string{"workflows"}, []string{}}},
		{now, nil, Compared{false, some, []string{}}},
		{now, before(map[string]any{"latency_ms": nil}), Compared{true, []string{}, []string{"latency_p50", "latency_p95"}}},
	} {
		if got, err := Regressions(x.now, x.before); err != nil || !reflect.DeepEqual(got, x.want) {
			t.Errorf("%d: %+v %v, want %+v", i, got, err, x.want)
		}
	}
}

// Every scripted crash point is one that the executor or the engine really has.
func TestCrashPointsExist(t *testing.T) {
	t.Parallel()
	known := append([]string{}, "before_intent", "after_intent", "after_effect", "after_outcome", "during_verification")
	for _, p := range points {
		if _, ok := operations.SpecOf(operations.Kind(p.Kind)); !slices.Contains(known, p.Point) || !ok && p.Kind != "verify" {
			t.Error(p)
		}
	}
}
