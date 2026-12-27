// Package authoritytest is a stand-in for the authority service, for tests and exercises only.
//
// It checks real Ed25519 signatures with throwaway keys that anybody can derive, so it protects nothing and a pass qualifies nothing. The
// real authority is the Rust service behind bridge.Remote. Only tests and the evaluation world import it, and a test checks that.
package authoritytest

import (
	"context"
	"crypto/ed25519"
	"encoding/base64"
	"encoding/hex"
	"fmt"
	"slices"
	"strings"
	"sync"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// MaxApprovalMS is the longest life of a decision.
const MaxApprovalMS = 24 * 3_600_000

const grantMS = 600_000

// Principal is somebody whom the authority knows.
type Principal struct {
	ID, Person, Kind, Role string
	PublicKey              ed25519.PublicKey
	Approves               []string // actions that this person may decide
}

// Options set up an authority.
type Options struct {
	Principals []Principal
	// Policy lists the operations of each actor. Nothing else is allowed.
	Policy map[string][]string
	Now    func() int64
	// Strict stands for the rules that the service will add: a signature covers the task, issue, repository, revision and question as well,
	// each approval of a person is used up once, nobody can abstain, and a halt ends all earlier signatures.
	Strict bool
	// Grants continues an earlier record.
	Grants []operations.GrantRecord
}

// Authority implements operations.Authority.
type Authority struct {
	mu         sync.Mutex
	principals map[string]Principal
	policy     map[string][]string
	now        func() int64
	strict     bool
	revoked    map[string]bool
	grants     []operations.GrantRecord
	halted     bool
	epoch      int64
	used       map[string]*use // by decision ID
}

type use struct {
	ticket, operation string
	state             string // started, done or not_done
}

var _ operations.Authority = (*Authority)(nil)

// New makes an authority.
func New(o Options) *Authority {
	a := &Authority{principals: map[string]Principal{}, policy: o.Policy, now: o.Now, strict: o.Strict, revoked: map[string]bool{}, grants: slices.Clone(o.Grants), epoch: 1, used: map[string]*use{}}
	for _, p := range o.Principals {
		a.principals[p.ID] = p
	}
	return a
}

// KeyFrom derives a throwaway key from a word.
func KeyFrom(seed string) ed25519.PrivateKey {
	b, err := hex.DecodeString(wire.SHA256Hex([]byte(seed)))
	if err != nil {
		panic(err)
	}
	return ed25519.NewKeyFromSeed(b)
}

func payload(statement any) []byte {
	b, err := wire.Canonical(statement)
	if err != nil {
		panic(err)
	}
	return append([]byte("dsi.signed-decision.v1\n"), b...)
}

// Sign makes an envelope as a person would. It gives no permission by itself.
func Sign(decision map[string]any, epoch int64, key ed25519.PrivateKey) map[string]any {
	s := ed25519.Sign(key, payload(map[string]any{"decision": decision, "epoch": epoch}))
	return map[string]any{"schema": "dsi.signed-decision.v1", "decision": decision, "epoch": epoch, "signature": base64.StdEncoding.EncodeToString(s)}
}

// SignBound makes an envelope for a strict authority. The signature also covers what the decision is about and the present epoch of the
// authority.
func (a *Authority) SignBound(decision map[string]any, epoch int64, about operations.About, key ed25519.PrivateKey) map[string]any {
	a.mu.Lock()
	defer a.mu.Unlock()
	about.Action, about.ExcludePerson, about.Reviewer = "", "", ""
	statement := map[string]any{"decision": decision, "epoch": epoch, "about": about, "authority_epoch": a.epoch}
	b, err := wire.Canonical(statement)
	if err != nil {
		panic(err)
	}
	return map[string]any{"schema": operations.Carrier, "epoch": epoch, "decision": decision, "envelope": map[string]any{
		"payload": base64.StdEncoding.EncodeToString(b), "signature": base64.StdEncoding.EncodeToString(ed25519.Sign(key, payload(statement))),
	}}
}

// Revoke withdraws an account for good.
func (a *Authority) Revoke(id string) {
	a.mu.Lock()
	defer a.mu.Unlock()
	a.revoked[id] = true
}

// IsRevoked tells whether an account was withdrawn. For a strict authority all accounts of one person end together.
func (a *Authority) IsRevoked(id string) bool {
	a.mu.Lock()
	defer a.mu.Unlock()
	return a.isRevoked(id)
}

func (a *Authority) isRevoked(id string) bool {
	if a.revoked[id] || !a.strict {
		return a.revoked[id]
	}
	for other := range a.revoked {
		if p, ok := a.principals[id]; ok && operations.Same(a.principals[other].Person, p.Person) {
			return true
		}
	}
	return false
}

// Halt stops everything. Signatures from before do not come back.
func (a *Authority) Halt() {
	a.mu.Lock()
	defer a.mu.Unlock()
	a.halted = true
	a.epoch++
}

// AnnounceHalt stops everything before the halt is durable, so the epoch is still the old one.
func (a *Authority) AnnounceHalt() {
	a.mu.Lock()
	defer a.mu.Unlock()
	a.halted = true
}

// Grants is the record of all requests for effects.
func (a *Authority) Grants() []operations.GrantRecord {
	a.mu.Lock()
	defer a.mu.Unlock()
	return slices.Clone(a.grants)
}

// Counts tells how many approvals are in each state.
func (a *Authority) Counts() (started, done, notDone int) {
	a.mu.Lock()
	defer a.mu.Unlock()
	for _, u := range a.used {
		switch u.state {
		case "started":
			started++
		case "done":
			done++
		default:
			notDone++
		}
	}
	return started, done, notDone
}

// Unsettled lists the approvals whose step nobody reported.
func (a *Authority) Unsettled() []operations.OpenApproval {
	a.mu.Lock()
	defer a.mu.Unlock()
	var out []operations.OpenApproval
	for id, u := range a.used {
		if u.state == "started" {
			out = append(out, operations.OpenApproval{Ticket: u.ticket, Decision: id})
		}
	}
	return out
}

func refuse(code string) error { return wire.Fail(wire.Refused, code) }

// Open gives a session to every actor. Authorize looks at the policy.
func (a *Authority) Open(_ context.Context, o bridge.Opening) (bridge.Session, error) {
	return bridge.Session{Token: "session." + o.Actor.ID, Actor: o.Actor, Purpose: o.Purpose, Task: o.Task, Epoch: 1}, nil
}

// Check refuses every grant after a halt.
func (a *Authority) Check(context.Context, bridge.Grant) error {
	a.mu.Lock()
	defer a.mu.Unlock()
	if a.halted {
		return refuse("halted")
	}
	return nil
}

// Settle takes every report. This stand-in has no budgets.
func (a *Authority) Settle(context.Context, bridge.Grant, bridge.Usage) error { return nil }

// Authorize gives one grant for one attempt of one operation.
func (a *Authority) Authorize(_ context.Context, x bridge.Action) (bridge.Grant, error) {
	a.mu.Lock()
	defer a.mu.Unlock()
	code := ""
	switch {
	case a.halted:
		code = "halted"
	case a.isRevoked(x.Session.Actor.ID):
		code = "actor_revoked"
	case !slices.Contains(a.policy[x.Session.Actor.ID], x.Operation):
		code = "operation_not_allowed"
	}
	id := wire.MustDigest(map[string]any{"actor": x.Session.Actor.ID, "operation": x.Operation, "workflow": x.Subject, "key": x.Key, "attempt": x.Attempt, "n": len(a.grants)})
	a.grants = append(a.grants, operations.GrantRecord{ID: id, Actor: x.Session.Actor.ID, Operation: x.Operation, Workflow: x.Subject, Key: x.Key, Attempt: x.Attempt, Allowed: code == ""})
	if code != "" {
		return bridge.Grant{}, refuse(code)
	}
	return bridge.Grant{ID: id, ActionDigest: wire.MustDigest(x), ExpiresAt: a.now() + grantMS}, nil
}

// Halted tells whether everything is stopped.
func (a *Authority) Halted(context.Context) (bool, error) {
	a.mu.Lock()
	defer a.mu.Unlock()
	return a.halted, nil
}

// Finish closes a used approval.
func (a *Authority) Finish(_ context.Context, ticket string, recorded bool) error {
	a.mu.Lock()
	defer a.mu.Unlock()
	for _, u := range a.used {
		if u.ticket == ticket {
			if u.state == "started" {
				if u.state = "not_done"; recorded {
					u.state = "done"
				}
			}
			return nil
		}
	}
	return refuse("operation_unknown")
}

// asked is a Question after its way through JSON, as the service would see it.
type asked struct {
	operations.Question
	envelope map[string]any
}

func receive(q operations.Question) asked {
	out := asked{Question: q}
	if g, err := wire.Generic(q.Envelope); err == nil {
		out.envelope, _ = g.(map[string]any)
	}
	return out
}

// Verify checks a signed decision. The reason is "" only when it holds for exactly this question.
func (a *Authority) Verify(_ context.Context, question operations.Question) (operations.Ruling, error) {
	q := receive(question)
	a.mu.Lock()
	defer a.mu.Unlock()
	if q.SubjectKind == "reviewer" {
		id := q.About.Reviewer
		if a.isRevoked(id) {
			return operations.Ruling{Reason: "revoked"}, nil
		}
		return operations.Ruling{DecidedBy: id, Outcome: "allow"}, nil
	}
	d, _ := q.envelope["decision"].(map[string]any)
	by, _ := d["decided_by"].(map[string]any)
	id, _ := by["id"].(string)
	outcome, _ := d["outcome"].(string)
	check := a.plain
	if a.strict {
		check = a.bound
	}
	code := check(q, d, by)
	if code != "" {
		return operations.Ruling{Reason: code}, nil
	}
	r := operations.Ruling{DecidedBy: id, Outcome: outcome}
	if a.strict && !q.Historic {
		if q.Kind == "review" {
			if a.halted {
				return operations.Ruling{Reason: "authority_halted"}, nil
			}
			return r, nil
		}
		return a.useUp(q, d, r), nil
	}
	return r, nil
}

func numberOf(v any) (int64, bool) {
	switch n := v.(type) {
	case int64:
		return n, true
	case float64:
		return int64(n), n == float64(int64(n))
	}
	return 0, false
}

func (a *Authority) signature(id string, statement any, text any) bool {
	s, _ := text.(string)
	sig, err := base64.StdEncoding.DecodeString(s)
	key := a.principals[id].PublicKey
	return err == nil && len(key) == ed25519.PublicKeySize && ed25519.Verify(key, payload(statement), sig)
}

func (a *Authority) registered(by map[string]any) (Principal, bool) {
	id, _ := by["id"].(string)
	p, ok := a.principals[id]
	return p, ok && p.Kind == by["kind"] && p.Role == by["role"]
}

func independent(p Principal, q asked) bool {
	return q.Exclude == "" || !strings.EqualFold(p.ID, q.Exclude) && !operations.Same(p.Person, q.About.ExcludePerson)
}

// timing looks at the life of a decision. A historic question asks whether it was valid when it was made.
func (a *Authority) timing(d map[string]any, historic bool) string {
	from, _ := wire.UTCMillis(d["decided_at"].(string))
	to, _ := wire.UTCMillis(d["expires_at"].(string))
	now := a.now()
	if historic {
		now = from
	}
	switch {
	case to <= from || to-from > MaxApprovalMS:
		return "bad_lifetime"
	case now < from:
		return "not_yet_valid"
	case now >= to:
		return "expired"
	}
	return ""
}

func (a *Authority) plain(q asked, d, by map[string]any) string {
	e := q.envelope
	epoch, ok := numberOf(e["epoch"])
	if _, signed := e["signature"].(string); e["schema"] != "dsi.signed-decision.v1" || !ok || !signed || len(wire.Problems("decision", d)) > 0 {
		return "malformed"
	}
	who, ok := a.registered(by)
	subject, _ := d["subject"].(map[string]any)
	switch {
	case !ok:
		return "not_registered"
	case a.isRevoked(who.ID):
		return "revoked"
	case !independent(who, q):
		return "not_independent"
	case d["kind"] != q.Kind:
		return "wrong_kind"
	case q.Kind == "human-approval" && (who.Kind != "human" || who.Role != "human-owner" || !slices.Contains(who.Approves, q.About.Action)):
		return "not_allowed_to_approve"
	case !a.signature(who.ID, map[string]any{"decision": d, "epoch": epoch}, e["signature"]):
		return "bad_signature"
	case subject["kind"] != q.SubjectKind || subject["digest"] != q.Subject:
		return "for_something_else"
	case epoch != q.Epoch:
		return "from_an_earlier_epoch"
	}
	return a.timing(d, q.Historic)
}

func (a *Authority) bound(q asked, d, by map[string]any) string {
	e := q.envelope
	epoch, ok := numberOf(e["epoch"])
	inner, _ := e["envelope"].(map[string]any)
	text, _ := inner["payload"].(string)
	raw, err := base64.StdEncoding.DecodeString(text)
	if e["schema"] != operations.Carrier || !ok || inner == nil || err != nil {
		return "malformed"
	}
	parsed, err := wire.Parse(raw)
	s, _ := parsed.(map[string]any)
	// The readable part is only a copy. Whoever changes it gets nothing.
	if err != nil || s == nil || !same(s["decision"], d) || !same(s["epoch"], epoch) || len(wire.Problems("decision", d)) > 0 {
		return "malformed"
	}
	about, _ := s["about"].(map[string]any)
	who, ok := a.registered(by)
	subject, _ := d["subject"].(map[string]any)
	operation, _ := subject["kind"].(string)
	question, whole := about["question"], q.About.TaskID == ""
	differs := func(name string, want any) bool { return !whole && !same(about[name], want) }
	switch {
	case !ok:
		return "not_registered"
	case !a.signature(who.ID, s, inner["signature"]):
		return "signature_invalid"
	case a.isRevoked(who.ID):
		return "reviewer_withdrawn"
	case !independent(who, q):
		return "reviewer_is_author"
	case d["kind"] != q.Kind || q.Kind == "human-approval" && who.Kind != "human" || q.Kind == "review" && who.Kind == "human":
		return "wrong_operation"
	case d["outcome"] == "abstain":
		return "outcome_not_allowed"
	case whole != (len(about) == 0) || differs("task_id", q.About.TaskID):
		return "wrong_task"
	case differs("issue", q.About.Issue):
		return "issue_out_of_scope"
	case differs("repo", q.About.Repo):
		return "wrong_repository"
	case differs("revision", q.About.Revision):
		return "revision_changed"
	case operation != q.SubjectKind || subject["digest"] != q.Subject || q.SubjectKind == "release" && (q.About.Question == nil || !same(question, *q.About.Question)):
		return "input_changed"
	}
	at, _ := numberOf(s["authority_epoch"])
	when := a.timing(d, q.Historic)
	switch {
	case when == "bad_lifetime":
		return "decision_lifetime"
	case !q.Historic && (epoch != q.Epoch || at != a.epoch):
		return "from_an_earlier_epoch"
	}
	return when
}

func same(a, b any) bool {
	x, err1 := wire.Digest(a)
	y, err2 := wire.Digest(b)
	return err1 == nil && err2 == nil && x == y
}

// useUp consumes the approval of a person. Settle must follow.
func (a *Authority) useUp(q asked, d map[string]any, r operations.Ruling) operations.Ruling {
	id, _ := d["id"].(string)
	operation := wire.MustDigest(map[string]any{"kind": q.SubjectKind, "subject": q.Subject, "about": q.About, "epoch": q.Epoch})
	if a.halted {
		return operations.Ruling{Reason: "halted"}
	}
	if a.used[id] != nil {
		return operations.Ruling{Reason: "decision_used"}
	}
	for _, u := range a.used {
		if u.operation == operation && u.state == "done" {
			return operations.Ruling{Reason: "authority_already_done"}
		}
	}
	r.Ticket = fmt.Sprintf("ticket.%d", len(a.used)+1)
	a.used[id] = &use{r.Ticket, operation, "started"}
	return r
}
