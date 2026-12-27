// Package wire holds the forms that every Go service shares with the other languages:
// canonical bytes, digests, typed failures, contract validation and private state paths.
// It follows contracts/ and adds no definition of its own.
package wire

import (
	"bytes"
	"cmp"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json/jsontext"
	json "encoding/json/v2"
	"errors"
	"fmt"
	"math"
	"math/big"
	"slices"
	"strconv"
	"strings"
	"unicode/utf8"
)

// Compare orders strings by UTF-16 code unit, as every digest in DSI does.
// It differs from byte order only when a character above U+FFFF meets one from U+E000 to U+FFFF.
func Compare(a, b string) int {
	for len(a) > 0 && len(b) > 0 {
		if a[0] < utf8.RuneSelf && b[0] < utf8.RuneSelf {
			if a[0] != b[0] {
				return cmp.Compare(a[0], b[0])
			}
			a, b = a[1:], b[1:]
			continue
		}
		x, n := utf8.DecodeRuneInString(a)
		y, m := utf8.DecodeRuneInString(b)
		if x != y {
			return cmp.Compare(unitRank(x), unitRank(y))
		}
		a, b = a[n:], b[m:]
	}
	return cmp.Compare(len(a), len(b))
}

// unitRank keeps the order of runes but moves U+E000..U+FFFF behind the characters that need a surrogate pair.
func unitRank(r rune) rune {
	if r >= 0xe000 && r <= 0xffff {
		return r + 0x200000
	}
	return r
}

// SHA256Hex is the lower-case hexadecimal SHA-256 of the bytes.
func SHA256Hex(data []byte) string {
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}

var errNumber = errors.New("canonical: number is not finite or loses precision")

// maxSafe is the largest integer that every reader of the format keeps exactly.
const maxSafe = 1<<53 - 1

// FormatNumber writes a number the way ECMAScript does, which the historical digests use.
func FormatNumber(f float64) (string, error) {
	if math.IsNaN(f) || math.IsInf(f, 0) {
		return "", errNumber
	}
	if f == 0 {
		return "0", nil // also for negative zero
	}
	abs := math.Abs(f)
	if abs >= 1e-6 && abs < 1e21 {
		return strconv.FormatFloat(f, 'f', -1, 64), nil
	}
	s := strconv.FormatFloat(f, 'e', -1, 64)
	mantissa, exp, _ := strings.Cut(s, "e")
	sign := exp[:1]
	return mantissa + "e" + sign + strings.TrimLeft(exp[1:], "0"), nil
}

// numberText turns a JSON number literal into canonical text. An integer literal that a reader would round is refused.
func numberText(lit string) (string, error) {
	f, err := strconv.ParseFloat(lit, 64)
	if err != nil {
		return "", errNumber
	}
	if !strings.ContainsAny(lit, ".eE") && math.Abs(f) > maxSafe {
		// 1e+23 and the 24 digits of it name the same number, so the values count and not the texts.
		short, err := FormatNumber(f)
		if err != nil {
			return "", err
		}
		want, ok1 := new(big.Rat).SetString(lit)
		got, ok2 := new(big.Rat).SetString(short)
		if !ok1 || !ok2 || want.Cmp(got) != 0 {
			return "", errNumber
		}
	}
	return FormatNumber(f)
}

const hexDigits = "0123456789abcdef"

// AppendString appends the JSON form of a string with ECMAScript escapes. Nothing else is escaped, also not < or U+2028.
func AppendString(dst []byte, s string) ([]byte, error) {
	if !utf8.ValidString(s) {
		return nil, errors.New("canonical: string is not UTF-8")
	}
	dst = append(dst, '"')
	for i := 0; i < len(s); i++ {
		switch c := s[i]; c {
		case '"', '\\':
			dst = append(dst, '\\', c)
		case '\b':
			dst = append(dst, '\\', 'b')
		case '\f':
			dst = append(dst, '\\', 'f')
		case '\n':
			dst = append(dst, '\\', 'n')
		case '\r':
			dst = append(dst, '\\', 'r')
		case '\t':
			dst = append(dst, '\\', 't')
		default:
			if c < 0x20 {
				dst = append(dst, '\\', 'u', '0', '0', hexDigits[c>>4], hexDigits[c&15])
			} else {
				dst = append(dst, c)
			}
		}
	}
	return append(dst, '"'), nil
}

// indexKey is the value of a key that looks like an array index, and a larger number for every other key.
func indexKey(k string) uint64 {
	n, err := strconv.ParseUint(k, 10, 32)
	if err != nil || n == math.MaxUint32 || strconv.FormatUint(n, 10) != k {
		return math.MaxUint64
	}
	return n
}

type writer struct {
	out    []byte
	indent bool
}

func (w *writer) line(depth int) {
	if w.indent {
		w.out = append(w.out, '\n')
		for range depth {
			w.out = append(w.out, ' ', ' ')
		}
	}
}

func (w *writer) value(v any, depth int) (err error) {
	if depth > 1000 {
		return errors.New("canonical: nested too deeply")
	}
	switch x := v.(type) {
	case nil:
		w.out = append(w.out, "null"...)
	case bool:
		w.out = strconv.AppendBool(w.out, x)
	case string:
		w.out, err = AppendString(w.out, x)
	case jsontext.Value:
		var s string
		if s, err = numberText(string(x)); err == nil {
			w.out = append(w.out, s...)
		}
	case float64:
		var s string
		if s, err = FormatNumber(x); err == nil {
			w.out = append(w.out, s...)
		}
	case int:
		return w.value(int64(x), depth)
	case int64:
		if x > maxSafe || x < -maxSafe {
			return errNumber
		}
		w.out = strconv.AppendInt(w.out, x, 10)
	case []any:
		w.out = append(w.out, '[')
		for i, e := range x {
			if i > 0 {
				w.out = append(w.out, ',')
			}
			w.line(depth + 1)
			if err = w.value(e, depth+1); err != nil {
				return err
			}
		}
		if len(x) > 0 {
			w.line(depth)
		}
		w.out = append(w.out, ']')
	case map[string]any:
		keys := make([]string, 0, len(x))
		for k := range x {
			keys = append(keys, k)
		}
		slices.SortFunc(keys, Compare)
		if w.indent {
			// The first implementation wrote whole-number keys first in these files. Digests never use this order.
			slices.SortStableFunc(keys, func(a, b string) int { return cmp.Compare(indexKey(a), indexKey(b)) })
		}
		w.out = append(w.out, '{')
		for i, k := range keys {
			if i > 0 {
				w.out = append(w.out, ',')
			}
			w.line(depth + 1)
			if w.out, err = AppendString(w.out, k); err != nil {
				return err
			}
			w.out = append(w.out, ':')
			if w.indent {
				w.out = append(w.out, ' ')
			}
			if err = w.value(x[k], depth+1); err != nil {
				return err
			}
		}
		if len(x) > 0 {
			w.line(depth)
		}
		w.out = append(w.out, '}')
	default:
		return fmt.Errorf("canonical: unsupported %T", v)
	}
	return err
}

// Generic turns any value into nil, bool, string, number, []any and map[string]any. A struct goes through its json tags.
// A nil slice becomes [] and a nil map becomes {}. Use a pointer for null, and omitzero for a field that is absent.
func Generic(v any) (any, error) {
	if plain(v) {
		return v, nil
	}
	b, err := json.Marshal(v)
	if err != nil {
		return nil, fmt.Errorf("canonical: %w", err)
	}
	return Parse(b)
}

func plain(v any) bool {
	switch x := v.(type) {
	case nil, bool, string, float64, int, int64:
		return true
	case []any:
		return !slices.ContainsFunc(x, func(e any) bool { return !plain(e) })
	case map[string]any:
		for _, e := range x {
			if !plain(e) {
				return false
			}
		}
		return true
	}
	return false
}

// Parse reads one JSON value. A repeated key, invalid UTF-8, trailing data and a number that would lose precision are refused.
func Parse(data []byte) (any, error) {
	d := jsontext.NewDecoder(bytes.NewReader(data))
	v, err := parseValue(d, 0)
	if err != nil {
		return nil, err
	}
	if _, err := d.ReadToken(); err == nil {
		return nil, errors.New("json: data after the value")
	} else if !isEOF(err) {
		return nil, err
	}
	return v, nil
}

func parseValue(d *jsontext.Decoder, depth int) (any, error) {
	if depth > 1000 {
		return nil, errors.New("json: nested too deeply")
	}
	t, err := d.ReadToken()
	if err != nil {
		return nil, err
	}
	switch t.Kind() {
	case 'n':
		return nil, nil
	case 't', 'f':
		return t.Bool(), nil
	case '"':
		return t.String(), nil
	case '0':
		if _, err := numberText(t.String()); err != nil {
			return nil, err
		}
		return strconv.ParseFloat(t.String(), 64)
	case '[':
		out := []any{}
		for d.PeekKind() != ']' {
			v, err := parseValue(d, depth+1)
			if err != nil {
				return nil, err
			}
			out = append(out, v)
		}
		_, err = d.ReadToken()
		return out, err
	case '{':
		out := map[string]any{}
		for d.PeekKind() != '}' {
			k, err := d.ReadToken()
			if err != nil {
				return nil, err
			}
			name := k.String()
			if out[name], err = parseValue(d, depth+1); err != nil {
				return nil, err
			}
		}
		_, err = d.ReadToken()
		return out, err
	}
	return nil, errors.New("json: unexpected token")
}

func encode(v any, indent bool) ([]byte, error) {
	g, err := Generic(v)
	if err != nil {
		return nil, err
	}
	w := writer{indent: indent}
	if err := w.value(g, 0); err != nil {
		return nil, err
	}
	return w.out, nil
}

// Canonical is the deterministic JSON of a value: sorted keys and no white space.
func Canonical(v any) ([]byte, error) { return encode(v, false) }

// Digest is the SHA-256 of the canonical bytes.
func Digest(v any) (string, error) {
	b, err := Canonical(v)
	if err != nil {
		return "", err
	}
	return SHA256Hex(b), nil
}

// MustDigest is Digest for values that this program built itself. It panics when the value has no canonical form.
func MustDigest(v any) string {
	d, err := Digest(v)
	if err != nil {
		panic(err)
	}
	return d
}

// Pretty is key-sorted, indented JSON with a final line break, for files and answers that people read.
func Pretty(v any) ([]byte, error) {
	b, err := encode(v, true)
	return append(b, '\n'), err
}

// Decode reads JSON into a typed value with the rules of Parse. An unknown member is refused.
func Decode(data []byte, into any) error {
	if _, err := Parse(data); err != nil {
		return err
	}
	return json.Unmarshal(data, into, json.RejectUnknownMembers(true))
}
