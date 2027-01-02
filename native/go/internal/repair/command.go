package repair

import (
	"context"
	"flag"
	"io"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/orchestration"
	"github.com/DeFiScoring/model/native/go/internal/repair/goci"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Command is the repair command. The host names the authority in bridge.HostVariable. Without one, the command explains a failure and
// refuses to seal a patch.
var Command = command(connect)

type list []string

func (l *list) String() string     { return strings.Join(*l, ",") }
func (l *list) Set(s string) error { *l = append(*l, s); return nil }

func tool(id, role string) orchestration.Actor {
	return orchestration.Actor{ID: "tool.repair-" + id, Role: role, Kind: "tool"}
}

// NewCommand returns the repair command with an authority that grants its write lease and its steps.
func NewCommand(a bridge.Authority, l bridge.Leases) wire.Command {
	return command(func(wire.Env) (*connection, error) { return unconnected(a, l), nil })
}

func command(connect func(wire.Env) (*connection, error)) wire.Command {
	return wire.Command{
		Name:    "repair",
		Summary: "Failing test to candidate patch, synthetic repositories only: repair --repo DIR --name example/NAME --base REV --test FILE --write SCOPE [--good REV] [--regression FILE] [--test-name NAME], or read Go CI events with repair triage-go",
		Run:     func(ctx context.Context, args []string, io wire.IO) (int, error) { return run(ctx, args, io, connect) },
	}
}

func run(ctx context.Context, args []string, out wire.IO, connect func(wire.Env) (*connection, error)) (code int, err error) {
	if len(args) > 0 && args[0] == "triage-go" {
		return goci.Run(args[1:], out)
	}
	flags := flag.NewFlagSet("repair", flag.ContinueOnError)
	flags.SetOutput(io.Discard)
	v := map[string]*string{}
	for _, k := range []string{"repo", "name", "base", "good", "test", "test-name", "regression"} {
		v[k] = flags.String(k, "", "")
	}
	var write list
	flags.Var(&write, "write", "")
	if flags.Parse(args) != nil || flags.NArg() > 0 {
		return 0, wire.Fail(wire.Usage, "invalid_arguments")
	}
	for _, k := range []string{"repo", "name", "base", "test"} {
		if *v[k] == "" {
			return 0, wire.Fail(wire.Usage, "option_required", "--"+k)
		}
	}
	if len(write) == 0 {
		return 0, wire.Fail(wire.Usage, "option_required", "--write")
	}
	given := func(k string) *string {
		if *v[k] == "" {
			return nil
		}
		return v[k]
	}
	host, err := connect(out.Env)
	if err != nil {
		return 0, err
	}
	var regression *string
	if p := given("regression"); p != nil {
		b, err := os.ReadFile(*p)
		if err != nil {
			return 0, wire.Fail(wire.Usage, "regression_not_readable")
		}
		regression = new(valid(string(b)))
	}
	program, err := lookPath("node", out.Env("PATH"))
	if err != nil {
		return 0, err
	}
	tools, err := NewNode(ctx, program, &Local{})
	if err != nil {
		return 0, err
	}
	tasks, err := wire.StoreDir("tasks", out.Env)
	if err != nil {
		return 0, err
	}
	history, err := wire.StoreDir("attempts", out.Env)
	if err != nil {
		return 0, err
	}
	anchor, err := orchestration.AnchorFile("tasks", out.Env)
	if err != nil {
		return 0, err
	}
	store, err := orchestration.Open(ctx, filepath.Join(tasks, "tasks.sqlite"), orchestration.Options{Anchor: anchor, Authenticate: host.authenticate})
	if err != nil {
		return 0, err
	}
	defer func() {
		if e := store.Close(); err == nil {
			err = e
		}
	}()
	report, err := Repair(ctx, Options{
		Failing:  Failing{Repo: gitread.Repo{Dir: *v["repo"]}, Name: *v["name"], Base: *v["base"], Good: given("good"), TestFile: *v["test"], Regression: regression},
		TestName: given("test-name"), Scope: orchestration.Scope{Read: write, Write: write, Exclude: []string{}}, Budget: orchestration.Budget{MaxSteps: 10, MaxWallMS: 900000, MaxFiles: 5, MaxChangedLines: 80},
		Store: store, Authority: host.authority, Leases: host.leases, Sign: host.sign, History: history, Clock: func() int64 { return time.Now().UnixMilli() }, Tools: tools,
		Actors: host.actors,
	})
	if err != nil {
		return 0, err
	}
	b, err := wire.Pretty(report)
	if err != nil {
		return 0, err
	}
	if _, err := out.Out.Write(b); err != nil {
		return 0, wire.Fail(wire.Unavailable, "output_not_writable")
	}
	switch report.Status {
	case orchestration.Verified:
		return wire.Exit["ok"], nil
	case orchestration.Rejected:
		return wire.Exit[wire.Failed], nil
	case orchestration.AwaitingHuman:
		return wire.Exit[wire.Refused], nil
	}
	return wire.Exit[wire.Abstained], nil
}

// lookPath finds a program in the absolute directories of a search path. The current directory is never one of them.
func lookPath(name, search string) (string, error) {
	for _, dir := range filepath.SplitList(search) {
		if !filepath.IsAbs(dir) {
			continue
		}
		p := filepath.Join(dir, name)
		if s, err := os.Stat(p); err == nil && s.Mode().IsRegular() && s.Mode()&0o111 != 0 {
			return p, nil
		}
	}
	return "", wire.Fail(wire.Unavailable, "runtime_not_found", name)
}
