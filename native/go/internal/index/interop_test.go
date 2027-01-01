package index

import (
	"encoding/json/jsontext"
	json "encoding/json/v2"
	"flag"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

var record = flag.Bool("record-interop", false, "write the current testdata/interop fixture again")

// The file in testdata is what another program reads. native/python/tests/assistant/test_native_index.py answers questions from it
// without the Go program, so a change of the stored form fails here first. A new extractor version needs a new file.
func TestTheStoredFormThatOtherProgramsRead(t *testing.T) {
	t.Parallel()
	r := newRepo(t)
	const risk = "native/rust/crates/dsi-fin/src/risk.rs"
	first := with(with(mixed, goFixture), tree{"native/app/evals/cases.py": "def secret_case(): ...\n", "native/app/app/ns/user.py": "def use(gate):\n    gate.close()\n"})
	second := tree{risk: strings.ReplaceAll(mixed[risk].(string), "health()", "healthy()"), "native/rust/crates/dsi-fin/src/lib.rs": "pub mod risk;\nmod util;\npub use risk::{healthy as health, Health};\npub use util::round;\n"}
	second["queue/worker.go"], second["queue/renamed.go"] = nil, first["queue/worker.go"]
	type revision struct {
		Files  tree   `json:"files"`
		Commit string `json:"commit"`
		Index  *Index `json:"index"`
		Facts  any    `json:"facts"`
	}
	var got []revision
	for _, files := range []tree{first, second} {
		b := r.build(r.commit(files))
		b.Index.Extractor.Digest = strings.Repeat("0", 64) // it follows every change of the source text
		got = append(got, revision{files, b.Index.Commit, b.Index, b.Facts})
	}
	data, err := json.Marshal(map[string]any{"schema": "dsi.test-index.v1", "revisions": got}, json.Deterministic(true), jsontext.WithIndent(" "))
	if err != nil {
		t.Fatal(err)
	}
	file := filepath.Join("testdata", "interop.v"+got[0].Index.Extractor.Version+".json")
	if *record {
		if err := os.WriteFile(file, append(data, '\n'), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	want, err := os.ReadFile(file)
	if err != nil {
		t.Fatal(err)
	}
	if string(want) != string(data)+"\n" {
		t.Error("the stored form differs from the recorded one")
	}
}
