package wire

import (
	"errors"
	"fmt"
	"testing"
)

func TestAnErrorLineNamesTheKindAndNoRawText(t *testing.T) {
	for want, err := range map[string]error{
		"usage: target_required":                     Fail(Usage, "target_required"),
		"unavailable: index_missing: build it first": Fail(Unavailable, "index_missing", "build it first"),
		"drift: unknown_revision":                    fmt.Errorf("raw input: %w", Fail(Drift, "unknown_revision")),
		"internal: internal_error":                   errors.New("raw input"),
	} {
		if got := Line(err); got != want {
			t.Errorf("%q, want %q", got, want)
		}
	}
}
