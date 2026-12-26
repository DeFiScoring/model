package main

import (
	"bytes"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

func TestExitCodes(t *testing.T) {
	for _, c := range []struct {
		args []string
		code int
	}{{nil, 2}, {[]string{"nope"}, 2}, {[]string{"operations", "states"}, 0}, {[]string{"operations", "nope"}, 2}} {
		var out, errs bytes.Buffer
		if got := run(t.Context(), c.args, wire.IO{Out: &out, Err: &errs}); got != c.code || (out.Len() > 0) != (c.code == 0) || (errs.Len() > 0) != (c.code != 0) {
			t.Errorf("%v: %d %q %q", c.args, got, out.String(), errs.String())
		}
	}
}
