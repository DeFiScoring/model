package orchestration

import (
	"errors"
	"fmt"
	"math/rand/v2"
	"strconv"
	"sync"
	"sync/atomic"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// facts are what the invariants compare over time.
type facts struct {
	ended  map[string]string // task → document
	tokens map[string]int64
	tasks  int
}

// holdsUp checks everything that must be true at any moment.
func (f *facts) holdsUp(t testing.TB, s *Store) {
	t.Helper()
	check(t, s.look(bg, func(c *conn) error {
		rows, err := all(c, rowColumns+"ORDER BY id", nil, scanRow)
		if err != nil {
			return err
		}
		if len(rows) < f.tasks {
			t.Errorf("%d tasks after %d", len(rows), f.tasks)
		}
		f.tasks = len(rows)
		locks := map[string]string{}
		if _, err := all(c, "SELECT task_id, worktree FROM locks", nil, func(scan func(...any) error) (x int, err error) {
			var id, w string
			err = scan(&id, &w)
			locks[id] = w
			return 0, err
		}); err != nil {
			return err
		}
		writers := []Task{}
		for _, r := range rows {
			x := r.doc
			if x.Ended() {
				if text := string(must(wire.Canonical(x))(t)); f.ended[x.ID] == "" {
					f.ended[x.ID] = text
				} else if f.ended[x.ID] != text {
					t.Errorf("%s changed after its end", x.ID)
				}
			}
			w, locked := locks[x.ID]
			if working := x.Mode == Write && (x.State == Leased || x.State == Running); working && (x.Lease == nil || w != x.Lease.Worktree) || x.Ended() && locked {
				t.Errorf("%s is %s with the lock %q", x.ID, x.State, w)
			}
			if locked {
				for _, y := range writers {
					if sameScope(x, y) {
						t.Errorf("%s and %s write in one place", x.ID, y.ID)
					}
				}
				writers = append(writers, x)
			}
			if x.State == Verified {
				n, err := c.count("SELECT COUNT(*) FROM reviews WHERE task_id = ?", x.ID)
				if err != nil || n != int64(len(required(x))) {
					t.Errorf("%s is verified with %d reviews (%v)", x.ID, n, err)
				}
			}
		}
		_, err = all(c, "SELECT worktree, token FROM fences", nil, func(scan func(...any) error) (x int, err error) {
			var w string
			var k int64
			err = scan(&w, &k)
			if k < f.tokens[w] {
				t.Errorf("the token of %s went from %d to %d", w, f.tokens[w], k)
			}
			f.tokens[w] = k
			return 0, err
		})
		return err
	}))
}

// something does one random operation. Its refusal is as good as its success.
func something(s *Store, r *rand.Rand, name string, now int64) error {
	ids, _ := s.List(bg)
	x, a := Task{ID: "task.none"}, as(writer, "actor.w"+strconv.Itoa(r.IntN(3)))
	for range 5 {
		if len(ids) > 0 {
			if x = ids[r.IntN(len(ids))]; !x.Ended() {
				break
			}
		}
	}
	k := int64(r.IntN(6))
	if x.Lease != nil && r.IntN(10) > 0 {
		k, a.ID = x.Lease.FencingToken, x.Lease.Holder
	}
	var err error
	pass := func(kind string) {
		c, e := s.Candidate(bg, x.ID)
		if e != nil || c == nil {
			err = e
			return
		}
		outcome := []string{"allow", "allow", "allow", "deny"}[r.IntN(4)]
		g := secure(c.Digest, outcome)
		if kind == "verification" {
			g = verify(x, c.Digest, outcome)
			g.Receipt = with(g.Receipt.(doc), doc{"author": who(a)})
		}
		g = taskBound(g, x.ID)
		g.Decision = with(g.Decision.(doc), doc{"id": "decision." + x.ID + "." + kind, "expires_at": "2099-01-01T00:00:00Z"})
		_, err = s.Review(bg, x.ID, kind, g, now)
	}
	switch n := r.IntN(100); {
	case n < 12 || len(ids) < 3:
		area := []string{"src/a/", "src/b/", "src/a/x/", "src/" + name + "/"}[r.IntN(4)]
		_, err = s.Admit(bg, []Task{task(name, writes(area))}, lead, now)
	case n < 40:
		_, err = s.Lease(bg, x.ID, Want{Worktree: "wt." + strconv.Itoa(r.IntN(3)), Actor: a, TTLMS: int64(1000 + r.IntN(20000))}, now)
	case n < 55:
		_, err = s.Start(bg, x.ID, a, k, now)
	case n < 60:
		_, err = s.BeginEffect(bg, x.ID, a, k, "w", r.IntN(2), now)
	case n < 65:
		err = s.CompleteEffect(bg, x.ID, a, k, "w", nil, now)
	case n < 75:
		_, err = s.Submit(bg, x.ID, a, k, doc{"patch": name}, nil, now)
	case n < 84:
		pass("verification")
	case n < 93:
		pass("security")
	case n < 95:
		_, err = s.Renew(bg, x.ID, a, k, 5000, now)
	case n < 96:
		_, err = s.Release(bg, x.ID, a, k, now)
	case n < 97:
		_, err = s.Cancel(bg, x.ID, lead, now)
	case n < 98:
		_, err = s.Resolve(bg, x.ID, with(human(x, "allow", "task"), doc{"expires_at": "2099-01-01T00:00:00Z"}), nil, now)
	default:
		_, err = s.Sweep(bg, now)
	}
	return err
}

func TestRandomOperationsKeepTheInvariants(t *testing.T) {
	t.Parallel()
	var ended atomic.Int64
	t.Cleanup(func() {
		if ended.Load() < 20 {
			t.Errorf("only %d tasks ended", ended.Load())
		}
	})
	for seed := range uint64(16) {
		t.Run(strconv.FormatUint(seed, 10), func(t *testing.T) {
			t.Parallel()
			o := open(t, Limits{BackoffMS: 1, MaxRunning: 8})
			f := facts{map[string]string{}, map[string]int64{}, 0}
			r, now := rand.New(rand.NewPCG(seed, 7)), at(1)
			for i := range 150 {
				if now += int64(r.IntN(1500)); r.IntN(20) == 0 {
					now -= int64(r.IntN(3000)) // the clock jumps back
				}
				if err := something(o.s, r, "p"+strconv.Itoa(i), max(now, at(0))); err != nil && !errors.As(err, new(*wire.Error)) {
					t.Fatalf("operation %d: %v", i, err)
				}
				if f.holdsUp(t, o.s); r.IntN(40) == 0 {
					o.restart()
				}
			}
			grows(t, o.s)
			ended.Add(int64(len(f.ended)))
		})
	}
	t.Run("together", func(t *testing.T) {
		t.Parallel()
		s := open(t, Limits{BackoffMS: 1, MaxRunning: 8}).s
		clock := SteadyClock(nil)
		var all sync.WaitGroup
		for n := range uint64(8) {
			all.Go(func() {
				r := rand.New(rand.NewPCG(n, 9))
				for i := range 60 {
					if err := something(s, r, fmt.Sprintf("p%d.%d", n, i), clock()); err != nil && !errors.As(err, new(*wire.Error)) {
						t.Error(err)
					}
				}
			})
		}
		f := facts{map[string]string{}, map[string]int64{}, 0}
		done := make(chan struct{})
		go func() { all.Wait(); close(done) }()
		for running := true; running; {
			select {
			case <-done:
				running = false
			default:
			}
			f.holdsUp(t, s)
		}
		grows(t, s)
	})
}
