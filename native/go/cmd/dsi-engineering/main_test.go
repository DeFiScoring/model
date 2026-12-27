package main

import (
	"bytes"
	"context"
	"errors"
	"os/exec"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

func TestRunReportsCodesAndNeverRawText(t *testing.T) {
	saved := commands
	defer func() { commands = saved }()
	fail := func(err error) func(context.Context, []string, wire.IO) (int, error) {
		return func(context.Context, []string, wire.IO) (int, error) { return 0, err }
	}
	commands = []wire.Command{{Name: "good", Summary: "s", Run: fail(nil)}, {Name: "typed", Run: fail(wire.Fail(wire.Drift, "stale", "d"))}, {Name: "raw", Run: fail(errors.New("input text"))}}
	for _, c := range []struct {
		args []string
		code int
		err  string
	}{{[]string{"good"}, 0, ""}, {[]string{"typed"}, 4, "drift: stale: d\n"}, {[]string{"raw"}, 70, "internal: internal_error\n"}, {[]string{"nope"}, 2, "usage: unknown_command\n"}, {nil, 0, ""}} {
		var out, errs bytes.Buffer
		if code := run(context.Background(), c.args, wire.IO{Out: &out, Err: &errs}); code != c.code || errs.String() != c.err {
			t.Errorf("%v: %d %q", c.args, code, errs.String())
		}
		if c.args == nil && !strings.Contains(out.String(), "good") {
			t.Error("help lists the commands")
		}
	}
}

func TestServeRunsACommandForTheCLI(t *testing.T) {
	saved := commands
	defer func() { commands = saved }()
	commands = []wire.Command{{Name: "say", Run: func(_ context.Context, args []string, io wire.IO) (int, error) {
		_, _ = io.Out.Write([]byte(strings.Join(args, "|")))
		return 5, nil
	}}}
	ask := func(input any) string {
		in, err := wire.Canonical(map[string]any{"schema": "dsi.process-request.v1", "id": "r", "command": "cli.run", "revision": nil, "input": input, "input_digest": wire.MustDigest(input), "deadline_ms": 1000})
		if err != nil {
			t.Fatal(err)
		}
		var out, errs bytes.Buffer
		if code := run(context.Background(), []string{"serve"}, wire.IO{In: strings.NewReader(string(in) + "\n"), Out: &out, Err: &errs}); code != 0 {
			t.Fatalf("%d %s", code, errs.String())
		}
		return out.String()
	}
	call := func(command string, argv ...any) map[string]any {
		return map[string]any{"schema": "dsi.cli-call.v1", "command": command, "argv": argv}
	}
	if got := ask(call("say", "a", "b c")); !strings.Contains(got, `"output":{"exit":5,"schema":"dsi.cli-result.v1","stderr":"","stdout":"a|b c"}`) {
		t.Error(got)
	}
	if got := ask(call("none")); !strings.Contains(got, `"exit":2,"schema":"dsi.cli-result.v1","stderr":"usage: unknown_command\n"`) {
		t.Error(got)
	}
	extra := call("say")
	extra["cwd"] = "/"
	for _, bad := range []any{nil, call("serve"), extra, map[string]any{"schema": "dsi.cli-call.v1", "command": "say"}, call("say", 1)} {
		if got := ask(bad); !strings.Contains(got, "invalid_cli_call") {
			t.Errorf("%v: %s", bad, got)
		}
	}
	var out, errs bytes.Buffer
	if code := run(context.Background(), []string{"serve"}, wire.IO{In: strings.NewReader("{}\n"), Out: &out, Err: &errs}); code != 2 || out.Len() > 0 {
		t.Errorf("a malformed request: %d %s", code, out.String())
	}
}

// A stand-in for the authority grants what a test wants. The real program must never hold one.
func TestTheProgramHoldsNoStandInAuthority(t *testing.T) {
	out, err := exec.Command("go", "list", "-deps", ".").Output()
	if err != nil || !strings.Contains(string(out), "/internal/bridge\n") {
		t.Fatal(err)
	}
	for line := range strings.Lines(string(out)) {
		if strings.Contains(line, "authoritytest") {
			t.Errorf("linked: %s", line)
		}
	}
}
