// Package planning compares an issue backlog with itself, with pull requests and with one repository revision. It writes
// findings, specifications, a schedule and proposed changes for a person to review.
//
// It uses fixed rules and no model. It has no network client and cannot publish, close, assign, approve or merge.
package planning

import (
	"strings"
	"unicode/utf16"
	"unicode/utf8"
)

// Positions in all records count UTF-16 code units, as in the first implementation. A page is a text with one byte for each
// unit, so a position in it is a position in the record, and the old text rules run over plain ASCII.
//
// Only a few characters outside ASCII matter to a rule. They get a mark of their own. All others become markOther, which is
// no space, no digit and no letter, just as the rules saw them before.
const (
	markOther  = '\x01'
	markDot    = '\x02' // the middle dot that separates a label from its value
	markQuote  = '\x03' // the right single quotation mark in "isn’t"
	markDegree = '\x04'
	markMicro  = '\x05'
	markSpace  = '\v'   // any space outside ASCII
	markLine   = '\r'   // a line end that is not \n
	markOpen   = '\x06' // a quotation mark that opens, such as “
	markClose  = '\x07' // and one that closes
)

type page struct {
	src  string
	raw  string  // one byte for each unit
	text string  // raw, but blanked parts are spaces
	off  []int32 // unit to byte in src, or nil when both are equal
}

func plainByte(c byte) bool { return c >= 0x20 && c < 0x7f || c >= '\t' && c <= '\r' }

// isPlain is true when a text is its own page.
func isPlain(s string) bool {
	for i := 0; i < len(s); i++ {
		if !plainByte(s[i]) {
			return false
		}
	}
	return true
}

func mark(r rune) byte {
	switch {
	case r < utf8.RuneSelf && plainByte(byte(r)):
		return byte(r)
	case r == '·':
		return markDot
	case r == '’':
		return markQuote
	case strings.ContainsRune("“„«", r):
		return markOpen
	case strings.ContainsRune("”»", r):
		return markClose
	case r == '°':
		return markDegree
	case r == 'µ' || r == 'μ' || r == 'Μ': // the last two are Greek and equal without case
		return markMicro
	case r == 0x2028 || r == 0x2029:
		return markLine
	case isSpace(r):
		return markSpace
	}
	return markOther
}

// shadow is the text of a page without its positions.
func shadow(s string) string {
	if isPlain(s) {
		return s
	}
	b := make([]byte, 0, len(s))
	for _, r := range s {
		b = append(b, mark(r))
		if r > 0xffff {
			b = append(b, markOther)
		}
	}
	return string(b)
}

func newPage(s string) *page {
	if isPlain(s) {
		return &page{src: s, raw: s, text: s}
	}
	b, off := make([]byte, 0, len(s)), make([]int32, 0, len(s)+1)
	for i, r := range s {
		b, off = append(b, mark(r)), append(off, int32(i))
		if r > 0xffff {
			b, off = append(b, markOther), append(off, int32(i))
		}
	}
	return &page{src: s, raw: string(b), text: string(b), off: append(off, int32(len(s)))}
}

// slice is the source between two positions, with blanks where the page has them.
func (p *page) slice(a, b int) string {
	if p.off == nil {
		return p.text[a:b]
	}
	var out strings.Builder
	for i := a; i < b; i++ {
		if p.text[i] == ' ' {
			out.WriteByte(' ')
			continue
		}
		if i > 0 && p.off[i] == p.off[i-1] {
			continue // the second half of a pair
		}
		r, _ := utf8.DecodeRuneInString(p.src[p.off[i]:])
		out.WriteRune(r)
	}
	return out.String()
}

// unitAt is the position of a byte offset that starts a character.
func (p *page) unitAt(at int) int {
	if p.off == nil {
		return at
	}
	return unitLen(p.src[:at])
}

func isASCII(s string) bool {
	for i := 0; i < len(s); i++ {
		if s[i] >= utf8.RuneSelf {
			return false
		}
	}
	return true
}

// unitLen is the length in UTF-16 code units.
func unitLen(s string) int {
	if isASCII(s) {
		return len(s)
	}
	n := 0
	for _, r := range s {
		n += utf16.RuneLen(r)
	}
	return n
}

// cutUnits is the start of a text up to n units. It never holds half of a pair, where the first implementation could.
func cutUnits(s string, n int) string { return unitSlice(s, 0, n) }

// unitSlice cuts by position. Positions outside the text are moved to its ends.
func unitSlice(s string, a, b int) string {
	a = max(a, 0)
	if isASCII(s) {
		a = min(a, len(s))
		return s[a:max(a, min(b, len(s)))]
	}
	from, to, n := len(s), len(s), 0
	for i, r := range s {
		if n >= a && from == len(s) {
			from = i
		}
		if n += utf16.RuneLen(r); n > b {
			to = i
			break
		}
	}
	return s[min(from, to):to]
}

// isSpace is the white space of ECMAScript.
func isSpace(r rune) bool {
	switch {
	case r >= 9 && r <= 13, r == 0x20, r == 0xa0, r == 0x1680, r >= 0x2000 && r <= 0x200a, r == 0x2028, r == 0x2029, r == 0x202f, r == 0x205f, r == 0x3000, r == 0xfeff:
		return true
	}
	return false
}

func trim(s string) string    { return strings.TrimFunc(s, isSpace) }
func trimEnd(s string) string { return strings.TrimRightFunc(s, isSpace) }

// squeeze makes every run of white space one space.
func squeeze(s string) string {
	var b strings.Builder
	b.Grow(len(s))
	in := false
	for _, r := range s {
		if isSpace(r) {
			if !in {
				b.WriteByte(' ')
			}
			in = true
			continue
		}
		in = false
		b.WriteRune(r)
	}
	return b.String()
}

// decodeText reads bytes as UTF-8. Every damaged sequence becomes one U+FFFD, as a browser and Node do it.
func decodeText(b []byte) string {
	if utf8.Valid(b) {
		return string(b)
	}
	var out strings.Builder
	for i := 0; i < len(b); {
		r, n := utf8.DecodeRune(b[i:])
		if r != utf8.RuneError || n > 1 {
			out.Write(b[i : i+n])
			i += n
			continue
		}
		out.WriteRune(utf8.RuneError)
		// The bytes that could still have become one character belong to the same damage.
		lo, hi, want := byte(0x80), byte(0xbf), 0
		switch c := b[i]; {
		case c >= 0xc2 && c <= 0xdf:
			want = 1
		case c >= 0xe0 && c <= 0xef:
			want = 2
			switch c {
			case 0xe0:
				lo = 0xa0
			case 0xed:
				hi = 0x9f
			}
		case c >= 0xf0 && c <= 0xf4:
			want = 3
			switch c {
			case 0xf0:
				lo = 0x90
			case 0xf4:
				hi = 0x8f
			}
		}
		for i++; want > 0 && i < len(b) && b[i] >= lo && b[i] <= hi; want-- {
			i++
			lo, hi = 0x80, 0xbf
		}
	}
	return out.String()
}
