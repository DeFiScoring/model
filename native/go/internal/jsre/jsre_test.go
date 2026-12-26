package jsre

import (
	"slices"
	"testing"
)

func TestECMAScriptMeaning(t *testing.T) {
	for _, c := range []struct {
		pattern, flags, text string
		want                 []string
	}{
		{`a$`, "", "a\n", nil},
		{`a$`, "m", "a\na\r", []string{"a", "a"}},
		{`^b`, "m", "a\nb\rb", []string{"b", "b"}},
		{`^b`, "", "a\nb", nil},
		{`.+`, "", "ab\u2028c\rd", []string{"ab", "c", "d"}},
		{`.+`, "s", "a\nb", []string{"a\nb"}},
		{`\w+`, "", "é1 b", []string{"1", "b"}},
		{`\d`, "", "٣4", []string{"4"}},
		{`\s`, "", "a\u00a0b\ufeffc", []string{"\u00a0", "\ufeff"}},
		{`(?<!x)y`, "", "xy y", []string{"y"}},
		{`(?<=é)b(?=c)`, "", "ébc bc", []string{"b"}},
		{`[^]b`, "", "\nb", []string{"\nb"}},
		{`[.$^[]`, "", "a.b$c^d[", []string{".", "$", "^", "["}},
		{`\bab`, "", "éab xab", []string{"ab"}},
		{`a\B.`, "", "aé ab", []string{"ab"}},
		{`[\b]`, "", "a\b", []string{"\b"}},
		{`TOKEN`, "i", "token", []string{"token"}},
		{`\.\$`, "", "a.$", []string{".$"}},
	} {
		var got []string
		for _, m := range Compile(c.pattern, c.flags).FindAll(c.text) {
			got = append(got, m.Text)
		}
		if !slices.Equal(got, c.want) {
			t.Errorf("/%s/%s on %q: got %q, want %q", c.pattern, c.flags, c.text, got, c.want)
		}
	}
}

func TestOffsetsAreBytes(t *testing.T) {
	m := Compile(`(z)?(b)`, "").Find("é😀b")
	if m.Start != 6 || m.End != 7 || m.Groups[1].Start != -1 || m.Groups[2].Text != "b" {
		t.Fatalf("%+v", m)
	}
	if got := Compile(`é(.)`, "").Replace("éa éb", func(m Match) string { return "<" + m.Groups[1].Text + ">" }); got != "<a> <b>" {
		t.Fatal(got)
	}
	if got := Compile(`,\s*`, "").Split("a, b,c"); !slices.Equal(got, []string{"a", "b", "c"}) {
		t.Fatal(got)
	}
}
