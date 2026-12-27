package wire

import (
	"errors"
	"io"
	"regexp"

	"github.com/DeFiScoring/model/contracts"
)

func isEOF(err error) bool { return errors.Is(err, io.EOF) }

// Kind selects a shared exit code.
type Kind string

// The kinds of contracts/exit-codes.v1.json.
const (
	Failed      Kind = "failed"
	Usage       Kind = "usage"
	Refused     Kind = "refused"
	Drift       Kind = "drift"
	Abstained   Kind = "abstained"
	Unavailable Kind = "unavailable"
	Internal    Kind = "internal"
)

// Exit maps a kind to its process exit code. "ok" is 0.
var Exit = func() map[Kind]int {
	var doc struct {
		Schema string `json:"schema"`
		Codes  map[Kind]struct {
			Exit    int    `json:"exit"`
			Meaning string `json:"meaning"`
		} `json:"codes"`
	}
	file, err := contracts.Files.ReadFile("exit-codes.v1.json")
	if err != nil {
		panic(err)
	}
	if err := Decode(file, &doc); err != nil || doc.Schema != "dsi.exit-codes.v1" {
		panic("wire: exit codes are damaged")
	}
	out := map[Kind]int{}
	for k, v := range doc.Codes {
		out[k] = v.Exit
	}
	return out
}()

// Error is a typed failure. Detail is human text and must not hold a secret or raw input.
type Error struct {
	Kind   Kind
	Code   string
	Detail string
}

func (e *Error) Error() string {
	if e.Detail == "" {
		return e.Code
	}
	return e.Code + ": " + e.Detail
}

// Is makes errors.Is(err, wire.Fail(kind, code)) compare the kind and the code only.
func (e *Error) Is(target error) bool {
	var t *Error
	return errors.As(target, &t) && t.Kind == e.Kind && t.Code == e.Code
}

// Fail makes a typed failure.
func Fail(kind Kind, code string, detail ...string) *Error {
	if _, ok := Exit[kind]; !ok || kind == "ok" {
		panic("wire: unknown failure kind")
	}
	e := &Error{Kind: kind, Code: code}
	if len(detail) > 0 {
		e.Detail = detail[0]
	}
	return e
}

// CodeOf is the stable code of an error, or "internal_error" for anything untyped, whose text may hold raw input.
func CodeOf(err error) string {
	var e *Error
	if errors.As(err, &e) {
		return e.Code
	}
	return "internal_error"
}

// Line is what a program prints for an error: "KIND: CODE" or "KIND: CODE: DETAIL". The text of an untyped error can hold raw input, so it stays out.
func Line(err error) string {
	var e *Error
	if errors.As(err, &e) {
		return string(e.Kind) + ": " + e.Error()
	}
	return string(Internal) + ": " + CodeOf(err)
}

// ExitCode is the process exit code for an error.
func ExitCode(err error) int {
	if err == nil {
		return Exit["ok"]
	}
	var e *Error
	if errors.As(err, &e) {
		return Exit[e.Kind]
	}
	return Exit[Internal]
}

var reasonForm = regexp.MustCompile(`^[a-z][a-z0-9_]{0,79}$`)

// IsReason tells whether a text has the form of a reason code.
func IsReason(s string) bool { return reasonForm.MatchString(s) }
