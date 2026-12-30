package repair

import (
	"context"
	"errors"
	"path"
	"regexp"
	"strings"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/wire"
	"github.com/DeFiScoring/model/native/go/internal/worktree"
)

func nativeError(ctx context.Context, err error) (kind, reason string) {
	var stopped *wire.Error
	switch {
	case errors.As(context.Cause(ctx), &stopped):
		err = stopped // The scheduler cancels the caller when a lease is lost.
	case errors.Is(ctx.Err(), context.DeadlineExceeded):
		return "timeout", "rehearsal_deadline"
	case errors.Is(ctx.Err(), context.Canceled):
		return "cancelled", "request_cancelled"
	}
	code := wire.CodeOf(err)
	switch code {
	case "deadline_exceeded", "step_timeout", "timed_out", "wall_limit":
		return "timeout", code
	case "call_cancelled", "cancelled", "caller_gone", "aborted":
		return "cancelled", code
	case "lease_expired", "lease_not_current", "lease_lost", "lease_not_active", "lease_not_held", "lease_for_something_else", "stale_fencing_token", "revision_changed":
		return "policy_denied", code
	case "cgroup_remove_failed", "workspace_cleanup_failed", "process_cleanup_failed", "worktree_not_removed":
		return "cleanup_failed", code
	case "peer_not_asked", "peer_not_started", "peer_failed", "stream_unreadable", "host_refused", "probe_failed", "runner_not_connected", "runner_not_qualified", "cgroup_unavailable":
		return "isolation_unavailable", code
	}
	var typed *wire.Error
	if errors.As(err, &typed) && typed.Kind == wire.Refused {
		// Native patch problems are local fixed vocabulary. Other policy
		// responses can contain untrusted text and are not copied.
		switch code {
		case "candidate_file_budget", "candidate_path_not_allowed", "candidate_content_not_allowed",
			"candidate_empty_patch", "candidate_too_many_lines", "candidate_edit_to_verifier",
			"candidate_restricted_file", "candidate_outside_write_scope", "candidate_too_many_files",
			"halted", "session_expired", "tree_mismatch", "job_for_something_else":
			return "policy_denied", code
		default:
			return "policy_denied", "request_refused"
		}
	}
	return "environment", "runner_or_replica_error"
}

func (n NativeRehearsal) check(ctx context.Context, tree *worktree.Tree, phase string, test NativeTest, argv []string, version string) NativeCheck {
	out := NativeCheck{Phase: phase, File: test.File, Test: test.Name}
	if ctx.Err() != nil {
		out.Kind, out.Reason = nativeError(ctx, ctx.Err())
		return out
	}
	remaining := int64(15_000)
	if deadline, ok := ctx.Deadline(); ok {
		// Leave room for setup, reply and cleanup in the process protocol.
		remaining = min(remaining, time.Until(deadline).Milliseconds()-5_000)
	}
	if remaining < 100 {
		out.Kind, out.Reason = "timeout", "rehearsal_deadline"
		return out
	}
	limits := map[string]int64{
		"wall_ms": remaining, "cpu_ms": 12_000, "memory_bytes": 512 * 1_048_576,
		"processes": 32, "tmp_bytes": 32 * 1_048_576, "file_bytes": 32 * 1_048_576, "output_bytes": 32_768,
	}
	r, err := tree.Execute(ctx, n.Runner, worktree.Command{Argv: argv, Dir: path.Join("/work", n.Plan.Directory), Limits: limits, Forget: true})
	if err != nil {
		out.Kind, out.Reason = nativeError(ctx, err)
		return out
	}
	if r.Receipt["runner_digest"] != n.Plan.RunnerDigest {
		out.Kind, out.Reason = "policy_denied", "runner_pin_mismatch"
		return out
	}
	if !nativeReceipt(r, limits) {
		out.Kind, out.Reason = "isolation_unavailable", "runner_receipt_mismatch"
		return out
	}
	if test.Name == "" {
		switch {
		case phase == "toolchain" && deref(r.Code) == "setup_failed":
			out.Kind, out.Reason = "missing_dependency", "native_tool_cannot_start"
		case r.Status == "completed" && r.ExitCode != nil && *r.ExitCode != 0 && phase == "toolchain":
			out.Kind, out.Reason = "missing_dependency", "native_tool_not_available"
		case r.Status == "completed" && r.ExitCode != nil && *r.ExitCode == 0:
			out.Kind = "passed"
			if version != "" && strings.TrimSpace(r.Stdout) != version {
				out.Kind, out.Reason = "policy_denied", "native_tool_version_mismatch"
			}
		default:
			c := classifyNative(n.Plan, test, r)
			out.Kind, out.Reason = c.Kind, c.Reason
		}
	} else {
		c := classifyNative(n.Plan, test, r)
		out.Kind, out.Reason, out.Signature = c.Kind, c.Reason, c.Signature
	}
	out.TreeDigest = r.TreeDigest
	out.OutputDigest = wire.MustDigest([]string{wire.SHA256Hex([]byte(r.Stdout)), wire.SHA256Hex([]byte(r.Stderr))})
	if usage, ok := r.Receipt["usage"].(map[string]any); ok {
		out.WallMS = nativeCount(usage["wall_ms"])
		out.MemoryPeakBytes = nativeCount(usage["memory_peak_bytes"])
	}
	return out
}

func nativeCount(value any) *int64 {
	// The bridge represents generic JSON numbers as float64. Sandbox usage is
	// bounded well below the exact integer limit of that representation.
	if n, ok := value.(float64); ok && n >= 0 && n <= 1<<53 && n == float64(int64(n)) {
		return new(int64(n))
	}
	if n, ok := value.(int64); ok && n >= 0 {
		return &n
	}
	return nil
}

func nativeReceipt(r worktree.Result, limits map[string]int64) bool {
	m := r.Receipt
	if m["schema"] != "dsi.sandbox-result.v2" || m["status"] != r.Status ||
		m["stdout_digest"] != wire.SHA256Hex([]byte(r.Stdout)) || m["stderr_digest"] != wire.SHA256Hex([]byte(r.Stderr)) ||
		m["base_digest"] != r.TreeDigest || m["ok"] != (r.Status == "completed" && r.ExitCode != nil && *r.ExitCode == 0) ||
		len(r.Stdout) > int(limits["output_bytes"]) || len(r.Stderr) > int(limits["output_bytes"]) {
		return false
	}
	if code, ok := m["code"].(string); (r.Code != nil) != ok || r.Code != nil && *r.Code != code || !ok && m["code"] != nil {
		return false
	}
	for key, expected := range map[string]*int64{"exit_code": r.ExitCode, "exit_signal": r.ExitSignal} {
		value := nativeCount(m[key])
		if (expected == nil) != (value == nil) || expected != nil && *expected != *value || value == nil && m[key] != nil {
			return false
		}
	}
	used, ok := m["limits"].(map[string]any)
	for key, expected := range limits {
		actual := nativeCount(used[key])
		if !ok || actual == nil || *actual != expected {
			return false
		}
	}
	return true
}

var (
	pythonPassed  = regexp.MustCompile(`(?m)^=+ 1 passed in [0-9.]+s =+$`)
	pythonFailed  = regexp.MustCompile(`(?m)^=+ 1 failed in [0-9.]+s =+$`)
	rustAssertion = regexp.MustCompile("^assertion (?:failed:|`[^\\n]+` failed(?:[: ]|$))")
)

func classifyNative(p NativePlan, test NativeTest, r worktree.Result) NativeCheck {
	say := func(kind, reason string) NativeCheck { return NativeCheck{Kind: kind, Reason: reason} }
	switch r.Status {
	case "cancelled":
		err := wire.Fail(wire.Refused, deref(r.Code))
		kind, reason := nativeError(context.Background(), err)
		return say(kind, reason)
	case "limit":
		switch deref(r.Code) {
		case "wall_limit":
			return say("timeout", "wall_limit")
		case "cpu_limit", "memory_limit", "output_limit":
			return say("resource_limit", *r.Code)
		default:
			return say("resource_limit", "sandbox_limit_reached")
		}
	case "refused":
		return say("isolation_unavailable", "sandbox_did_not_start")
	case "completed":
		if r.Truncated {
			return say("resource_limit", "output_limit")
		}
		if r.ExitCode == nil || r.ExitSignal != nil {
			return say("environment", "native_runner_interrupted")
		}
	default:
		return say("isolation_unavailable", "sandbox_status_unknown")
	}

	if *r.ExitCode != 0 {
		if nativeDependencyMissing(r.Stdout, r.Stderr) {
			return say("missing_dependency", "native_dependency_unavailable")
		}
		if strings.Contains(r.Stderr, "No space left on device") || strings.Contains(r.Stdout, "OSError: [Errno 28] No space left on device") {
			return say("resource_limit", "sandbox_storage_exhausted")
		}
	}
	var assertion string
	file := pathRelative(p.Directory, test.File)
	switch p.Runtime {
	case NativePython:
		id := file + "::" + test.Name
		output := "\n" + r.Stdout
		if !strings.Contains(output, "\ncollecting ... collected 1 item\n") {
			return say("environment", "no_exact_test_outcome")
		}
		if *r.ExitCode == 0 && pythonPassed.MatchString(output) && strings.Contains(output, "\n"+id+" PASSED ") {
			return say("passed", "")
		}
		if *r.ExitCode == 1 && pythonFailed.MatchString(output) && strings.Contains(output, "\n"+id+" FAILED ") {
			location := regexp.MustCompile(`(?m)^` + regexp.QuoteMeta(file) + `:[0-9]+: in ` + regexp.QuoteMeta(test.Name) +
				`\n(?:[ \t]+[^\n]*\n)?E +(assert |AssertionError(?::|$))`)
			for line := range strings.SplitSeq(r.Stdout, "\n") {
				if summary, ok := strings.CutPrefix(line, "FAILED "+id+" - "); ok &&
					(strings.HasPrefix(summary, "assert ") || strings.HasPrefix(summary, "AssertionError")) &&
					location.MatchString(r.Stdout) {
					assertion = summary
				}
			}
		}
	case NativeRust:
		output := "\n" + r.Stdout
		if !strings.Contains(output, "\nrunning 1 test\n") {
			return say("environment", "no_exact_test_outcome")
		}
		if *r.ExitCode == 0 && strings.Contains(output, "\ntest "+test.Name+" ... ok\n") &&
			strings.Contains(output, "\ntest result: ok. 1 passed; 0 failed; 0 ignored;") {
			return say("passed", "")
		}
		if *r.ExitCode == 101 && strings.Contains(output, "\ntest "+test.Name+" ... FAILED\n") &&
			strings.Contains(output, "\ntest result: FAILED. 0 passed; 1 failed; 0 ignored;") {
			lines := strings.Split(r.Stdout, "\n")
			location := regexp.MustCompile(`^thread '[^']+' (?:\([0-9]+\) )?panicked at ` + regexp.QuoteMeta(file) + `:[0-9]+:[0-9]+:$`)
			for i := 0; i+1 < len(lines); i++ {
				if location.MatchString(lines[i]) && rustAssertion.MatchString(lines[i+1]) {
					assertion = strings.Join(lines[i+1:min(i+4, len(lines))], "\n")
					break
				}
			}
		}
	}
	if assertion == "" {
		return say("environment", "no_exact_test_outcome")
	}
	c := say("assertion", "independent_assertion_failed")
	c.Signature = wire.MustDigest([]string{p.Runtime, test.File, test.Name, strings.TrimSpace(assertion)})
	return c
}

func pathRelative(dir, file string) string {
	if dir == "." {
		return file
	}
	return strings.TrimPrefix(file, dir+"/")
}

func nativeDependencyMissing(stdout, stderr string) bool {
	for _, line := range []string{"ModuleNotFoundError:", "No module named pytest", "could not execute process `rustc", "could not execute process `/usr/bin/rustc", "linker `cc` not found", "no matching package named"} {
		if strings.Contains(stdout, line) || strings.Contains(stderr, line) {
			return true
		}
	}
	return false
}
