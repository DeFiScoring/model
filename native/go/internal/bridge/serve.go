package bridge

import (
	"bufio"
	"context"
	"errors"
	"io"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Handler answers one command. The context ends at the deadline of the request.
type Handler func(ctx context.Context, input any) (any, error)

// Serve answers requests in order until the input ends. The first malformed message ends the stream, because nothing after it can
// be trusted. A failure without a type is reported as internal, so its text never leaves the process.
func Serve(ctx context.Context, in io.Reader, out io.Writer, handlers map[string]Handler) error {
	r, seen := bufio.NewReaderSize(in, MaxLine), map[string]bool{}
	for {
		m, err := readMessage(r, request)
		if errors.Is(err, io.EOF) {
			return nil
		}
		if err != nil {
			return err
		}
		id, _ := m["id"].(string)
		if seen[id] {
			return wire.Fail(wire.Usage, "request_repeated")
		}
		seen[id] = true
		answer := map[string]any{"schema": "dsi.process-response.v1", "id": id, "input_digest": m["input_digest"], "output": nil, "output_digest": nil, "error": nil}
		line, err := handle(ctx, m, handlers, answer)
		if err != nil {
			kind, code := wire.Kind(wire.Internal), "unexpected"
			var typed *wire.Error
			if errors.As(err, &typed) && typed.Kind != "ok" {
				kind, code = typed.Kind, wire.CodeOf(err)
			}
			answer["output"], answer["output_digest"], answer["error"] = nil, nil, map[string]any{"kind": string(kind), "code": code}
			if line, err = encodeLine(response, answer); err != nil {
				return err
			}
		}
		if _, err := out.Write(line); err != nil {
			return bad("stream_closed")
		}
	}
}

func handle(ctx context.Context, m map[string]any, handlers map[string]Handler, answer map[string]any) ([]byte, error) {
	name, _ := m["command"].(string)
	h, ok := handlers[name]
	if !ok {
		return nil, wire.Fail(wire.Usage, "unknown_command")
	}
	ms, _ := m["deadline_ms"].(float64)
	ctx, cancel := context.WithTimeout(ctx, time.Duration(ms)*time.Millisecond)
	defer cancel()
	v, err := h(ctx, m["input"])
	if err != nil {
		return nil, err
	}
	output, err := wire.Generic(v)
	if err != nil {
		return nil, wire.Fail(wire.Internal, "output_not_json")
	}
	digest, err := wire.Digest(output)
	if err != nil {
		return nil, wire.Fail(wire.Internal, "output_not_json")
	}
	answer["output"], answer["output_digest"] = output, digest
	return encodeLine(response, answer)
}
