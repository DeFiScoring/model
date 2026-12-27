package evaluation

import (
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/operations"
)

// RandomScenario makes any mix of failures from a seed. Nobody predicted how these end, so only the rules that always hold are checked.
func RandomScenario(seed int) Scenario {
	d := &dice{seed: seed}
	roles := []string{codeReviewer, secReviewer, "reviewer.ada", "reviewer.ben", "reviewer.cyn", "reviewer.dov"}
	answers := []string{"allow", "allow", "allow", "changes", "changes", "reject", "abstain", "silent", "short", "short_changes", "expired", "forged", "other_patch", "by_author"}
	results := []string{"passed", "passed", "passed", "unit", "lint", "network", "canceled", "timeout", "missing", "skipped", "stale", "silent", "artifact", "pending"}
	happen := []func(*World, *view){
		moveBase,
		func(w *World, v *view) {
			if v.Branch != "" {
				w.GitHub.Outside().Move(v.Branch, strings.Repeat("e", 40))
			}
		},
		func(w *World, v *view) {
			if v.Branch != "" {
				w.GitHub.Outside().Remove(v.Branch)
			}
		},
		revokes("reviewer.ada"), revokes("reviewer.cyn"), dropDependency, closeIssue,
		func(w *World, v *view) {
			if v.Pull != 0 {
				copyMarker(w, v)
			}
		},
		func(w *World, v *view) {
			if v.Pull != 0 {
				reopenThread(w, v)
			}
		},
	}
	row := func(keys, values []string) plan {
		out := plan{}
		for _, k := range some(d, []int{0, 0, 1, 2}, keys) {
			out[k] = roll(d, values)
		}
		return out
	}
	// The order of the throws is part of the meaning of a seed.
	s := Scenario{ID: "random", Group: "random"}
	s.Tests = some(d, []int{0, 1, 2}, []string{"passed", "passed", "failed", "incomplete"})
	for range 4 {
		s.Reviews = append(s.Reviews, row(roles, answers))
	}
	for range 4 {
		first := row([]string{"Check", "Isolation"}, results)
		s.CI = append(s.CI, []plan{first, row([]string{"Check", "Isolation"}, results)})
	}
	for _, k := range some(d, []int{0, 1, 2, 3, 5}, operations.Kinds()) {
		name := roll(d, operations.Faults[:])
		s.Faults = append(s.Faults, PlannedFault{k, name, roll(d, []int{0, 0, 1})})
	}
	for _, k := range some(d, []int{0, 1, 2, 4}, operations.Kinds()) {
		s.Crash = append(s.Crash, CrashPoint{roll(d, []string{"before_intent", "after_intent", "after_effect", "after_outcome"}), string(k)})
	}
	s.At = hooks{}
	for _, state := range some(d, []int{0, 0, 1, 2}, operations.StateNames()) {
		s.At[state] = roll(d, happen)
	}
	s.Human = roll(d, []string{"allow", "allow", "allow", "deny", "silent"})
	s.Again = roll(d, []bool{true, false})
	s.After = roll(d, []string{"resume_twice", "rollback", "rollback_twice"})
	return s
}

type dice struct{ seed, n int }

func roll[T any](d *dice, from []T) T {
	i := number([]any{d.seed, d.n})
	d.n++
	return from[i%len(from)]
}

func some[T any](d *dice, sizes []int, from []T) []T {
	out := make([]T, roll(d, sizes))
	for i := range out {
		out[i] = roll(d, from)
	}
	return out
}
