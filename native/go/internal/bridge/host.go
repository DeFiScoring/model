package bridge

import (
	"context"
	"os"
	"path/filepath"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// HostVariable names the file that connects a command to the authority. Only whoever starts the program sets it. A request, a task and a
// repository cannot, so none of them chooses who decides.
const HostVariable = "DSI_AUTHORITY_HOST"

// HostSchema names the file.
const HostSchema = "dsi.authority-host.v1"

// Host says where the authority is and who works for this host. It names files and programs, and holds no key.
type Host struct {
	Schema    string               `json:"schema"`
	Program   string               `json:"program"` // dsi-authority
	State     string               `json:"state"`   // directory
	Anchor    string               `json:"anchor"`  // directory outside the backup of the state
	Policy    string               `json:"policy"`  // the trust policy
	ToolList  string               `json:"tool_list"`
	Tools     map[string]Tool      `json:"tools"`  // by operation
	Signer    string               `json:"signer"` // a program of the host that holds the keys
	Purpose   string               `json:"purpose"`
	Issue     int64                `json:"issue"` // that the work belongs to
	TimeoutMS int64                `json:"timeout_ms"`
	Actors    map[string]HostActor `json:"actors"` // by their part in a command
}

// HostActor is the registered name for one part, and who vouches for its key.
type HostActor struct {
	ID     string `json:"id"`
	Kind   string `json:"kind"`
	Issuer string `json:"issuer"`
}

// ReadHost reads the file that the environment names, or returns nil when it names none. Anything wrong with it is an error, so that a
// mistake never looks like a host without an authority.
func ReadHost(env wire.Env) (*Host, error) {
	file := env(HostVariable)
	if file == "" {
		return nil, nil
	}
	bad := func(what string) error { return wire.Fail(wire.Usage, "authority_host_not_valid", what) }
	if !filepath.IsAbs(file) {
		return nil, bad("path")
	}
	s, err := os.Stat(file)
	if err != nil || !s.Mode().IsRegular() || s.Size() > MaxLine {
		return nil, wire.Fail(wire.Unavailable, "authority_host_not_readable")
	}
	if s.Mode()&0o022 != 0 {
		return nil, wire.Fail(wire.Refused, "authority_host_writable_by_others")
	}
	b, err := os.ReadFile(file)
	if err != nil {
		return nil, wire.Fail(wire.Unavailable, "authority_host_not_readable")
	}
	h := &Host{}
	if wire.Decode(b, h) != nil {
		return nil, bad("fields")
	}
	if h.Schema != HostSchema {
		return nil, bad("schema")
	}
	for name, p := range map[string]string{"program": h.Program, "signer": h.Signer, "state": h.State, "anchor": h.Anchor, "policy": h.Policy, "tool_list": h.ToolList} {
		if !filepath.IsAbs(p) {
			return nil, bad(name)
		}
	}
	// Without this a missing signer would only show after the work was done.
	for name, p := range map[string]string{"program": h.Program, "signer": h.Signer} {
		if s, err := os.Stat(p); err != nil || !s.Mode().IsRegular() || s.Mode()&0o111 == 0 {
			return nil, wire.Fail(wire.Unavailable, "authority_host_program_not_found", name)
		}
	}
	if h.Purpose == "" {
		return nil, bad("purpose")
	}
	if h.Issue < 1 {
		return nil, bad("issue")
	}
	if h.TimeoutMS < 1000 || h.TimeoutMS > 60_000 {
		return nil, bad("timeout_ms")
	}
	names := map[string]bool{}
	for _, a := range h.Actors {
		// Separate parts need separate names. The authority also compares the people behind them.
		if a.ID == "" || a.Issuer == "" || a.Kind != "tool" && a.Kind != "model" || names[a.ID] {
			return nil, bad("actors")
		}
		names[a.ID] = true
	}
	return h, nil
}

// Service is the authority for one side: worker or host.
func (h *Host) Service(side string) Remote {
	timeout := time.Duration(h.TimeoutMS) * time.Millisecond
	return Remote{
		Caller: Process{
			Program: h.Program, Env: []string{}, Timeout: timeout,
			Args: []string{"serve", side, "--state", h.State, "--anchor", h.Anchor, "--policy", h.Policy, "--tools", h.ToolList},
		},
		Now: func() int64 { return time.Now().UnixMilli() }, Sign: SignWith(Process{Program: h.Signer, Env: []string{}, Timeout: timeout}), Tools: h.Tools,
	}
}

// SignCommand is the one command of a signer. Its input has the members payload_type and statement, and its answer has the member envelope.
const SignCommand = "sign"

// SignWith asks a program of the host for each signature. The program holds the keys, and decides itself what it signs. The authority
// checks the envelope, so a wrong one is refused there.
func SignWith(c Caller) Signer {
	return func(ctx context.Context, payloadType string, statement any) (any, error) {
		var out struct {
			Envelope map[string]any `json:"envelope"`
		}
		if err := c.Call(ctx, SignCommand, map[string]any{"payload_type": payloadType, "statement": statement}, &out); err != nil {
			return nil, err
		}
		if len(out.Envelope) == 0 {
			return nil, bad("answer_malformed")
		}
		return out.Envelope, nil
	}
}

// Authorization is the type of a signed decision.
const Authorization = "application/vnd.dsi.authorization.v1+json"

// SignDecision has the reviewer of a decision sign it for exactly one request, in the present epoch of the authority. It refuses a
// decision about something else before anybody signs it.
func (r Remote) SignDecision(ctx context.Context, q DecisionRequest, issuer string, decision any) (any, error) {
	if r.Sign == nil {
		return nil, wire.Fail(wire.Refused, "signer_not_connected")
	}
	v, err := wire.Generic(decision)
	d, _ := v.(map[string]any)
	if err != nil || d == nil {
		return nil, wire.Fail(wire.Usage, "decision_not_valid")
	}
	subject, _ := d["subject"].(map[string]any)
	if subject["kind"] != q.Subject.Kind || subject["digest"] != q.Subject.Digest {
		return nil, wire.Fail(wire.Refused, "decision_for_something_else")
	}
	now, err := r.status(ctx)
	if err != nil {
		return nil, err
	}
	d["policy_digest"] = now.TrustDigest
	return r.Sign(ctx, Authorization, map[string]any{
		"schema": "dsi.authorization.v1", "issuer": issuer, "issues": []int64{q.Issue}, "trust_epoch": now.TrustEpoch, "authority_epoch": now.Epoch, "decision": d,
		"operation": q.Operation, "audience": q.Audience, "purpose": q.Purpose, "actor": q.Actor, "task_id": q.Task, "repo": q.Repo, "revision": q.Revision,
		"input_digest": q.InputDigest, "patch_digest": q.PatchDigest,
	})
}
