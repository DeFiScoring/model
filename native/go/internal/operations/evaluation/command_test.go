package evaluation_test

import (
	"bytes"
	"encoding/json/v2"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/operations/evaluation"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

func command(t *testing.T, args ...string) (int, []byte) {
	t.Helper()
	var out, errs bytes.Buffer
	code, err := evaluation.Command.Run(t.Context(), args, wire.IO{In: strings.NewReader(""), Out: &out, Err: &errs, Env: func(string) string { return "" }})
	if err != nil {
		return wire.ExitCode(err), nil
	}
	return code, out.Bytes()
}

func TestCommandLine(t *testing.T) {
	t.Parallel()
	code, out := command(t, "states")
	var s struct {
		States map[string]string `json:"states"`
	}
	if err := json.Unmarshal(out, &s); code != 0 || err != nil || len(s.States) != 22 {
		t.Fatal(code, err, len(s.States))
	}
	code, out = command(t, "evaluate", "--variants", "0", "--random", "2", "--baseline", "1")
	var r struct {
		Workflows int `json:"workflows"`
	}
	if err := json.Unmarshal(out, &r); code != 0 || err != nil || r.Workflows != 2 {
		t.Fatal(code, err, r)
	}
	if code, _ = command(t, "evaluate", "--variants", "0", "--random", "0", "--baseline", "0"); code != 1 {
		t.Fatal("no workflow is not a pass", code)
	}
	// The report of an earlier run can be compared, and one of another plan is not a pass.
	file := filepath.Join(t.TempDir(), "before.json")
	if err := os.WriteFile(file, out, 0o600); err != nil {
		t.Fatal(err)
	}
	if code, out = command(t, "evaluate", "--variants", "0", "--random", "1", "--baseline", "0", "--previous", file); code != 1 || !bytes.Contains(out, []byte(`"comparable": false`)) {
		t.Fatal(code, string(out))
	}
	missing := filepath.Join(t.TempDir(), "nothing")
	for _, bad := range [][]string{
		{}, {"merge"}, {"evaluate", "--variants", "-1"}, {"evaluate", "--variants", "101"}, {"evaluate", "--force"}, {"evaluate", "--authority", "live"}, {"evaluate", "--previous", missing}, {"evaluate", "more"},
		{"ci"}, {"ci", "--input", missing}, {"ci", "--input", file}, {"states", "--x"},
	} {
		if code, _ := command(t, bad...); code != 2 {
			t.Error(bad, code)
		}
	}
}

func TestCommandReadsRecordedCI(t *testing.T) {
	t.Parallel()
	head := strings.Repeat("a", 40)
	input := func(state string) string {
		log := evaluation.Logs["unit"].Text
		b, err := wire.Canonical(map[string]any{
			"head": head, "required": []any{map[string]any{"name": "Check", "workflow": "ci.yml"}}, "tree": []any{"test/app/main.test.mjs"},
			"logs": []any{map[string]any{"check": "Check", "workflow": "ci.yml", "text": log}},
			"ci": map[string]any{"schema": "dsi.ci-verdict.v1", "result": "passed", "sha": head, "event": "pull_request", "gaps": []any{}, "mixed_outcomes": []any{},
				"checks": []any{map[string]any{"name": "Check", "workflow": "ci.yml", "state": state, "extra": 1}}},
		})
		if err != nil {
			t.Fatal(err)
		}
		file := filepath.Join(t.TempDir(), state+".json")
		if err := os.WriteFile(file, b, 0o600); err != nil {
			t.Fatal(err)
		}
		return file
	}
	if code, out := command(t, "ci", "--input", input("passed")); code != 0 || !bytes.Contains(out, []byte(`"analysis": null`)) {
		t.Fatal(code, string(out))
	}
	code, out := command(t, "ci", "--input", input("failed"))
	if code != 1 || !bytes.Contains(out, []byte(`"kind": "unit_test"`)) || bytes.Contains(out, []byte("not ok")) {
		t.Fatal(code, string(out))
	}
}
