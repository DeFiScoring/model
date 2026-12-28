package repair

import (
	"context"
	"sync"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// inOrder asks up to n questions, at most workers at a time, and hands the answers over in order until take returns false.
// The questions that are then still open are cancelled, and nothing runs any more when it returns.
func inOrder[T any](ctx context.Context, n, workers int, ask func(ctx context.Context, i int) T, take func(i int, answer T) bool) {
	var wg sync.WaitGroup
	defer wg.Wait()
	ctx, cancel := context.WithCancel(ctx)
	defer cancel()
	answers := make([]chan T, n)
	for i, next := 0, 0; i < n; i++ {
		for ; next < min(n, i+max(1, workers)); next++ {
			c, at := make(chan T, 1), next
			answers[at] = c
			wg.Go(func() { c <- ask(ctx, at) })
		}
		if !take(i, <-answers[i]) {
			return
		}
	}
}

// Rounds is how often each side must give its answer. A test that fails with chance p looks repaired with chance p^n * (1-p)^n,
// so at most 4^-n: less than one in a million.
const Rounds = 10

// Repeat says how often a test failed before a change and passed after it.
type Repeat struct {
	OK           bool `json:"ok"`
	Rounds       int  `json:"rounds"`
	BeforeFailed int  `json:"before_failed"`
	AfterPassed  int  `json:"after_passed"`
}

// Comparison names two sets of files and the test that must fail on the first and pass on the second.
type Comparison struct {
	Name          string // repository
	Before, After map[string]string
	TestFile      string
	Target        Signature
	Rounds        int // 0 means Rounds
	Workers       int // rounds at the same time
}

// Repeated runs the test on both sides, because "fails before, passes after" from one run each is also what a random failure looks like.
// It counts up to the first round with another answer.
func Repeated(ctx context.Context, tools Toolchain, c Comparison) (Repeat, error) {
	seen := Repeat{OK: true}
	if c.Rounds == 0 {
		c.Rounds = Rounds
	}
	err := WithReplica(c.Name, c.Before, func(old string) error {
		return WithReplica(c.Name, c.After, func(fresh string) error {
			inOrder(ctx, c.Rounds, c.Workers, func(ctx context.Context, _ int) [2]bool {
				failed := has(FailuresOf(tools.RunTestFile(ctx, old, c.TestFile)), c.Target.Digest)
				return [2]bool{failed, passes(tools.RunTestFile(ctx, fresh, c.TestFile), c.Target.Test)}
			}, func(_ int, r [2]bool) bool {
				seen.Rounds++
				if r[0] {
					seen.BeforeFailed++
				}
				if r[1] {
					seen.AfterPassed++
				}
				seen.OK = r[0] && r[1]
				return seen.OK
			})
			return cancelled(ctx)
		})
	})
	return seen, err
}

// passes is true when a test is there and each result with its name passed.
func passes(r Run, test string) bool {
	found := false
	for _, t := range r.Tests {
		if t.Name == test {
			if found = t.State == Passed; !found {
				return false
			}
		}
	}
	return found
}

func cancelled(ctx context.Context) error {
	if ctx.Err() != nil {
		return wire.Fail(wire.Unavailable, "cancelled")
	}
	return nil
}
