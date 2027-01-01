//go:build authority && isolation

package repair

import (
	"os"
	"path/filepath"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/bridge/servicetest"
	"github.com/DeFiScoring/model/native/go/internal/orchestration"
)

// Run only on a disposable Linux host with a registered, complete native image.
// The same image digest must be used for both plans and the sandbox authority.
func TestNativeRegisteredJail(t *testing.T) {
	programs := [][2]string{
		{"/usr/bin/python3", os.Getenv("DSI_REPAIR_JAIL_PYTHON")},
		{"/usr/bin/rustc", os.Getenv("DSI_REPAIR_JAIL_RUSTC")},
		{"/usr/bin/cargo", os.Getenv("DSI_REPAIR_JAIL_CARGO")},
		{"/usr/bin/cc", os.Getenv("DSI_REPAIR_JAIL_CC")},
	}
	if os.Geteuid() != 0 || !nativeDigest.MatchString(os.Getenv("DSI_ISOLATION_DIGEST")) {
		t.Skip("requires root on a disposable host and the registered native image digest")
	}
	for _, tool := range programs {
		if !filepath.IsAbs(tool[1]) {
			t.Skip("requires the operator's root-owned native image programs")
		}
	}
	for _, runtime := range []string{NativePython, NativeRust} {
		t.Run(runtime, func(t *testing.T) {
			world := servicetest.New(t)
			authority := world.Remote("worker")
			h := nativeHarness{
				authority: authority, leases: authority, writer: orchestration.Actor(servicetest.Writer),
				lead: orchestration.Actor(servicetest.Host), stepTimeout: 60 * time.Second,
				runner: func(repo string) bridge.Caller {
					process := world.Runner(repo)
					for _, tool := range programs {
						process.Args = append(process.Args, "--program", tool[0]+"="+tool[1])
					}
					return process
				},
			}
			plan, files, changes := nativeFixture(runtime)
			plan.RunnerDigest = os.Getenv("DSI_ISOLATION_DIGEST")
			report, patch := h.run(t, plan, files, changes, nil)
			if report.Kind != "regression_corrected" || patch == nil || report.Cleanup != "removed" {
				t.Fatalf("%s", mustNativeJSON(t, report))
			}
			t.Log(string(mustNativeJSON(t, report)))
			entries, err := os.ReadDir(world.Place("runner"))
			if err != nil || len(entries) != 0 {
				t.Fatalf("registered runner left state: %v %v", entries, err)
			}
		})
	}
}
