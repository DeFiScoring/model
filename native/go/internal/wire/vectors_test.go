package wire

import (
	"encoding/base64"
	"maps"
	"os"
	"slices"
	"strconv"
	"strings"
	"testing"
)

// The shared answers of #108. Every language must give them.
func sharedVectors(t *testing.T, name string) object {
	t.Helper()
	b, err := os.ReadFile("../../../../migration/contracts/vectors/" + name + ".v1.json")
	if err != nil {
		t.Fatal(err)
	}
	v, err := Parse(b)
	if err != nil {
		t.Fatal(err)
	}
	return v.(object)
}

// changed sets, or with a marker removes, the member that a JSON pointer names.
func changed(v any, path []string, to any) any {
	if len(path) == 0 {
		return to
	}
	remove := false
	if m, ok := to.(object); ok && len(path) == 1 && len(m) == 1 && m["$delete"] == true {
		remove = true
	}
	switch x := v.(type) {
	case object:
		x = maps.Clone(x)
		if remove {
			delete(x, path[0])
		} else {
			x[path[0]] = changed(x[path[0]], path[1:], to)
		}
		return x
	case []any:
		i, err := strconv.Atoi(path[0])
		if err != nil {
			panic(err)
		}
		x = slices.Clone(x)
		if i == len(x) {
			return append(x, changed(nil, path[1:], to))
		}
		x[i] = changed(x[i], path[1:], to)
		return x
	}
	panic("wire: a pointer into nothing")
}

func TestSharedDocuments(t *testing.T) {
	d := sharedVectors(t, "documents")
	for _, e := range list(d, "accepted") {
		c := e.(object)
		v, err := ParseStrict([]byte(str(c, "text")))
		if c["strict"] != nil {
			if CodeOf(err) != c["strict"] {
				t.Errorf("%s: %v, want %s", c["name"], err, c["strict"])
			}
			continue
		}
		old, err2 := Parse([]byte(str(c, "text")))
		if err != nil || err2 != nil {
			t.Errorf("%s: %v %v", c["name"], err, err2)
			continue
		}
		for _, x := range []any{v, old} {
			text, _ := Canonical(x)
			pretty, _ := Pretty(x)
			if string(text) != c["canonical"] || MustDigest(x) != c["digest"] || string(pretty) != c["pretty"] {
				t.Errorf("%s: %s", c["name"], text)
			}
		}
	}
	for _, e := range list(d, "refused") {
		c := e.(object)
		b, err := base64.StdEncoding.DecodeString(str(c, "base64"))
		if err != nil {
			t.Fatal(err)
		}
		if _, err := ParseStrict(b); CodeOf(err) != c["strict"] {
			t.Errorf("%s: %v, want %s", c["name"], err, c["strict"])
		}
		if _, err := Parse(b); err == nil {
			t.Errorf("%s: read as an old document", c["name"])
		}
	}
}

func TestSharedContracts(t *testing.T) {
	d, n := sharedVectors(t, "contracts"), 0
	same := func(what, name string, v any, want []any) {
		n++
		got := []any{}
		for _, p := range Problems(name, v) {
			got = append(got, p)
		}
		if !slices.Equal(got, want) {
			t.Errorf("%s %s: %v, want %v", name, what, got, want)
		}
	}
	for _, e := range list(d, "cases") {
		c := e.(object)
		v := obj(d, "samples")[str(c, "contract")]
		changes := obj(c, "changes")
		for _, at := range slices.Sorted(maps.Keys(changes)) {
			v = changed(v, strings.Split(at, "/")[1:], changes[at])
		}
		same(str(c, "name"), str(c, "contract"), v, list(c, "problems"))
	}
	for _, e := range list(sharedVectors(t, "messages"), "cases") {
		c := e.(object)
		same(str(c, "name"), str(c, "message"), c["value"], list(c, "problems"))
	}
	for _, e := range list(d, "decisions") {
		c := e.(object)
		q := obj(c, "ask")
		if _, reason := DecisionAllows(c["decision"], Asked{str(q, "kind"), str(q, "subjectKind"), q["subject"], str(q, "at")}); reason != c["reason"] {
			t.Errorf("%s: %s, want %s", c["name"], reason, c["reason"])
		}
	}
	for _, e := range list(d, "scopes") {
		c := e.(object)
		if InScope(str(c, "path"), strs(c["scopes"])) != c["inside"] {
			t.Errorf("scope: %v", c)
		}
	}
	for _, e := range list(sharedVectors(t, "times"), "cases") {
		c := e.(object)
		if ms, ok := UTCMillis(str(c, "text")); ok != (c["millis"] != nil) || ok && float64(ms) != c["millis"] {
			t.Errorf("%s: %d %v", c["text"], ms, ok)
		}
	}
	if n < 100 {
		t.Errorf("only %d contracts were compared", n)
	}
}
