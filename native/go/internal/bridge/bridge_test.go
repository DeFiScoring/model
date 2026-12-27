package bridge

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// The test program plays the service when DSI_FAKE_SERVICE is set. It proves the adapter, not the real authority.
func TestMain(m *testing.M) {
	mode := os.Getenv("DSI_FAKE_SERVICE")
	if mode == "" {
		os.Exit(m.Run())
	}
	lease := func(id string, token int, end string) any {
		return map[string]any{"worktree_id": id, "fencing_token": token, "expires_at": end}
	}
	grant := func(digest, end string) any {
		return map[string]any{"id": "g", "action_digest": digest, "expires_at": end}
	}
	const later, now = "2026-01-01T00:00:10Z", "2026-01-01T00:00:05Z"
	outputs := map[string]any{
		"empty": map[string]any{}, "null": nil, "running": map[string]any{"halted": false},
		"unknown-member": map[string]any{"text": "a", "more": 1}, "env": text{strings.Join(os.Environ(), " ")},
		"lease": lease("w", 7, later), "other-lease": lease("x", 7, later), "old-lease": lease("w", 7, now), "new-token": lease("w", 8, later),
		"other-grant": grant(strings.Repeat("0", 64), later),
	}
	faults := map[string]error{"refuse": wire.Fail(wire.Refused, "actor_revoked"), "untyped": errors.New("raw text")}
	answer := func(_ context.Context, input any) (any, error) {
		if err := faults[mode]; err != nil {
			return nil, err
		}
		if out, ok := outputs[mode]; ok {
			return out, nil
		}
		switch mode {
		case "grant", "old-grant":
			return grant(wire.MustDigest(input), map[string]string{"grant": later, "old-grant": now}[mode]), nil
		case "many":
			return text{strings.Repeat("x", MaxLine)}, nil
		}
		return input, nil
	}
	// edit changes a correct answer on its way out.
	edit := func(old, new string) {
		var b bytes.Buffer
		if err := Serve(context.Background(), os.Stdin, &b, handlers(answer)); err != nil {
			os.Exit(8)
		}
		fmt.Print(strings.Replace(b.String(), old, new, 1))
	}
	switch mode {
	case "other-id":
		edit(`"request.one"`, `"request.two"`)
	case "other-input":
		edit(`"input_digest":"`+wire.MustDigest(text{"é"}), `"input_digest":"`+strings.Repeat("0", 64))
	case "other-schema":
		edit("response.v1", "response.v2")
	case "changed-output":
		edit("é", "e")
	case "name-twice":
		edit(`{"error":null`, `{"error":null,"error":null`)
	case "no-line-break":
		edit("\n", "")
	case "text-after":
		edit("\n", "\n ")
	case "twice":
		edit("", "")
		fmt.Println("{}")
	case "silent":
	case "large":
		fmt.Print(strings.Repeat("x", MaxLine+10))
	case "hang":
		child := exec.Command("sleep", "30")
		child.Stdout = os.Stdout
		_ = child.Start()
		time.Sleep(30 * time.Second)
	default:
		if err := Serve(context.Background(), os.Stdin, os.Stdout, handlers(answer)); err != nil {
			os.Exit(8)
		}
		switch mode {
		case "crash":
			os.Exit(3)
		case "leaves-a-child":
			child := exec.Command("sleep", "30")
			_ = child.Start()
			fmt.Fprintln(os.Stderr)
			_ = os.WriteFile(os.Getenv("PID_FILE"), []byte(strconv.Itoa(child.Process.Pid)), 0o600)
		}
	}
	os.Exit(0)
}

func handlers(h Handler) map[string]Handler {
	return map[string]Handler{"m": h, "authority.authorize": h, "authority.status": h, "authority.settle": h, "authority.verify": h, "lease.acquire": h, "lease.renew": h, "lease.accept": h, "lease.release": h}
}

type text struct {
	Text string `json:"text"`
}

func service(t *testing.T, mode string) Process {
	t.Helper()
	exe, err := os.Executable()
	if err != nil {
		t.Fatal(err)
	}
	return Process{Program: exe, Env: []string{"DSI_FAKE_SERVICE=" + mode, "GORACE=atexit_sleep_ms=0"}, Revision: strings.Repeat("a", 40), Timeout: 20 * time.Second}
}

func TestOnlyAnExactAnswerCounts(t *testing.T) {
	t.Setenv("SECRET_OF_THE_CALLER", "1")
	for mode, want := range map[string]string{
		"echo": "", "refuse": "actor_revoked", "untyped": "unexpected", "many": "message_too_large", "null": "", "empty": "",
		"other-id": "answer_for_another_request", "other-input": "answer_for_another_request", "other-schema": "invalid_process_response",
		"changed-output": "invalid_process_response", "name-twice": "duplicate_name", "no-line-break": "message_truncated", "text-after": "answer_repeated",
		"unknown-member": "answer_malformed", "twice": "answer_repeated", "crash": "peer_failed", "silent": "peer_gave_no_answer", "large": "message_too_large",
	} {
		var out text
		err := service(t, mode).Call(context.Background(), "m", text{"é"}, &out)
		if want == "" {
			if err != nil || mode == "echo" && out.Text != "é" {
				t.Errorf("%s: %v %+v", mode, err, out)
			}
		} else if err == nil || wire.CodeOf(err) != want {
			t.Errorf("%s: %v, want %s", mode, err, want)
		}
	}
	var out text
	if err := service(t, "env").Call(context.Background(), "m", text{}, &out); err != nil || strings.Contains(out.Text, "SECRET_OF_THE_CALLER") {
		t.Errorf("the environment reached the service: %q %v", out.Text, err)
	}
}

func TestATimeoutEndsTheWholeGroup(t *testing.T) {
	p := service(t, "hang")
	p.Timeout = 300 * time.Millisecond
	start := time.Now()
	if err := p.Call(context.Background(), "m", text{}, &text{}); wire.CodeOf(err) != "deadline_exceeded" {
		t.Error(err)
	}
	if d := time.Since(start); d > 5*time.Second {
		t.Errorf("took %v", d)
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if err := p.Call(ctx, "m", text{}, &text{}); wire.CodeOf(err) != "peer_not_asked" {
		t.Error(err)
	}
	p.Program = "/does/not/exist"
	if err := p.Call(context.Background(), "m", text{}, &text{}); wire.CodeOf(err) != "peer_not_started" {
		t.Error(err)
	}
	p.Program = "relative"
	if err := p.Call(context.Background(), "m", text{}, &text{}); wire.CodeOf(err) != "program_path_not_absolute" {
		t.Error(err)
	}
}

func TestACallCanBeCancelledAndLeavesNothingBehind(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	time.AfterFunc(100*time.Millisecond, cancel)
	if err := service(t, "hang").Call(ctx, "m", text{}, &text{}); wire.CodeOf(err) != "call_cancelled" {
		t.Error(err)
	}
	p := service(t, "leaves-a-child")
	file := filepath.Join(t.TempDir(), "pid")
	p.Env = append(p.Env, "PID_FILE="+file, "PATH="+os.Getenv("PATH"))
	if err := p.Call(context.Background(), "m", text{}, &text{}); err != nil {
		t.Fatal(err)
	}
	b, err := os.ReadFile(file)
	if err != nil {
		t.Fatal(err)
	}
	pid, err := strconv.Atoi(string(b))
	if err != nil {
		t.Fatal(err)
	}
	for end := time.Now().Add(5 * time.Second); syscall.Kill(pid, 0) == nil && !isZombie(pid); time.Sleep(time.Millisecond) {
		if time.Now().After(end) {
			t.Fatal("the child still runs")
		}
	}
}

func TestServeStopsAtTheFirstBadMessage(t *testing.T) {
	line := func(id, command string, ms int) string {
		b, err := encodeLine(request, map[string]any{"schema": "dsi.process-request.v1", "id": id, "command": command, "revision": nil, "input": "a", "input_digest": wire.MustDigest("a"), "deadline_ms": ms})
		if err != nil {
			t.Fatal(err)
		}
		return string(b)
	}
	h := map[string]Handler{
		"echo": func(_ context.Context, v any) (any, error) { return v, nil },
		"wait": func(ctx context.Context, _ any) (any, error) {
			<-ctx.Done()
			return nil, wire.Fail(wire.Unavailable, "deadline_exceeded")
		},
	}
	for in, want := range map[string][]string{
		line("a", "echo", 9) + line("b", "none", 9) + line("c", "wait", 1): {"", "\"output\":\"a\"", "unknown_command", "deadline_exceeded"},
		line("a", "echo", 9) + line("a", "echo", 9):                        {"request_repeated", "\"output\":\"a\""},
		line("a", "echo", 9) + "{}\n" + line("b", "echo", 9):               {"invalid_process_request", "\"output\":\"a\""},
		line("a", "echo", 9) + "{":                                         {"message_truncated", "\"output\":\"a\""},
	} {
		var out bytes.Buffer
		err := Serve(context.Background(), strings.NewReader(in), &out, h)
		got := strings.Split(strings.TrimSuffix(out.String(), "\n"), "\n")
		if (err == nil) != (want[0] == "") || err != nil && wire.CodeOf(err) != want[0] || len(got) != len(want)-1 {
			t.Fatalf("%v: %v", want, err)
		}
		for i, w := range want[1:] {
			if !strings.Contains(got[i], w) {
				t.Errorf("%s has no %s", got[i], w)
			}
		}
	}
}

func TestAGrantNamesTheActionAndEnds(t *testing.T) {
	now := func() int64 { ms, _ := wire.UTCMillis("2026-01-01T00:00:05Z"); return ms }
	a := Action{Operation: "task_lease", Actor: "a", Subject: "t", Key: "k", Attempt: 1}
	for mode, want := range map[string]string{"grant": "", "other-grant": "grant_for_something_else", "old-grant": "grant_expired", "refuse": "actor_revoked", "crash": "peer_failed"} {
		g, err := Remote{service(t, mode), now}.Authorize(context.Background(), a)
		if want == "" && (err != nil || g.ID != "g") || want != "" && (wire.CodeOf(err) != want || g != (Grant{})) {
			t.Errorf("%s: %+v %v", mode, g, err)
		}
	}
}

func TestWithoutAnAuthorityNothingIsAllowed(t *testing.T) {
	var a Authority = None{}
	ctx := context.Background()
	_, err1 := a.Authorize(ctx, Action{})
	_, err2 := a.Verify(ctx, Question{})
	halted, _ := a.Halted(ctx)
	if !errors.Is(err1, ErrNoAuthority) || !errors.Is(err2, ErrNoAuthority) || !errors.Is(a.Settle(ctx, "", true), ErrNoAuthority) || !halted {
		t.Error("something was allowed")
	}
	if halted, err := (Remote{service(t, "crash"), nil}).Halted(ctx); !halted || err == nil {
		t.Error("an authority that does not answer counts as stopped")
	}
	for mode, want := range map[string]bool{"running": false, "empty": true, "null": true, "refuse": true} {
		if halted, _ := (Remote{service(t, mode), nil}).Halted(ctx); halted != want {
			t.Errorf("%s: halted %v", mode, halted)
		}
	}
	if !IsRefusal(ErrNoAuthority) || IsRefusal(errors.New("x")) || IsRefusal(bad("deadline_exceeded")) {
		t.Error("refusals")
	}
}

func TestALeaseNamesTheWorktreeAndKeepsItsToken(t *testing.T) {
	now := func() int64 { ms, _ := wire.UTCMillis("2026-01-01T00:00:05Z"); return ms }
	ctx, held := context.Background(), WriteLease{"w", 7, "2026-01-01T00:00:10Z"}
	for mode, want := range map[string]string{"lease": "", "other-lease": "lease_for_something_else", "old-lease": "lease_expired", "new-token": "lease_for_something_else", "refuse": "actor_revoked", "crash": "peer_failed"} {
		r := Remote{service(t, mode), now}
		if got, err := r.Renew(ctx, held, 1000); wire.CodeOf(err) != want && want != "" || want == "" && (err != nil || got != held) {
			t.Errorf("renew, %s: %+v %v", mode, got, err)
		}
		if mode == "new-token" { // a fresh lease may have any token, and accept refuses only an older one
			continue
		}
		if got, err := r.Acquire(ctx, LeaseRequest{"w", strings.Repeat("a", 40), 1000}); wire.CodeOf(err) != want && want != "" || want == "" && (err != nil || got != held) {
			t.Errorf("acquire, %s: %+v %v", mode, got, err)
		}
		if err := r.Accept(ctx, held); want == "" && err != nil || want != "" && wire.CodeOf(err) != want {
			t.Errorf("accept, %s: %v", mode, err)
		}
	}
	var none Leases = None{}
	_, err1 := none.Acquire(ctx, LeaseRequest{})
	_, err2 := none.Renew(ctx, held, 1)
	for _, err := range []error{err1, err2, none.Accept(ctx, held), none.Release(ctx, held)} {
		if !errors.Is(err, ErrNoAuthority) {
			t.Error("a lease without an authority")
		}
	}
}
