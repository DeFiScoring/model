package engineering

import (
	"context"
	"regexp"
	"slices"
	"strings"
	"sync"

	"github.com/DeFiScoring/model/native/go/internal/repair"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// These probes run the finished patch in ways that its author did not choose. The code runs in a replica, without network and writes.

const (
	repeats  = 3
	maxParts = 12
)

// Change is one patch with what a probe needs to run it. Tests are the test files, the regression test first.
type Change struct {
	Name  string // repository
	Tree  repair.Tree
	Patch repair.Patch
	Tests []string
}

func (c Change) after() map[string]string { return repair.Patched(c.Tree, c.Patch) }

// each asks n questions at the same time and returns the first error in their order. The Runtime bounds the processes.
func each(n int, ask func(i int) error) error {
	errs := make([]error, n)
	var wg sync.WaitGroup
	for i := range n {
		wg.Go(func() { errs[i] = ask(i) })
	}
	wg.Wait()
	for _, err := range errs {
		if err != nil {
			return err
		}
	}
	return nil
}

// stateOf is what a run showed: the state of the file and of each test.
func stateOf(r repair.Run) string {
	rows := make([][2]string, len(r.Tests))
	for i, t := range r.Tests {
		rows[i] = [2]string{t.Name, string(t.State)}
	}
	return string(r.State) + wire.MustDigest(rows)
}

func resultsOf(ctx context.Context, tools repair.Toolchain, name string, files map[string]string, tests []string) (string, error) {
	out := make([]string, len(tests))
	err := repair.WithReplica(name, files, func(dir string) error {
		return each(len(tests), func(i int) error {
			out[i] = stateOf(tools.RunTestFile(ctx, dir, tests[i]))
			return nil
		})
	})
	if err == nil && ctx.Err() != nil {
		err = wire.Fail(wire.Unavailable, "cancelled")
	}
	return strings.Join(out, ","), err
}

// Stable runs the regression test again, several times. A result that changes is no evidence.
func Stable(ctx context.Context, tools repair.Toolchain, name string, files map[string]string, testFile string) (bool, error) {
	seen := make([]string, repeats)
	err := each(repeats, func(i int) (err error) {
		seen[i], err = resultsOf(ctx, tools, name, files, []string{testFile})
		return err
	})
	return !slices.ContainsFunc(seen, func(s string) bool { return s != seen[0] }), err
}

// Part is a place of a patch.
type Part struct {
	Path string `json:"path"`
	Line int    `json:"line"`
}

var codeFileRE = regexp.MustCompile(`\.[cm]?[jt]sx?$`)

// Unnoticed finds parts of the change that can be taken out without any test noticing. They are untested or not needed.
// left counts the parts that were not tried.
func Unnoticed(ctx context.Context, tools repair.Toolchain, c Change) (found []Part, left int, err error) {
	type variant struct {
		Part
		text string
	}
	var parts []variant
	for _, f := range c.Patch.Files {
		if repair.IsVerifier(f.Path) || !codeFileRE.MatchString(f.Path) {
			continue
		}
		before := c.Tree.Files[f.Path]
		list := repair.Hunks(before, f.After)
		for i, h := range list {
			text, err := repair.ApplyHunks(before, slices.Delete(slices.Clone(list), i, i+1))
			if err != nil {
				return nil, 0, err
			}
			parts = append(parts, variant{Part{f.Path, h.From + 1}, text})
		}
	}
	found, left = []Part{}, max(0, len(parts)-maxParts)
	parts = some(parts, maxParts)
	if len(parts) == 0 {
		return found, left, nil
	}
	results := make([]string, len(parts)+1)
	err = each(len(results), func(i int) (err error) {
		files := c.after()
		if i > 0 {
			files[parts[i-1].Path] = parts[i-1].text
		}
		results[i], err = resultsOf(ctx, tools, c.Name, files, c.Tests)
		return err
	})
	for i, p := range parts {
		if results[i+1] == results[0] {
			found = append(found, p.Part)
		}
	}
	return found, left, err
}
