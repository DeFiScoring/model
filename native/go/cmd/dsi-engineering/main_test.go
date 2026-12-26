package main

import (
	"bytes"
	"context"
	"errors"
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
	}{{[]string{"good"}, 0, ""}, {[]string{"typed"}, 4, "stale: d\n"}, {[]string{"raw"}, 70, "internal_error\n"}, {[]string{"nope"}, 2, "unknown_command\n"}, {nil, 0, ""}} {
		var out, errs bytes.Buffer
		if code := run(context.Background(), c.args, wire.IO{Out: &out, Err: &errs}); code != c.code || errs.String() != c.err {
			t.Errorf("%v: %d %q", c.args, code, errs.String())
		}
		if c.args == nil && !strings.Contains(out.String(), "good") {
			t.Error("help lists the commands")
		}
	}
}
