// dsi-engineering runs the engineering services: code index, GitHub snapshots, planning, scheduling and the simulated lifecycle.
// It has no write access to GitHub and starts no action that the authority has not granted.
package main

import (
	"context"
	"fmt"
	"os"
	"os/signal"
	"slices"
	"syscall"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// commands lists the subcommands. Each package offers its own.
var commands = []wire.Command{}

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
