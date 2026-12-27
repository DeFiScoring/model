package repair

import (
	"cmp"
	"context"
	"os"
	"os/exec"
	"path/filepath"
	"reflect"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// node is the runtime of the product code under repair. The Go program does not need it, but these tests prove the real thing.
func node(t testing.TB) *Node {
	t.Helper()
	p, err := exec.LookPath("node")
	if err == nil {
		p, err = filepath.Abs(p)
	}
	if err != nil {
		if os.Getenv("DSI_REQUIRE_NODE") == "1" {
			t.Fatal("DSI_REQUIRE_NODE=1, but there is no node in PATH")
		}
		t.Skip("needs node in PATH to run JavaScript test files. Set DSI_REQUIRE_NODE=1 to make this a failure")
	}
	n, err := NewNode(t.Context(), p, &Local{})
	if err != nil {
		t.Fatal(err)
	}
	return n
}

func runIn(t *testing.T, tools Toolchain, files map[string]string, file string) (r Run) {
	t.Helper()
	if err := WithReplica("example/x", files, func(dir string) error {
		r = tools.RunTestFile(context.WithoutCancel(t.Context()), dir, file)
		return nil
	}); err != nil {
		t.Fatal(err)
	}
	return r
}

// Where the reports differ from the old ones, and why. The end of a run stays the same but for the last one, which is stricter.
var reportDiffers = map[string]string{
	"inspected":   "an error that writes its own description, and has a value that cannot be copied, arrives without its name and its stack",
	"uncloneable": "the own code of an error with a value that cannot be copied is lost. The codes of the system are read from the message",
	"many_causes": "an error that is its own cause is named once and without a stack",
	"prints":      "the old reporter lost a test when the test printed a text without a line end",
	"crash_after": "the exit code is 1 and not 7", "crash_red": "the exit code is 1 and not 7", "crash_async": "the exit code is 1 and not 7",
	"rejects_red": "a promise that the file itself rejects counts as a crash of the file, as a thrown error always did",
}

// The old program read the events of a test run with a reporter that was JavaScript. This one reads the event stream itself.
// Each case holds the old answer, so no difference between skipped, todo, cancelled, not run, failed in a hook, without tests and crashed is lost.
func TestReportsEqualTheOldReporter(t *testing.T) {
	t.Parallel()
	n := node(t)
	var v struct {
		Files map[string]string
		Cases []struct {
			Name     string
			Steady   bool
			Text     string
			Run      Run
			Failures []string
			Kind     string
			Reason   string
		}
	}
	load(t, "reports", &v)
	many(t, len(v.Cases))
	for _, c := range v.Cases {
		t.Run(c.Name, func(t *testing.T) {
			t.Parallel()
			r := runIn(t, n, overlay(v.Files, map[string]string{"test/x.test.mjs": c.Text}), "test/x.test.mjs")
			if c.Name != "rejects_red" {
				same(t, "end", []any{r.State, r.Reason}, []any{c.Run.State, c.Run.Reason})
			} else if r.State != Broken {
				t.Error("a file that failed outside of its tests gave a result")
			}
			digests := []string{}
			for _, s := range FailuresOf(r) {
				digests = append(digests, s.Digest)
			}
			k := Classify([]Run{r, r, r}, nil)
			tests, _ := wire.Canonical(r.Tests)
			old, _ := wire.Canonical(c.Run.Tests)
			got, want := []any{*cmp.Or(r.ExitCode, new(-1)), string(tests), digests, k.Kind, k.Reason}, []any{*cmp.Or(c.Run.ExitCode, new(-1)), string(old), c.Failures, c.Kind, c.Reason}
			if c.Steady {
				got, want = append(got, r.OutputDigest), append(want, c.Run.OutputDigest)
			}
			if why := reportDiffers[c.Name]; why == "" {
				same(t, "report", got, want)
			} else if reflect.DeepEqual(got, want) {
				t.Error("there is no difference any more:", why)
			}
		})
	}
}
