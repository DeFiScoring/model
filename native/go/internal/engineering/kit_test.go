package engineering

import (
	"context"
	"os"
	"os/exec"
	"sync"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/repair"
)

var shared = sync.OnceValues(func() (Runtime, error) {
	program, err := exec.LookPath("node")
	if err != nil {
		return nil, err
	}
	return NewRuntime(context.Background(), program, &repair.Local{}, 4)
})

// runtimeOf is the Node of this machine. Where DSI_REQUIRE_NODE=1 is set, a missing one is a failure and not a skipped test.
func runtimeOf(t *testing.T) Runtime {
	t.Helper()
	rt, err := shared()
	if err == nil {
		return rt
	}
	if os.Getenv("DSI_REQUIRE_NODE") == "1" {
		t.Fatal("no Node program: ", err)
	}
	t.Skip("no Node program on this machine")
	return nil
}
