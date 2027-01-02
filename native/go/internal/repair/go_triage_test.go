package repair

import (
	"bytes"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

func TestRepairDispatchesGoTriageWithoutOpeningAuthority(t *testing.T) {
	t.Parallel()
	cmd := command(func(wire.Env) (*connection, error) {
		t.Fatal("read-only triage opened an authority connection")
		return nil, nil
	})
	log := `{"Action":"start","Package":"example.invalid/fixture"}
{"Action":"skip","Package":"example.invalid/fixture"}
`
	args := []string{"triage-go", "--name", "example/fixture", "--commit", "1234567890abcdef1234567890abcdef12345678",
		"--workflow", ".github/workflows/native-go.yml", "--run-id", "42", "--attempt", "1",
		"--package", "example.invalid/fixture", "--exit-code", "0"}
	var report bytes.Buffer
	code, err := cmd.Run(t.Context(), args, wire.IO{In: strings.NewReader(log), Out: &report})
	if err != nil || code != 0 || !bytes.Contains(report.Bytes(), []byte(`"outcome": "no_tests"`)) {
		t.Fatalf("unexpected triage result %d, %v: %s", code, err, &report)
	}
}
