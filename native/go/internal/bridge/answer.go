package bridge

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"reflect"
)

func randomDigest() (string, error) {
	b := make([]byte, 32)
	if _, err := rand.Read(b); err != nil {
		return "", bad("random_unavailable")
	}
	return hex.EncodeToString(b), nil
}

func textOf(v any) string { s, _ := v.(string); return s }

// ask is one command. Its answer must have exactly the members of out.
func (r Remote) ask(ctx context.Context, command string, input, out any) error {
	var m map[string]any
	if err := r.Caller.Call(ctx, command, input, &m); err != nil {
		return err
	}
	return exactly(m, out)
}

// confirm is a command whose only good answer is one member with the value true.
func (r Remote) confirm(ctx context.Context, command string, input any, member string) error {
	var m map[string]any
	if err := r.Caller.Call(ctx, command, input, &m); err != nil {
		return err
	}
	if m[member] != true || len(m) != 1 {
		return bad("answer_malformed")
	}
	return nil
}

// audited is a confirm that also names its audit entry.
func (r Remote) audited(ctx context.Context, command string, input any, member string) error {
	var m map[string]any
	if err := r.Caller.Call(ctx, command, input, &m); err != nil {
		return err
	}
	if m[member] != true || len(m) != 2 || textOf(m["audit_id"]) == "" {
		return bad("answer_malformed")
	}
	return nil
}

// exactly decodes an answer. A member that is missing, unknown or null where it cannot be null is an error, because a zero value must never
// pass for an answer: a missing "halted" would mean that work goes on.
func exactly(m map[string]any, out any) error {
	if !complete(m, reflect.TypeOf(out).Elem()) {
		return bad("answer_malformed")
	}
	return decode(m, out)
}

func complete(m map[string]any, t reflect.Type) bool {
	if m == nil {
		return false
	}
	for i := range t.NumField() {
		f := t.Field(i)
		v, there := m[f.Tag.Get("json")]
		if !there || v == nil && f.Type.Kind() != reflect.Pointer {
			return false
		}
		if f.Type.Kind() == reflect.Struct {
			if inner, ok := v.(map[string]any); !ok || !complete(inner, f.Type) {
				return false
			}
		}
	}
	return true
}
