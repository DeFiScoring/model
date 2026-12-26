// Package wire holds canonical JSON, digests and the process protocol of DSI for Go. It needs only the standard library.
//
// Rust is the reference (native/rust/crates/dsi-contracts). Both are checked against migration/contracts/vectors.
// A message is never an authorization: signatures and permissions are checked by the Rust authority.
package wire

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"math"
	"regexp"
	"slices"
	"sort"
	"strconv"
	"strings"
	"time"
	"unicode/utf16"
	"unicode/utf8"
)

const (
	maxSafeInteger = 1<<53 - 1
	maxDepth       = 64
)

// Exits maps the kind of a failure to its exit code, as in contracts/exit-codes.v1.json.
var Exits = map[string]int{"failed": 1, "usage": 2, "refused": 3, "drift": 4, "abstained": 5, "unavailable": 6, "internal": 70}

// Error is a failure with a kind, which selects the exit code, and a stable code without raw input.
type Error struct{ Kind, Code string }

func (e *Error) Error() string { return e.Kind + ":" + e.Code }

// Fail makes an Error.
func Fail(kind, code string) error { return &Error{kind, code} }

func usage(code string) error { return Fail("usage", code) }

var escapes = regexp.MustCompile(`\\(?:u[0-9a-fA-F]{4}|.)`)

// loneSurrogate looks at the text, because encoding/json replaces a lone surrogate without a word.
func loneSurrogate(data []byte) bool {
	unit := func(m []int) rune {
		if m[1]-m[0] != 6 {
			return 0
		}
		n, _ := strconv.ParseUint(string(data[m[0]+2:m[1]]), 16, 16)
		return rune(n)
	}
	found := escapes.FindAllIndex(data, -1)
	for i := 0; i < len(found); i++ {
		r := unit(found[i])
		if !utf16.IsSurrogate(r) {
			continue
		}
		if i+1 == len(found) || found[i+1][0] != found[i][1] || utf16.DecodeRune(r, unit(found[i+1])) == utf8.RuneError {
			return true
		}
		i++
	}
	return false
}

// Parse reads one JSON document and refuses everything that another language could read in a different way. The values are nil,
// bool, string, int64, float64, []any and map[string]any.
func Parse(data []byte) (any, error) {
	switch {
	case bytes.HasPrefix(data, []byte("\xef\xbb\xbf")):
		return nil, usage("byte_order_mark")
	case !utf8.Valid(data):
		return nil, usage("invalid_utf8")
	case !json.Valid(data):
		return nil, usage("malformed_json")
	case loneSurrogate(data):
		return nil, usage("lone_surrogate")
	}
	d := json.NewDecoder(bytes.NewReader(data))
	d.UseNumber()
	return value(d, maxDepth)
}

func value(d *json.Decoder, left int) (any, error) {
	token, err := d.Token()
	if err != nil {
		return nil, usage("malformed_json")
	}
	switch t := token.(type) {
	case json.Number:
		return number(string(t))
	case json.Delim:
		if left == 0 {
			return nil, usage("nested_too_deep")
		}
		if t == '[' {
			return list(d, left-1)
		}
		return object(d, left-1)
	}
	return token, nil
}

func list(d *json.Decoder, left int) (any, error) {
	out := []any{}
	for d.More() {
		v, err := value(d, left)
		if err != nil {
			return nil, err
		}
		out = append(out, v)
	}
	_, err := d.Token()
	return out, err
}

func object(d *json.Decoder, left int) (any, error) {
	out := map[string]any{}
	for d.More() {
		token, err := d.Token()
		name, ok := token.(string)
		if err != nil || !ok {
			return nil, usage("malformed_json")
		}
		if _, twice := out[name]; twice {
			return nil, usage("duplicate_name")
		}
		if out[name], err = value(d, left); err != nil {
			return nil, err
		}
	}
	_, err := d.Token()
	return out, err
}

func number(text string) (any, error) {
	mantissa, _, _ := strings.Cut(strings.ToLower(text), "e")
	digits := strings.Trim(strings.NewReplacer("-", "", ".", "").Replace(mantissa), "0")
	f, err := strconv.ParseFloat(text, 64)
	switch {
	case err != nil || (f == 0 && digits != ""):
		return nil, usage("number_out_of_range")
	case f == math.Trunc(f) && math.Abs(f) > maxSafeInteger:
		return nil, usage("unsafe_integer")
	case len(digits) > 17:
		return nil, usage("inexact_number")
	case f == math.Trunc(f):
		return int64(f), nil
	}
	return f, nil
}

// Canonical is deterministic JSON: names in the order of their UTF-16 code units, no space.
func Canonical(v any) (string, error) {
	var b strings.Builder
	err := write(&b, v)
	return b.String(), err
}

// Digest is the SHA-256 of the canonical JSON.
func Digest(v any) (string, error) {
	text, err := Canonical(v)
	return SHA256([]byte(text)), err
}

// SHA256 is a digest as 64 lowercase hexadecimal digits.
func SHA256(data []byte) string {
	sum := sha256.Sum256(data)
	return hex.EncodeToString(sum[:])
}

func write(b *strings.Builder, v any) error {
	switch t := v.(type) {
	case nil:
		b.WriteString("null")
	case bool:
		b.WriteString(strconv.FormatBool(t))
	case string:
		return quote(b, t)
	case int:
		return write(b, int64(t))
	case int64:
		if t > maxSafeInteger || t < -maxSafeInteger {
			return usage("unsafe_integer")
		}
		b.WriteString(strconv.FormatInt(t, 10))
	case float64:
		if math.IsNaN(t) || math.IsInf(t, 0) {
			return usage("number_out_of_range")
		}
		b.WriteString(double(t))
	case []any:
		b.WriteByte('[')
		for i, item := range t {
			if i > 0 {
				b.WriteByte(',')
			}
			if err := write(b, item); err != nil {
				return err
			}
		}
		b.WriteByte(']')
	case map[string]any:
		names := make([]string, 0, len(t))
		for name := range t {
			names = append(names, name)
		}
		sort.Slice(names, func(i, j int) bool {
			return slices.Compare(utf16.Encode([]rune(names[i])), utf16.Encode([]rune(names[j]))) < 0
		})
		b.WriteByte('{')
		for i, name := range names {
			if i > 0 {
				b.WriteByte(',')
			}
			if err := quote(b, name); err != nil {
				return err
			}
			b.WriteByte(':')
			if err := write(b, t[name]); err != nil {
				return err
			}
		}
		b.WriteByte('}')
	default:
		return usage("not_json")
	}
	return nil
}

func quote(b *strings.Builder, s string) error {
	if !utf8.ValidString(s) {
		return usage("invalid_utf8")
	}
	b.WriteByte('"')
	for _, r := range s {
		if i := strings.IndexRune("\"\\\b\t\n\f\r", r); i >= 0 {
			b.WriteByte('\\')
			b.WriteByte(`"\btnfr`[i])
		} else if r < ' ' {
			b.WriteString(`\u00` + hex.EncodeToString([]byte{byte(r)}))
		} else {
			b.WriteRune(r)
		}
	}
	b.WriteByte('"')
	return nil
}

// double gives the shortest digits of a double, laid out as ECMAScript does.
func double(f float64) string {
	if f == 0 {
		return "0"
	}
	mantissa, exponent, _ := strings.Cut(strconv.FormatFloat(math.Abs(f), 'e', -1, 64), "e")
	digits := strings.Replace(mantissa, ".", "", 1)
	n, _ := strconv.Atoi(exponent)
	point, sign := n+1, ""
	if f < 0 {
		sign = "-"
	}
	switch {
	case len(digits) <= point && point <= 21:
		return sign + digits + strings.Repeat("0", point-len(digits))
	case 0 < point && point <= 21:
		return sign + digits[:point] + "." + digits[point:]
	case -6 < point && point <= 0:
		return sign + "0." + strings.Repeat("0", -point) + digits
	}
	if len(digits) > 1 {
		digits = digits[:1] + "." + digits[1:]
	}
	if point > 0 {
		return sign + digits + "e+" + strconv.Itoa(point-1)
	}
	return sign + digits + "e" + strconv.Itoa(point-1)
}

var (
	utc     = regexp.MustCompile(`^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{3})?Z$`)
	integer = regexp.MustCompile(`^(?:0|-?[1-9][0-9]{0,77})$`)
	decimal = regexp.MustCompile(`^(?:0|-?[1-9][0-9]{0,77}|-?(?:0|[1-9][0-9]{0,77})\.[0-9]{0,77}[1-9])$`)
)

const uint256Max = "115792089237316195423570985008687907853269984665640564039457584007913129639935"

// UTCMillis is the time since 1970 of a contract timestamp.
func UTCMillis(text string) (int64, error) {
	t, err := time.Parse(time.RFC3339, text)
	if err != nil || !utc.MatchString(text) {
		return 0, errors.New("not a contract timestamp")
	}
	return t.UnixMilli(), nil
}

// IsInteger reports whether a text is an integer_string of exact.v1.
func IsInteger(s string) bool { return integer.MatchString(s) }

// IsDecimal reports whether a text is a decimal_string of exact.v1.
func IsDecimal(s string) bool { return decimal.MatchString(s) }

// IsUint256 reports whether a text is an integer from 0 to 2^256 - 1.
func IsUint256(s string) bool {
	return IsInteger(s) && s[0] != '-' && (len(s) < len(uint256Max) || s <= uint256Max)
}

// PAE is the text that a DSSE v1 signature covers.
func PAE(payloadType string, body []byte) []byte {
	head := "DSSEv1 " + strconv.Itoa(len(payloadType)) + " " + payloadType + " " + strconv.Itoa(len(body)) + " "
	return append([]byte(head), body...)
}
