package repair

import (
	"os"
	"regexp"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/orchestration"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

var (
	historyTime   = regexp.MustCompile(`"at":"[^"]*"`)
	historyDigest = regexp.MustCompile(`"digest":"[0-9a-f]{64}","row"`)
)

// Whole reports, byte for byte, except for what has to differ: times, the command line of a check, the environment, the digest of the
// sealed candidate, and the answers of the comparison of behavior, which is not a part of this package.
func TestWholeReportsEqualTheOldOnes(t *testing.T) {
	t.Parallel()
	n := node(t)
	var v struct {
		Cases map[string]struct {
			Broken, Extra map[string]string
			Good          bool
			TestFile      string  `json:"test_file"`
			TestName      *string `json:"test_name"`
			Regression    *string
			CI            *CI
			Scope         orchestration.Scope
			Budget        orchestration.Budget
			Report        map[string]any
			History       string
		}
	}
	load(t, "repairs", &v)
	if len(v.Cases) != 10 {
		t.Fatal(len(v.Cases))
	}
	for name, c := range v.Cases {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			f := seeded(t, n, c.Broken, c.Extra)
			if !c.Good {
				f.Good = nil
			}
			f.TestFile, f.TestName, f.Regression, f.CI, f.Scope, f.Budget, f.History = c.TestFile, c.TestName, c.Regression, c.CI, c.Scope, c.Budget, t.TempDir()
			r := mustRepair(t, f.Options)
			r.Questions = r.Questions[:min(1, len(r.Questions))]
			x, err := wire.Parse([]byte(jsonOf(t, r)))
			if err != nil {
				t.Fatal(err)
			}
			if receipt, ok := x.(map[string]any)["receipt"].(map[string]any); ok {
				for _, k := range []string{"started_at", "finished_at", "id", "subject", "environment"} {
					delete(receipt, k)
				}
				for _, one := range receipt["checks"].([]any) {
					if m := one.(map[string]any); m["argv"] != nil {
						m["argv"] = []any{"node"}
					}
				}
			}
			got, want := x.(map[string]any), c.Report
			for k := range want {
				if a, b := jsonOf(t, got[k]), jsonOf(t, want[k]); a != b {
					t.Errorf("%s:\n got %.1500s\nwant %.1500s", k, a, b)
				}
			}
			same(t, "members", sortedKeys(got), sortedKeys(want))
			history, err := os.ReadFile(historyFile(f.History))
			if err != nil {
				t.Fatal(err)
			}
			same(t, "history", historyDigest.ReplaceAllString(historyTime.ReplaceAllString(strings.TrimSpace(string(history)), `"at":""`), `"row"`), strings.TrimSpace(c.History))
		})
	}
}
