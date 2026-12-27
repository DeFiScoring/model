package operations_test

import (
	"context"
	"database/sql"
	"fmt"
	"os"
	"os/exec"
	"slices"
	"strconv"
	"strings"
	"sync"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/operations/evaluation"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// childVariable holds the arguments of a child process of a test, separated by "|".
const childVariable = "DSI_OPERATIONS_TEST_CHILD"

func TestMain(m *testing.M) {
	if s := os.Getenv(childVariable); s != "" {
		if err := child(strings.Split(s, "|")); err != nil {
			fmt.Println("error", err)
			os.Exit(1)
		}
		os.Exit(0)
	}
	os.Exit(m.Run())
}

func answer(err error) string {
	if err == nil {
		return "granted"
	}
	return wire.CodeOf(err)
}

// child opens the ledger again for each try and asks for the same thing as the other processes.
func child(a []string) error {
	job, dir, anchor, wf, who := a[0], a[1], a[2], a[3], a[4]
	var n [3]int64 // fence, time and number of tries
	for i := range n {
		n[i], _ = strconv.ParseInt(a[5+i], 10, 64)
	}
	ctx := context.Background()
	for range n[2] {
		l, err := operations.OpenLedger(ctx, operations.LedgerOptions{Dir: dir, AnchorDir: anchor})
		if err != nil {
			return err
		}
		switch job {
		case "intend":
			key, err := operations.OperationKey(wf, operations.CreateBranch, branchArgs)
			if err != nil {
				return err
			}
			_, err = l.Intend(ctx, wf, n[0], operations.Announcement{Key: key, Kind: operations.CreateBranch, Args: branchArgs, Grant: "g"}, n[1])
			fmt.Println(answer(err))
		case "lease":
			fence, err := l.Acquire(ctx, wf, who, 1000, n[1])
			fmt.Println(answer(err), fence)
		case "observe":
			fresh, err := l.Observe(ctx, wf, operations.Delivery{Delivery: "delivery.one", Type: "workflow_run", PayloadDigest: long("a", 64)}, n[1])
			fmt.Println(answer(err), fresh)
		}
		if err := l.Close(); err != nil {
			return err
		}
	}
	return nil
}

// processes starts several children at once and returns all their lines.
func (k *kit) processes(count int, job string, fence, tries int64) []string {
	k.t.Helper()
	self, err := os.Executable()
	must(k.t, err)
	out := make([]string, count)
	errs := make([]error, count)
	var wg sync.WaitGroup
	for i := range count {
		wg.Go(func() {
			c := exec.CommandContext(k.t.Context(), self)
			c.Env = []string{childVariable + "=" + strings.Join([]string{job, k.dir, k.anchor, k.wf, fmt.Sprint("child.", i), fmt.Sprint(fence), fmt.Sprint(k.w.Clock.Now()), fmt.Sprint(tries)}, "|"), "GORACE=atexit_sleep_ms=0"}
			b, err := c.CombinedOutput()
			out[i], errs[i] = string(b), err
		})
	}
	wg.Wait()
	for i, err := range errs {
		if err != nil {
			k.t.Fatal(err, out[i])
		}
	}
	return strings.Fields(strings.ReplaceAll(strings.Join(out, ""), " ", "_"))
}

func tally(lines []string) map[string]int {
	m := map[string]int{}
	for _, l := range lines {
		m[l]++
	}
	return m
}

// 10 processes that ask 100 times for the same effect get one permission
func TestProcessesGetOnePermission(t *testing.T) {
	t.Parallel()
	k, l, f := started(t, 1e9)
	must(t, l.Close())
	equal(t, tally(k.processes(10, "intend", f, 10)), map[string]int{"granted": 1, "operation_pending": 99})
	l = k.ledger()
	h, err := l.Verify(t.Context())
	must(t, err)
	equal(t, []any{h.OK, len(k.view(l).Ops)}, []any{true, 1})
}

// Two processes on one ledger: one lease with one fence, one record of a delivery.
func TestTwoProcessesOnOneLedger(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{})
	l := k.ledger()
	k.start(k.engine(l))
	leases := tally(k.processes(2, "lease", 0, 1))
	equal(t, leases, map[string]int{"granted_1": 1, "workflow_is_leased_0": 1})
	equal(t, tally(k.processes(2, "observe", 0, 5)), map[string]int{"granted_true": 1, "granted_false": 9})
	// The handle that was open all the time sees both, and the chain holds.
	v := k.view(l)
	equal(t, []any{len(v.Observed), v.Lease.Fence}, []any{1, int64(1)})
	h, err := l.Verify(t.Context())
	must(t, err)
	equal(t, h.OK, true)
}

// Many goroutines through several handles: one permission, one lease holder, rising fences.
func TestConcurrentClaims(t *testing.T) {
	t.Parallel()
	k, first, f := started(t, 1e9)
	handles := []*operations.Ledger{first, k.ledger(), k.ledger(), k.ledger()}
	a, now := branchIntent(t, k.wf), k.w.Clock.Now()
	const n = 100
	answers := make([]string, n)
	var wg sync.WaitGroup
	for i := range n {
		wg.Go(func() {
			_, err := handles[i%len(handles)].Intend(t.Context(), k.wf, f, a, now)
			answers[i] = answer(err)
		})
	}
	wg.Wait()
	equal(t, tally(answers), map[string]int{"granted": 1, "operation_pending": n - 1})
	fences := make([]int64, n)
	for i := range n {
		wg.Go(func() {
			// Each one comes after the lease of the one before is over, in no fixed order.
			fence, err := handles[i%len(handles)].Acquire(t.Context(), k.wf, fmt.Sprint("w", i), 1, now+2e9+int64(i))
			if err == nil {
				fences[i] = fence
			} else if c := wire.CodeOf(err); c != "workflow_is_leased" {
				t.Error(err)
			}
		})
	}
	wg.Wait()
	got := slices.DeleteFunc(slices.Clone(fences), func(f int64) bool { return f == 0 })
	slices.Sort(got)
	if len(got) == 0 || len(slices.Compact(slices.Clone(got))) != len(got) || got[0] <= f {
		t.Fatal("a fence was given twice", got)
	}
	h, err := first.Verify(t.Context())
	must(t, err)
	equal(t, h.OK, true)
}

// One engine drives many calls for one workflow at the same time without doing anything twice.
func TestOneEngineManyCallers(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{})
	l := k.ledger()
	e := k.engine(l)
	k.start(e)
	var wg sync.WaitGroup
	for range 8 {
		wg.Go(func() {
			for range 6 {
				if _, err := e.Step(t.Context(), k.wf); err != nil {
					t.Error(err)
				}
			}
		})
	}
	wg.Wait()
	equal(t, k.view(l).State, "review_requested")
	equal(t, []int{k.count(operations.CreateBranch), k.count(operations.PushCommit), k.count(operations.CreateDraftPull), k.count(operations.RequestReviewers)}, []int{1, 1, 1, 1})
	k.clean(l)
}

// Every column of a stored row is protected, wherever the row is, and so are missing, added and exchanged rows.
func TestTamperedRows(t *testing.T) {
	t.Parallel()
	k, l, _, _ := ready(t, evaluation.Scenario{}, "tests_passed")
	h, err := l.Verify(t.Context())
	must(t, err)
	must(t, l.Close())
	restore := k.save()
	last, middle := h.Events, h.Events/2
	for _, x := range []struct {
		name, sql string
		at        int64
		code      string // of the first use of the workflow
	}{
		// The anchor holds the end of the chain, so a change there looks like another history. Both answers refuse all work.
		{"body", "UPDATE events SET body = replace(body, '{', '{ ') WHERE seq = ?", middle, "ledger_damaged"},
		{"time", "UPDATE events SET at = at + 1 WHERE seq = ?", middle, "ledger_damaged"},
		{"type", "UPDATE events SET type = 'lease' WHERE seq = ?", 1, "ledger_damaged"},
		{"workflow", "UPDATE events SET wf = 'wf.other' WHERE seq = ?", middle, "ledger_damaged"},
		{"reference", "UPDATE events SET ref = 'other' WHERE seq = ?", middle, "ledger_damaged"},
		{"previous", "UPDATE events SET prev = hash WHERE seq = ?", middle, "ledger_damaged"},
		{"hash", "UPDATE events SET hash = prev WHERE seq = ?", middle, "ledger_damaged"},
		{"hash of the last", "UPDATE events SET hash = prev WHERE seq = ?", last, "history_was_restored"},
		{"removed", "DELETE FROM events WHERE seq = ?", middle, "ledger_damaged"},
		{"removed at the end", "DELETE FROM events WHERE seq = ?", last, "history_was_restored"},
		{"added", "INSERT INTO events SELECT seq + 1, wf, type, NULL, at, body, hash, hash FROM events WHERE seq = ?", last, "history_was_restored"},
	} {
		restore()
		db := database(t, k.file())
		_, err := db.Exec("DROP TRIGGER events_no_update; DROP TRIGGER events_no_delete")
		must(t, err)
		r, err := db.Exec(x.sql, x.at)
		must(t, err)
		if n, _ := r.RowsAffected(); n != 1 {
			t.Fatal(x.name, n)
		}
		must(t, db.Close())
		l, err := k.open()
		if err == nil {
			var h operations.Health
			h, err = l.Verify(t.Context())
			if err == nil && h.OK {
				t.Errorf("%s: %+v", x.name, h)
			}
			_, err = l.Acquire(t.Context(), k.wf, "w", 1000, k.w.Clock.Now()+9e6)
			must(t, l.Close())
		}
		if got := wire.CodeOf(err); err == nil || got != x.code {
			t.Errorf("%s: %v, want %s", x.name, err, x.code)
		}
	}
	// The untouched copy still works.
	restore()
	h2, err := k.ledger().Verify(t.Context())
	must(t, err)
	equal(t, h2.Head, h.Head)
}

// schemaOf reads the statements that made a database.
func schemaOf(t *testing.T, db *sql.DB) (out []string) {
	t.Helper()
	rows, err := db.Query("SELECT sql FROM sqlite_schema WHERE sql IS NOT NULL ORDER BY rowid")
	must(t, err)
	defer func() { must(t, rows.Close()) }()
	for rows.Next() {
		var s string
		must(t, rows.Scan(&s))
		out = append(out, s)
	}
	must(t, rows.Err())
	return out
}
