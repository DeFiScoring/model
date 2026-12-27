// Package bridge connects the Go services to the Rust authority and the Python services through bounded local processes.
//
// It speaks version 1 of the shared process protocol (migration/contracts/README.md, #108) and gives the same failure codes as the
// reference clients. A process that answers is not thereby authorized to decide anything: only the authority grants an action, and
// Go never replaces it. Without a configured service every request is refused.
//
// Remote speaks the commands of the authority service (migration/security/authority/README.md, #114):
//
//   - Authority: an actor opens a session with a signed request. A step then takes one grant with authorize and redeem right before it
//     starts, check while it runs, and settle afterwards. The service names the operations. One that it does not know is refused.
//   - Leases: the write lease of a worktree. The service gives the fencing token.
//   - Decisions: the signed decision of a person or a reviewer. Verify only reads. Begin uses the decision up, Ready asks once more right
//     before the change, and Finish says how it ended. After a lost answer, Outcome and Reconcile tell what the service knows.
//
// This package holds no rule of the service. It asks, reads the answer strictly and refuses one that is incomplete or about something
// else. A service that is stopping counts as stopped. Grants and approvals exist only as answers of the service.
package bridge

import (
	"bufio"
	"bytes"
	"context"
	"errors"
	"io"
	"time"

	json "encoding/json/v2"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

const (
	// MaxLine is the largest message in bytes, with its line break.
	MaxLine = 8 * 1024 * 1024
	// MaxDeadline is the longest time for one request.
	MaxDeadline = time.Hour

	request  = "process-request"
	response = "process-response"
)

// Caller asks one command of a service. The output is decoded into out, and an unknown member is refused.
type Caller interface {
	Call(ctx context.Context, command string, input, out any) error
}

func bad(code string) error { return wire.Fail(wire.Unavailable, code) }

// encodeLine checks our own message with the same rules as a foreign one.
func encodeLine(name string, message map[string]any) ([]byte, error) {
	if err := wire.AssertContract(name, message); err != nil {
		return nil, err
	}
	text, err := wire.Canonical(message)
	if err != nil {
		return nil, wire.Fail(wire.Usage, "not_json")
	}
	if len(text) >= MaxLine {
		return nil, wire.Fail(wire.Usage, "message_too_large")
	}
	return append(text, '\n'), nil
}

// readMessage returns the next message, or io.EOF at the end of the stream. The reader needs a buffer of MaxLine.
func readMessage(r *bufio.Reader, name string) (map[string]any, error) {
	data, err := r.ReadSlice('\n')
	switch {
	case errors.Is(err, bufio.ErrBufferFull) || errors.Is(err, io.EOF) && len(data) >= MaxLine:
		return nil, wire.Fail(wire.Usage, "message_too_large")
	case errors.Is(err, io.EOF) && len(data) == 0:
		return nil, io.EOF
	case errors.Is(err, io.EOF):
		return nil, wire.Fail(wire.Usage, "message_truncated")
	case err != nil:
		return nil, bad("stream_unreadable")
	}
	v, err := wire.ParseStrict(data)
	if err != nil {
		return nil, err
	}
	if err := wire.AssertContract(name, v); err != nil {
		return nil, err
	}
	return v.(map[string]any), nil
}

// readAnswer accepts exactly one response, and only to this request.
func readAnswer(data []byte, id, digest string) (map[string]any, error) {
	r := bufio.NewReaderSize(bytes.NewReader(data), MaxLine)
	m, err := readMessage(r, response)
	if errors.Is(err, io.EOF) {
		return nil, bad("peer_gave_no_answer")
	}
	if err != nil {
		return nil, err
	}
	if _, err := r.ReadByte(); err == nil {
		return nil, wire.Fail(wire.Usage, "answer_repeated")
	}
	if m["id"] != id || m["input_digest"] != digest {
		return nil, wire.Fail(wire.Usage, "answer_for_another_request")
	}
	return m, nil
}

// decode puts an output into a typed value.
func decode(v, out any) error {
	b, err := wire.Canonical(v)
	if err != nil {
		return bad("answer_malformed")
	}
	if err := json.Unmarshal(b, out, json.RejectUnknownMembers(true)); err != nil {
		return bad("answer_malformed")
	}
	return nil
}

// ErrNoAuthority is the refusal without a configured authority.
var ErrNoAuthority = wire.Fail(wire.Refused, "authority_not_connected")

// IsRefusal separates a decision against the request from a service that did not answer or answered nonsense.
func IsRefusal(err error) bool {
	var e *wire.Error
	return errors.As(err, &e) && (e.Kind == wire.Refused || e.Kind == wire.Drift)
}
