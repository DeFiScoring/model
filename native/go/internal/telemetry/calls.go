// Package telemetry records what the engineering services did, and turns such records into a report.
//
// A record says which step or call it was, how long it took, how it ended and how large it was. It never holds a question, an answer,
// a path or the text of an error.
package telemetry

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json/jsontext"
	"errors"
	"log/slog"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Names of the two kinds of record. orchestration.LogTransitions writes the first one.
const (
	taskRecord = "task"
	callRecord = "call"
)

// Call is the record of one request to a service.
type Call struct {
	At         string
	Request    string // new for each call
	Task       string // or ""
	Method     string
	Outcome    string // ok, refused or failed
	Code       string // of a refusal or failure
	WaitedMS   int64  // for a free place, before the request
	DurationMS int64  // of the request itself
	BytesIn    int64  // canonical size of the question
	BytesOut   int64  // canonical size of the answer
}

// LogCalls writes each record as one structured line.
func LogCalls(l *slog.Logger) func(Call) {
	return func(c Call) {
		level := slog.LevelInfo
		if c.Outcome != "ok" {
			level = slog.LevelWarn
		}
		l.LogAttrs(context.Background(), level, callRecord, slog.String("at", c.At), slog.String("request", c.Request), slog.String("task", c.Task), slog.String("method", c.Method),
			slog.String("outcome", c.Outcome), slog.String("code", c.Code), slog.Int64("waited_ms", c.WaitedMS), slog.Int64("duration_ms", c.DurationMS), slog.Int64("bytes_in", c.BytesIn), slog.Int64("bytes_out", c.BytesOut))
	}
}

type taskKey struct{}

// WithTask names the task that the calls of a context belong to.
func WithTask(ctx context.Context, task string) context.Context {
	return context.WithValue(ctx, taskKey{}, task)
}

// Checked is an answer that can say itself that the service did not do what was asked, for example with an exit code.
type Checked interface{ Failure() error }

// Observed passes calls on to another caller, at most a fixed number at the same time, and records each one.
type Observed struct {
	next    bridge.Caller
	places  chan struct{}
	clock   func() int64
	observe func(Call)
}

// Observe wraps a caller. atOnce bounds the calls that run at the same time. clock gives milliseconds. Several goroutines can call
// observe.
func Observe(next bridge.Caller, atOnce int, clock func() int64, observe func(Call)) *Observed {
	return &Observed{next, make(chan struct{}, max(1, atOnce)), clock, observe}
}

func stopped(ctx context.Context) error {
	if errors.Is(ctx.Err(), context.DeadlineExceeded) {
		return wire.Fail(wire.Unavailable, "deadline_exceeded")
	}
	return wire.Fail(wire.Unavailable, "call_cancelled")
}

// Call waits for a free place, asks once and records the end.
func (o *Observed) Call(ctx context.Context, method string, input, out any) (err error) {
	id := make([]byte, 8)
	_, _ = rand.Read(id) // it never fails
	task, _ := ctx.Value(taskKey{}).(string)
	c := Call{At: wire.FormatUTC(o.clock()), Request: "call." + hex.EncodeToString(id), Task: task, Method: method, Outcome: "ok"}
	from := time.Now()
	var asked time.Time
	defer func() {
		if asked.IsZero() {
			c.WaitedMS = time.Since(from).Milliseconds()
		} else {
			c.WaitedMS, c.DurationMS = asked.Sub(from).Milliseconds(), time.Since(asked).Milliseconds()
		}
		if err != nil {
			c.Outcome, c.Code = "failed", wire.CodeOf(err)
			if bridge.IsRefusal(err) {
				c.Outcome = "refused"
			}
		}
		o.observe(c)
	}()
	question, err := wire.Canonical(input)
	if err != nil {
		return wire.Fail(wire.Usage, "not_json")
	}
	c.BytesIn = int64(len(question))
	// With a free place and an ended context, select takes either one.
	if ctx.Err() != nil {
		return stopped(ctx)
	}
	select {
	case o.places <- struct{}{}:
		defer func() { <-o.places }()
	case <-ctx.Done():
		return stopped(ctx)
	}
	asked = time.Now()
	var answer jsontext.Value
	if err := o.next.Call(ctx, method, input, &answer); err != nil {
		return err
	}
	c.BytesOut = int64(len(answer))
	if wire.Decode(answer, out) != nil {
		return wire.Fail(wire.Unavailable, "answer_malformed")
	}
	if x, ok := out.(Checked); ok {
		return x.Failure()
	}
	return nil
}
