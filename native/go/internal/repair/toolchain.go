package repair

import (
	"bytes"
	"context"
	"errors"
	"io"
	"os/exec"
	"path/filepath"
	"regexp"
	"runtime"
	"slices"
	"strings"
	"sync"
	"syscall"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Toolchain runs the tests of the repository under repair. The tests of this package put a scripted one in its place.
type Toolchain interface {
	// RunTestFile runs one test file of a replica. A run without a result to trust is Broken, never an error.
	RunTestFile(ctx context.Context, dir, file string) Run
	Environment(ctx context.Context) Environment
}

// Environment is what a receipt says about the place of the runs.
type Environment struct {
	Platform  string `json:"platform"`
	Runtime   string `json:"runtime"`
	Isolation string `json:"isolation"`
	Network   string `json:"network"` // denied or unverified
}

// Invocation is one program run: an absolute program, an argument array and the whole environment. No shell is involved.
type Invocation struct {
	Program   string
	Args      []string
	Env       []string
	Dir       string
	Timeout   time.Duration
	MaxOutput int // bytes, for each of the two streams
}

// Outcome is what a program run left behind.
type Outcome struct {
	Stdout, Stderr []byte
	ExitCode       int
	Problem        string // "", timeout, cancelled, killed or could_not_run
}

// Executor runs a command with some isolation. The runner of #14 will take the place of Local.
type Executor interface {
	Execute(ctx context.Context, c Invocation) Outcome
	// Isolation is one of the words of the receipt contract, and denied tells whether the network is closed.
	Isolation(ctx context.Context) (kind string, denied bool)
}

// Local runs programs as processes of this machine. Where Linux namespaces work, they have no network and see no other process.
// This is no sandbox for hostile code.
type Local struct {
	once   sync.Once
	prefix []string
}

// In its own process namespace the code can also signal nobody outside.
var namespaces = [][]string{{"-rnpf", "--kill-child"}, {"-rn"}}

func (l *Local) spaces() []string {
	l.once.Do(func() {
		unshare, err := exec.LookPath("unshare")
		probe, err2 := exec.LookPath("true")
		if err != nil || err2 != nil {
			return
		}
		for _, s := range namespaces {
			ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
			err := exec.CommandContext(ctx, unshare, append(slices.Clone(s), probe)...).Run()
			cancel()
			if err == nil {
				l.prefix = append(append([]string{unshare}, s...), "--")
				return
			}
		}
	})
	return l.prefix
}

// Isolation tells whether a child can run in an empty network namespace here.
func (l *Local) Isolation(context.Context) (string, bool) { return "process", len(l.spaces()) > 0 }

// bounded does not embed the buffer. Its ReadFrom would take a copy around the limit.
type bounded struct {
	buf  bytes.Buffer
	max  int
	over bool
	stop func() // ends the program, which would else wait until its timeout for somebody to read
}

func (b *bounded) Write(p []byte) (int, error) {
	if b.buf.Len()+len(p) > b.max {
		b.over = true
		b.stop()
		return 0, io.ErrShortWrite
	}
	return b.buf.Write(p)
}

// Execute runs the command. The whole process group ends at a timeout or when ctx ends.
func (l *Local) Execute(ctx context.Context, c Invocation) Outcome {
	if !filepath.IsAbs(c.Program) || !filepath.IsAbs(c.Dir) || c.Timeout <= 0 || c.MaxOutput <= 0 {
		return Outcome{ExitCode: -1, Problem: "could_not_run"}
	}
	if ctx.Err() != nil {
		return Outcome{ExitCode: -1, Problem: "cancelled"}
	}
	full := slices.Concat(l.spaces(), []string{c.Program}, c.Args)
	limited, cancel := context.WithTimeout(ctx, c.Timeout)
	defer cancel()
	cmd := exec.CommandContext(limited, full[0], full[1:]...)
	cmd.Dir, cmd.Env = c.Dir, append([]string{}, c.Env...)
	stdout, stderr := &bounded{max: c.MaxOutput, stop: cancel}, &bounded{max: c.MaxOutput, stop: cancel}
	cmd.Stdout, cmd.Stderr = stdout, stderr
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	cmd.Cancel = func() error { return syscall.Kill(-cmd.Process.Pid, syscall.SIGKILL) }
	cmd.WaitDelay = time.Second
	err := cmd.Run()
	if cmd.Process != nil {
		_ = syscall.Kill(-cmd.Process.Pid, syscall.SIGKILL) // a child that the program left behind ends too
	}
	out := Outcome{Stdout: stdout.buf.Bytes(), Stderr: stderr.buf.Bytes(), ExitCode: -1}
	if cmd.ProcessState != nil {
		out.ExitCode = cmd.ProcessState.ExitCode()
	}
	var exit *exec.ExitError
	switch {
	case ctx.Err() != nil:
		out.Problem = "cancelled"
	case stdout.over || stderr.over:
		out.Problem = "could_not_run"
	case limited.Err() != nil:
		out.Problem = "timeout"
	case err != nil && !errors.As(err, &exit):
		out.Problem = "could_not_run"
	case out.ExitCode < 0:
		out.Problem = "killed"
	}
	return out
}

// Node is the toolchain of a repository that tests with node:test. This program itself does not need Node.
type Node struct {
	exec      Executor
	program   string
	version   string
	timeout   time.Duration
	maxOutput int
}

// Limits of one test file.
const (
	TestTimeout = 20 * time.Second
	maxOutput   = 4_000_000
)

var nodeVersion = regexp.MustCompile(`^v(\d+\.\d+\.\d+)\n$`)

// NewNode asks a Node program for its version. The path must be absolute.
func NewNode(ctx context.Context, program string, exec Executor) (*Node, error) {
	if !filepath.IsAbs(program) {
		return nil, wire.Fail(wire.Usage, "toolchain_path_not_absolute")
	}
	r := exec.Execute(ctx, Invocation{Program: program, Args: []string{"--version"}, Dir: "/", Timeout: 10 * time.Second, MaxOutput: 1000})
	m := nodeVersion.FindSubmatch(r.Stdout)
	if r.Problem != "" || r.ExitCode != 0 || m == nil {
		return nil, wire.Fail(wire.Unavailable, "toolchain_unavailable")
	}
	return &Node{exec, program, string(m[1]), TestTimeout, maxOutput}, nil
}

// WithTimeout is the same toolchain with another limit for one test file.
func (n *Node) WithTimeout(d time.Duration) *Node {
	out := *n
	out.timeout = d
	return &out
}

// Environment names the place of the runs.
func (n *Node) Environment(ctx context.Context) Environment {
	kind, denied := n.exec.Isolation(ctx)
	network := "unverified"
	if denied {
		network = "denied"
	}
	return Environment{runtime.GOOS, "node " + n.version, kind, network}
}

// NODE_TEST_CONTEXT makes a test file report the way it does to `node --test`, as events and not as text.
var testEnv = []string{"TZ=UTC", "LC_ALL=C", "NODE_ENV=test", "NODE_TEST_CONTEXT=child-v8"}

// RunTestFile runs one test file. The child reads the replica only. Node denies it writes, processes, workers and addons.
func (n *Node) RunTestFile(ctx context.Context, dir, file string) Run {
	args := []string{"--permission", "--allow-fs-read=" + dir, "--disable-warning=ExperimentalWarning", file}
	r := n.exec.Execute(ctx, Invocation{Program: n.program, Args: args, Env: testEnv, Dir: dir, Timeout: n.timeout, MaxOutput: n.maxOutput})
	argv := []string{"node"}
	for _, a := range args {
		argv = append(argv, strings.ReplaceAll(a, dir, "."))
	}
	return judge(r, dir, file, argv)
}

// judge turns the end of a process and its events into a Run.
func judge(r Outcome, dir, file string, argv []string) Run {
	// The directory name is random. Remove it so that equal results have equal digests.
	clean := func(s *string) *string {
		if s == nil {
			return nil
		}
		return new(strings.ReplaceAll(strings.ReplaceAll(*s, "file://"+dir+"/", ""), dir+"/", ""))
	}
	rep := parseEvents(r.Stdout)
	stderr := valid(string(r.Stderr))
	if rep.crash != "" {
		rep.tests, rep.summary = nil, false
		stderr = strings.TrimLeft(stderr+"\n"+rep.crash+"\n", "\n")
	}
	passed, failed := 0, 0
	for i := range rep.tests {
		t := &rep.tests[i]
		switch t.State {
		case Passed:
			passed++
		case Failed:
			failed++
		}
		t.Name = *clean(&t.Name) // a failing hook of the file is a test with the path as its name
		if t.Error != nil {
			t.Error.Message, t.Error.Stack = clean(t.Error.Message), clean(t.Error.Stack)
			for j := range t.Error.Causes {
				t.Error.Causes[j].Stack = clean(t.Error.Causes[j].Stack)
			}
		}
	}
	slices.SortStableFunc(rep.tests, func(a, b Test) int { return wire.Compare(a.Name, b.Name) })
	out := Run{File: file, State: Broken, Argv: argv, Tests: append([]Test{}, rep.tests...), Stderr: *clean(new(cut(stderr, 4000)))}
	if r.ExitCode >= 0 && r.Problem != "timeout" {
		out.ExitCode = new(r.ExitCode)
	}
	reason := ""
	switch {
	case r.Problem != "":
		reason = r.Problem
	case rep.damaged:
		reason = "report_not_readable"
	case !rep.summary:
		reason = "no_summary"
	case (r.ExitCode == 0) != (failed == 0):
		reason = "exit_code_disagrees"
	case passed+failed == 0:
		reason = "nothing_ran"
	case failed > 0:
		out.State = Failed
	default:
		out.State = Passed
	}
	if reason != "" {
		out.Reason = &reason
	}
	rows := make([]any, len(out.Tests))
	for i, t := range out.Tests {
		row := []any{t.Name, string(t.State), nil, nil}
		if t.Error != nil {
			for j, s := range []*string{t.Error.Code, t.Error.Message} {
				if s != nil {
					row[2+j] = *s
				}
			}
		}
		rows[i] = row
	}
	out.OutputDigest = wire.MustDigest([]any{string(out.State), nullable(out.Reason), rows})
	return out
}

func nullable(s *string) any {
	if s == nil {
		return nil
	}
	return *s
}
