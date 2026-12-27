package bridge

import (
	"context"
	"encoding/json"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

const goodHost = `{"schema":"dsi.authority-host.v1","program":"/bin/sh","state":"/s","anchor":"/n","policy":"/p","tool_list":"/t","tools":{"worktree_write":{"name":"e","version":"1","digest":"d"}},"signer":"/bin/cat","purpose":"delivery","issue":123,"timeout_ms":5000,"actors":{"lead":{"id":"a","kind":"tool","issuer":"i"},"writer":{"id":"b","kind":"model","issuer":"i"}}}`

func hostFrom(t *testing.T, text string, mode os.FileMode) (*Host, error) {
	t.Helper()
	p := filepath.Join(t.TempDir(), "host.json")
	if err := os.WriteFile(p, []byte(text), mode); err != nil {
		t.Fatal(err)
	}
	if err := os.Chmod(p, mode); err != nil {
		t.Fatal(err)
	}
	return ReadHost(func(string) string { return p })
}

func TestAMistakeInTheHostFileNeverLooksLikeNoAuthority(t *testing.T) {
	t.Parallel()
	if h, err := ReadHost(func(string) string { return "" }); h != nil || err != nil {
		t.Error(h, err)
	}
	h, err := hostFrom(t, goodHost, 0o600)
	if err != nil || h.Service("worker").Caller.(Process).Args[1] != "worker" || len(h.Service("host").Caller.(Process).Env) != 0 {
		t.Fatal(h, err)
	}
	for _, c := range [][3]string{
		{`"/bin/sh"`, `"sh"`, "program"}, {`"/bin/cat"`, `"cat"`, "signer"}, {`"/n"`, `"n"`, "anchor"}, {`"/s"`, `""`, "state"}, {`"/p"`, `"../p"`, "policy"}, {`"/t"`, `"t"`, "tool_list"},
		{"host.v1", "host.v2", "schema"}, {`"issue":123`, `"issue":0`, "issue"}, {`"delivery"`, `""`, "purpose"}, {"5000", "999", "timeout_ms"}, {"5000", "60001", "timeout_ms"},
		{`"id":"b"`, `"id":"a"`, "actors"}, {`"model"`, `"human"`, "actors"}, {`"kind":"tool","issuer":"i"`, `"kind":"tool","issuer":""`, "actors"},
		{`"issue":123`, `"issue":123,"key":"x"`, "fields"}, {goodHost, "{", "fields"},
	} {
		text := strings.Replace(goodHost, c[0], c[1], 1)
		if text == goodHost {
			t.Fatal("no change", c)
		}
		if h, err := hostFrom(t, text, 0o600); h != nil || wire.CodeOf(err) != "authority_host_not_valid" || !strings.HasSuffix(wire.Line(err), c[2]) {
			t.Error(c, h, err)
		}
	}
	for _, p := range []string{"/bin", "/no/such/program", "/etc/passwd"} {
		if _, err := hostFrom(t, strings.Replace(goodHost, "/bin/cat", p, 1), 0o600); wire.CodeOf(err) != "authority_host_program_not_found" || !strings.HasSuffix(wire.Line(err), "signer") {
			t.Error(p, err)
		}
	}
	if _, err := hostFrom(t, goodHost, 0o620); wire.CodeOf(err) != "authority_host_writable_by_others" {
		t.Error(err)
	}
	for p, want := range map[string]string{"host.json": "authority_host_not_valid", t.TempDir(): "authority_host_not_readable", "/no/such/file": "authority_host_not_readable"} {
		if _, err := ReadHost(func(string) string { return p }); wire.CodeOf(err) != want {
			t.Error(p, err)
		}
	}
}

type answers func(method string, in any) any

func (f answers) Call(_ context.Context, method string, in, out any) error {
	b, err := json.Marshal(f(method, in))
	if err != nil {
		return err
	}
	return wire.Decode(b, out)
}

func TestNobodySignsADecisionAboutSomethingElse(t *testing.T) {
	t.Parallel()
	service := answers(func(string, any) any {
		return map[string]any{"halted": false, "stopping": false, "epoch": 4, "trust_epoch": 2, "trust_digest": "trust", "policy_digest": "policy", "environment": "test"}
	})
	var signed []map[string]any
	r := Remote{Caller: service, Sign: SignWith(answers(func(method string, in any) any {
		signed = append(signed, in.(map[string]any))
		return map[string]any{"envelope": map[string]any{"by": method}}
	}))}
	q := DecisionRequest{Operation: "task_review", Subject: Subject{"patch", "one"}, Issue: 123, Actor: "host"}
	about := func(kind, digest string) any {
		return map[string]any{"subject": map[string]any{"kind": kind, "digest": digest}, "policy_digest": nil, "outcome": "deny"}
	}
	for _, d := range []any{about("patch", "two"), about("task", "one"), map[string]any{}} {
		if _, err := r.SignDecision(t.Context(), q, "i", d); wire.CodeOf(err) != "decision_for_something_else" {
			t.Error(err)
		}
	}
	if _, err := r.SignDecision(t.Context(), q, "i", "yes"); wire.CodeOf(err) != "decision_not_valid" || len(signed) != 0 {
		t.Error(err, signed)
	}
	if _, err := (Remote{Caller: service}).SignDecision(t.Context(), q, "i", about("patch", "one")); wire.CodeOf(err) != "signer_not_connected" {
		t.Error(err)
	}
	if _, err := r.SignDecision(t.Context(), q, "i", about("patch", "one")); err != nil || len(signed) != 1 {
		t.Fatal(err, signed)
	}
	s := signed[0]["statement"].(map[string]any)
	d := s["decision"].(map[string]any)
	if signed[0]["payload_type"] != Authorization || s["issuer"] != "i" || s["operation"] != "task_review" || d["policy_digest"] != "trust" || d["outcome"] != "deny" {
		t.Error(s)
	}
	for _, reply := range []any{map[string]any{"envelope": nil}, map[string]any{"envelope": map[string]any{}}, map[string]any{}} {
		if _, err := SignWith(answers(func(string, any) any { return reply }))(t.Context(), "x", nil); wire.CodeOf(err) != "answer_malformed" {
			t.Error(reply, err)
		}
	}
}
