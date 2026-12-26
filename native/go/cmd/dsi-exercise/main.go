// dsi-exercise runs the synthetic evaluations. It contains a stand-in for the authority with keys that anybody can derive, so its results
// qualify nothing. It is a program of its own, because dsi-engineering must never contain that stand-in.
package main

import (
	"context"
	"fmt"
	"os"
	"os/signal"
	"slices"
	"syscall"

	engineering "github.com/DeFiScoring/model/native/go/internal/engineering/evaluation"
	operations "github.com/DeFiScoring/model/native/go/internal/operations/evaluation"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

var commands = []wire.Command{operations.Command, engineering.NewCommand(nil)}

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	code := run(ctx, os.Args[1:], wire.IO{In: os.Stdin, Out: os.Stdout, Err: os.Stderr, Env: os.Getenv})
	stop()
	os.Exit(code)
}

func run(ctx context.Context, args []string, io wire.IO) int {
	i := slices.IndexFunc(commands, func(c wire.Command) bool { return len(args) > 0 && c.Name == args[0] })
	if i < 0 {
		_, _ = fmt.Fprintln(io.Err, "dsi-exercise COMMAND [ARGUMENT...]")
		for _, c := range commands {
			_, _ = fmt.Fprintf(io.Err, "  %-14s %s\n", c.Name, c.Summary)
		}
		return wire.Exit[wire.Usage]
	}
	code, err := commands[i].Run(ctx, args[1:], io)
	if err != nil {
		text := wire.CodeOf(err) // the text of an untyped error can hold raw input
		if text != "internal_error" {
			text = err.Error()
		}
		_, _ = fmt.Fprintln(io.Err, text)
		return wire.ExitCode(err)
	}
	return code
}
