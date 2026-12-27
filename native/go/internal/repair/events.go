package repair

import (
	"bytes"
	"encoding/binary"
	"errors"
	"math"
	"strconv"
	"strings"
	"unicode/utf16"
)

// A test file of the target reports to `node --test` through a stream of its own: one frame for each event, in the format of
// structured clones. This file reads that stream, so no reporter has to be written in JavaScript, and nothing is lost on the way to
// text: TAP and JUnit drop the errors behind an error, and TAP writes a line break in a name like a backslash with an n.
//
// frame: 0xff 0x0f, four bytes of length, 0xff 0x0f, one value.

var frameHead = []byte{0xff, 0x0f}

// object is a decoded JavaScript object. Arrays keep their items in list. Other kinds that no result needs are empty objects.
type object struct {
	kind  string // object, array, bytes, error or other
	props map[string]any
	list  []any
	bytes []byte
	told  bool // only a description arrived, not the object
	bare  bool // a plain copy, which can have lost its code
}

type undefined struct{}

var errClone = errors.New("event stream: not readable")

const maxNesting = 200

type reader struct {
	data []byte
	at   int
	seen []*object
}

func (r *reader) need(n int) []byte {
	if n < 0 || n > len(r.data)-r.at {
		panic(errClone)
	}
	r.at += n
	return r.data[r.at-n : r.at]
}

func (r *reader) byte() byte { return r.need(1)[0] }

func (r *reader) varint() uint64 {
	v, n := binary.Uvarint(r.data[r.at:])
	if n <= 0 {
		panic(errClone)
	}
	r.at += n
	return v
}

func (r *reader) size() int {
	n := r.varint()
	if n > uint64(len(r.data)) {
		panic(errClone)
	}
	return int(n)
}

func (r *reader) double() float64 { return math.Float64frombits(binary.LittleEndian.Uint64(r.need(8))) }

func (r *reader) tag() byte {
	for {
		if b := r.byte(); b != 0 { // zero bytes only align the next value
			return b
		}
	}
}

func (r *reader) push(kind string) *object {
	o := &object{kind: kind, props: map[string]any{}}
	r.seen = append(r.seen, o)
	return o
}

func (r *reader) string() string {
	s, ok := r.value(0).(string)
	if !ok {
		panic(errClone)
	}
	return s
}

// members reads names and values up to an end tag.
func (r *reader) members(end byte, depth int, set func(k, v any)) {
	for {
		k := r.item(end, depth)
		if k == nil {
			return
		}
		set(*k, r.value(depth))
	}
}

// item reads one value, or nil at the end tag.
func (r *reader) item(end byte, depth int) *any {
	t := r.tag()
	if t == end {
		return nil
	}
	v := r.tagged(t, depth)
	return &v
}

func keyText(k any) string {
	switch x := k.(type) {
	case string:
		return x
	case float64:
		return strconv.FormatFloat(x, 'f', -1, 64)
	}
	panic(errClone)
}

func (r *reader) value(depth int) any { return r.tagged(r.tag(), depth) }

func (r *reader) tagged(t byte, depth int) any {
	if depth > maxNesting {
		panic(errClone)
	}
	depth++
	switch t {
	case '_', '-':
		return undefined{}
	case '0':
		return nil
	case 'T', 'F':
		return t == 'T'
	case 'I':
		n := uint32(r.varint())
		return float64(int32(n>>1) ^ -int32(n&1))
	case 'U':
		return float64(uint32(r.varint()))
	case 'N':
		return r.double()
	case 'Z':
		r.need(int(uint32(r.varint()) >> 1 & 0xffffff))
		return undefined{}
	case '"':
		b := r.need(r.size())
		runes := make([]rune, len(b)) // one byte is one character from U+0000 to U+00FF
		for i, c := range b {
			runes[i] = rune(c)
		}
		return string(runes)
	case 'S':
		return valid(string(r.need(r.size())))
	case 'c':
		b := r.need(r.size())
		if len(b)%2 != 0 {
			panic(errClone)
		}
		u := make([]uint16, len(b)/2)
		for i := range u {
			u[i] = binary.LittleEndian.Uint16(b[2*i:])
		}
		return string(utf16.Decode(u))
	case '^':
		id := r.varint()
		if id >= uint64(len(r.seen)) {
			panic(errClone)
		}
		return r.seen[id]
	case 'o':
		o := r.push("object")
		r.members('{', depth, func(k, v any) { o.props[keyText(k)] = v })
		if r.varint() != uint64(len(o.props)) {
			panic(errClone)
		}
		return o
	case 'A':
		o := r.push("array")
		for range r.size() {
			o.list = append(o.list, r.value(depth))
		}
		r.members('$', depth, func(any, any) {})
		r.varint()
		r.varint()
		return o
	case 'a':
		o := r.push("array")
		r.varint()
		r.members('@', depth, func(_, v any) { o.list = append(o.list, v) })
		r.varint()
		r.varint()
		return o
	case ';', '\'':
		o := r.push("other")
		for r.item(map[byte]byte{';': ':', '\'': ','}[t], depth) != nil {
		}
		r.varint()
		return o
	case 'D', 'n':
		o := r.push("other")
		r.double()
		return o
	case 'y', 'x':
		return r.push("other")
	case 'z':
		o := r.push("other")
		r.need(int(uint32(r.varint()) >> 1 & 0xffffff))
		return o
	case 's':
		o := r.push("other")
		r.string()
		return o
	case 'R':
		o := r.push("other")
		r.string()
		r.varint()
		return o
	case 'B':
		o := r.push("other")
		r.need(r.size())
		return o
	case '\\': // bytes, as Node writes them
		r.varint()
		b := r.need(r.size())
		o := r.push("bytes")
		o.bytes = b
		return o
	case 'r':
		return r.failure(depth)
	}
	panic(errClone)
}

func (r *reader) failure(depth int) *object {
	o := r.push("error")
	name := "Error"
	for {
		switch t := byte(r.varint()); t {
		case 'E':
			name = "EvalError"
		case 'R':
			name = "RangeError"
		case 'F':
			name = "ReferenceError"
		case 'S':
			name = "SyntaxError"
		case 'T':
			name = "TypeError"
		case 'U':
			name = "URIError"
		case 'm':
			o.props["message"] = r.string()
		case 's':
			o.props["stack"] = r.string()
		case 'c':
			o.props["cause"] = r.value(depth)
		case '.':
			o.props["name"] = name
			return o
		default:
			panic(errClone)
		}
	}
}

// decodeClone reads one value with its header. The value must fill the data.
func decodeClone(data []byte) (v any, err error) {
	defer func() {
		if e := recover(); e != nil {
			if e != errClone { //nolint:errorlint // the reader panics with exactly this value
				panic(e)
			}
			err = errClone
		}
	}()
	if !bytes.HasPrefix(data, frameHead) {
		return nil, errClone
	}
	r := &reader{data: data, at: 2}
	v = r.value(0)
	if len(bytes.Trim(data[r.at:], "\x00")) > 0 {
		return nil, errClone
	}
	return v, nil
}

func prop(v any, k string) any {
	if o, ok := v.(*object); ok {
		if x, ok := o.props[k]; ok {
			return x
		}
	}
	return undefined{}
}

// text is a value as a string of at most 4000 units, or nil when there is none.
func text(v any) *string {
	s := ""
	switch x := v.(type) {
	case nil, undefined:
		return nil
	case string:
		s = x
	case bool:
		s = strconv.FormatBool(x)
	case float64:
		s = strconv.FormatFloat(x, 'f', -1, 64)
	default:
		s = "[object Object]"
	}
	return new(cut(s, 4000))
}

// thrown opens an error in the form in which Node passes one between two processes.
func thrown(v any, depth int) any {
	o, ok := v.(*object)
	if !ok || o.kind != "bytes" {
		return v
	}
	if len(o.bytes) == 0 || depth > maxNesting {
		panic(errClone)
	}
	open := func() any {
		x, err := decodeClone(o.bytes[1:])
		if err != nil {
			panic(err)
		}
		return x
	}
	switch o.bytes[0] {
	case 0: // an error with all of its properties, each as { value, … }
		all, ok := prop(open(), "properties").(*object)
		if !ok {
			panic(errClone)
		}
		out := &object{kind: "error", props: map[string]any{}}
		for k := range all.props {
			x := prop(all.props[k], "value")
			if k == "cause" {
				x = thrown(x, depth+1)
			}
			out.props[k] = x
		}
		return out
	case 1:
		x := named(open())
		if e, ok := x.(*object); ok {
			e.bare = true
		}
		return x
	case 2, 4: // only a description, because a property could not be copied
		return described(valid(string(o.bytes[1:])))
	case 3:
		return valid(string(o.bytes[1:]))
	case 5:
		return &object{kind: "other"}
	}
	panic(errClone)
}

// named finds the name, the code and the message again that a plain copy of an error lost. Node puts its own codes into the first line of the stack.
func named(v any) any {
	o, ok := v.(*object)
	if !ok || o.kind != "error" || o.props["code"] != nil {
		return v
	}
	stack, _ := o.props["stack"].(string)
	name, code := header(stack)
	if name != "" {
		o.props["name"] = name
	}
	if code != "" {
		o.props["code"] = code
	}
	if _, message, found := strings.Cut(firstLines(stack), ": "); found && name != "" && o.props["message"] == nil {
		o.props["message"] = message
	}
	return o
}

// firstLines is a stack without its frames.
func firstLines(stack string) string {
	if i := strings.Index(stack, "\n    at "); i >= 0 {
		return stack[:i]
	}
	return stack
}

// header reads "Name [CODE]: message", the first line of a stack.
func header(stack string) (name, code string) {
	line, _, _ := strings.Cut(stack, "\n")
	head, _, found := strings.Cut(line, ": ")
	if !found {
		head = line
	}
	name, code, found = strings.Cut(head, " [")
	if found {
		var ok bool
		if code, ok = strings.CutSuffix(code, "]"); !ok {
			return "", ""
		}
	}
	if name == "" || strings.ContainsFunc(name, func(r rune) bool {
		return (r < '0' || r > '9') && (r < 'A' || r > 'Z') && (r < 'a' || r > 'z') && r != '_' && r != '$'
	}) {
		return "", ""
	}
	return name, code
}

// described takes apart what util.inspect wrote: the first line, the message, the frames and then the properties in braces.
func described(s string) any {
	name, code := header(s)
	if name == "" || !strings.Contains(s, "\n    at ") { // the error writes its own description
		return &object{kind: "other", told: true}
	}
	o := &object{kind: "error", props: map[string]any{"name": name}, told: true}
	if code != "" {
		o.props["code"] = code
	}
	head := firstLines(s)
	frames := len(head)
	end := len(s)
	for at := frames; at < len(s); {
		next := strings.IndexByte(s[at+1:], '\n')
		if !strings.HasPrefix(s[at:], "\n    at ") {
			end = at
			break
		}
		if next < 0 {
			break
		}
		at += 1 + next
	}
	o.props["stack"] = strings.TrimSuffix(s[:end], " {")
	if _, message, found := strings.Cut(head, ": "); found {
		o.props["message"] = message
	}
	return o
}

// systemText names the errors of the system whose code a plain copy loses. The code or a fixed sentence is in the message.
var systemText = map[string]string{
	"Access to this API has been restricted": "ERR_ACCESS_DENIED", "certificate has expired": "CERT_HAS_EXPIRED", "Connect Timeout Error": "UND_ERR_CONNECT_TIMEOUT",
}

func codeOf(o *object) *string {
	if c := text(prop(o, "code")); c != nil || o.kind != "error" {
		return c
	}
	message, _ := o.props["message"].(string)
	for w := range strings.FieldsFuncSeq(message, func(r rune) bool { return r == ' ' || r == ':' || r == ',' }) {
		for _, c := range systemCodes {
			if w == c {
				return new(c)
			}
		}
	}
	for start, c := range systemText {
		if strings.HasPrefix(message, start) {
			return new(c)
		}
	}
	return nil
}

func behind(o *object) []*object {
	var out []*object
	add := func(v any) {
		if x, ok := v.(*object); ok {
			out = append(out, x)
		}
	}
	add(prop(o, "cause"))
	if l, ok := prop(o, "errors").(*object); ok && l.kind == "array" {
		for _, x := range l.list[:min(10, len(l.list))] {
			add(named(x))
		}
	}
	return out
}

// errorOf turns the error of an event into a TestError. The error of the system can be wrapped by product code, so the chain of causes is told too.
func errorOf(v any) *TestError {
	outer := thrown(v, 0)
	if outer == nil || outer == any(undefined{}) {
		return nil
	}
	e := prop(outer, "cause")
	if e == nil || e == any(undefined{}) {
		e = outer
	}
	kind := text(prop(outer, "failureType"))
	if o, ok := outer.(*object); ok && o.bare && kind == nil && o.props["name"] == "AbortError" {
		// The runner passes on the error of an aborted test as it is. Its numeric code is always the same.
		kind = new("testAborted")
		o.props["code"] = "20"
	}
	out := &TestError{Name: text(prop(e, "name")), Code: text(prop(e, "code")), Message: text(prop(e, "message")), Stack: text(prop(e, "stack")), Kind: kind}
	o, ok := e.(*object)
	if !ok {
		return out
	}
	if o.told && deref(kind) != "hookFailed" {
		out.Message = text(prop(outer, "message")) // the runner repeats the message as it was
	}
	if o.bare {
		out.Code = codeOf(o)
	}
	next := behind(o)
	for len(next) > 0 && len(out.Causes) < 10 {
		c := next[0]
		out.Causes = append(out.Causes, Cause{codeOf(c), text(prop(c, "stack"))})
		next = append(next[1:], behind(c)...)
	}
	return out
}

// report is what a test file said.
type report struct {
	tests   []Test
	summary bool   // the runner reached its end
	crash   string // what the runner said about an error outside of every test
	damaged bool   // a frame could not be read, so a result can be missing
}

func parseEvents(out []byte) (rep report) {
	for {
		i := bytes.Index(out, frameHead)
		if i < 0 || len(out)-i < 6 {
			return rep
		}
		out = out[i:] // what a test printed itself is before the frame
		n := int(binary.BigEndian.Uint32(out[2:6]))
		if n > len(out)-6 || n < 2 {
			rep.damaged = true
			out = out[2:]
			continue
		}
		if !rep.event(out[6 : 6+n]) {
			rep.damaged = true
			out = out[2:]
			continue
		}
		out = out[6+n:]
	}
}

func (rep *report) event(data []byte) (ok bool) {
	defer func() {
		if e := recover(); e != nil {
			if e != errClone { //nolint:errorlint // the reader panics with exactly this value
				panic(e)
			}
			ok = false
		}
	}()
	item, err := decodeClone(data)
	if err != nil {
		return false
	}
	kind, _ := prop(item, "type").(string)
	info := prop(item, "data")
	switch kind {
	case "test:summary":
		rep.summary = true
	case "test:diagnostic":
		// The code of the file itself failed, so tests can be missing. The old reporter ended without a summary then.
		if m, _ := prop(info, "message").(string); strings.HasPrefix(m, "Error: A resource generated asynchronous activity after the test ended.") {
			rep.crash = m
		}
	case "test:pass", "test:fail":
		name, ok := prop(info, "name").(string)
		if !ok {
			return false
		}
		t := Test{Name: name, State: Failed}
		absent := any(undefined{})
		switch {
		case prop(info, "skip") != absent || prop(info, "todo") != absent:
			t.State = Skipped
		case kind == "test:pass":
			t.State = Passed
		}
		if x := prop(prop(info, "details"), "error"); x != nil && x != absent {
			t.Error = errorOf(x)
		}
		rep.tests = append(rep.tests, t)
	}
	return true
}
