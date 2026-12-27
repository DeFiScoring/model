package wire

import (
	"bytes"
	"encoding/json/jsontext"
	"math"
	"strconv"
	"strings"
	"unicode/utf8"
)

// maxDepth is the deepest nesting of a message between processes.
const maxDepth = 64

// ParseStrict reads a new document or a message, as migration/contracts/README.md asks. It refuses everything that another
// language could read in a different way. Parse stays for old documents, whose digests must not change.
func ParseStrict(data []byte) (any, error) {
	text := jsontext.Value(data)
	switch {
	case bytes.HasPrefix(data, []byte("\xef\xbb\xbf")):
		return nil, Fail(Usage, "byte_order_mark")
	case !utf8.Valid(data):
		return nil, Fail(Usage, "invalid_utf8")
	case !text.IsValid(jsontext.AllowInvalidUTF8(true), jsontext.AllowDuplicateNames(true)):
		return nil, Fail(Usage, "malformed_json")
	case !text.IsValid(jsontext.AllowDuplicateNames(true)): // the bytes are UTF-8, so only an escape can be wrong
		return nil, Fail(Usage, "lone_surrogate")
	}
	return strictValue(jsontext.NewDecoder(bytes.NewReader(data), jsontext.AllowDuplicateNames(true)), maxDepth)
}

func strictValue(d *jsontext.Decoder, left int) (any, error) {
	t, err := d.ReadToken()
	if err != nil {
		return nil, Fail(Usage, "malformed_json")
	}
	kind := t.Kind()
	switch kind {
	case 'n':
		return nil, nil
	case 't', 'f':
		return t.Bool(), nil
	case '"':
		return t.String(), nil
	case '0':
		return strictNumber(t.String())
	}
	if left == 0 {
		return nil, Fail(Usage, "nested_too_deep")
	}
	if kind == '[' {
		out := []any{}
		for d.PeekKind() != ']' {
			v, err := strictValue(d, left-1)
			if err != nil {
				return nil, err
			}
			out = append(out, v)
		}
		_, err = d.ReadToken()
		return out, err
	}
	out := map[string]any{}
	for d.PeekKind() != '}' {
		k, err := d.ReadToken()
		if err != nil {
			return nil, Fail(Usage, "malformed_json")
		}
		name := k.String()
		if _, twice := out[name]; twice {
			return nil, Fail(Usage, "duplicate_name")
		}
		if out[name], err = strictValue(d, left-1); err != nil {
			return nil, err
		}
	}
	_, err = d.ReadToken()
	return out, err
}

func strictNumber(lit string) (any, error) {
	mantissa, _, _ := strings.Cut(strings.ToLower(lit), "e")
	digits := strings.Trim(strings.NewReplacer("-", "", ".", "").Replace(mantissa), "0")
	f, err := strconv.ParseFloat(lit, 64)
	switch {
	case err != nil || f == 0 && digits != "":
		return nil, Fail(Usage, "number_out_of_range")
	case f == math.Trunc(f) && math.Abs(f) > maxSafe:
		return nil, Fail(Usage, "unsafe_integer")
	case len(digits) > 17:
		return nil, Fail(Usage, "inexact_number")
	}
	return f, nil
}
