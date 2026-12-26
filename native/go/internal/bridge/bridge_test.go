package bridge

import (
	"bufio"
	"context"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"strings"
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
	line, _ := bufio.NewReader(os.Stdin).ReadBytes('\n')
	v, err := wire.Parse(line)
	if err != nil {
		os.Exit(9)
	}
	in := v.(map[string]any)
	reply := func(changes map[string]any) {
		out := map[string]any{"schema": AnswerSchema, "id": in["id"], "input_digest": in["input_digest"], "result": in["input"]}
		for k, x := range changes {
			if out[k] = x; x == nil {
				delete(out, k)
			}
		}
		b, _ := wire.Canonical(out)
		fmt.Println(string(b))
	}
	switch mode {
	case "echo":
		reply(nil)
	case "env":
		reply(map[string]any{"result": map[string]any{"text": strings.Join(os.Environ(), " ")}})
	case "refuse":
		reply(map[string]any{"result": nil, "error": map[string]any{"kind": "refused", "code": "actor_revoked"}})
	case "leak":
		reply(map[string]any{"result": nil, "error": map[string]any{"kind": "refused", "code": "Raw Text!"}})
	case "ok-error":
		reply(map[string]any{"result": nil, "error": map[string]any{"kind": "ok", "code": "fine"}})
	case "both":
		reply(map[string]any{"error": map[string]any{"kind": "refused", "code": "x"}})
	case "other-id":
		reply(map[string]any{"id": "x"})
	case "other-input":
		reply(map[string]any{"input_digest": strings.Repeat("0", 64)})
	case "other-schema":
		reply(map[string]any{"schema": "dsi.process-answer.v9"})
	case "unknown-member":
		reply(map[string]any{"result": map[string]any{"text": "a", "more": 1}})
	case "twice":
		reply(nil)
		reply(nil)
	case "crash":
		reply(nil)
		os.Exit(3)
	case "silent":
	case "large":
		fmt.Println(strings.Repeat("x", 1<<20))
	case "hang":
		child := exec.Command("sleep", "30")
		child.Stdout = os.Stdout
		_ = child.Start()
		time.Sleep(30 * time.Second)
	case "lease", "other-lease", "old-lease", "new-token":
		l := map[string]any{"worktree_id": "w", "fencing_token": 7, "expires_at": "2026-01-01T00:00:10Z"}
		switch mode {
		case "other-lease":
			l["worktree_id"] = "x"
		case "old-lease":
			l["expires_at"] = "2026-01-01T00:00:05Z"
		case "new-token":
			l["fencing_token"] = 8
		}
		reply(map[string]any{"result": l})
	case "grant", "other-grant", "old-grant":
		d := in["input_digest"]
		if mode == "other-grant" {
			d = strings.Repeat("0", 64)
		}
		end := "2026-01-01T00:00:10Z"
		if mode == "old-grant" {
			end = "2026-01-01T00:00:00Z"
		}
		reply(map[string]any{"result": map[string]any{"id": "g", "action_digest": d, "expires_at": end}})
	}
	os.Exit(0)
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
	return Process{Program: exe, Env: []string{"DSI_FAKE_SERVICE=" + mode, "GORACE=atexit_sleep_ms=0"}, Revision: "r", Timeout: 20 * time.Second, MaxBytes: 1 << 16, NewID: func() string { return "call-1" }}
}

func TestOnlyAnExactAnswerCounts(t *testing.T) {
	t.Setenv("SECRET_OF_THE_CALLER", "1")
	for mode, want := range map[string]string{
		"echo": "", "refuse": "actor_revoked", "leak": "service_answer_malformed", "ok-error": "service_answer_malformed", "both": "service_answer_malformed",
		"other-id": "service_answer_for_something_else", "other-input": "service_answer_for_something_else", "other-schema": "service_answer_malformed",
		"unknown-member": "service_answer_malformed", "twice": "service_answer_malformed", "crash": "service_crashed", "silent": "service_answer_malformed", "large": "service_answer_too_large",
	} {
		var out text
		err := service(t, mode).Call(context.Background(), "m", text{"é"}, &out)
		if want == "" {
			if err != nil || out.Text != "é" {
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
	if err := p.Call(context.Background(), "m", text{}, &text{}); wire.CodeOf(err) != "service_timeout" {
		t.Error(err)
	}
	if d := time.Since(start); d > 5*time.Second {
		t.Errorf("took %v", d)
	}
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if err := p.Call(ctx, "m", text{}, &text{}); wire.CodeOf(err) != "service_not_asked" {
		t.Error(err)
	}
	p.Program = "/does/not/exist"
	if err := p.Call(context.Background(), "m", text{}, &text{}); wire.CodeOf(err) != "service_missing" {
		t.Error(err)
	}
	p.Program = "relative"
	if err := p.Call(context.Background(), "m", text{}, &text{}); wire.CodeOf(err) != "bridge_not_configured" {
		t.Error(err)
	}
}

func TestAGrantNamesTheActionAndEnds(t *testing.T) {
	now := func() int64 { ms, _ := wire.UTCMillis("2026-01-01T00:00:05Z"); return ms }
	a := Action{Operation: "task_lease", Actor: "a", Subject: "t", Key: "k", Attempt: 1}
	for mode, want := range map[string]string{"grant": "", "other-grant": "grant_for_something_else", "old-grant": "grant_expired", "refuse": "actor_revoked", "crash": "service_crashed"} {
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
	if !IsRefusal(ErrNoAuthority) || IsRefusal(errors.New("x")) || IsRefusal(bad("service_timeout")) {
		t.Error("refusals")
	}
}

func TestALeaseNamesTheWorktreeAndKeepsItsToken(t *testing.T) {
	now := func() int64 { ms, _ := wire.UTCMillis("2026-01-01T00:00:05Z"); return ms }
	ctx, held := context.Background(), WriteLease{"w", 7, "2026-01-01T00:00:10Z"}
	for mode, want := range map[string]string{"lease": "", "other-lease": "lease_for_something_else", "old-lease": "lease_expired", "new-token": "lease_for_something_else", "refuse": "actor_revoked", "crash": "service_crashed"} {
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
