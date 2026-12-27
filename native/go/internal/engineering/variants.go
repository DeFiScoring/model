package engineering

import (
	"math"
	"slices"
	"strings"

	"encoding/json/jsontext"
	json "encoding/json/v2"

	"golang.org/x/text/cases"
	"golang.org/x/text/language"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// input is a JSON value that keeps the order of its members, because code can depend on it.
type input struct {
	kind byte // the kind of jsontext: n f t " 0 { [
	text string
	num  float64
	keys []string
	list []input // elements, or the values of the members
}

func readInput(d *jsontext.Decoder) (input, error) {
	t, err := d.ReadToken()
	if err != nil {
		return input{}, err
	}
	v := input{kind: byte(t.Kind())}
	switch v.kind {
	case '"':
		v.text = t.String()
	case '0':
		// A number beyond the range becomes the largest one. Such an input cannot come from JSON.stringify.
		if v.num, err = t.Float(); err != nil && !math.IsInf(v.num, 0) && math.Abs(v.num) != math.MaxFloat64 {
			return v, err
		}
		err = nil
	case '{', '[':
		for d.PeekKind() != '}' && d.PeekKind() != ']' {
			if v.kind == '{' {
				k, err := d.ReadToken()
				if err != nil {
					return v, err
				}
				v.keys = append(v.keys, k.String())
			}
			x, err := readInput(d)
			if err != nil {
				return v, err
			}
			v.list = append(v.list, x)
		}
		_, err = d.ReadToken()
	}
	return v, err
}

// parseInputs reads the arguments of one call, an array.
func parseInputs(text string) ([]input, bool) {
	v, err := readInput(jsontext.NewDecoder(strings.NewReader(text), jsontext.AllowInvalidUTF8(true), jsontext.AllowDuplicateNames(true)))
	return v.list, err == nil && v.kind == '['
}

func quote(s string) string {
	b, err := wire.AppendString(nil, s)
	if err != nil {
		b, _ = json.Marshal(s, jsontext.AllowInvalidUTF8(true))
	}
	return string(b)
}

// write appends the value as JSON.stringify does. With signs a negative zero keeps its sign, which JSON.parse reads and JSON.stringify drops.
func (v input) write(b *strings.Builder, signs bool) {
	switch v.kind {
	case '"':
		b.WriteString(quote(v.text))
	case '0':
		if signs && v.num == 0 && math.Signbit(v.num) {
			b.WriteByte('-')
		}
		b.WriteString(numberText(v.num))
	case 't':
		b.WriteString("true")
	case 'f':
		b.WriteString("false")
	case '{':
		b.WriteByte('{')
		for i, x := range v.list {
			if i > 0 {
				b.WriteByte(',')
			}
			b.WriteString(quote(v.keys[i]) + ":")
			x.write(b, signs)
		}
		b.WriteByte('}')
	case '[':
		b.WriteByte('[')
		for i, x := range v.list {
			if i > 0 {
				b.WriteByte(',')
			}
			x.write(b, signs)
		}
		b.WriteByte(']')
	default:
		b.WriteString("null")
	}
}

func array(l ...input) input  { return input{kind: '[', list: l} }
func textOf(s string) input   { return input{kind: '"', text: s} }
func numeral(f float64) input { return input{kind: '0', num: f} }
func (v input) isNest() bool  { return v.kind == '{' || v.kind == '[' }
func (v input) object() input { // an array spread into an object has its positions as names
	if v.kind == '[' {
		v = input{kind: '{', keys: make([]string, len(v.list)), list: v.list}
		for i := range v.keys {
			v.keys[i] = numberText(float64(i))
		}
	}
	return v
}

// with replaces one element or adds one member.
func (v input) with(i int, x input) input {
	v.list = slices.Clone(v.list)
	v.list[i] = x
	return v
}

func (v input) set(key string, x input) input {
	if i := slices.Index(v.keys, key); i >= 0 {
		return v.with(i, x)
	}
	v.keys, v.list = append(slices.Clone(v.keys), key), append(slices.Clone(v.list), x)
	return v
}

func reversed(l []input) []input {
	l = slices.Clone(l)
	slices.Reverse(l)
	return l
}

// variants are inputs near one value that nobody wrote into a test. words are short texts of the old code.
func variants(v input, words []string, depth int) []input {
	var out []input
	add := func(l ...input) { out = append(out, l...) }
	switch v.kind {
	case '"':
		s := v.text
		first, last := s, s
		if r := []rune(s); len(r) > 0 {
			first, last = string(r[1:]), string(r[:len(r)-1])
		}
		for _, x := range append([]string{"", s + s, " " + s + " ", cases.Upper(language.Und).String(s), s + "\n" + s, s + "\r\n" + s + "\r\n", s + `"<&>'`, `"` + s + `","a ""b"""`, first, last}, words...) {
			add(textOf(x))
		}
	case '0':
		for _, x := range []float64{0, 1, -v.num, v.num + 1, v.num - 1, v.num*10 + 1, v.num / 2, 1<<53 - 1} {
			if !math.IsInf(x, 0) {
				add(numeral(x))
			}
		}
	case 't':
		add(input{kind: 'f'})
	case 'f':
		add(input{kind: 't'})
	case '[':
		l := v.list
		add(array(), array(reversed(l)...), array(slices.Concat(l, l)...), array(l[min(1, len(l)):]...))
		// Equal keys show the order between equal elements.
		if len(l) > 1 && !slices.ContainsFunc(l, func(x input) bool { return !x.isNest() }) {
			first := l[0].object()
			for i, k := range first.keys {
				same := make([]input, len(l))
				for j, x := range l {
					same[j] = x.object().set(k, first.list[i])
				}
				add(array(same...), array(reversed(same)...))
			}
		}
		if depth < 3 {
			for i, x := range some(l, 3) {
				for _, y := range variants(x, words, depth+1) {
					add(v.with(i, y))
				}
			}
		}
	case '{':
		for i := range min(8, len(v.keys)) {
			add(input{kind: '{', keys: slices.Delete(slices.Clone(v.keys), i, i+1), list: slices.Delete(slices.Clone(v.list), i, i+1)}, v.with(i, input{kind: 'n'}))
			if depth < 3 {
				for _, y := range variants(v.list[i], words, depth+1) {
					add(v.with(i, y))
				}
			}
		}
	}
	return out
}

// trial is one call: the name of its arguments, and the text that the driver reads.
type trial struct{ key, args string }

// trialsOf lists the calls of the tests, and after them at most limit variants. One name stands once among the variants.
func trialsOf(inputs, words []string, limit int) []trial {
	var out []trial
	at := map[string]int{}
	var near []trial
	add := func(args []input) {
		var key, text strings.Builder
		array(args...).write(&key, false)
		array(args...).write(&text, true)
		if i, had := at[key.String()]; had {
			near[i].args = text.String()
			return
		}
		at[key.String()] = len(near)
		near = append(near, trial{key.String(), text.String()})
	}
	for _, t := range inputs {
		out = append(out, trial{t, t})
		args, ok := parseInputs(t)
		if !ok {
			continue
		}
		for _, w := range words {
			add(append(slices.Clone(args), textOf(w)))
		}
		for i, a := range args {
			for _, v := range variants(a, words, 0) {
				add(array(args...).with(i, v).list)
			}
		}
	}
	return append(out, some(near, limit)...)
}
