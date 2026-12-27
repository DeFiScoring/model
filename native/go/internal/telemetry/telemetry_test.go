package telemetry_test

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"log/slog"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"testing/synctest"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/orchestration"
	. "github.com/DeFiScoring/model/native/go/internal/telemetry"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

type caller func(ctx context.Context, method string, in, out any) error

func (f caller) Call(ctx context.Context, method string, in, out any) error {
	return f(ctx, method, in, out)
}

func says(v any) caller {
	return func(_ context.Context, _ string, _, out any) error {
		b, _ := wire.Canonical(v)
		return wire.Decode(b, out)
	}
}

type answer struct {
	Text string `json:"text"`
	Exit int    `json:"exit"`
}

func (a answer) Failure() error {
	if a.Exit != 0 {
		return wire.Fail(wire.Drift, "command_failed")
	}
	return nil
}

func clock() int64 { return 1767600000000 }

const private = "private words"

func TestEachCallLeavesOneRecordWithoutContent(t *testing.T) {
	t.Parallel()
	for _, c := range []struct {
		next          caller
		outcome, code string
		out           int64
	}{
		{says(answer{Text: private}), "ok", "", 33},
		{says(answer{Text: private, Exit: 4}), "refused", "command_failed", 33},
		{says(map[string]any{"other": private}), "failed", "answer_malformed", 25},
		{func(context.Context, string, any, any) error { return wire.Fail(wire.Refused, "not_allowed", private) }, "refused", "not_allowed", 0},
		{func(context.Context, string, any, any) error { return fmt.Errorf("%s", private) }, "failed", "internal_error", 0},
	} {
		var log bytes.Buffer
		var seen []Call
		write := LogCalls(slog.New(slog.NewJSONHandler(&log, nil)))
		o := Observe(c.next, 1, clock, func(x Call) { seen = append(seen, x); write(x) })
		var a answer
		err := o.Call(WithTask(t.Context(), "task.one"), "retrieval.search", map[string]any{"query": private}, &a)
		if (err == nil) != (c.outcome == "ok") || len(seen) != 1 {
			t.Fatal(err, seen)
		}
		if x := seen[0]; x.Outcome != c.outcome || x.Code != c.code || x.BytesOut != c.out || x.BytesIn != 25 || x.Task != "task.one" || x.Method != "retrieval.search" || !strings.HasPrefix(x.Request, "call.") {
			t.Errorf("%+v", x)
		}
		if strings.Contains(log.String(), private) || strings.Count(log.String(), "\n") != 1 {
			t.Error(log.String())
		}
		var s Summary
		if err := s.Read(t.Context(), &log); err != nil || s.Report().Records != 1 || s.Report().Unreadable != 0 {
			t.Error("the report cannot read what LogCalls writes:", err, s.Report())
		}
	}
}

func TestCallsAreBoundedAndAStoppedOneNeverStarts(t *testing.T) {
	t.Parallel()
	synctest.Test(t, func(t *testing.T) {
		var now, most, asked atomic.Int64
		var mu sync.Mutex
		var seen []Call
		o := Observe(caller(func(ctx context.Context, _ string, _, out any) error {
			asked.Add(1)
			if n := now.Add(1); n > most.Load() {
				most.Store(n)
			}
			defer now.Add(-1)
			time.Sleep(time.Second)
			return says(answer{})(ctx, "", nil, out)
		}), 2, clock, func(c Call) { mu.Lock(); defer mu.Unlock(); seen = append(seen, c) })
		var wg sync.WaitGroup
		for range 6 {
			wg.Go(func() {
				if err := o.Call(t.Context(), "m", nil, new(answer)); err != nil {
					t.Error(err)
				}
			})
		}
		synctest.Wait()
		// Both places are taken for three seconds, so this one gives up while it waits.
		late, cancel := context.WithTimeout(t.Context(), 500*time.Millisecond)
		defer cancel()
		if err := o.Call(late, "m", nil, new(answer)); wire.CodeOf(err) != "deadline_exceeded" {
			t.Error(err)
		}
		wg.Wait()
		gone, stop := context.WithCancel(t.Context())
		stop()
		if err := o.Call(gone, "m", nil, new(answer)); wire.CodeOf(err) != "call_cancelled" {
			t.Error(err)
		}
		if most.Load() != 2 || asked.Load() != 6 || len(seen) != 8 {
			t.Error(most.Load(), asked.Load(), len(seen))
		}
		var waits []int64
		ids := map[string]bool{}
		for _, c := range seen {
			ids[c.Request] = true
			if c.Outcome == "ok" {
				waits = append(waits, c.WaitedMS)
				if c.DurationMS != 1000 {
					t.Error("the wait counts as work:", c)
				}
			}
		}
		slices.Sort(waits)
		if !slices.Equal(waits, []int64{0, 0, 1000, 1000, 2000, 2000}) || len(ids) != 8 {
			t.Error(waits, ids)
		}
	})
}

func lines(write func(tasks func(orchestration.Transition), calls func(Call))) string {
	var b bytes.Buffer
	l := slog.New(slog.NewJSONHandler(&b, nil))
	write(orchestration.LogTransitions(l), LogCalls(l))
	return b.String()
}

func trace(t *testing.T, in string, args ...string) (Report, string, int, error) {
	t.Helper()
	var out bytes.Buffer
	code, err := Command.Run(t.Context(), args, wire.IO{In: strings.NewReader(in), Out: &out})
	var r Report
	if err == nil {
		if err := json.Unmarshal(out.Bytes(), &r); err != nil {
			t.Fatal(err)
		}
	}
	return r, out.String(), code, err
}

func TestAReportShowsFailuresAndTimesOfTasksAndCalls(t *testing.T) {
	t.Parallel()
	text := lines(func(tasks func(orchestration.Transition), calls func(Call)) {
		for i := range 100 {
			at := wire.FormatUTC(clock() + int64(i)*1000)
			x := orchestration.Transition{At: at, Task: fmt.Sprintf("task.n%d", i), Trace: "3b1f6c1e-1d0a-4c57-9a70-0f3a5b7c9d11", Attempt: 1, Token: 2, Step: "work", Outcome: "ok", DurationMS: int64(i + 1)}
			if i >= 90 {
				x.Outcome, x.Code = "failed", "step_timeout"
			}
			tasks(x)
			calls(Call{At: at, Request: "call.a1", Method: "cli.run", Outcome: "ok", WaitedMS: 3, DurationMS: 10, BytesIn: 5, BytesOut: int64(i)})
		}
		tasks(orchestration.Transition{At: wire.FormatUTC(clock()), Task: "", Step: "look", Outcome: "refused", Code: "store_locked"})
		tasks(orchestration.Transition{At: wire.FormatUTC(clock()), Task: "task.n1", Step: "effect", Key: private, Outcome: "ok"})
	})
	file := filepath.Join(t.TempDir(), "records")
	if err := os.WriteFile(file, []byte(text), 0o600); err != nil {
		t.Fatal(err)
	}
	r, shown, code, err := trace(t, "", file)
	if strings.Contains(shown, private) {
		t.Error("the report shows the key of an effect")
	}
	if err != nil || code != 0 || r.Records != 202 || r.Unreadable != 0 || r.From != wire.FormatUTC(clock()) || r.To != wire.FormatUTC(clock()+99_000) {
		t.Fatalf("%v %d %+v", err, code, r)
	}
	want := []Step{
		{Kind: "call", Name: "cli.run", Count: 100, OK: 100, P50MS: 10, P95MS: 10, MaxMS: 10, WaitedP95MS: 3, MaxBytesIn: 5, MaxBytesOut: 99},
		{Kind: "task", Name: "effect", Count: 1, OK: 1}, {Kind: "task", Name: "look", Count: 1, Refused: 1},
		{Kind: "task", Name: "work", Count: 100, OK: 90, Failed: 10, P50MS: 50, P95MS: 95, MaxMS: 100},
	}
	if !slices.Equal(r.Steps, want) {
		t.Errorf("%+v", r.Steps)
	}
	if len(r.Failures) != 2 || r.Failures[0].Code != "step_timeout" || r.Failures[0].Count != 10 || !slices.Equal(r.Failures[0].Tasks, []string{"task.n90", "task.n91", "task.n92", "task.n93", "task.n94"}) || r.Failures[0].LastAt != r.To || len(r.Failures[1].Tasks) != 0 {
		t.Errorf("%+v", r.Failures)
	}
	if again, _, _, _ := trace(t, text); fmt.Sprint(again) != fmt.Sprint(r) {
		t.Error("standard input gives another report")
	}
}

func TestARecordThatIsNotOursIsCountedAndNeverShown(t *testing.T) {
	t.Parallel()
	good := strings.TrimSpace(lines(func(tasks func(orchestration.Transition), _ func(Call)) {
		tasks(orchestration.Transition{At: wire.FormatUTC(clock()), Task: "task.a", Trace: "t1", Attempt: 1, Step: "work", Outcome: "failed", Code: "step_timeout", DurationMS: 5})
	}))
	call := strings.TrimSpace(lines(func(_ func(orchestration.Transition), calls func(Call)) {
		calls(Call{At: wire.FormatUTC(clock()), Request: "call.a", Method: "cli.run", Outcome: "ok"})
	}))
	swap := func(s, old, with string) string {
		if !strings.Contains(s, old) {
			t.Fatal("no", old)
		}
		return strings.Replace(s, old, with, 1)
	}
	bad := []string{
		"plain " + private, "{}", "[]", "null", `"task"`, "",
		swap(good, `"step":"work"`, `"step":"`+private+`"`), swap(good, `"task":"task.a"`, `"task":"`+private+`"`), swap(good, `"code":"step_timeout"`, `"code":"`+private+`"`),
		swap(good, `"code":"step_timeout"`, `"code":""`), swap(good, `"outcome":"failed"`, `"outcome":"ok"`), swap(good, `"outcome":"failed"`, `"outcome":"`+private+`"`),
		swap(good, `"duration_ms":5`, `"duration_ms":-5`), swap(good, `"duration_ms":5`, `"duration_ms":1e300`), swap(good, `"duration_ms":5`, `"duration_ms":"5"`),
		swap(good, `"duration_ms":5`, `"duration_ms":5,"input":"`+private+`"`), swap(good, `"trace":"t1"`, `"note":"t1"`), swap(good, `"trace":"t1"`, `"trace":"t1","trace":"t1"`),
		swap(good, `"trace":"t1"`, `"trace":"`+private+`"`), swap(good, `"attempt":1`, `"attempt":-1`), swap(good, `"at":"2026`, `"at":"soon 2026`), swap(good, `"msg":"task"`, `"msg":"call"`), swap(good, `"msg":"task"`, `"msg":"other"`),
		swap(call, `"request":"call.a"`, `"request":""`), swap(call, `"bytes_in":0`, `"bytes_in":-1`), swap(call, `"waited_ms":0`, `"waited_ms":-1`), swap(call, `"cli.run"`, `"../`+private+`"`),
		good + good, swap(good, `"key":""`, `"key":"`+strings.Repeat("k", 100_000)+`"`),
	}
	r, shown, code, err := trace(t, good+"\n"+strings.Join(bad, "\n")+"\n"+call)
	if err != nil || code != 1 || r.Records != 2 || r.Unreadable != len(bad) || !slices.Equal(r.UnreadableLines, []int{2, 3, 4, 5, 6}) {
		t.Errorf("%v %d records %d, unreadable %d of %d, %v", err, code, r.Records, r.Unreadable, len(bad), r.UnreadableLines)
	}
	if strings.Contains(shown, "private") {
		t.Error(shown)
	}
	if r, _, code, err := trace(t, ""); err != nil || code != 0 || r.Records != 0 || r.Steps == nil {
		t.Error("nothing to report:", err, code, r)
	}
	for want, args := range map[string][]string{"invalid_arguments": {"--all"}, "records_not_readable": {filepath.Join(t.TempDir(), private)}} {
		if _, _, _, err := trace(t, "", args...); wire.CodeOf(err) != want || strings.Contains(err.Error(), private) {
			t.Error(err)
		}
	}
	many := lines(func(tasks func(orchestration.Transition), _ func(Call)) {
		for i := range 2001 {
			tasks(orchestration.Transition{At: wire.FormatUTC(clock()), Step: fmt.Sprintf("s%d", i), Outcome: "ok"})
		}
	})
	if _, shown, _, err := trace(t, many); wire.CodeOf(err) != "too_many_kinds_of_records" || shown != "" {
		t.Error(err)
	}
	gone, stop := context.WithCancel(t.Context())
	stop()
	if err := new(Summary).Read(gone, strings.NewReader(good)); wire.CodeOf(err) != "cancelled" {
		t.Error(err)
	}
}
