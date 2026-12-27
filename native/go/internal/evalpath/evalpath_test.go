package evalpath

import (
	"bytes"
	"encoding/json"
	"maps"
	"os"
	"slices"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

func TestTheThreeCopiesOfTheRulesAreEqual(t *testing.T) {
	t.Parallel()
	for _, other := range []string{"../../../python/dsi_intelligence/core/evaluation-rules.v1.json", "../../../rust/crates/dsi-isolation/data/evaluation-rules.v1.json"} {
		// A checkout can have the Go part only. Then the tests of the other languages compare.
		if b, err := os.ReadFile(other); err == nil && !bytes.Equal(b, file) {
			t.Error(other, "has other rules")
		}
	}
	if Digest() != wire.SHA256Hex(file) {
		t.Error("the digest is not that of the file")
	}
}

func TestDamagedRulesStopTheProgram(t *testing.T) {
	t.Parallel()
	change := func(f func(map[string]any)) []byte {
		var v map[string]any
		if err := json.Unmarshal(file, &v); err != nil {
			t.Fatal(err)
		}
		f(v)
		b, err := json.Marshal(v)
		if err != nil {
			t.Fatal(err)
		}
		return b
	}
	compile(change(func(map[string]any) {}))
	exception := func(k string, x any) func(map[string]any) {
		return func(v map[string]any) { v["exceptions"].([]any)[0].(map[string]any)[k] = x }
	}
	for name, data := range map[string][]byte{
		"no file": nil, "half a file": file[:len(file)/2], "another schema": change(func(v map[string]any) { v["schema"] = "x" }), "no version": change(func(v map[string]any) { v["version"] = 0 }),
		"no pattern": change(func(v map[string]any) { v["held"] = []any{} }), "an empty pattern": change(func(v map[string]any) { v["held"] = []any{""} }),
		"a bad pattern": change(func(v map[string]any) { v["held"] = []any{"("} }), "a new field": change(func(v map[string]any) { v["also_open"] = []any{"x"} }),
		"an exception for everything": change(exception("prefix", "")), "an exception without a purpose": change(exception("purpose", "")), "an exception without an owner": change(exception("owner", 0)),
	} {
		func() {
			defer func() {
				if recover() == nil {
					t.Error(name, "is accepted")
				}
			}()
			compile(data)
		}()
	}
}

func TestAnotherLetterIsAnotherName(t *testing.T) {
	t.Parallel()
	for _, p := range []string{"an\u017fwers/x", "b\u0130ind/x", "x/\uff45\uff56\uff41\uff4c/a.md"} {
		if Held(p) {
			t.Error(p)
		}
	}
	if !Held("docs/evaluation\\a.md") || Held("docs/evaluation/a.md") {
		t.Error("only the exact spelling of the exception is open")
	}
}

func TestTheSameBytesAreHeldUnderEveryName(t *testing.T) {
	t.Parallel()
	e := func(path, oid, kind string, size int64) gitread.Entry {
		return gitread.Entry{Path: path, OID: oid, Type: kind, Bytes: size, ValidPath: true}
	}
	tree := []gitread.Entry{e("eval/a.json", "a", "blob", 3), e("src/b.json", "a", "blob", 3), e("eval/empty", "e", "blob", 0), e("src/c", "c", "blob", 9), e("blind/sub", "s", "commit", -1)}
	if got := Blobs(tree); !maps.Equal(got, map[string]bool{"a": true}) {
		t.Error(got)
	}
	got := Paths(map[string]string{"eval/a.json": "one", "src/b.json": "one", "eval/empty": "", "src/__init__.py": "", "src/c": "two"})
	if want := []string{"eval/a.json", "eval/empty", "src/b.json"}; !slices.Equal(slices.Sorted(maps.Keys(got)), want) {
		t.Error(got)
	}
}

func BenchmarkHeld(b *testing.B) {
	paths := []string{"src/risk/score.mjs", "native/python/eval/a.py", strings.Repeat("folder/", 12) + "name.go"}
	for b.Loop() {
		for _, p := range paths {
			Held(p)
		}
	}
}
