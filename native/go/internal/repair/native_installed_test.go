//go:build native_repair_tools

package repair

import (
	"bytes"
	"context"
	"errors"
	"os"
	"os/exec"
	"path"
	"path/filepath"
	"slices"
	"syscall"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/wire"
	"github.com/DeFiScoring/model/native/go/internal/worktree"
)

// This opt-in test uses real pinned test executables on authored synthetic data,
// behind a protocol stand-in. It makes no claim about kernel jail enforcement.
func TestNativeInstalledRehearsal(t *testing.T) {
	for _, lang := range []string{NativePython, NativeRust} {
		t.Run(lang, func(t *testing.T) {
			programs := map[string]string{"/usr/bin/true": "/usr/bin/true"}
			switch lang {
			case NativePython:
				programs["/usr/bin/python3"] = os.Getenv("DSI_REPAIR_TEST_PYTHON")
			case NativeRust:
				programs["/usr/bin/cargo"] = os.Getenv("DSI_REPAIR_TEST_CARGO")
				programs["/usr/bin/rustc"] = os.Getenv("DSI_REPAIR_TEST_RUSTC")
			}
			for _, exe := range programs {
				if !filepath.IsAbs(exe) {
					t.Fatal("set absolute paths to the pinned synthetic rehearsal tools")
				}
			}
			p, files, changes := nativeFixture(lang)
			scratch := t.TempDir()
			peer := &nativePeer{t: t}
			peer.reply = func(ctx context.Context, argv []string, in map[string]any) (_ worktree.Result, err error) {
				replica, err := os.MkdirTemp(scratch, "fresh-")
				if err != nil {
					return worktree.Result{}, err
				}
				defer func() { err = errors.Join(err, os.RemoveAll(replica)) }()
				input := map[string]string{}
				for key, content := range files {
					input[key] = content
				}
				for _, c := range in["changes"].([]worktree.Change) {
					input[c.Path] = *c.Content
				}
				if err := writeFiles(replica, input); err != nil {
					return worktree.Result{}, err
				}
				if in["cwd"] != "/work" || programs[argv[0]] == "" {
					return worktree.Result{}, wire.Fail(wire.Refused, "command_not_allowed")
				}
				args := slices.Clone(argv[1:])
				for i, arg := range args {
					if arg == `build.rustc="/usr/bin/rustc"` {
						args[i] = `build.rustc="` + programs["/usr/bin/rustc"] + `"`
					}
				}
				runCtx, stop := context.WithTimeout(ctx, 15*time.Second)
				defer stop()
				cmd := exec.CommandContext(runCtx, programs[argv[0]], args...)
				cmd.Dir = replica
				cmd.Env = []string{"PATH=/usr/bin:/bin", "HOME=" + path.Join(replica, "home"), "LANG=C.UTF-8", "TZ=UTC"}
				var stdout, stderr bytes.Buffer
				cmd.Stdout, cmd.Stderr = &stdout, &stderr
				from := time.Now()
				runErr := cmd.Run()
				var exit *exec.ExitError
				if runErr != nil && !errors.As(runErr, &exit) {
					return worktree.Result{}, runErr
				}
				out := complete(int64(cmd.ProcessState.ExitCode()), stdout.String())
				out.Stderr = stderr.String()
				usage := map[string]any{"wall_ms": time.Since(from).Milliseconds()}
				if stats, ok := cmd.ProcessState.SysUsage().(*syscall.Rusage); ok {
					usage["memory_peak_bytes"] = int64(stats.Maxrss) * 1024
				}
				out.Receipt = map[string]any{"usage": usage}
				return out, nil
			}
			report, patch := nativeSynthetic(t, p, files, changes, peer, nil)
			if report.Kind != "regression_corrected" || patch == nil || !sameNativeTreeArms(peer.fixedTrees) {
				t.Fatalf("%s", mustNativeJSON(t, report))
			}
			// A second independent digest and exact normalized classification
			// are available without recording test output.
			t.Log(string(mustNativeJSON(t, report)))
			entries, err := os.ReadDir(scratch)
			if err != nil || len(entries) != 0 {
				t.Fatalf("offline synthetic process left a replica: %v %v", entries, err)
			}
		})
	}
}
