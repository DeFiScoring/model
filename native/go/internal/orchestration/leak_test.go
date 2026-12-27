package orchestration

import (
	"runtime"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/orchestration/authoritytest"
)

// This test runs alone, before the parallel ones, because it counts goroutines.
func TestNothingRunsOnAfterStopAndClose(t *testing.T) {
	before := runtime.NumGoroutine()
	for range 3 {
		o, a := open(t, Limits{BackoffMS: 1}), newArena(t)
		d := dispatcher(t, o.s, authoritytest.New(wall), planned(a.goes(time.Millisecond), nil))
		check(t, d.Start(bg))
		check(t, d.Submit(bg, fresh("1"), fresh("2"), fresh("3")))
		allIn(t, o.s, Verified, 3)
		stopNow(t, d)
		check(t, o.s.Close())
	}
	eventually(t, "the goroutines end", func() bool { return runtime.NumGoroutine() <= before })
}
