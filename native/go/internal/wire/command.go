package wire

import (
	"context"
	"io"
)

// IO is what a command may touch besides its arguments.
type IO struct {
	In       io.Reader
	Out, Err io.Writer
	Env      Env
}

// Command is one subcommand of dsi-engineering. Run returns the exit code, or an error that selects one.
type Command struct {
	Name, Summary string
	Run           func(ctx context.Context, args []string, io IO) (int, error)
}
