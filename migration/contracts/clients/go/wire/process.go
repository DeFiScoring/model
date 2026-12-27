package wire

import (
	"bufio"
	"bytes"
	"errors"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strconv"
	"syscall"
	"time"
)

const (
	// MaxLine is the largest message in bytes, with its line break.
	MaxLine = 8 * 1024 * 1024
	// MaxDeadline is the longest deadline.
	MaxDeadline = time.Hour
)

var (
	id     = regexp.MustCompile(`^[a-z][a-z0-9]*(?:[._:-][A-Za-z0-9]+)*$`)
	commit = regexp.MustCompile(`^[0-9a-f]{40}$`)
	sha    = regexp.MustCompile(`^[0-9a-f]{64}$`)
	reason = regexp.MustCompile(`^[a-z][a-z0-9_]{0,79}$`)
)

func fits(p *regexp.Regexp, v any) bool {
	s, ok := v.(string)
	return ok && len(s) <= 128 && p.MatchString(s)
}

func hasExactly(m map[string]any, names ...string) bool {
	for _, name := range names {
		if _, ok := m[name]; !ok {
			return false
		}
	}
	return len(m) == len(names)
}

func covers(digest, v any) bool {
	want, err := Digest(v)
	return err == nil && digest == want
}

// IsMessage reports whether a value fits process-request.v1 or process-response.v1, with a digest that matches.
func IsMessage(name string, v any) bool {
	m, ok := v.(map[string]any)
	if !ok || m["schema"] != "dsi."+name+".v1" || !fits(id, m["id"]) {
		return false
	}
	switch name {
	case "process-request":
		ms, ok := m["deadline_ms"].(int64)
		return hasExactly(m, "schema", "id", "command", "revision", "input", "input_digest", "deadline_ms") && fits(id, m["command"]) &&
			(m["revision"] == nil || fits(commit, m["revision"])) && ok && ms >= 1 && ms <= MaxDeadline.Milliseconds() && covers(m["input_digest"], m["input"])
	case "process-response":
		if !hasExactly(m, "schema", "id", "input_digest", "output", "output_digest", "error") || !fits(sha, m["input_digest"]) {
			return false
		}
		if m["error"] == nil {
			return covers(m["output_digest"], m["output"])
		}
		e, ok := m["error"].(map[string]any)
		if !ok || !hasExactly(e, "kind", "code") || !fits(reason, e["code"]) {
			return false
		}
		kind, _ := e["kind"].(string)
		_, known := Exits[kind]
		return known && m["output"] == nil && m["output_digest"] == nil
	}
	return false
}

func invalid(name string) error {
	if name == "process-request" {
		return usage("invalid_process_request")
	}
	return usage("invalid_process_response")
}

func line(name string, message map[string]any) ([]byte, error) {
	if !IsMessage(name, message) {
		return nil, invalid(name)
	}
	text, err := Canonical(message)
	if err == nil && len(text) >= MaxLine {
		err = usage("message_too_large")
	}
	return append([]byte(text), '\n'), err
}

// ReadMessage returns the next message, or io.EOF at the end of the stream. The reader needs a buffer of MaxLine.
func ReadMessage(r *bufio.Reader, name string) (map[string]any, error) {
	data, err := r.ReadSlice('\n')
	switch {
	case errors.Is(err, bufio.ErrBufferFull):
		return nil, usage("message_too_large")
	case errors.Is(err, io.EOF) && len(data) == 0:
		return nil, io.EOF
	case errors.Is(err, io.EOF):
		if len(data) >= MaxLine {
			return nil, usage("message_too_large")
		}
		return nil, usage("message_truncated")
	case err != nil:
		return nil, Fail("unavailable", "stream_unreadable")
	}
	v, err := Parse(data)
	if err != nil {
		return nil, err
	}
	if !IsMessage(name, v) {
		return nil, invalid(name)
	}
	return v.(map[string]any), nil
}

// Serve answers requests until the input ends. The first malformed message ends the stream, because nothing after it can be trusted.
func Serve(in io.Reader, out io.Writer, handle func(command string, input any) (any, error)) error {
	r, seen := bufio.NewReaderSize(in, MaxLine), map[any]bool{}
	for {
		request, err := ReadMessage(r, "process-request")
		if errors.Is(err, io.EOF) {
			return nil
		}
		if err != nil {
			return err
		}
		if seen[request["id"]] {
			return usage("request_repeated")
		}
		seen[request["id"]] = true
		output, err := handle(request["command"].(string), request["input"])
		answer := map[string]any{"schema": "dsi.process-response.v1", "id": request["id"], "input_digest": request["input_digest"], "error": nil}
		var data []byte
		if err == nil {
			answer["output"] = output
			answer["output_digest"], err = Digest(output)
		}
		if err == nil {
			data, err = line("process-response", answer)
		}
		if err != nil {
			typed := &Error{"internal", "unexpected"}
			errors.As(err, &typed)
			answer["output"], answer["output_digest"] = nil, nil
			answer["error"] = map[string]any{"kind": typed.Kind, "code": typed.Code}
			if data, err = line("process-response", answer); err != nil {
				return err
			}
		}
		if _, err := out.Write(data); err != nil {
			return Fail("unavailable", "stream_closed")
		}
	}
}

// Call starts a program by its path, sends one request and returns the output. The process group is stopped on every path.
func Call(program string, args, env []string, dir, command string, revision, input any, deadline time.Duration) (any, error) {
	digest, err := Digest(input)
	if err != nil {
		return nil, err
	}
	request := map[string]any{"schema": "dsi.process-request.v1", "id": "request.one", "command": command, "revision": revision, "input": input, "input_digest": digest, "deadline_ms": deadline.Milliseconds()}
	data, err := line("process-request", request)
	if err != nil {
		return nil, err
	}
	if !filepath.IsAbs(program) {
		return nil, usage("program_path_not_absolute")
	}
	timer := time.NewTimer(deadline)
	defer timer.Stop()
	stdin, toPeer, err := os.Pipe()
	if err != nil {
		return nil, Fail("unavailable", "peer_not_started")
	}
	fromPeer, stdout, err := os.Pipe()
	if err != nil {
		return nil, errors.Join(Fail("unavailable", "peer_not_started"), stdin.Close(), toPeer.Close())
	}
	child := &exec.Cmd{Path: program, Args: append([]string{program}, args...), Env: append([]string{}, env...), Dir: dir, Stdin: stdin, Stdout: stdout, SysProcAttr: &syscall.SysProcAttr{Setpgid: true}}
	err = child.Start()
	_, _ = stdin.Close(), stdout.Close()
	if err != nil {
		_, _ = toPeer.Close(), fromPeer.Close()
		return nil, Fail("unavailable", "peer_not_started")
	}
	go func() {
		_, _ = toPeer.Write(data)
		_ = toPeer.Close()
	}()
	type result struct {
		data []byte
		err  error
	}
	answer, late := make(chan result, 1), false
	go func() {
		got, err := io.ReadAll(io.LimitReader(fromPeer, MaxLine+1))
		_ = fromPeer.Close()
		answer <- result{got, err}
	}()
	var got result
	select {
	case got = <-answer:
		late = !ended(child.Process.Pid, timer.C)
	case <-timer.C:
		late = true
	}
	// Also after a good answer: the peer may have left a process behind.
	_ = syscall.Kill(-child.Process.Pid, syscall.SIGKILL)
	exit := child.Wait()
	_ = toPeer.Close()
	if late {
		return nil, Fail("unavailable", "deadline_exceeded")
	}
	if got.err != nil {
		return nil, Fail("unavailable", "stream_unreadable")
	}
	r := bufio.NewReaderSize(bytes.NewReader(got.data), MaxLine)
	response, err := ReadMessage(r, "process-response")
	if errors.Is(err, io.EOF) {
		return nil, Fail("unavailable", "peer_gave_no_answer")
	}
	if err != nil {
		return nil, err
	}
	if _, err := r.ReadByte(); err == nil {
		return nil, usage("answer_repeated")
	}
	if response["id"] != request["id"] || response["input_digest"] != digest {
		return nil, usage("answer_for_another_request")
	}
	if exit != nil {
		return nil, Fail("unavailable", "peer_failed")
	}
	if e, failed := response["error"].(map[string]any); failed {
		return nil, Fail(e["kind"].(string), e["code"].(string))
	}
	return response["output"], nil
}

// ended waits for the end of a process and does not reap it, so its number still names its group.
func ended(pid int, late <-chan time.Time) bool {
	for {
		if isZombie(pid) {
			return true
		}
		select {
		case <-late:
			return false
		case <-time.After(time.Millisecond):
		}
	}
}

// isZombie reads the state of a child from /proc. The standard library has no waitid.
func isZombie(pid int) bool {
	data, err := os.ReadFile(filepath.Join("/proc", strconv.Itoa(pid), "stat"))
	i := bytes.LastIndexByte(data, ')')
	return err == nil && i > 0 && len(data) > i+2 && data[i+2] == 'Z'
}
