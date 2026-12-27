package bridge

import (
	"context"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Subject names what a decision is about.
type Subject struct {
	Kind   string `json:"kind"`
	Digest string `json:"digest"`
}

// DecisionRequest is what a signed decision must have been made for. The service that acts on the decision builds it from its own facts and
// never from the envelope.
type DecisionRequest struct {
	Operation string `json:"operation"` // of the trust policy
	Audience  string `json:"audience"`  // the service that acts
	Purpose   string `json:"purpose"`
	Actor     string `json:"actor"` // who acts
	Task      string `json:"task_id"`
	Issue     int64  `json:"issue"`
	Repo      string `json:"repo"`
	Revision  string `json:"revision"`
	// InputDigest covers everything that makes the effect. Two decisions with the same input are two approvals of one effect.
	InputDigest string  `json:"input_digest"`
	PatchDigest *string `json:"patch_digest"`
	Subject     Subject `json:"subject"`
	// Authors are all who cannot decide. The service compares persons, not names.
	Authors []string `json:"authors"`
}

// Ruling is a decision that the authority accepted, as it was signed.
type Ruling struct {
	Decision  map[string]any `json:"decision"` // a dsi.decision.v1
	Reviewer  string         `json:"reviewer"`
	KeyID     string         `json:"keyid"`
	Assurance string         `json:"assurance"`
	ExpiresAt int64          `json:"expires_at"` // milliseconds since 1970
}

// Ticket is the use of one decision for one effect. Whoever has it can say how the effect ended.
type Ticket struct {
	OpKey    string `json:"op_key"`
	Attempt  int64  `json:"attempt"`
	Token    string `json:"token"`
	Deadline int64  `json:"deadline"`
}

// The states of an operation.
const (
	Started    = "started"
	Done       = "done"
	NotDone    = "not_done"
	Unknown    = "unknown"
	InProgress = "in_progress"  // somebody else started it
	Already    = "already_done" // it never runs again
)

// Begun is the answer to Begin. Only Started allows the effect, and only then there is a ticket.
type Begun struct {
	State  string
	OpKey  string
	Ticket Ticket
	Ruling Ruling
}

// Decisions is what a service asks before it acts on somebody's signature. Only the host side of the authority answers.
type Decisions interface {
	// Verify asks whether a decision holds now. It uses nothing up, so it permits no effect.
	Verify(ctx context.Context, r DecisionRequest, envelope any) (Ruling, error)
	// Objection asks whether somebody objected. It accepts only a refusal, also when its time is over or the authority was restarted.
	Objection(ctx context.Context, r DecisionRequest, envelope any) (Ruling, error)
	// Reviewer asks whether an account may sign decisions now, without one. It is for the choice of a reviewer and permits nothing.
	Reviewer(ctx context.Context, id string) error
	// Begin uses a decision up for one effect.
	Begin(ctx context.Context, r DecisionRequest, envelope any) (Begun, error)
	// Ready is the last question before the effect. Until it was asked, the record counts for nobody.
	Ready(ctx context.Context, t Ticket) error
	// Finish records Done, NotDone or Unknown, and returns what is recorded.
	Finish(ctx context.Context, t Ticket, state string) (string, error)
	// Outcome is the recorded state of an effect, or "" when nobody began it.
	Outcome(ctx context.Context, r DecisionRequest) (opKey, state string, err error)
	// Reconcile records what somebody found after a lost answer: Done or NotDone. The state is "" while it is too early to say NotDone.
	Reconcile(ctx context.Context, opKey, found, by string) (string, error)
}

// Verify refuses.
func (None) Verify(context.Context, DecisionRequest, any) (Ruling, error) {
	return Ruling{}, ErrNoAuthority
}

// Objection refuses.
func (None) Objection(context.Context, DecisionRequest, any) (Ruling, error) {
	return Ruling{}, ErrNoAuthority
}

// Reviewer refuses.
func (None) Reviewer(context.Context, string) error { return ErrNoAuthority }

// Begin refuses.
func (None) Begin(context.Context, DecisionRequest, any) (Begun, error) {
	return Begun{}, ErrNoAuthority
}

// Ready refuses.
func (None) Ready(context.Context, Ticket) error { return ErrNoAuthority }

// Finish refuses.
func (None) Finish(context.Context, Ticket, string) (string, error) { return "", ErrNoAuthority }

// Outcome refuses.
func (None) Outcome(context.Context, DecisionRequest) (opKey, state string, err error) {
	return "", "", ErrNoAuthority
}

// Reconcile refuses.
func (None) Reconcile(context.Context, string, string, string) (string, error) {
	return "", ErrNoAuthority
}

// about refuses a ruling that is not about the request.
func (x Ruling) about(r DecisionRequest) error {
	subject, _ := x.Decision["subject"].(map[string]any)
	by, _ := x.Decision["decided_by"].(map[string]any)
	if len(wire.Problems("decision", x.Decision)) > 0 || x.Reviewer == "" {
		return bad("answer_malformed")
	}
	if subject["kind"] != r.Subject.Kind || subject["digest"] != r.Subject.Digest || by["id"] != x.Reviewer {
		return wire.Fail(wire.Refused, "ruling_for_something_else")
	}
	return nil
}

// Verify passes the envelope on and never reads it.
func (r Remote) Verify(ctx context.Context, q DecisionRequest, envelope any) (Ruling, error) {
	return r.rule(ctx, "decision.verify", q, envelope)
}

// Objection passes the envelope on and never reads it.
func (r Remote) Objection(ctx context.Context, q DecisionRequest, envelope any) (Ruling, error) {
	got, err := r.rule(ctx, "decision.objection", q, envelope)
	if err == nil && got.Decision["outcome"] != "deny" {
		return Ruling{}, wire.Fail(wire.Refused, "ruling_for_something_else")
	}
	return got, err
}

// Reviewer accepts only an answer about the same account.
func (r Remote) Reviewer(ctx context.Context, id string) error {
	var got struct {
		Reviewer   string `json:"reviewer"`
		Active     bool   `json:"active"`
		TrustEpoch int64  `json:"trust_epoch"`
	}
	if err := r.ask(ctx, "reviewer.standing", map[string]any{"reviewer": id}, &got); err != nil {
		return err
	}
	if got.Reviewer != id {
		return wire.Fail(wire.Refused, "ruling_for_something_else")
	}
	if !got.Active {
		return bad("answer_malformed")
	}
	return nil
}

func (r Remote) rule(ctx context.Context, command string, q DecisionRequest, envelope any) (Ruling, error) {
	var got Ruling
	err := r.ask(ctx, command, map[string]any{"request": q, "envelope": envelope}, &got)
	if err == nil {
		err = got.about(q)
	}
	if err != nil {
		return Ruling{}, err
	}
	return got, nil
}

// Begin passes the envelope on and never reads it. If the answer is lost, Outcome tells whether the decision was used.
func (r Remote) Begin(ctx context.Context, q DecisionRequest, envelope any) (Begun, error) {
	none := func(err error) (Begun, error) { return Begun{}, err }
	var m map[string]any
	if err := r.Caller.Call(ctx, "operation.begin", map[string]any{"request": q, "envelope": envelope, "asks": true}, &m); err != nil {
		return none(err)
	}
	switch m["state"] {
	case Started:
		var got struct {
			State    string `json:"state"`
			Ticket   Ticket `json:"ticket"`
			Accepted Ruling `json:"accepted"`
		}
		if err := exactly(m, &got); err != nil {
			return none(err)
		}
		if err := got.Accepted.about(q); err != nil {
			return none(err)
		}
		return Begun{got.State, got.Ticket.OpKey, got.Ticket, got.Accepted}, nil
	case Already:
		var got struct {
			State  string  `json:"state"`
			OpKey  string  `json:"op_key"`
			Result *string `json:"result_digest"`
		}
		return Begun{State: Already, OpKey: textOf(m["op_key"])}, exactly(m, &got)
	case InProgress, Unknown:
		var got struct {
			State string `json:"state"`
			OpKey string `json:"op_key"`
		}
		err := exactly(m, &got)
		return Begun{State: got.State, OpKey: got.OpKey}, err
	}
	return none(bad("answer_malformed"))
}

// Ready says that the service has asked who decided, and asks whether the effect may still happen.
func (r Remote) Ready(ctx context.Context, t Ticket) error {
	input := map[string]any{"ticket": t}
	if err := r.confirm(ctx, "operation.confirm", input, "confirmed"); err != nil {
		return err
	}
	return r.confirm(ctx, "operation.check", input, "active")
}

// Finish works also while everything is stopped. It can be repeated.
func (r Remote) Finish(ctx context.Context, t Ticket, state string) (string, error) {
	var code any
	if state != Done {
		code = "effect_not_recorded"
	}
	var got struct {
		State string `json:"state"`
	}
	err := r.ask(ctx, "operation.finish", map[string]any{"ticket": t, "state": state, "result_digest": nil, "code": code}, &got)
	return got.State, err
}

// Outcome names the operation too, for Reconcile.
func (r Remote) Outcome(ctx context.Context, q DecisionRequest) (opKey, state string, err error) {
	var got struct {
		OpKey   string  `json:"op_key"`
		State   *string `json:"state"`
		Attempt *int64  `json:"attempt"`
	}
	if err := r.ask(ctx, "operation.outcome", map[string]any{"request": q}, &got); err != nil {
		return "", "", err
	}
	if got.State != nil {
		state = *got.State
	}
	return got.OpKey, state, nil
}

// Standing returns nil while a finished operation counts: recorded as done, and nobody withdrew the decision, the key or the reviewer.
func (r Remote) Standing(ctx context.Context, q DecisionRequest) error {
	return r.confirm(ctx, "operation.standing", map[string]any{"request": q}, "standing")
}

// Reconcile never repeats the effect.
func (r Remote) Reconcile(ctx context.Context, opKey, found, by string) (string, error) {
	var got struct {
		State *string `json:"state"`
		Wait  bool    `json:"wait"`
	}
	if err := r.ask(ctx, "operation.reconcile", map[string]any{"op_key": opKey, "found": found, "by": by}, &got); err != nil {
		return "", err
	}
	if got.Wait == (got.State != nil) {
		return "", bad("answer_malformed")
	}
	if got.Wait {
		return "", nil
	}
	return *got.State, nil
}
