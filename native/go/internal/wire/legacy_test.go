package wire

import (
	"os"
	"path/filepath"
	"slices"
	"testing"
)

// The vectors hold what the first implementation gave at the revision in "source".
type vectors struct {
	Source    string `json:"source"`
	Canonical []struct {
		Value     string `json:"value"`
		Canonical string `json:"canonical"`
		Digest    string `json:"digest"`
		Pretty    string `json:"pretty"`
	} `json:"canonical"`
	Order     []string `json:"order"`
	Contracts []struct {
		Name     string   `json:"name"`
		Value    any      `json:"value"`
		Problems []string `json:"problems"`
	} `json:"contracts"`
	Scopes []struct {
		Path   string   `json:"path"`
		Scopes []string `json:"scopes"`
		In     bool     `json:"in"`
	} `json:"scopes"`
	Times []struct {
		Text   string `json:"text"`
		Millis *int64 `json:"millis"`
	} `json:"times"`
}

func load(t *testing.T) vectors {
	t.Helper()
	b, err := os.ReadFile("testdata/legacy.v1.json")
	if err != nil {
		t.Fatal(err)
	}
	var v vectors
	if err := Decode(b, &v); err != nil {
		t.Fatal(err)
	}
	if len(v.Canonical) < 300 || len(v.Contracts) < 1000 {
		t.Fatal("vectors are missing")
	}
	return v
}

func TestCanonicalBytesMatchTheFirstImplementation(t *testing.T) {
	v := load(t)
	for _, c := range v.Canonical {
		x, err := Parse([]byte(c.Value))
		if err != nil {
			t.Fatalf("%s: %v", c.Value, err)
		}
		b, err := Canonical(x)
		p, _ := Pretty(x)
		if err != nil || string(b) != c.Canonical || MustDigest(x) != c.Digest || string(p) != c.Pretty {
			t.Errorf("%s\n got %s\nwant %s", c.Value, b, c.Canonical)
		}
	}
	sorted := slices.Clone(v.Order)
	slices.Sort(sorted)
	if slices.Equal(sorted, v.Order) {
		t.Fatal("the vectors do not separate byte order from UTF-16 order")
	}
	slices.SortFunc(sorted, Compare)
	if !slices.Equal(sorted, v.Order) {
		t.Error("another order")
	}
}

func TestContractProblemsMatchTheFirstImplementation(t *testing.T) {
	v := load(t)
	bad := 0
	for _, c := range v.Contracts {
		if got := Problems(c.Name, c.Value); !slices.Equal(got, c.Problems) {
			if bad++; bad < 6 {
				t.Errorf("%s\n got %v\nwant %v", c.Name, got, c.Problems)
			}
		}
	}
	if bad > 0 {
		t.Errorf("%d of %d differ", bad, len(v.Contracts))
	}
	for _, c := range v.Scopes {
		if InScope(c.Path, c.Scopes) != c.In {
			t.Errorf("scope %q: want %v", c.Path, c.In)
		}
	}
	for _, c := range v.Times {
		ms, ok := UTCMillis(c.Text)
		if ok != (c.Millis != nil) || ok && ms != *c.Millis {
			t.Errorf("time %s: %d %v", c.Text, ms, ok)
		}
	}
}

func TestCopiesEqualTheSharedContracts(t *testing.T) {
	root := filepath.Join("..", "..", "..", "..", "contracts")
	files, err := filepath.Glob("schemas/*.json")
	if err != nil || len(files) != 7 {
		t.Fatal(files, err)
	}
	shared, _ := filepath.Glob(filepath.Join(root, "schemas", "*.json"))
	if len(shared) != len(files) {
		t.Errorf("contracts has %d schemas, the copy has %d", len(shared), len(files))
	}
	for _, f := range append(files, "exit-codes.v1.json") {
		a, err1 := os.ReadFile(f)
		b, err2 := os.ReadFile(filepath.Join(root, f))
		if err1 != nil || err2 != nil || string(a) != string(b) {
			t.Errorf("%s differs from contracts/", f)
		}
	}
}
