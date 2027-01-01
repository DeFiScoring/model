package orchestration

import (
	"sync"
	"time"
)

// SteadyClock follows a wall clock forward and never goes back: during a jump back it goes on with the time that really passed.
// A nil wall is the clock of the system. Two processes with different clocks can still disagree. Then the store refuses.
func SteadyClock(wall func() int64) func() int64 {
	return steadyClock(wall, time.Now)
}

// The monotonic clock is injectable so clock jumps can be tested without scheduling assumptions.
func steadyClock(wall func() int64, monotonic func() time.Time) func() int64 {
	if wall == nil {
		wall = func() int64 { return time.Now().UnixMilli() }
	}
	var mu sync.Mutex
	last, seen := wall(), monotonic()
	return func() int64 {
		mu.Lock()
		defer mu.Unlock()
		n := monotonic() // its monotonic part counts
		passed := n.Sub(seen).Milliseconds()
		seen = seen.Add(time.Duration(passed) * time.Millisecond)
		last = max(last+passed, wall())
		return last
	}
}
