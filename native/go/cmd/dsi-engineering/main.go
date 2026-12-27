// dsi-engineering runs the engineering services: code index, GitHub snapshots, planning, scheduling and the simulated lifecycle.
// It has no write access to GitHub and starts no action that the authority has not granted.
package main

import (
	"bytes"
	"context"
	"fmt"
	"os"
	"os/signal"
	"slices"
	"strings"
	"syscall"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/engineering"
	"github.com/DeFiScoring/model/native/go/internal/githubsnapshot"
	"github.com/DeFiScoring/model/native/go/internal/index"
	"github.com/DeFiScoring/model/native/go/internal/orchestration"
	"github.com/DeFiScoring/model/native/go/internal/planning"
	"github.com/DeFiScoring/model/native/go/internal/repair"
	"github.com/DeFiScoring/model/native/go/internal/telemetry"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// commands lists the subcommands. Each package offers its own.
var commands = []wire.Command{githubsnapshot.Command, index.Command, planning.Command, orchestration.Command, repair.Command, engineering.Command, telemetry.Command}

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	code := run(ctx, os.Args[1:], wire.IO{In: os.Stdin, Out: os.Stdout, Err: os.Stderr, Env: os.Getenv})
	stop()
	os.Exit(code)
}

func run(ctx context.Context, args []string, io wire.IO) int {
	if len(args) == 0 || args[0] == "help" || args[0] == "--help" {
		_, _ = fmt.Fprintln(io.Out, "dsi-engineering COMMAND [ARGUMENT...]")
		for _, c := range commands {
			_, _ = fmt.Fprintf(io.Out, "  %-14s %s\n", c.Name, c.Summary)
		}
		_, _ = fmt.Fprintf(io.Out, "  %-14s %s\n", "serve", "Answer requests of the dsi command on standard input")
		return 0
	}
	if args[0] == "serve" && len(args) == 1 {
		if err := bridge.Serve(ctx, io.In, io.Out, map[string]bridge.Handler{"cli.run": cliRun(io.Env)}); err != nil {
			return report(io, err)
		}
		return 0
	}
	i := slices.IndexFunc(commands, func(c wire.Command) bool { return c.Name == args[0] })
	if i < 0 {
		return report(io, wire.Fail(wire.Usage, "unknown_command"))
	}
	code, err := commands[i].Run(ctx, args[1:], io)
	if err != nil {
		return report(io, err)
	}
	return code
}

// report prints the typed code and detail. The text of an untyped error can hold raw input, so it stays out.
func report(io wire.IO, err error) int {
	code := wire.ExitCode(err)
	text := wire.CodeOf(err)
	if text != "internal_error" {
		text = err.Error()
	}
	_, _ = fmt.Fprintln(io.Err, text)
	return code
}

// cliRun runs one subcommand for the dsi command (#109) and returns what it wrote. A request cannot start another serve.
// dsi.cli-call.v1 and dsi.cli-result.v1 are agreed with #109, and their schemas follow there.
func cliRun(env wire.Env) bridge.Handler {
	return func(ctx context.Context, input any) (any, error) {
		var call struct {
			Schema  string    `json:"schema"`
			Command *string   `json:"command"`
			Argv    *[]string `json:"argv"`
		}
		b, err := wire.Canonical(input)
		if err != nil || wire.Decode(b, &call) != nil || call.Schema != "dsi.cli-call.v1" || call.Command == nil || call.Argv == nil || *call.Command == "serve" {
			return nil, wire.Fail(wire.Usage, "invalid_cli_call")
		}
		var stdout, stderr bytes.Buffer
		exit := run(ctx, append([]string{*call.Command}, *call.Argv...), wire.IO{In: strings.NewReader(""), Out: &stdout, Err: &stderr, Env: env})
		return map[string]any{"schema": "dsi.cli-result.v1", "exit": exit, "stdout": stdout.String(), "stderr": stderr.String()}, nil
	}
}
