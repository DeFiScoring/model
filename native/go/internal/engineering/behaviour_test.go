package engineering

import (
	"os"
	"path/filepath"
	"regexp"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/repair"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

const (
	testAt = "test/x.test.mjs"
	codeAt = "src/x.mjs"
)

func compareCode(t *testing.T, before, after, call string) Behaviour {
	t.Helper()
	files := map[string]string{"package.json": `{"type":"module"}`, codeAt: before, testAt: "import test from \"node:test\";\nimport * as x from \"../src/x.mjs\";\ntest(\"t\", async () => { await " + call + "; });\n"}
	blob := "a"
	b, err := Compare(t.Context(), runtimeOf(t), Change{"example/x", repair.Tree{Files: files}, repair.Patch{Files: []repair.PatchFile{{Path: codeAt, After: after, BeforeBlob: &blob}}}, []string{testAt}})
	if err != nil {
		t.Fatal(err)
	}
	return b
}

func matches(t *testing.T, b Behaviour, pattern string) {
	t.Helper()
	if len(b.Found) == 0 || !regexp.MustCompile(pattern).MatchString(b.Found[0].Text) {
		t.Errorf("no %q in %s", pattern, show(b))
	}
}

func TestADifferenceThatNoTestCoversIsShown(t *testing.T) {
	t.Parallel()
	sort, call := "export const sorted = (l) => [...l].sort((a, b) => a - b);\n", "x.sorted([3, 1, 2])"
	same := compareCode(t, sort, "export function sorted(list) {\n  return list.toSorted((a, b) => a - b);\n}\n", call)
	if len(same.Found) != 0 || same.Compared <= 10 {
		t.Errorf("equal code raises a question: %s", show(same))
	}
	matches(t, compareCode(t, sort, "export const sorted = (l) => l.sort((a, b) => a - b);\n", call), "changes the objects of its caller")
	matches(t, compareCode(t, "export const last = (l) => l.at(-1) ?? null;\n", "export const last = (l) => { if (!l.length) throw new RangeError('empty'); return l.at(-1); };\n", "x.last([3, 1, 2])"),
		`now fails for \d+ inputs that worked.*last\(\[\]\) gives null before and throws RangeError: empty now`)
}

func TestChanceLateAnswersAndInputsWithoutACopy(t *testing.T) {
	t.Parallel()
	chance := "export const f = (a) => a + Math.random();\n"
	if b := compareCode(t, chance, "export const f = (a) => { const r = Math.random(); return a + r; };\n", "x.f(1)"); len(b.Found) != 0 {
		t.Error(show(b))
	}
	matches(t, compareCode(t, chance, "export const f = (a) => a + Math.random() + 1;\n", "x.f(1)"), "another answer")
	never := "let n = 0;\nexport const f = () => (n += 1);\n"
	matches(t, compareCode(t, never, never+"// More.\n", "x.f(1)"), "never the same")
	matches(t, compareCode(t, "export const f = async (a) => a;\n", "export const f = (a) => (a > 1 ? new Promise(() => {}) : a);\n", "x.f(1)"), "throws no answer now")
	for _, call := range []string{"x.f({ get: () => 1 })", "Promise.resolve()"} {
		matches(t, compareCode(t, "export const f = (a) => a.get();\n", "export const f = (a) => a.get() + 0;\n", call), "could not be compared")
	}
}

func TestTheComparisonCannotWriteStartAProcessOrReachOutside(t *testing.T) {
	t.Parallel()
	dir := t.TempDir()
	outside, _ := wire.Canonical(filepath.Join(dir, "written"))
	secret, _ := wire.Canonical(filepath.Join(dir, "secret"))
	if err := os.WriteFile(filepath.Join(dir, "secret"), []byte("x"), 0o600); err != nil {
		t.Fatal(err)
	}
	evil := "import { readFileSync, writeFileSync } from \"node:fs\";\nimport { spawnSync } from \"node:child_process\";\nexport const f = (a) => { try { writeFileSync(" + string(outside) + ", \"x\"); return \"wrote\"; } catch {} try { spawnSync(\"true\"); return \"ran\"; } catch {} try { readFileSync(" + string(secret) + "); return \"read\"; } catch { return a; } };\n"
	if b := compareCode(t, "export const f = (a) => a;\n", evil, "x.f(1)"); len(b.Found) != 0 || b.Compared == 0 {
		t.Error(show(b))
	}
	if _, err := os.Stat(filepath.Join(dir, "written")); err == nil {
		t.Error("the code wrote a file")
	}
}

func TestCodeThatNeverEndsLeavesAQuestion(t *testing.T) {
	t.Parallel()
	slow := *runtimeOf(t).(*node)
	slow.timeout = 2 * time.Second
	before, after := "export const f = (n) => { while (n > 5) ; return n; };\n", "export const f = (n) => { while (n > 5) ; return n + 0; };\n"
	tree, patch := patchOf(t, map[string]string{"package.json": `{"type":"module"}`, codeAt: before, testAt: "import { f } from \"../src/x.mjs\";\nf(1);\n"}, map[string]string{codeAt: after})
	b, err := Compare(t.Context(), &slow, Change{"example/x", tree, patch, []string{testAt}})
	if err != nil || b.Compared != 0 {
		t.Fatal(err, show(b))
	}
	matches(t, b, "^The comparison of the old and the new code did not finish")
}

func TestParityOfTheComparison(t *testing.T) {
	t.Parallel()
	var v struct {
		Source string `json:"source"`
		Cases  []struct {
			Files     map[string]string `json:"files"`
			After     map[string]string `json:"after"`
			Tests     []string          `json:"tests"`
			Behaviour struct {
				Found []struct {
					Path *string `json:"path"`
					Text string  `json:"text"`
				} `json:"found"`
				Compared int `json:"compared"`
			} `json:"behaviour"`
			Unnoticed struct {
				Found      []Part `json:"found"`
				NotChecked int    `json:"not_checked"`
			} `json:"unnoticed"`
		} `json:"cases"`
	}
	load(t, "behaviour.v1.json", &v)
	rt := runtimeOf(t)
	for i, c := range v.Cases {
		t.Run("", func(t *testing.T) {
			t.Parallel()
			tree, patch := patchOf(t, c.Files, c.After)
			change := Change{"example/workshop", tree, patch, c.Tests}
			got, err := Compare(t.Context(), rt, change)
			want := Behaviour{[]Seen{}, c.Behaviour.Compared}
			for _, f := range c.Behaviour.Found {
				want.Found = append(want.Found, Seen{*f.Path, f.Text})
			}
			if err != nil || !same(got, want) {
				t.Errorf("case %d: %v\n got %s\nwant %s", i, err, show(got), show(want))
			}
			parts, left, err := Unnoticed(t.Context(), rt, change)
			if err != nil || !same(parts, c.Unnoticed.Found) || left != c.Unnoticed.NotChecked {
				t.Errorf("case %d: parts %v %s %d, want %s %d", i, err, show(parts), left, show(c.Unnoticed.Found), c.Unnoticed.NotChecked)
			}
		})
	}
}
