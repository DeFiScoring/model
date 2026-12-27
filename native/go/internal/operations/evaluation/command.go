package evaluation

import (
	"context"
	"encoding/json/v2"
	"flag"
	"io"
	"os"
	"regexp"
	"runtime"
	"strconv"

	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Command is `operations`: the state machine, the evaluation and the analysis of a recorded CI verdict. It reaches no real service.
var Command = wire.Command{
	Name: "operations", Summary: "Simulated engineering lifecycle: operations <states|evaluate|ci>. It reaches no real service", Run: run,
}

func run(ctx context.Context, args []string, o wire.IO) (int, error) {
	what := ""
	if len(args) > 0 {
		what, args = args[0], args[1:]
	}
	f := flag.NewFlagSet("operations", flag.ContinueOnError)
	f.SetOutput(io.Discard)
	var good bool
	var out any
	var err error
	switch what {
	case "states":
		good, out, err = showStates(f, args)
	case "evaluate":
		good, out, err = evaluate(ctx, f, args)
	case "ci":
		good, out, err = readCI(f, args)
	default:
		err = wire.Fail(wire.Usage, "expected_states_evaluate_or_ci")
	}
	if err != nil {
		return 0, err
	}
	text, err := wire.Pretty(out)
	if err != nil {
		return 0, err
	}
	if _, err := o.Out.Write(text); err != nil {
		return 0, wire.Fail(wire.Unavailable, "output_failed")
	}
	if !good {
		return wire.Exit[wire.Failed], nil
	}
	return 0, nil
}

func parse(f *flag.FlagSet, args []string) error {
	if f.Parse(args) != nil || f.NArg() > 0 {
		return wire.Fail(wire.Usage, "invalid_arguments")
	}
	return nil
}

func showStates(f *flag.FlagSet, args []string) (bool, any, error) {
	if err := parse(f, args); err != nil {
		return false, nil, err
	}
	states := map[string]string{}
	for _, s := range operations.StateNames() {
		states[s] = string(operations.ModeOf(s))
	}
	return true, map[string]any{"states": states, "transitions": operations.Transitions(), "preconditions": operations.Preconditions()}, nil
}

func readJSON(file string) (any, error) {
	b, err := os.ReadFile(file)
	if err != nil {
		return nil, wire.Fail(wire.Usage, "unreadable_json")
	}
	v, err := wire.Parse(b)
	if err != nil {
		return nil, wire.Fail(wire.Usage, "unreadable_json")
	}
	return v, nil
}

type compared struct {
	Report
	Compared *Compared `json:"compared,omitzero"`
}

func evaluate(ctx context.Context, f *flag.FlagSet, args []string) (bool, any, error) {
	previous := f.String("previous", "", "")
	authority := f.String("authority", "mock", "")
	p := Plan{Workers: runtime.GOMAXPROCS(0)}
	limits := []struct {
		name       string
		into       *int
		start, max int
	}{{"variants", &p.Variants, 2, 100}, {"random", &p.Random, 100, 100_000}, {"first", &p.First, 0, 999_999}, {"baseline", &p.Baseline, 20, 1000}, {"workers", &p.Workers, p.Workers, 256}}
	given := make([]*string, len(limits))
	for i, l := range limits {
		given[i] = f.String(l.name, strconv.Itoa(l.start), "")
	}
	if err := parse(f, args); err != nil {
		return false, nil, err
	}
	for i, l := range limits {
		n, err := strconv.ParseUint(*given[i], 10, 31)
		if err != nil || int(n) > l.max {
			return false, nil, wire.Fail(wire.Usage, "invalid_"+l.name)
		}
		*l.into = int(n)
	}
	if *authority != "mock" && *authority != "test" {
		return false, nil, wire.Fail(wire.Usage, "expected_mock_or_test")
	}
	p.Strict = *authority == "test"
	var before any
	if *previous != "" {
		var err error
		if before, err = readJSON(*previous); err != nil {
			return false, nil, err
		}
	}
	r, err := Evaluate(ctx, p)
	if err != nil {
		return false, nil, err
	}
	out := compared{Report: r}
	good := r.Workflows > 0 && len(r.Wrong) == 0 && r.Unauthorized+r.Duplicates+r.Orphans+r.WithoutGrounds == 0 && r.Audit.EffectsRecorded.N == r.Audit.EffectsRecorded.Of
	if *previous != "" {
		c, err := Regressions(r, before)
		if err != nil {
			return false, nil, err
		}
		out.Compared = &c
		good = good && c.Comparable && len(c.Worse) == 0
	}
	return good, out, nil
}

var commitForm = regexp.MustCompile(`^[0-9a-f]{40}$`)

// readCI reads a recorded verdict and logs. It prints no log text.
func readCI(f *flag.FlagSet, args []string) (bool, any, error) {
	file := f.String("input", "", "")
	if err := parse(f, args); err != nil {
		return false, nil, err
	}
	if *file == "" {
		return false, nil, wire.Fail(wire.Usage, "input_required")
	}
	v, err := readJSON(*file)
	if err != nil {
		return false, nil, err
	}
	in, _ := v.(map[string]any)
	var x struct {
		Head     string
		Required []operations.Required
		Logs     []operations.JobLog
		Tree     []string
	}
	// Members that this command does not know are ignored, because a recorded verdict has more of them.
	read := func(name string, into any) bool {
		b, err := wire.Canonical(in[name])
		return err == nil && json.Unmarshal(b, into) == nil
	}
	if !read("head", &x.Head) || !commitForm.MatchString(x.Head) || !read("required", &x.Required) || x.Required == nil || !read("logs", &x.Logs) || !read("tree", &x.Tree) {
		return false, nil, wire.Fail(wire.Usage, "invalid_input")
	}
	var ci *operations.CIResult
	if !read("ci", &ci) {
		ci = nil // no result
	}
	g := operations.CheckGate(ci, x.Head, x.Required)
	var a *operations.Analysis
	if !g.Accepted {
		found := operations.Analyze(operations.CIFacts{CI: ci, Gate: g, Logs: x.Logs, Tree: x.Tree, Waited: in["waited"] == true})
		a = &found
	}
	return g.Accepted, map[string]any{"gate": g, "analysis": a}, nil
}
