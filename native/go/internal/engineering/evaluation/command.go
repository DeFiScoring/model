package evaluation

import (
	"context"
	"regexp"
	"runtime"
	"slices"
	"strconv"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/engineering"
	"github.com/DeFiScoring/model/native/go/internal/repair"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// NewCommand returns the engineer command with its evaluation. Only a program for exercises may use it, because it holds the stand-in
// authority. The evaluation changes nothing outside of its own temporary directories.
func NewCommand(caller bridge.Caller) wire.Command {
	c := engineering.NewCommand(caller)
	rest := c.Run
	c.Summary = strings.Replace(c.Summary, "From an issue to a checked request:", "From an issue to a checked draft, in a simulation:", 1) + " | evaluate [--authority mock|test] [--only TEXT] [--part I/N] [--workers N]"
	c.Run = func(ctx context.Context, args []string, out wire.IO) (int, error) {
		if len(args) > 0 && args[0] == "evaluate" {
			return evaluate(ctx, args[1:], out)
		}
		if len(args) == 0 || !slices.Contains([]string{"families", "template", "check", "prepare"}, args[0]) {
			return 0, wire.Fail(wire.Usage, "expected_families_template_check_prepare_or_evaluate")
		}
		return rest(ctx, args, out)
	}
	return c
}

var partRE = regexp.MustCompile(`^([1-9]\d?)/([1-9]\d?)$`)

func evaluate(ctx context.Context, args []string, out wire.IO) (int, error) {
	o, err := engineering.Flags(args, "authority", "only", "part", "workers")
	if err != nil {
		return 0, err
	}
	if a, given := o["authority"]; given && a != "mock" && a != "test" {
		return 0, wire.Fail(wire.Usage, "expected_mock_or_test")
	}
	part, of, workers := 1, 1, min(4, runtime.GOMAXPROCS(0))
	if text, given := o["part"]; given {
		m := partRE.FindStringSubmatch(text)
		if m == nil {
			return 0, wire.Fail(wire.Usage, "invalid_part", "for example 1/4")
		}
		part, _ = strconv.Atoi(m[1])
		if of, _ = strconv.Atoi(m[2]); part > of {
			return 0, wire.Fail(wire.Usage, "invalid_part", "for example 1/4")
		}
	}
	if text, given := o["workers"]; given {
		if workers, err = strconv.Atoi(text); err != nil || workers < 1 || workers > 64 {
			return 0, wire.Fail(wire.Usage, "invalid_workers", "1 to 64")
		}
	}
	var chosen []Scenario
	n := 0
	for _, s := range Scenarios() {
		if strings.Contains(s.ID, o["only"]) {
			if n%of == part-1 {
				chosen = append(chosen, s)
			}
			n++
		}
	}
	if len(chosen) == 0 {
		return 0, wire.Fail(wire.Usage, "no_such_scenario")
	}
	h, err := NewHost(ctx, out.Env, workers)
	if err != nil {
		return 0, err
	}
	r, _, err := Evaluate(ctx, chosen, Options{Host: h, Strict: o["authority"] == "test", Workers: workers})
	if err != nil {
		return 0, err
	}
	code := 0
	if !r.Good() {
		code = wire.Exit[wire.Failed]
	}
	return engineering.Print(out, r, code)
}

// NewHost uses the Node of PATH. limit bounds its processes for the whole evaluation.
func NewHost(ctx context.Context, env wire.Env, limit int) (Host, error) {
	program, err := engineering.FindNode(env)
	if err != nil {
		return Host{}, err
	}
	local := &repair.Local{}
	rt, err := engineering.NewRuntime(ctx, program, local, limit)
	return Host{rt, program, local}, err
}
