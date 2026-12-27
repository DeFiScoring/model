package repair

import (
	"maps"
	"math"
	"slices"
	"strings"
	"unicode/utf8"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

func deref(s *string) string {
	if s == nil {
		return ""
	}
	return *s
}

func lookup(m map[string]string, k string) *string {
	if v, ok := m[k]; ok {
		return &v
	}
	return nil
}

func sortedKeys[V any](m map[string]V) []string {
	return slices.SortedFunc(maps.Keys(m), wire.Compare)
}

// overlay returns a copy of files with some more.
func overlay(files map[string]string, more map[string]string) map[string]string {
	out := make(map[string]string, len(files)+len(more))
	maps.Copy(out, files)
	maps.Copy(out, more)
	return out
}

// cut keeps the first n UTF-16 units, because the old limits count them. It never leaves half a character.
func cut(s string, n int) string {
	if len(s) <= n {
		return s
	}
	for i, r := range s {
		size := 1
		if r > 0xffff {
			size = 2
		}
		if n -= size; n < 0 {
			return s[:i]
		}
	}
	return s
}

func trim(s string) string {
	return strings.TrimFunc(s, func(r rune) bool {
		switch r {
		case '\t', '\n', '\v', '\f', '\r', ' ', 0xa0, 0x1680, 0x2028, 0x2029, 0x202f, 0x205f, 0x3000, 0xfeff:
			return true
		}
		return r >= 0x2000 && r <= 0x200a
	})
}

func valid(s string) string {
	if utf8.ValidString(s) {
		return s
	}
	return strings.ToValidUTF8(s, "\ufffd")
}

// round4 keeps four places and rounds a half up.
func round4(f float64) float64 { return math.Floor(f*1e4+0.5) / 1e4 }
