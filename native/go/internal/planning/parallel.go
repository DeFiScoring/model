package planning

import (
	"runtime"
	"sync"
	"sync/atomic"
)

// maxWorkers bounds the goroutines of one step. More of them than processors gain nothing, because no step waits.
const maxWorkers = 8

func workersFor(n int) int { return max(1, min(n, runtime.GOMAXPROCS(0), maxWorkers)) }

// each calls f for 0 to n-1 on a few goroutines and returns the error with the lowest number, so the answer is always the same.
// f must write only to its own place.
func each(n int, f func(i int) error) error {
	return eachWith(n, func() struct{} { return struct{}{} }, func(i int, _ struct{}) error { return f(i) })
}

// eachWith gives every goroutine a work space of its own.
func eachWith[S any](n int, space func() S, f func(i int, s S) error) error {
	const chunk = 8
	errs := make([]error, n)
	var next atomic.Int64
	var wg sync.WaitGroup
	for range workersFor((n + chunk - 1) / chunk) {
		wg.Go(func() {
			s := space()
			for {
				end := int(next.Add(chunk))
				for i := end - chunk; i < min(end, n); i++ {
					errs[i] = f(i, s)
				}
				if end >= n {
					return
				}
			}
		})
	}
	wg.Wait()
	for _, err := range errs {
		if err != nil {
			return err
		}
	}
	return nil
}
