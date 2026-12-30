package repair

import (
	"context"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/wire"
	"github.com/DeFiScoring/model/native/go/internal/worktree"
)

func TestNativeCancellationRetainsLeaseFailure(t *testing.T) {
	ctx, cancel := context.WithCancelCause(context.Background())
	cancel(wire.Fail(wire.Drift, "lease_lost"))
	kind, reason := nativeError(ctx, wire.Fail(wire.Unavailable, "call_cancelled"))
	if kind != "policy_denied" || reason != "lease_lost" {
		t.Fatalf("got %s %s", kind, reason)
	}
}

func TestNativeResultClassification(t *testing.T) {
	py := NativePlan{Runtime: NativePython}
	rs := NativePlan{Runtime: NativeRust}
	python := NativeTest{File: "tests/test_feature.py", Name: "test_value"}
	rust := NativeTest{File: "tests/exposure.rs", Name: "value"}
	const collect = "collecting ... collected 1 item\n"
	const failed = "============================== 1 failed in 0.02s ==============================\n"
	const passed = "============================== 1 passed in 0.02s ==============================\n"
	const rustFailed = "\ntest result: FAILED. 0 passed; 1 failed; 0 ignored; 0 measured; 1 filtered out; finished in 0.00s\n"
	for _, tc := range []struct {
		name              string
		plan              NativePlan
		test              NativeTest
		code              int64
		out, stderr, want string
	}{
		{"python assertion", py, python, 1, collect + "tests/test_feature.py::test_value FAILED [100%]\ntests/test_feature.py:4: in test_value\nE   AssertionError: synthetic-secret\nFAILED tests/test_feature.py::test_value - AssertionError: synthetic-secret\n" + failed, "", "assertion"},
		{"python rewritten assertion", py, python, 1, collect + "tests/test_feature.py::test_value FAILED [100%]\ntests/test_feature.py:4: in test_value\nE   assert 3 == 4\nFAILED tests/test_feature.py::test_value - assert 3 == 4\n" + failed, "", "assertion"},
		{"python wrong assertion file", py, python, 1, collect + "tests/test_feature.py::test_value FAILED [100%]\ntests/test_feature.py:4: in test_value\nfeature/amount.py:4: in amount\nE   assert 3 == 4\nFAILED tests/test_feature.py::test_value - assert 3 == 4\n" + failed, "", "environment"},
		{"python import", py, python, 4, "E   ModuleNotFoundError: No module named 'unavailable'\n", "", "missing_dependency"},
		{"python runtime error", py, python, 1, "FAILED tests/test_feature.py::test_value - OSError: error\n", "", "environment"},
		{"python wrong test", py, python, 0, collect + "tests/test_feature.py::test_other PASSED [100%]\n" + passed, "", "environment"},
		{"python skipped", py, python, 0, "tests/test_feature.py::test_value SKIPPED [100%]\n", "", "environment"},
		{"python green", py, python, 0, collect + "tests/test_feature.py::test_value PASSED [100%]\n" + passed, "", "passed"},
		{"python incomplete", py, python, 0, collect + "tests/test_feature.py::test_value PASSED [100%]\n", "", "environment"},
		{"rust assertion", rs, rust, 101, "running 1 test\ntest value ... FAILED\nthread 'value' panicked at tests/exposure.rs:4:5:\nassertion `left == right` failed\n  left: 3\n right: 4\n" + rustFailed, "", "assertion"},
		{"rust different panic", rs, rust, 101, "running 1 test\ntest value ... FAILED\nthread 'value' panicked at tests/exposure.rs:4:5:\nother panic\n" + rustFailed, "", "environment"},
		{"rust wrong assertion file", rs, rust, 101, "running 1 test\ntest value ... FAILED\nthread 'value' panicked at src/lib.rs:4:5:\nassertion failed: x\n" + rustFailed, "", "environment"},
		{"rust compile error", rs, rust, 101, "", "error[E0425]: cannot find function\n", "environment"},
		{"rust missing rustc", rs, rust, 101, "", "error: could not execute process `rustc -vV`\n", "missing_dependency"},
		{"rust disk limit", rs, rust, 101, "", "error: No space left on device (os error 28)\n", "resource_limit"},
	} {
		t.Run(tc.name, func(t *testing.T) {
			got := classifyNative(tc.plan, tc.test, worktree.Result{Status: "completed", ExitCode: &tc.code, Stdout: tc.out, Stderr: tc.stderr})
			if got.Kind != tc.want {
				t.Fatalf("kind %q, want %q", got.Kind, tc.want)
			}
			if (got.Signature != "") != (tc.want == "assertion") {
				t.Fatal("only the independently selected assertion may have a signature")
			}
		})
	}
}
