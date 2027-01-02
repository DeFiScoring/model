package operations

import (
	"context"
	"encoding/base64"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Question asks whether a signed approval holds for exactly this.
type Question struct {
	Kind        string `json:"kind"` // review or human-approval
	SubjectKind string `json:"subject_kind"`
	Subject     string `json:"subject"` // digest
	Actor       string `json:"actor"`
	About       About  `json:"about"`
	Exclude     string `json:"exclude"`  // an author who cannot approve, or ""
	Epoch       int64  `json:"epoch"`    // generation of the ledger
	Historic    bool   `json:"historic"` // did it hold when it was signed?
	Envelope    any    `json:"envelope"`
}

// Ruling is the answer to a Question. Reason is "" only when the approval holds.
// A ticket is set when the approval was used up. Finish must follow.
type Ruling struct {
	Reason    string `json:"reason"`
	DecidedBy string `json:"decided_by"`
	Outcome   string `json:"outcome"`
	Ticket    string `json:"ticket"`
}

// Approvals answers questions about signed approvals. A review can be read again. The approval of a person is used up.
type Approvals interface {
	Verify(ctx context.Context, q Question) (Ruling, error)
	// Finish tells whether the step that used an approval was recorded.
	Finish(ctx context.Context, ticket string, recorded bool) error
}

// Authority is all that the lifecycle asks the authority.
type Authority interface {
	bridge.Authority
	Approvals
}

// Carrier is the schema of an envelope of the authority together with a readable copy of the decision in it.
const Carrier = "dsi.operations-approval.v1"

// Host tells what the authority has to be asked for, beside the facts of a workflow.
type Host struct {
	Purpose string // of the trust policy
	Ledger  About  // stands for a decision about the whole ledger, which belongs to no task
}

type connected struct {
	bridge.Authority
	decisions bridge.Decisions
	host      Host
}

// Connect asks the real service. Without one, everything is refused.
func Connect(a bridge.Authority, d bridge.Decisions, h Host) Authority {
	if a == nil {
		a = bridge.None{}
	}
	if d == nil {
		d = bridge.None{}
	}
	return connected{a, d, h}
}

// operationOf names the decision of a person in the trust policy. An action that is not here has none, so nobody can approve it.
var operationOf = map[string]string{
	"release": "release_decide", "resume": "workflow_restart", "rollback": "workflow_rollback", "close": "workflow_close", "resume_all": "lifecycle_restart", "adopt": "lifecycle_adopt",
}

// Request is what somebody signs to answer a question. Whoever signs and whoever asks build it from their own facts.
func (h Host) Request(q Question, outcome string) (bridge.DecisionRequest, error) {
	at := q.About
	if at.TaskID == "" {
		at.TaskID, at.Issue, at.Repo, at.Revision = h.Ledger.TaskID, h.Ledger.Issue, h.Ledger.Repo, h.Ledger.Revision
	}
	r := bridge.DecisionRequest{Audience: "operations", Purpose: h.Purpose, Actor: q.Actor, Task: at.TaskID, Issue: at.Issue, Repo: at.Repo, Revision: at.Revision, Subject: bridge.Subject{Kind: q.SubjectKind, Digest: q.Subject}, Authors: []string{q.Actor}}
	if q.Exclude != "" {
		r.Authors = []string{q.Exclude}
	}
	switch {
	case q.Kind == "review" && (q.SubjectKind == "patch" || q.SubjectKind == "evidence"):
		// The trust policy knows reviews only for the audience of the scheduler. The input names the lifecycle, so none fits both.
		r.Operation, r.Audience = "task_review", "scheduler"
		if outcome == "abstain" {
			r.Operation = "review_abstain"
		}
	case q.Kind == "human-approval":
		r.Operation = operationOf[at.Action]
	}
	if r.Operation == "" {
		return r, wire.Fail(wire.Refused, "operation_unknown")
	}
	if q.Kind == "review" && q.SubjectKind == "patch" {
		if !digestForm.MatchString(at.ReviewEvidence) {
			return r, wire.Fail(wire.Refused, "review_evidence_missing")
		}
		r.PatchDigest = &q.Subject
	}
	var question any
	if q.SubjectKind == "release" && at.Question != nil {
		question = *at.Question
	}
	input := map[string]any{"schema": Carrier, "kind": q.Kind, "subject_kind": q.SubjectKind, "subject": q.Subject, "epoch": q.Epoch, "question": question}
	if r.PatchDigest != nil {
		input["review_evidence"] = at.ReviewEvidence
	}
	var err error
	r.InputDigest, err = wire.Digest(input)
	return r, err
}

// carried returns the envelope of the authority inside a carrier, with the readable decision and its generation.
func carried(v any) (envelope map[string]any, decision any, ok bool) {
	g, err := wire.Generic(v)
	e, _ := g.(map[string]any)
	envelope, _ = e["envelope"].(map[string]any)
	return envelope, e["decision"], err == nil && len(e) == 4 && e["schema"] == Carrier && envelope != nil
}

func sameValue(a, b any) bool {
	x, err1 := wire.Digest(a)
	y, err2 := wire.Digest(b)
	return err1 == nil && err2 == nil && x == y
}

// Verify has the authority check an approval. The readable copy must say what was signed. The approval of a person is used up for exactly
// this step, and Finish must follow.
func (c connected) Verify(ctx context.Context, q Question) (Ruling, error) {
	if q.SubjectKind == "reviewer" {
		err := c.decisions.Reviewer(ctx, q.About.Reviewer)
		switch code := wire.CodeOf(err); {
		case err == nil:
			return Ruling{DecidedBy: q.About.Reviewer}, nil
		case code == "reviewer_unknown", code == "reviewer_withdrawn", code == "key_withdrawn":
			return Ruling{Reason: code}, nil
		default:
			return Ruling{}, err
		}
	}
	envelope, readable, ok := carried(q.Envelope)
	s, known := readSigned(q.Envelope)
	if !ok || !known {
		return Ruling{Reason: "malformed"}, nil
	}
	if q.Historic {
		q.Epoch = s.epoch
	} else if s.epoch != q.Epoch {
		return Ruling{Reason: "from_an_earlier_epoch"}, nil
	}
	r, err := c.host.Request(q, s.outcome)
	if err != nil {
		return Ruling{}, err
	}
	yes := Ruling{DecidedBy: s.by.ID, Outcome: s.outcome}
	if q.Kind == "review" {
		look := c.decisions.Verify
		if q.Historic && s.outcome == "deny" {
			look = c.decisions.Objection
		}
		got, err := look(ctx, r, envelope)
		switch code := wire.CodeOf(err); {
		case err == nil && !sameValue(got.Decision, readable):
			return Ruling{Reason: "malformed"}, nil
		case err == nil:
			return yes, nil
		case code == "decision_expired" && !q.Historic:
			return Ruling{Reason: "expired"}, nil
		case code == "decision_expired" && sameValue(payloadDecision(envelope), readable):
			// The authority says this only about a genuine decision to which everything else fits. Such an approval counts for nothing, but it
			// still replaces an older objection of the same reviewer: see Judge.
			return yes, nil
		case code == "decision_not_yet_valid":
			return Ruling{Reason: "not_yet_valid"}, nil
		case code == "authority_epoch_changed" && !q.Historic:
			return Ruling{Reason: "from_an_earlier_epoch"}, nil
		}
		return Ruling{}, err
	}
	b, err := c.decisions.Begin(ctx, r, envelope)
	switch {
	case wire.CodeOf(err) == "decision_expired":
		return Ruling{Reason: "expired"}, nil
	case wire.CodeOf(err) == "decision_not_yet_valid":
		return Ruling{Reason: "not_yet_valid"}, nil
	case err != nil:
		return Ruling{}, err
	case b.State != bridge.Started:
		return Ruling{Reason: "authority_" + b.State}, nil
	}
	ticket, err := wire.Canonical(b.Ticket)
	if err != nil {
		return Ruling{}, err
	}
	yes.Ticket = string(ticket)
	if !sameValue(b.Ruling.Decision, readable) {
		yes.Reason = "malformed"
	} else if err := c.decisions.Ready(ctx, b.Ticket); err != nil {
		if yes.Reason = wire.CodeOf(err); !bridge.IsRefusal(err) {
			yes.Reason = "authority_silent"
		}
	}
	return yes, nil // with its ticket, also when it does not hold: the authority has to hear that nothing happened
}

// payloadDecision is the decision inside an envelope that the authority called genuine.
func payloadDecision(envelope map[string]any) any {
	b, err := base64.StdEncoding.DecodeString(text(envelope["payload"]))
	if err != nil {
		return nil
	}
	v, _ := wire.Parse(b)
	s, _ := v.(map[string]any)
	return s["decision"]
}

// Finish can be repeated until the authority answers.
func (c connected) Finish(ctx context.Context, ticket string, recorded bool) error {
	var t bridge.Ticket
	if err := wire.Decode([]byte(ticket), &t); err != nil {
		return wire.Fail(wire.Usage, "ticket_malformed")
	}
	want := bridge.NotDone
	if recorded {
		want = bridge.Done
	}
	got, err := c.decisions.Finish(ctx, t, want)
	if err == nil && got != want {
		err = wire.Fail(wire.Drift, "recorded_otherwise")
	}
	return err
}
