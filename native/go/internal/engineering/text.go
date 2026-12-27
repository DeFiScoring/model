package engineering

import (
	"slices"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// isSpace is the white space of the first implementation, which counts a no-break space and U+FEFF.
func isSpace(r rune) bool {
	switch {
	case r >= 9 && r <= 13, r == ' ', r == 0xa0, r == 0x1680, r >= 0x2000 && r <= 0x200a, r == 0x2028, r == 0x2029, r == 0x202f, r == 0x205f, r == 0x3000, r == 0xfeff:
		return true
	}
	return false
}

func trim(s string) string { return strings.TrimFunc(s, isSpace) }

// oneLine joins every run of white space to one space.
func oneLine(s string) string {
	var b strings.Builder
	space := false
	for _, r := range s {
		if isSpace(r) {
			space = true
			continue
		}
		if space {
			b.WriteByte(' ')
			space = false
		}
		b.WriteRune(r)
	}
	if space {
		b.WriteByte(' ')
	}
	return b.String()
}

// units is the length in UTF-16 units, which every old limit counts.
func units(s string) int {
	n := 0
	for _, r := range s {
		n++
		if r > 0xffff {
			n++
		}
	}
	return n
}

// cut keeps the first n UTF-16 units. A character that would be split goes away whole.
func cut(s string, n int) string {
	if len(s) <= n {
		return s
	}
	for i, r := range s {
		n--
		if r > 0xffff {
			n--
		}
		if n < 0 {
			return s[:i]
		}
	}
	return s
}

// some is the first n elements.
func some[T any](l []T, n int) []T { return l[:min(n, len(l))] }

// unique keeps the first of each value, in order.
func unique[T comparable](l []T) []T {
	seen, out := map[T]bool{}, []T{}
	for _, x := range l {
		if !seen[x] {
			seen[x] = true
			out = append(out, x)
		}
	}
	return out
}

func sorted(l []string) []string {
	out := unique(l)
	slices.SortFunc(out, wire.Compare)
	return out
}

func ticked(l []string) string {
	out := make([]string, len(l))
	for i, s := range l {
		out[i] = "`" + s + "`"
	}
	return strings.Join(out, ", ")
}

// orEmpty is the text or "".
func orEmpty(s *string) string {
	if s == nil {
		return ""
	}
	return *s
}
