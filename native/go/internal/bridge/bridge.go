// Package bridge connects the Go services to the Rust authority and the Python services through bounded local processes.
//
// The envelope is a draft until #108 publishes the shared one. A process that answers is not thereby authorized to decide anything:
// only the authority service grants an action, and Go never replaces it. Without a configured service every request is refused.
package bridge

import (
	"bytes"
	"context"
	"errors"
	"io"
	"os/exec"
	"path/filepath"
	"syscall"
	"time"

	"encoding/json/jsontext"
	json "encoding/json/v2"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// CallSchema and AnswerSchema name the draft envelope.
const (
	CallSchema   = "dsi.process-call.v0"
	AnswerSchema = "dsi.process-answer.v0"
)

// Caller asks one method of a service. The answer is decoded into out, and an unknown member is refused.
type Caller interface {
	Call(ctx context.Context, method string, input, out any) error
}

// Process starts one process for each call: a program and an argument array, never a shell.
type Process struct {
	Program  string   // absolute path
	Args     []string // fixed arguments
	Env      []string // the whole environment of the process
	Revision string   // revision of the caller, for the record of the service
	Timeout  time.Duration
	MaxBytes int // limit for the input and for the answer
	// NewID gives the request ID. The answer must repeat it.
	NewID func() string
}

type call struct {
	Schema      string `json:"schema"`
	ID          string `json:"id"`
	Method      string `json:"method"`
	Revision    string `json:"revision"`
	InputDigest string `json:"input_digest"`
	TimeoutMS   int64  `json:"timeout_ms"`
	Input       any    `json:"input"`
}

type answer struct {
	Schema      string         `json:"schema"`
	ID          string         `json:"id"`
	InputDigest string         `json:"input_digest"`
	Result      jsontext.Value `json:"result,omitzero"`
	Error       *struct {
		Kind wire.Kind `json:"kind"`
		Code string    `json:"code"`
	} `json:"error,omitzero"`
}

// bounded does not embed the buffer. Its ReadFrom would take a copy around the limit.
type bounded struct {
	buf  bytes.Buffer
	max  int
	over bool
}

func (b *bounded) Write(p []byte) (int, error) {
	if b.buf.Len()+len(p) > b.max {
		b.over = true
		return 0, io.ErrShortWrite
	}
	return b.buf.Write(p)
}

func bad(code string) error { return wire.Fail(wire.Unavailable, code) }

// Call runs the process once. A crash, a late answer, an answer to something else and a malformed answer are all failures.
// After a failure the caller does not know whether the service acted. It must reconcile and never repeat blindly.
func (p Process) Call(ctx context.Context, method string, input, out any) error {
	if !filepath.IsAbs(p.Program) || p.NewID == nil || p.Timeout <= 0 || p.MaxBytes <= 0 {
		return wire.Fail(wire.Usage, "bridge_not_configured")
	}
	digest, err := wire.Digest(input)
	if err != nil {
		return wire.Fail(wire.Usage, "bridge_input_not_canonical")
	}
	timeout := p.Timeout
	if end, ok := ctx.Deadline(); ok {
		timeout = min(timeout, time.Until(end))
	}
	if timeout <= 0 || ctx.Err() != nil {
		return bad("service_not_asked")
	}
	id := p.NewID()
	body, err := wire.Canonical(call{CallSchema, id, method, p.Revision, digest, timeout.Milliseconds(), input})
	if err != nil {
		return wire.Fail(wire.Usage, "bridge_input_not_canonical")
	}
	if len(body) > p.MaxBytes {
		return wire.Fail(wire.Usage, "bridge_input_too_large")
	}
	ctx, cancel := context.WithTimeout(ctx, timeout)
	defer cancel()
	cmd := exec.CommandContext(ctx, p.Program, p.Args...)
	cmd.Env = append([]string{}, p.Env...)
	cmd.Dir = "/"
	cmd.Stdin = bytes.NewReader(append(body, '\n'))
	stdout := &bounded{max: p.MaxBytes}
	cmd.Stdout = stdout
	cmd.SysProcAttr = &syscall.SysProcAttr{Setpgid: true}
	// The whole group ends, so a child of the service cannot outlive the call.
	cmd.Cancel = func() error { return syscall.Kill(-cmd.Process.Pid, syscall.SIGKILL) }
	cmd.WaitDelay = time.Second
	err = cmd.Run()
	switch {
	case ctx.Err() != nil:
		return bad("service_timeout")
	case stdout.over:
		return bad("service_answer_too_large")
	case cmd.Process == nil:
		return bad("service_missing")
	case err != nil:
		return bad("service_crashed")
	}
	raw := bytes.TrimSuffix(stdout.buf.Bytes(), []byte{'\n'})
	var a answer
	if bytes.ContainsRune(raw, '\n') || wire.Decode(raw, &a) != nil || a.Schema != AnswerSchema || (a.Error == nil) == (a.Result == nil) {
		return bad("service_answer_malformed")
	}
	if a.ID != id || a.InputDigest != digest {
		return bad("service_answer_for_something_else")
	}
	if a.Error != nil {
		if _, ok := wire.Exit[a.Error.Kind]; !ok || a.Error.Kind == "ok" || !wire.IsReason(a.Error.Code) {
			return bad("service_answer_malformed")
		}
		return wire.Fail(a.Error.Kind, a.Error.Code)
	}
	if err := json.Unmarshal(a.Result, out, json.RejectUnknownMembers(true)); err != nil {
		return bad("service_answer_malformed")
	}
	return nil
}

// ErrNoAuthority is the refusal without a configured authority.
var ErrNoAuthority = wire.Fail(wire.Refused, "authority_not_connected")

// IsRefusal separates a decision against the request from a service that did not answer.
func IsRefusal(err error) bool {
	var e *wire.Error
	return errors.As(err, &e) && (e.Kind == wire.Refused || e.Kind == wire.Drift)
}
