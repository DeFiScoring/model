package orchestration

import (
	"bufio"
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"os/exec"
	"strconv"
	"sync"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// The test program starts itself again as another process. The first argument names the part.
var parts = map[string]func(args []string) error{"race": raceChild, "wait": waitChild, "kill": killChild, "dispatch": dispatchChild, "contend": contendChild}

func TestMain(m *testing.M) {
	if name := os.Getenv("DSI_TEST_PART"); name != "" {
		if err := parts[name](os.Args[1:]); err != nil {
			fmt.Println("failed:", err)
			os.Exit(1)
		}
		os.Exit(0)
	}
	os.Exit(m.Run())
}

type process struct {
	t     testing.TB
	cmd   *exec.Cmd
	in    io.WriteCloser
	lines *bufio.Scanner
	once  sync.Once
	err   error
}

func launch(t testing.TB, part string, args ...string) *process {
	t.Helper()
	p := &process{t: t, cmd: exec.Command(must(os.Executable())(t), args...)}
	p.cmd.Env = append(os.Environ(), "DSI_TEST_PART="+part, "GORACE=atexit_sleep_ms=0")
	p.cmd.Stderr = os.Stderr
	p.in = must(p.cmd.StdinPipe())(t)
	p.lines = bufio.NewScanner(must(p.cmd.StdoutPipe())(t))
	p.lines.Buffer(nil, 1<<22)
	check(t, p.cmd.Start())
	t.Cleanup(func() { p.kill() })
	return p
}

// line is the next line of the output, or "" at the end.
func (p *process) line() string {
	if p.lines.Scan() {
		return p.lines.Text()
	}
	return ""
}

func (p *process) say(s string) { p.t.Helper(); _, err := fmt.Fprintln(p.in, s); check(p.t, err) }

func (p *process) wait() error { p.once.Do(func() { p.err = p.cmd.Wait() }); return p.err }

func (p *process) kill() { _ = p.cmd.Process.Kill(); _ = p.wait() }

func number(s string) int64 { n, _ := strconv.ParseInt(s, 10, 64); return n }

var wide = Limits{MaxRunning: 64, MaxTokens: 1e9}

// raceChild leases one task and prints what happened.
func raceChild(a []string) error {
	s, err := Open(bg, a[0], Options{Anchor: a[1], Limits: wide})
	if err != nil {
		return err
	}
	defer func() { _ = s.Close() }()
	fmt.Println("ready")
	_, _ = bufio.NewReader(os.Stdin).ReadString('\n')
	k, err := lease(s, a[2], a[3], as(writer, "actor.w"+a[4]), 60000, at(1))
	if err != nil {
		fmt.Println(wire.CodeOf(err))
		return nil
	}
	fmt.Println("token", k)
	return nil
}

func TestManyProcessesRaceForOneWorktree(t *testing.T) {
	t.Parallel()
	o := open(t, Limits{})
	for i := range 8 {
		add(t, o.s, task("r"+strconv.Itoa(i)))
	}
	race := func(n int, id, worktree func(int) string) map[string]int {
		all, out := []*process{}, map[string]int{}
		for i := range n {
			all = append(all, launch(t, "race", o.file, o.o.Anchor, id(i), worktree(i), strconv.Itoa(i)))
		}
		for _, p := range all {
			equal(t, p.line(), "ready")
		}
		for _, p := range all {
			p.say("go")
		}
		for _, p := range all {
			out[p.line()]++
			check(t, p.wait())
		}
		return out
	}
	equal(t, race(8, func(i int) string { return "task.r" + strconv.Itoa(i) }, func(int) string { return "wt.shared" }), doc{"token 1": 1, "worktree_is_leased": 7})
	free := ""
	for _, x := range must(o.s.List(bg))(t) {
		if x.State == Scoped {
			free = x.ID
		}
	}
	equal(t, race(6, func(int) string { return free }, func(i int) string { return "wt.own" + strconv.Itoa(i) }), doc{"token 1": 1, "wrong_state": 5})
}

// waitChild joins the queue of one worktree and says so. Its parent kills it.
func waitChild(a []string) error {
	s, err := Open(bg, a[0], Options{Anchor: a[1]})
	if err != nil {
		return err
	}
	said := false
	_, err = LeaseWhenFree(bg, s, a[2], Want{Worktree: shared, Actor: writer, TTLMS: 60000}, Line{Clock: wall, Wait: time.Minute, Hold: time.Duration(number(a[3])) * time.Millisecond, Stopped: func(context.Context) string {
		if n, _ := count(s, "SELECT COUNT(*) FROM waiters WHERE task_id = ?", a[2]); n == 1 && !said {
			said = true
			fmt.Println("waiting")
		}
		return ""
	}})
	return errors.Join(err, s.Close())
}

func count(s *Store, q string, args ...any) (n int64, err error) {
	err = s.look(bg, func(c *conn) error { n, err = c.count(q, args...); return err })
	return n, err
}
