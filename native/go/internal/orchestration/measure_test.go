package orchestration

import (
	"bufio"
	"context"
	"fmt"
	"os"
	"runtime"
	"slices"
	"strconv"
	"strings"
	"syscall"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/orchestration/authoritytest"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

const holdMS, each = 10, 4

func micros() int64 { return time.Now().UnixMicro() }

func peakMiB() int64 {
	var u syscall.Rusage
	_ = syscall.Getrusage(syscall.RUSAGE_SELF, &u)
	return u.Maxrss / 1024
}

// contendChild leases one worktree for each of its tasks in turn, as contend.mjs did.
func contendChild(a []string) error {
	s, err := Open(bg, a[0], Options{Anchor: a[1], Limits: wide})
	if err != nil {
		return err
	}
	fmt.Println("ready")
	_, _ = bufio.NewReader(os.Stdin).ReadString('\n')
	for _, id := range a[3:] {
		asked := micros()
		l, err := LeaseWhenFree(bg, s, id, Want{Worktree: shared, Actor: as(writer, "actor.w"+a[2]), TTLMS: 600000}, Line{Clock: func() int64 { return at(1) }, Wait: 2 * time.Minute})
		if err != nil {
			return err
		}
		got := micros()
		time.Sleep(holdMS * time.Millisecond)
		left := micros()
		if _, err := s.Cancel(bg, id, lead, at(1)); err != nil {
			return err
		}
		fmt.Println(asked, got, left, l.FencingToken)
	}
	fmt.Println("mib", peakMiB())
	return s.Close()
}

type grant struct{ asked, got, left, token int64 }

// contention has many processes ask for one worktree, and checks that nobody has it at the same time.
func contention(t testing.TB, workers int) (grants []grant, mib int64) {
	t.Helper()
	o := open(t, Limits{})
	all := []*process{}
	for i := range workers {
		args := []string{o.file, o.o.Anchor, strconv.Itoa(i)}
		for k := range each {
			x := task(fmt.Sprintf("q%d", i*each+k))
			add(t, o.s, x)
			args = append(args, x.ID)
		}
		all = append(all, launch(t, "contend", args...))
	}
	for _, p := range all {
		equal(t, p.line(), "ready")
	}
	for _, p := range all {
		p.say("go")
	}
	for _, p := range all {
		for range each {
			f := strings.Fields(p.line())
			if len(f) != 4 {
				t.Fatal("a worker failed:", f)
			}
			grants = append(grants, grant{number(f[0]), number(f[1]), number(f[2]), number(f[3])})
		}
		mib = max(mib, number(strings.TrimPrefix(p.line(), "mib ")))
		check(t, p.wait())
	}
	slices.SortFunc(grants, func(a, b grant) int { return int(a.got - b.got) })
	for i, g := range grants {
		if g.token != int64(i+1) {
			t.Errorf("grant %d has the token %d", i, g.token)
		}
		if i > 0 && g.got < grants[i-1].left {
			t.Error("two writers at once")
		}
	}
	return grants, mib
}

func TestOneWorktreeForManyProcesses(t *testing.T) {
	t.Parallel()
	for _, n := range []int{1, 2, 4, 8} { // DSI_MEASURE runs 16 and 32 too
		contention(t, n)
	}
}

func quantile(l []float64, q float64) float64 {
	l = slices.Sorted(slices.Values(l))
	return l[max(0, int(float64(len(l))*q+0.999999)-1)]
}

// TestMeasure prints numbers for a report: DSI_MEASURE=3 go test -run TestMeasure -v. Without it, it checks one small run.
func TestMeasure(t *testing.T) {
	runs, sizes := int(number(os.Getenv("DSI_MEASURE"))), []int{1, 2, 4, 8, 16, 32}
	if runs == 0 {
		t.Parallel()
		runs, sizes = 1, []int{2}
	}
	for _, n := range sizes {
		waits, rates, mib := []float64{}, []float64{}, int64(0)
		for range runs {
			g, m := contention(t, n)
			first, end := g[0].asked, int64(0)
			for _, x := range g {
				waits = append(waits, float64(x.got-x.asked)/1000)
				first, end = min(first, x.asked), max(end, x.left)
			}
			rates, mib = append(rates, float64(len(g))/(float64(end-first)/1e6)), max(mib, m)
		}
		t.Logf("lease  %2d processes: %6.1f grants/s, wait p50 %7.1f ms, p95 %7.1f ms, peak %d MiB for one process", n, quantile(rates, 0.5), quantile(waits, 0.5), quantile(waits, 0.95), mib)
	}
	for _, n := range sizes {
		rates, times := []float64{}, []float64{}
		for range runs {
			r, l := throughput(t, n)
			rates, times = append(rates, r), append(times, l...)
		}
		t.Logf("dispatch %2d workers: %6.1f tasks/s, one task p50 %6.1f ms, p95 %6.1f ms, peak %d MiB, %d processors", n, quantile(rates, 0.5), quantile(times, 0.5), quantile(times, 0.95), peakMiB(), runtime.NumCPU())
	}
}

// throughput runs whole tasks, with leases, an effect, a seal and two reviews. The work itself takes no time.
func throughput(t testing.TB, workers int) (rate float64, times []float64) {
	t.Helper()
	s := open(t, Limits{MaxRunning: 64, MaxTokens: 1e9, BackoffMS: 1}).s
	n := 8 * workers
	for i := range n {
		must(s.Admit(bg, []Task{fresh(strconv.Itoa(i))}, lead, wall()))(t)
	}
	took := make(chan float64, n)
	d := dispatcher(t, s, authoritytest.New(wall), planned(func(ctx context.Context, j *Job) (any, error) {
		return j.Effect(ctx, "w", nil, func(context.Context) (any, error) { return wire.FormatUTC(0), nil })
	}, nil), func(c *Config) {
		c.Workers = workers
		c.Observe = func(x Transition) {
			if x.Step == "run" {
				took <- float64(x.DurationMS)
			}
		}
	})
	from := time.Now()
	check(t, d.Start(bg))
	for range n {
		times = append(times, <-took)
	}
	rate = float64(n) / time.Since(from).Seconds()
	allIn(t, s, Verified, n)
	stopNow(t, d)
	return rate, times
}
