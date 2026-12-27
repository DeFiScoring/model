package engineering

import (
	"context"
	"path/filepath"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/repair"
)

// Runtime runs code of the repository under repair, and only in a private copy of it. This program itself needs no Node.
type Runtime interface {
	repair.Toolchain
	// RunScript runs a file of a replica and returns what it printed. ok is false when the process did not end by itself.
	RunScript(ctx context.Context, dir, file string) (out string, ok bool)
}

const (
	scriptTimeout = 20 * time.Second
	scriptOutput  = 4_000_000
)

// node adds plain scripts to the toolchain of the repair engine. slots bounds the processes of all workflows that share it.
type node struct {
	tools   repair.Toolchain
	exec    repair.Executor
	program string
	timeout time.Duration // of one script
	slots   chan struct{}
}

// NewRuntime uses one Node program for tests and scripts. The path must be absolute. At most limit processes run at the same time.
func NewRuntime(ctx context.Context, program string, exec repair.Executor, limit int) (Runtime, error) {
	tools, err := repair.NewNode(ctx, program, exec)
	if err != nil {
		return nil, err
	}
	return &node{tools, exec, filepath.Clean(program), scriptTimeout, make(chan struct{}, max(1, limit))}, nil
}

func (n *node) enter(ctx context.Context) (leave func()) {
	select {
	case n.slots <- struct{}{}:
		return func() { <-n.slots }
	case <-ctx.Done():
		return func() {} // the run itself then reports the end
	}
}

// Environment names the place of the runs.
func (n *node) Environment(ctx context.Context) repair.Environment { return n.tools.Environment(ctx) }

// RunTestFile runs one test file of a replica.
func (n *node) RunTestFile(ctx context.Context, dir, file string) repair.Run {
	defer n.enter(ctx)()
	return n.tools.RunTestFile(ctx, dir, file)
}

// RunScript denies the script what a test is denied: writes, processes, workers, addons and every file outside of the replica.
func (n *node) RunScript(ctx context.Context, dir, file string) (string, bool) {
	defer n.enter(ctx)()
	r := n.exec.Execute(ctx, repair.Invocation{
		Program: n.program, Args: []string{"--permission", "--allow-fs-read=" + dir, "--no-warnings", file},
		Env: []string{"TZ=UTC", "LC_ALL=C", "NODE_ENV=test"}, Dir: dir, Timeout: n.timeout, MaxOutput: scriptOutput,
	})
	return string(r.Stdout), r.Problem == ""
}
