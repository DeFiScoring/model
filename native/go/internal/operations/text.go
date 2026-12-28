package operations

import (
	"regexp"
	"strconv"
	"strings"
	"unicode/utf16"
)

// isSpace is the white space of ECMAScript, which the rules of the first implementation count on.
func isSpace(r rune) bool {
	switch {
	case r >= 9 && r <= 13, r == 0x20, r == 0xa0, r == 0x1680, r >= 0x2000 && r <= 0x200a, r == 0x2028, r == 0x2029, r == 0x202f, r == 0x205f, r == 0x3000, r == 0xfeff:
		return true
	}
	return false
}

func trimSpace(s string) string { return strings.TrimFunc(s, isSpace) }

// cutUnits keeps at most n UTF-16 units, which the limits of the format count. A character that does not fit whole is left out.
func cutUnits(s string, n int) string {
	if len(s) <= n {
		return s
	}
	for i, r := range s {
		if n -= utf16.RuneLen(r); n < 0 {
			return s[:i]
		}
	}
	return s
}

// pattern compiles a rule of the first implementation with its exact meaning for the standard library, which runs in linear time.
// A log is hostile text, so the engine that backtracks is no choice here. Look-around has no translation and stops the program.
// With the flag i, only the letters A to Z have two cases, and no class may hold a letter.
func pattern(p, flags string) *regexp.Regexp {
	const space = `\t\n\v\f\r \x{a0}\x{1680}\x{2000}-\x{200a}\x{2028}\x{2029}\x{202f}\x{205f}\x{3000}\x{feff}`
	var b strings.Builder
	class := false
	for i := 0; i < len(p); i++ {
		c := p[i]
		switch letter := c|0x20 >= 'a' && c|0x20 <= 'z'; {
		case c == '\\':
			i++
			switch p[i] {
			case 's', 'S':
				switch {
				case class && p[i] == 's':
					b.WriteString(space)
				case class:
					panic("operations: \\S in a class")
				case p[i] == 's':
					b.WriteString("[" + space + "]")
				default:
					b.WriteString("[^" + space + "]")
				}
			case 'u':
				b.WriteString(`\x{` + p[i+1:i+5] + `}`)
				i += 4
			default:
				b.WriteByte(c)
				b.WriteByte(p[i])
			}
		case class:
			if letter && flags == "i" {
				panic("operations: a letter in a class without case")
			}
			class = c != ']'
			b.WriteByte(c)
		case c == '[':
			class = true
			b.WriteByte(c)
		case c == '.':
			b.WriteString(`[^\n\r\x{2028}\x{2029}]`)
		case letter && flags == "i":
			b.WriteString("[" + string(c&^0x20) + string(c|0x20) + "]")
		default:
			b.WriteByte(c)
		}
	}
	return regexp.MustCompile(b.String())
}

func itoa(n int64) string { return strconv.FormatInt(n, 10) }
