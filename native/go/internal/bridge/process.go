package bridge

import (
	"bytes"
	"context"
	"errors"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"syscall"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Process starts one process for each call: a program and an argument array, never a shell.
type Process struct {
	Program  string   // absolute path
	Args     []string // fixed arguments
	Env      []string // the whole environment of the process
	Revision string   // the commit that the input belongs to, or ""
	Timeout  time.Duration
}

// Call runs the process once. A crash, a late answer, an answer to something else and a malformed answer are all failures.
// After a failure the caller does not know whether the service acted. It must reconcile and never repeat blindly.
func (p Process) Call(ctx context.Context, command string, input, out any) error {
	if !filepath.IsAbs(p.Program) {
		return wire.Fail(wire.Usage, "program_path_not_absolute")
	}
	value, err := wire.Generic(input)
	if err != nil {
		return wire.Fail(wire.Usage, "not_json")
	}
	digest, err := wire.Digest(value)
	if err != nil {
		return wire.Fail(wire.Usage, "not_json")
	}
	timeout := p.Timeout
	if end, ok := ctx.Deadline(); ok {
		timeout = min(timeout, time.Until(end))
	}
	if ctx.Err() != nil || p.Timeout >= time.Millisecond && timeout < time.Millisecond {
		return bad("peer_not_asked") // nothing was started, so nothing happened
	}
	var revision any
	if p.Revision != "" {
		revision = p.Revision
	}
	// One process gets one request, so the same name is enough.
	const id = "request.one"
	line, err := encodeLine(request, map[string]any{"schema": "dsi.process-request.v1", "id": id, "command": command, "revision": revision, "input": value, "input_digest": digest, "deadline_ms": timeout.Milliseconds()})
	if err != nil {
		return err
	}
	ctx, cancel := context.WithTimeout(ctx, timeout)
	defer cancel()
	data, exit, err := p.run(ctx, line)
	if err != nil {
		return err
	}
	answer, err := readAnswer(data, id, digest)
	if err != nil {
		return err
	}
	if exit != nil {
		return bad("peer_failed")
	}
	if e, failed := answer["error"].(map[string]any); failed {
		kind, _ := e["kind"].(string)
		code, _ := e["code"].(string)
		return wire.Fail(wire.Kind(kind), code)
	}
	return decode(answer["output"], out)
}

// run returns what the process wrote and how it ended. The process group is stopped on every path, also after a good answer,
// because the process may have left another one behind.
func (p Process) run(ctx context.Context, line []byte) (data []byte, exit, err error) {
	stdin, toPeer, err := os.Pipe()
	if err != nil {
		return nil, nil, bad("peer_not_started")
	}
	fromPeer, stdout, err := os.Pipe()
	if err != nil {
		_, _ = stdin.Close(), toPeer.Close()
		return nil, nil, bad("peer_not_started")
	}
	child := &exec.Cmd{Path: p.Program, Args: append([]string{p.Program}, p.Args...), Env: append([]string{}, p.Env...), Dir: "/", Stdin: stdin, Stdout: stdout, SysProcAttr: &syscall.SysProcAttr{Setpgid: true}}
	err = child.Start()
	_, _ = stdin.Close(), stdout.Close()
	if err != nil {
		_, _ = toPeer.Close(), fromPeer.Close()
		return nil, nil, bad("peer_not_started")
	}
	go func() {
		_, _ = toPeer.Write(line)
		_ = toPeer.Close()
	}()
	type result struct {
		data []byte
		err  error
	}
	done := make(chan result, 1)
	go func() {
		got, err := io.ReadAll(io.LimitReader(fromPeer, MaxLine+1))
		_ = fromPeer.Close()
		done <- result{got, err}
	}()
	var got result
	late := false
	select {
	case got = <-done:
		late = !ended(ctx, child.Process.Pid)
	case <-ctx.Done():
		late = true
	}
	// The child is not reaped yet, so its number still names its own group.
	_ = syscall.Kill(-child.Process.Pid, syscall.SIGKILL)
	exit = child.Wait()
	_ = toPeer.Close()
	switch {
	case late && errors.Is(ctx.Err(), context.Canceled):
		return nil, nil, bad("call_cancelled")
	case late:
		return nil, nil, bad("deadline_exceeded")
	case got.err != nil:
		return nil, nil, bad("stream_unreadable")
	}
	return got.data, exit, nil
}

// ended waits for the end of a process and does not reap it. A process that wrote too much is still busy, and it ends late.
func ended(ctx context.Context, pid int) bool {
	tick := time.NewTicker(time.Millisecond)
	defer tick.Stop()
	for !isZombie(pid) {
		select {
		case <-ctx.Done():
			return false
		case <-tick.C:
		}
	}
	return true
}

// isZombie reads the state of a child from /proc. The standard library has no waitid.
func isZombie(pid int) bool {
	data, err := os.ReadFile(filepath.Join("/proc", strconv.Itoa(pid), "stat"))
	i := bytes.LastIndexByte(data, ')')
	return err == nil && i > 0 && len(data) > i+2 && data[i+2] == 'Z'
}
