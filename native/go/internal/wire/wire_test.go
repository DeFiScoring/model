package wire

import (
	"errors"
	"math"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strings"
	"testing"
)

func TestCanonicalRefusesWhatItWouldChange(t *testing.T) {
	for name, v := range map[string]any{"nan": math.NaN(), "infinity": math.Inf(1), "large integer": int64(1<<53 + 1), "not utf-8": "a\xff", "not utf-8 in a struct": struct{ A string }{"\xff"}, "function": func() {}} {
		if b, err := Canonical(v); err == nil {
			t.Errorf("%s: %s", name, b)
		}
	}
	for _, s := range []string{`{"a":1,"a":2}`, `9007199254740993`, `100000000000000000000001`, `1e999`, `[1] 2`, `{"a":}`, "\"\xff\"", ``, `"\ud800"`, strings.Repeat("[", 5000)} {
		if v, err := Parse([]byte(s)); err == nil {
			t.Errorf("%.20q was read as %v", s, v)
		}
	}
	for in, want := range map[string]string{`100000000000000000000000`: `1e+23`, `9007199254740992`: `9007199254740992`, `1.0`: `1`, `-0`: `0`} {
		v, err := Parse([]byte(in))
		if b, _ := Canonical(v); err != nil || string(b) != want {
			t.Errorf("%s: %s %v", in, b, err)
		}
	}
	type row struct {
		A *int     `json:"a"`
		B []string `json:"b"`
		C string   `json:"c,omitzero"`
	}
	if b, err := Canonical(row{}); err != nil || string(b) != `{"a":null,"b":[]}` {
		t.Errorf("%s %v", b, err)
	}
	var r row
	if err := Decode([]byte(`{"a":1,"b":[],"d":1}`), &r); err == nil {
		t.Error("an unknown member was accepted")
	}
}

func TestErrorsSelectSharedExitCodes(t *testing.T) {
	for kind, want := range map[Kind]int{Failed: 1, Usage: 2, Refused: 3, Drift: 4, Abstained: 5, Unavailable: 6, Internal: 70} {
		if got := ExitCode(Fail(kind, "x")); got != want {
			t.Errorf("%s: %d", kind, got)
		}
	}
	if ExitCode(nil) != 0 || ExitCode(errors.New("raw input")) != 70 || CodeOf(errors.New("raw input")) != "internal_error" {
		t.Error("an untyped error must be internal")
	}
	if e := Fail(Drift, "a", "b"); !errors.Is(e, Fail(Drift, "a")) || errors.Is(e, Fail(Usage, "a")) || e.Error() != "a: b" {
		t.Error("comparison of failures")
	}
}

func env(m map[string]string) Env { return func(k string) string { return m[k] } }

func TestStateStaysOutsideEveryCheckout(t *testing.T) {
	dir := t.TempDir()
	repo := filepath.Join(dir, "repo")
	if out, err := exec.Command("git", "init", "-q", repo).CombinedOutput(); err != nil {
		t.Fatal(string(out))
	}
	if err := os.Symlink(repo, filepath.Join(dir, "link")); err != nil {
		t.Fatal(err)
	}
	for _, home := range []string{repo, filepath.Join(repo, "a", "b"), filepath.Join(dir, "link", "x")} {
		if _, err := StoreDir("tasks", env(map[string]string{"DSI_HOME": home})); CodeOf(err) != "state_dir_inside_checkout" {
			t.Errorf("%s: %v", home, err)
		}
	}
	ok := env(map[string]string{"DSI_HOME": filepath.Join(dir, "home")})
	got, err := StoreDir("tasks", ok)
	if err != nil {
		t.Fatal(err)
	}
	if info, err := os.Stat(got); err != nil || info.Mode().Perm() != 0o700 {
		t.Error("the store must belong to its owner only")
	}
	for _, name := range []string{"blind", "x", "../x"} {
		if _, err := StoreDir(name, ok); CodeOf(err) != "unknown_store" {
			t.Errorf("%s: %v", name, err)
		}
	}
}

func TestDecisionAllowsOnlyTheExactSubjectInTime(t *testing.T) {
	var d map[string]any
	for _, c := range load(t).Contracts {
		if c.Name == "decision" && len(c.Problems) == 0 {
			d = c.Value.(map[string]any)
			break
		}
	}
	subject := map[string]any{"a": 1}
	set := func(k string, v any) map[string]any {
		out := map[string]any{}
		for x, y := range d {
			out[x] = y
		}
		out["subject"] = map[string]any{"kind": "patch", "digest": MustDigest(subject)}
		out["outcome"], out["decided_at"], out["expires_at"] = "allow", "2026-01-01T00:00:00Z", "2026-01-02T00:00:00Z"
		if k != "" {
			out[k] = v
		}
		return out
	}
	kind := d["kind"].(string)
	for _, c := range []struct {
		d    any
		q    Asked
		want string
	}{
		{set("", nil), Asked{kind, "patch", subject, "2026-01-01T00:00:00Z"}, "allowed"},
		{set("", nil), Asked{kind, "patch", subject, "2026-01-02T00:00:00Z"}, "decision_expired"},
		{set("", nil), Asked{kind, "patch", subject, "2025-12-31T23:59:59Z"}, "not_yet_valid"},
		{set("", nil), Asked{kind, "patch", map[string]any{"a": 2}, "2026-01-01T00:00:00Z"}, "subject_changed"},
		{set("", nil), Asked{kind, "release", subject, "2026-01-01T00:00:00Z"}, "subject_changed"},
		{set("", nil), Asked{"other", "patch", subject, "2026-01-01T00:00:00Z"}, "wrong_decision_kind"},
		{set("outcome", "deny"), Asked{kind, "patch", subject, "2026-01-01T00:00:00Z"}, "not_allowed"},
		{set("extra", 1), Asked{kind, "patch", subject, "2026-01-01T00:00:00Z"}, "invalid_decision"},
		{set("", nil), Asked{kind, "patch", subject, "now"}, "invalid_time"},
		{nil, Asked{kind, "patch", subject, "2026-01-01T00:00:00Z"}, "invalid_decision"},
	} {
		if ok, why := DecisionAllows(c.d, c.q); why != c.want || ok != (why == "allowed") {
			t.Errorf("got %s, want %s", why, c.want)
		}
	}
}

func TestHygiene(t *testing.T) {
	var o Ownership
	if err := Decode([]byte(`{"schema":"dsi.ownership.v1","paths":[{"prefix":"a/","issue":1},{"prefix":"a/b/","issue":2},{"prefix":"f","issue":3}]}`), &o); err != nil || o.Check() != nil {
		t.Fatal(err)
	}
	for path, want := range map[string]int{"a/x": 1, "a/b/x": 2, "f": 3, "f/x": 0, "ab": 0} {
		if o.OwnerOf(path) != want {
			t.Errorf("%s: %d", path, o.OwnerOf(path))
		}
	}
	found := CheckFiles(o, []File{{"a/x", "100644", "AKIA" + strings.Repeat("A", 16)}, {"q", "120000", ""}, {"a/Node_Modules/x", "100644", ""}, {"a/private/x", "100644", "-----BEGIN " + "PRIVATE KEY-----"}, {"a/ok", "100644", "text"}})
	var got []string
	for _, f := range found {
		got = append(got, f.Path+" "+f.Problem)
	}
	want := []string{"a/Node_Modules/x installed_package", "a/private/x private_key", "a/private/x private_path", "a/x aws_access_key", "q no_owner", "q symlink_or_submodule"}
	if !slices.Equal(got, want) {
		t.Errorf("%q", got)
	}
}

func FuzzParseAndWriteAgree(f *testing.F) {
	f.Add([]byte(`{"a":[1,2.5e-9,"é"],"b":null}`))
	f.Fuzz(func(t *testing.T, data []byte) {
		v, err := Parse(data)
		if err != nil {
			return
		}
		b, err := Canonical(v)
		if err != nil {
			t.Fatal(err)
		}
		again, err := Parse(b)
		if err != nil {
			t.Fatal(err)
		}
		if c, _ := Canonical(again); string(c) != string(b) {
			t.Fatalf("%s became %s", b, c)
		}
	})
}
