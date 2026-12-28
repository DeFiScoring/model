//go:build authority

// Package servicetest runs the real authority service (#114) for tests: a synthetic trust policy, a new state for each test, and keys that
// anybody can derive from their names, so they protect nothing. The program comes from DSI_AUTHORITY_BIN. A test without it fails.
package servicetest

import (
	"context"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/base64"
	"encoding/json/v2"
	"fmt"
	"maps"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Object is a JSON object.
type Object = map[string]any

// People that the trust policy knows. OwnerTwice is a second name of Owner.
var (
	Owner      = bridge.Actor{ID: "owner-1", Role: "human-owner", Kind: "human"}
	OwnerTwice = bridge.Actor{ID: "owner-1b", Role: "human-owner", Kind: "human"}
	OwnerTwo   = bridge.Actor{ID: "owner-2", Role: "human-owner", Kind: "human"}
	Writer     = bridge.Actor{ID: "model-writer", Role: "python-ml-engineer", Kind: "model"}
	WriterTwo  = bridge.Actor{ID: "model-writer-2", Role: "python-ml-engineer", Kind: "model"}
	Reviewer   = bridge.Actor{ID: "model-reviewer", Role: "independent-code-reviewer", Kind: "model"}
	Verifier   = bridge.Actor{ID: "tool-verifier", Role: "test-simulation-engineer", Kind: "tool"}
	Security   = bridge.Actor{ID: "tool-security", Role: "security-reviewer", Kind: "tool"}
	Host       = bridge.Actor{ID: "host-1", Role: "lead-orchestrator", Kind: "tool"}
)

var identities = map[bridge.Actor]string{Owner: "person-one", OwnerTwice: "person-one", OwnerTwo: "person-two", Writer: "model-one", WriterTwo: "model-two", Reviewer: "model-three", Verifier: "tool-one", Security: "tool-two", Host: "tool-three"}

// operations of the trust policy with their audience, whether a person decides, and the kind of their subject.
var operations = map[string]struct {
	audience string
	person   bool
}{
	"pr_submit": {"review", true}, "rights_grant": {"knowledge", true}, "knowledge_admit": {"knowledge", true}, "experience_admit": {"memory", true}, "task_review": {"scheduler", false}, "task_resolve": {"scheduler", true},
	"store_adopt": {"scheduler", true}, "gap_close": {"research", true}, "hosted_send": {"hosted", true}, "review_abstain": {"scheduler", false}, "release_decide": {"operations", true}, "workflow_restart": {"operations", true},
	"workflow_rollback": {"operations", true}, "workflow_close": {"operations", true}, "lifecycle_restart": {"operations", true}, "lifecycle_adopt": {"operations", true}, "authority_resume": {"authority", true},
	"clock_reset": {"authority", true}, "operation_resolve": {"authority", true}, "trust_policy_update": {"authority", true},
}

var toolOf = map[string]string{"worktree_write": "worktree-editor", "sandbox_execute": "sandbox-runner"}

// World is one authority with its files.
type World struct {
	t       testing.TB
	program string
	dir     string
	Policy  Object
	n       atomic.Int64
}

func check(t testing.TB, err error) {
	t.Helper()
	if err != nil {
		t.Fatal(err)
	}
}

func seconds(t time.Time) string { return t.UTC().Format("2006-01-02T15:04:05Z") }

// Key derives a throwaway key from a name.
func Key(name string) ed25519.PrivateKey {
	seed := sha256.Sum256([]byte("synthetic key of " + name))
	return ed25519.NewKeyFromSeed(seed[:])
}

func issuer(name string, audiences []string, who ...bridge.Actor) Object {
	ids := []string{}
	for _, a := range who {
		ids = append(ids, a.ID)
	}
	now := time.Now()
	return Object{"principals": ids, "audiences": audiences, "keys": []any{Object{
		"keyid": "key-" + name, "public_key": base64.RawURLEncoding.EncodeToString(Key(name).Public().(ed25519.PublicKey)),
		"not_before": seconds(now.Add(-time.Hour)), "not_after": seconds(now.Add(24 * time.Hour)), "status": "active",
	}}}
}

// Policy is a trust policy with everybody and every operation.
func Policy() Object {
	principals, all, rules := Object{}, map[string]bool{}, Object{}
	for a, person := range identities {
		principals[a.ID] = Object{"identity": person, "kind": a.Kind, "roles": []string{a.Role}, "status": "active"}
	}
	for name, o := range operations {
		all[o.audience] = true
		roles := []string{"human-owner"}
		if !o.person {
			roles = []string{Reviewer.Role, Security.Role, Verifier.Role}
		}
		rules[name] = Object{"reviewer_roles": roles, "purposes": []string{"delivery", "recovery", "submit"}, "max_age_ms": 3600_000, "max_run_ms": 60_000}
	}
	reviews := []string{"review", "scheduler"}
	issuers := Object{"issuer-people": issuer("people", slices.Sorted(maps.Keys(all)), Owner, OwnerTwice, OwnerTwo)}
	for _, a := range []bridge.Actor{Writer, WriterTwo, Reviewer, Verifier, Security, Host} {
		issuers["issuer-"+a.ID] = issuer(a.ID, reviews, a)
	}
	return Object{"schema": "dsi.trust-policy.v1", "epoch": 1, "environment": "test", "principals": principals, "issuers": issuers, "operations": rules}
}

// New makes an authority. change can edit its trust policy first.
func New(t testing.TB, change ...func(policy Object)) *World {
	t.Helper()
	program := os.Getenv("DSI_AUTHORITY_BIN")
	if !filepath.IsAbs(program) {
		t.Fatal("DSI_AUTHORITY_BIN must be the absolute path of the program dsi-authority")
	}
	w := &World{t: t, program: program, dir: t.TempDir(), Policy: Policy()}
	for _, f := range change {
		f(w.Policy)
	}
	tools := Object{}
	for _, name := range toolOf {
		tools[name] = Object{"version": "1.0.0", "digest": wire.MustDigest("synthetic-tool:" + name)}
	}
	w.write("policy.json", w.Policy)
	w.write("tools.json", tools)
	for _, d := range []string{"state", "anchor"} {
		check(t, os.Mkdir(filepath.Join(w.dir, d), 0o700))
	}
	w.Command("init")
	return w
}

func (w *World) write(name string, v any) string {
	w.t.Helper()
	b, err := wire.Canonical(v)
	check(w.t, err)
	p := filepath.Join(w.dir, name)
	check(w.t, os.WriteFile(p, b, 0o600))
	return p
}

// Place is a path beside the state and the anchor of this authority. Their names are state and anchor.
func (w *World) Place(name string) string { return filepath.Join(w.dir, name) }

func (w *World) store() []string {
	return []string{"--state", w.Place("state"), "--anchor", w.Place("anchor"), "--policy", w.Place("policy.json")}
}

// Command runs the command line of an operator and returns what it printed. Exit code 1 only means that work is open.
func (w *World) Command(name string, args ...string) Object {
	w.t.Helper()
	c := exec.Command(w.program, append([]string{name}, args...)...)
	if name != "halt" {
		c.Args = append(c.Args, w.store()...)
	}
	c.Env, c.Dir = []string{}, w.dir
	out, err := c.Output()
	if err != nil && c.ProcessState.ExitCode() != 1 {
		text := ""
		if e, ok := err.(*exec.ExitError); ok {
			text = string(e.Stderr)
		}
		w.t.Fatalf("dsi-authority %s: %v %s", name, err, text)
	}
	var v Object
	_ = json.Unmarshal(out, &v)
	return v
}

// Halt stops all work.
func (w *World) Halt() {
	w.t.Helper()
	w.Command("halt", append(w.store()[:4], "--by", "operator-1", "--reason", "synthetic")...)
}

// Announce writes only the announcement of a halt, as when the disk fails before the halt is recorded.
func (w *World) Announce() {
	w.t.Helper()
	check(w.t, os.WriteFile(filepath.Join(w.dir, "anchor", "stopping"), nil, 0o600))
}

// Revoke withdraws a signing-key, an actor or an approval for good.
func (w *World) Revoke(kind, id string) {
	w.t.Helper()
	w.Command("revoke", kind, id, "--by", "operator-1", "--reason", "synthetic")
}

// Resume ends a halt with the signature of a person.
func (w *World) Resume() {
	w.t.Helper()
	file := w.write("context.json", Object{"purpose": "recovery", "actor": Host.ID, "task_id": "task.restart", "issue": 114, "repo": "synthetic-owner/synthetic-repo", "revision": fmt.Sprintf("%040d", 0), "authors": []string{Host.ID}})
	asked := w.Command("resume", "--context", file)
	b, err := wire.Canonical(asked["request"])
	check(w.t, err)
	var q bridge.DecisionRequest
	check(w.t, wire.Decode(b, &q))
	w.Command("resume", "--context", file, "--decision", w.write("decision.json", w.Approve(q, By{})))
}

// Process asks one new process of the service for each command. who is worker or host.
func (w *World) Process(who string) bridge.Process {
	args := append([]string{"serve", who}, w.store()...)
	return bridge.Process{Program: w.program, Args: append(args, "--tools", filepath.Join(w.dir, "tools.json")), Env: []string{}, Timeout: 20 * time.Second}
}

// Runner registers the isolated runner (#115) with this authority and returns a process of it for jobs on commits of repo. The program comes
// from DSI_ISOLATION_BIN, and the digest that its command probe reported from DSI_ISOLATION_DIGEST. It needs root on a machine that will be thrown away, and starts with a test of itself.
func (w *World) Runner(repo string, leaveOut ...string) bridge.Process {
	w.t.Helper()
	program, digest := os.Getenv("DSI_ISOLATION_BIN"), os.Getenv("DSI_ISOLATION_DIGEST")
	if !filepath.IsAbs(program) || digest == "" {
		w.t.Fatal("DSI_ISOLATION_BIN must be the absolute path of the program dsi-isolation, and DSI_ISOLATION_DIGEST the runner_digest that it reports")
	}
	tools := w.write("runner-tools.json", Object{"sandbox-runner": Object{"version": "2", "digest": digest}})
	args := slices.Concat([]string{"serve"}, w.store(), []string{"--tools", tools, "--repo", repo, "--runner", filepath.Join(w.dir, "runner"), "--disposable-vm", "synthetic-test-operator"})
	for _, f := range leaveOut {
		args = append(args, "--leave-out", f)
	}
	return bridge.Process{Program: program, Args: args, Env: []string{"PATH=/usr/bin:/bin"}, Timeout: 40 * time.Second}
}

// Now is the clock of the service.
func Now() int64 { return time.Now().UnixMilli() }

// Remote is the service as Go sees it.
func (w *World) Remote(who string) bridge.Remote { return RemoteBy(w.Process(who)) }

// RemoteBy is the service behind another caller.
func RemoteBy(c bridge.Caller) bridge.Remote {
	tools := map[string]bridge.Tool{}
	for operation, name := range toolOf {
		tools[operation] = bridge.Tool{Name: name, Version: "1.0.0", Digest: wire.MustDigest("synthetic-tool:" + name)}
	}
	return bridge.Remote{Caller: c, Now: Now, Sign: Sign, Tools: tools}
}

// Sign signs the request of an actor for a session with the key of that actor.
func Sign(_ context.Context, kind string, statement any) (any, error) {
	s, _ := statement.(Object)
	name, _ := s["actor"].(string)
	return Seal(kind, statement, name), nil
}

// Seal makes a DSSE envelope with the key of a name.
func Seal(kind string, statement any, name string) Object {
	body, err := wire.Canonical(statement)
	if err != nil {
		panic(err)
	}
	text := fmt.Appendf(nil, "DSSEv1 %d %s %d %s", len(kind), kind, len(body), body)
	return Object{"payloadType": kind, "payload": base64.StdEncoding.EncodeToString(body), "signatures": []any{Object{"keyid": "key-" + name, "sig": base64.StdEncoding.EncodeToString(ed25519.Sign(Key(name), text))}}}
}

// Payload is the statement inside an envelope.
func Payload(envelope Object) []byte {
	b, err := base64.StdEncoding.DecodeString(envelope["payload"].(string))
	if err != nil {
		panic(err)
	}
	return b
}

// By changes who signs and what. Without an actor it is Owner, who allows.
type By struct {
	Actor    bridge.Actor
	Key      string // whose key signs really
	Decision Object // changes of the decision
}

// Approve signs a decision for a request.
func (w *World) Approve(q bridge.DecisionRequest, by By) Object {
	w.t.Helper()
	if by.Actor.ID == "" {
		by.Actor = Owner
	}
	kind := "review"
	if by.Actor.Kind == "human" {
		kind = "human-approval"
	}
	now := time.Now()
	d := Object{
		"schema": "dsi.decision.v1", "id": fmt.Sprintf("decision.n%d", w.n.Add(1)), "kind": kind, "outcome": "allow", "reason": "reviewed", "decided_by": by.Actor, "evidence_ids": []any{},
		"decided_at": wire.FormatUTC(now.UnixMilli()), "expires_at": wire.FormatUTC(now.UnixMilli() + 600_000),
	}
	maps.Copy(d, by.Decision)
	return w.Carry(q, d, by)
}

// Carry signs a decision that somebody else wrote, for a request.
func (w *World) Carry(q bridge.DecisionRequest, decision Object, by By) Object {
	w.t.Helper()
	var s struct {
		Halted       bool   `json:"halted"`
		Stopping     bool   `json:"stopping"`
		Epoch        int64  `json:"epoch"`
		TrustEpoch   int64  `json:"trust_epoch"`
		TrustDigest  string `json:"trust_digest"`
		PolicyDigest string `json:"policy_digest"`
		Environment  string `json:"environment"`
	}
	check(w.t, w.Process("host").Call(context.Background(), "status", Object{}, &s))
	d := maps.Clone(decision)
	d["subject"], d["policy_digest"] = q.Subject, s.TrustDigest
	issuer := by.Actor.ID
	if by.Actor.Kind == "human" {
		issuer = "people"
	}
	key := by.Key
	if key == "" {
		key = issuer
	}
	e := Seal("application/vnd.dsi.authorization.v1+json", Object{
		"schema": "dsi.authorization.v1", "issuer": "issuer-" + issuer, "issues": []int64{q.Issue}, "trust_epoch": s.TrustEpoch, "authority_epoch": s.Epoch, "decision": d,
		"operation": q.Operation, "audience": q.Audience, "purpose": q.Purpose, "actor": q.Actor, "task_id": q.Task, "repo": q.Repo, "revision": q.Revision, "input_digest": q.InputDigest, "patch_digest": q.PatchDigest,
	}, key)
	e["signatures"].([]any)[0].(Object)["keyid"] = "key-" + issuer
	return e
}

// Signer answers one request as the program of a host that holds the keys. A test program calls it when it was started as one.
func Signer() error {
	return bridge.Serve(context.Background(), os.Stdin, os.Stdout, map[string]bridge.Handler{bridge.SignCommand: func(_ context.Context, input any) (any, error) {
		in := input.(Object)
		statement := in["statement"].(Object)
		name, _ := statement["actor"].(string)
		if issuer, ok := statement["issuer"].(string); ok {
			name = strings.TrimPrefix(issuer, "issuer-")
		}
		return Object{"envelope": Seal(in["payload_type"].(string), statement, name)}, nil
	}})
}

// HostFile writes the file that connects a command to this authority. signer is a program that calls Signer. actors go by their part.
func (w *World) HostFile(signer string, issue int64, actors map[string]bridge.Actor) string {
	w.t.Helper()
	at := func(name string) string { return filepath.Join(w.dir, name) }
	h := bridge.Host{
		Schema: bridge.HostSchema, Program: w.program, State: at("state"), Anchor: at("anchor"), Policy: at("policy.json"), ToolList: at("tools.json"), Tools: w.Remote("worker").Tools,
		Signer: signer, Purpose: "delivery", Issue: issue, TimeoutMS: 20_000, Actors: map[string]bridge.HostActor{},
	}
	for part, a := range actors {
		h.Actors[part] = bridge.HostActor{ID: a.ID, Kind: a.Kind, Issuer: "issuer-" + a.ID}
	}
	return w.write("host.json", h)
}
