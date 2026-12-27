package repair

import (
	"bytes"
	"context"
	"encoding/binary"
	"os"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"sync/atomic"
	"syscall"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

const shell = "/bin/sh"

func execute(t *testing.T, l *Local, script string, timeout time.Duration, limit int) Outcome {
	t.Helper()
	return l.Execute(t.Context(), Invocation{Program: shell, Args: []string{"-c", script}, Env: []string{"PATH=/usr/bin:/bin"}, Dir: t.TempDir(), Timeout: timeout, MaxOutput: limit})
}

// gone waits until a process has ended.
func gone(t *testing.T, file string) {
	t.Helper()
	b, err := os.ReadFile(file)
	if err != nil {
		t.Fatal(err)
	}
	pid, err := strconv.Atoi(strings.TrimSpace(string(b)))
	if err != nil {
		t.Fatal(err)
	}
	for range 100 {
		stat, err := os.ReadFile("/proc/" + strconv.Itoa(pid) + "/stat")
		if err != nil || strings.Contains(string(stat), ") Z ") {
			return
		}
		time.Sleep(20 * time.Millisecond)
	}
	_ = syscall.Kill(pid, syscall.SIGKILL)
	t.Error("a child of the process is still alive")
}

// Without a namespace, so the process ID in the file is the one that this test sees.
func plain() *Local {
	l := &Local{}
	l.once.Do(func() {})
	return l
}

func TestTimeoutAndCancellationEndTheWholeGroup(t *testing.T) {
	t.Parallel()
	pid := filepath.Join(t.TempDir(), "pid")
	script := "sleep 60 & echo $! > " + pid + "; wait"
	from := time.Now()
	same(t, "timeout", execute(t, plain(), script, 200*time.Millisecond, 100).Problem, "timeout")
	gone(t, pid)
	ctx, cancel := context.WithCancel(t.Context())
	time.AfterFunc(200*time.Millisecond, cancel)
	r := plain().Execute(ctx, Invocation{Program: shell, Args: []string{"-c", script}, Env: []string{"PATH=/usr/bin:/bin"}, Dir: t.TempDir(), Timeout: time.Minute, MaxOutput: 100})
	same(t, "cancelled", r.Problem, "cancelled")
	gone(t, pid)
	if d := time.Since(from); d > 20*time.Second {
		t.Error("took", d)
	}
}

func TestOneProcessIsBoundedAndSeesOnlyItsEnvironment(t *testing.T) {
	t.Setenv("DSI_CANARY", "1")
	r := execute(t, &Local{}, "echo ${DSI_CANARY:-none}; exit 3", time.Minute, 100)
	same(t, "exit", []any{r.Problem, r.ExitCode, string(r.Stdout)}, []any{"", 3, "none\n"})
	from := time.Now()
	r = execute(t, &Local{}, "while :; do echo xxxxxxxxxxxxxxxx; done", time.Minute, 1000)
	if r.Problem != "could_not_run" || time.Since(from) > 30*time.Second || len(r.Stdout) > 1000 {
		t.Error("too much output is no result", r.Problem, len(r.Stdout))
	}
	same(t, "signal", execute(t, plain(), "kill -9 $$", time.Minute, 100).Problem, "killed")
	r = (&Local{}).Execute(t.Context(), Invocation{Program: "/nonexistent/node", Dir: t.TempDir(), Timeout: time.Minute, MaxOutput: 10})
	if r.Problem == "" && r.ExitCode == 0 {
		t.Error("a missing program passed")
	}
}

func TestTheRuntimeMustHaveAnAbsolutePath(t *testing.T) {
	t.Parallel()
	for _, p := range []string{"node", "./node", "", "/nonexistent/node", shell} {
		if n, err := NewNode(t.Context(), p, &Local{}); err == nil {
			t.Error("accepted", p, n)
		}
	}
	dir := t.TempDir()
	if err := os.WriteFile(filepath.Join(dir, "node"), nil, 0o600); err != nil {
		t.Fatal(err)
	}
	_, err := lookPath("node", ".:"+dir+":relative")
	wantCode(t, err, "runtime_not_found")
}

func frame(body ...byte) []byte {
	return append(binary.BigEndian.AppendUint32([]byte{0xff, 0x0f}, uint32(len(body))), body...)
}

// member is the start of { type: name } as the runner writes it.
func summaryFrame() []byte {
	b := []byte{0xff, 0x0f, 'o', '"', 4}
	b = append(b, "type"...)
	b = append(b, '"', 12)
	b = append(b, "test:summary"...)
	return frame(append(b, '{', 1)...)
}

func TestADamagedReportIsNeverAResult(t *testing.T) {
	t.Parallel()
	whole := summaryFrame()
	if r := parseEvents(whole); !r.summary || r.damaged {
		t.Fatal("the test frame is wrong", r)
	}
	if r := parseEvents(append([]byte("noise \xff\x0e\xff"), whole...)); !r.summary || r.damaged {
		t.Error("noise of a test hid the summary", r)
	}
	for i := range whole {
		cut := parseEvents(whole[:i])
		if cut.summary {
			t.Error("a cut frame gave a summary", i)
		}
		bad := bytes.Clone(whole)
		bad[i] ^= 0x55
		if r := parseEvents(bad); r.summary && i >= 6+8 && !r.damaged {
			t.Error("a changed byte in the name was not seen", i)
		}
	}
	huge := frame(0xff, 0x0f, '"', 0xff, 0xff, 0xff, 0xff, 0x0f)
	deep := frame(append([]byte{0xff, 0x0f}, bytes.Repeat([]byte{'A', 1}, 100000)...)...)
	for _, b := range [][]byte{huge, deep, frame(0xff, 0x0f, '^', 9), frame(0xff, 0x0f), {0xff, 0x0f, 0xff, 0xff, 0xff, 0xff, 1}} {
		if r := parseEvents(b); !r.damaged || r.summary {
			t.Error("not refused", len(b), r)
		}
	}
	r := judge(Outcome{Stdout: append(huge, whole...)}, "/x", "test/a.test.mjs", nil)
	same(t, "state", []string{string(r.State), deref(r.Reason)}, []string{"broken", "report_not_readable"})
}

func FuzzEvents(f *testing.F) {
	f.Add(summaryFrame())
	f.Add([]byte{0xff, 0x0f, 0, 0, 0, 4, 0xff, 0x0f, 'o', '{'})
	f.Fuzz(func(_ *testing.T, b []byte) { parseEvents(b) })
}

func TestQuestionsInOrderAreBoundedAndEnd(t *testing.T) {
	t.Parallel()
	var now, most, asked atomic.Int64
	var got []int
	inOrder(t.Context(), 100, 3, func(ctx context.Context, i int) int {
		asked.Add(1)
		if n := now.Add(1); n > most.Load() {
			most.Store(n)
		}
		defer now.Add(-1)
		select {
		case <-time.After(time.Duration(i%3) * time.Millisecond):
		case <-ctx.Done():
		}
		return i
	}, func(i, a int) bool {
		got = append(got, a)
		return i < 9
	})
	same(t, "answers", got, []int{0, 1, 2, 3, 4, 5, 6, 7, 8, 9})
	if now.Load() != 0 || most.Load() > 3 || asked.Load() > 12 {
		t.Error("open, most, asked:", now.Load(), most.Load(), asked.Load())
	}
}

func TestNoGoroutineAndNoReplicaStays(t *testing.T) {
	n := node(t)
	t.Setenv("TMPDIR", t.TempDir())
	before := runtime.NumGoroutine()
	f := seeded(t, n, nil, nil)
	mustRepair(t, f.Options)
	left, err := filepath.Glob(filepath.Join(os.TempDir(), "dsi-replica-*"))
	if err != nil || len(left) > 0 {
		t.Error("left behind:", left, err)
	}
	for range 100 {
		if runtime.NumGoroutine() <= before+2 { // the database of the open store
			return
		}
		time.Sleep(10 * time.Millisecond)
	}
	t.Error("goroutines before and after:", before, runtime.NumGoroutine())
}

func TestTheHistoryTakesOneLineFromEachWriter(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	done := make(chan error)
	for i := range 20 {
		go func() {
			_, err := Remember(dir, Record{Signature: Signature{File: "test/a.test.mjs", Test: strings.Repeat("x", 5000+i)}, Outcome: "stopped", Files: []string{}})
			done <- err
		}()
	}
	for range 20 {
		if err := <-done; err != nil {
			t.Error(err)
		}
	}
	rows, damaged, err := Recall(dir)
	same(t, "rows", []any{len(rows), damaged, err}, []any{20, 0, nil})
	_, err = Remember(dir, Record{Outcome: "proved"})
	wantCode(t, err, "bad_outcome")
	if wire.ExitCode(err) != 2 {
		t.Error(err)
	}
}
