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

func TestAnErrorNamesItsKindAndTheOption(t *testing.T) {
	for want, args := range map[string][]string{
		"usage: invalid_random\n":    {"evaluate", "--random", "x"},
		"usage: invalid_variants\n":  {"evaluate", "--variants", "-1"},
		"usage: invalid_first\n":     {"evaluate", "--first", "1000000"},
		"usage: invalid_arguments\n": {"evaluate", "--none", "1"},
		"usage: input_required\n":    {"ci"},
	} {
		var out, errs bytes.Buffer
		if code := run(t.Context(), append([]string{"operations"}, args...), wire.IO{Out: &out, Err: &errs}); code != 2 || errs.String() != want {
			t.Errorf("%v: %d %q", args, code, errs.String())
		}
	}
}

func TestTheEngineerCommandNamesItsEvaluation(t *testing.T) {
	for _, args := range [][]string{{"engineer"}, {"engineer", "nope"}} {
		var out, errs bytes.Buffer
		if code := run(t.Context(), args, wire.IO{Out: &out, Err: &errs}); code != 2 || errs.String() != "usage: expected_families_template_check_prepare_or_evaluate\n" {
			t.Errorf("%v: %d %q", args, code, errs.String())
		}
	}
}
