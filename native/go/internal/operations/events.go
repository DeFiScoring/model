package operations

import (
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Intent announces an effect before it is sent.
type Intent struct {
	Key     string `json:"key"`
	Kind    Kind   `json:"kind"`
	Args    Args   `json:"args"`
	Grant   string `json:"grant"`
	Attempt int    `json:"attempt"`
}

// Outcome records what happened to an announced effect.
type Outcome struct {
	Key       string  `json:"key"`
	State     string  `json:"state"`
	Result    *Result `json:"result"`
	Code      *string `json:"code"`
	Via       string  `json:"via"`
	Ambiguous bool    `json:"ambiguous"`
}

// Looked lists operations that can no longer arrive.
type Looked struct {
	Keys []string `json:"keys"`
}

// Step is a transition as it is stored.
type Step struct {
	Event string `json:"event"`
	From  string `json:"from"`
	To    string `json:"to"`
	Facts Facts  `json:"facts"`
}

type halted struct {
	By     string `json:"by"`
	Reason string `json:"reason"`
}

type adopted struct {
	Approval   Approval `json:"approval"`
	LostAfter  int64    `json:"lost_after"`
	AnchorSeq  int64    `json:"anchor_seq"`
	AnchorHash string   `json:"anchor_hash"`
	Generation int64    `json:"generation"`
}

// Event is one row of the ledger. Exactly one body is set, and none for the events that concern the whole ledger.
type Event struct {
	Seq      int64
	Workflow string
	Type     string
	Ref      string
	At       int64

	Created    *Proposal
	Lease      *Lease
	Intent     *Intent
	Outcome    *Outcome
	Looked     *Looked
	Rollback   *Rollback
	Observed   *Delivery
	Transition *Step
}

// read decodes the stored body. A body of another form is damage, also when its hash fits.
func (e *Event) read(body string) error {
	var into any
	switch e.Type {
	case "created":
		e.Created = &Proposal{}
		into = e.Created
	case "lease":
		e.Lease = &Lease{}
		into = e.Lease
	case "intent":
		e.Intent = &Intent{}
		into = e.Intent
	case "outcome":
		e.Outcome = &Outcome{}
		into = e.Outcome
	case "looked":
		e.Looked = &Looked{}
		into = e.Looked
	case "rollback":
		e.Rollback = &Rollback{}
		into = e.Rollback
	case "observed":
		e.Observed = &Delivery{}
		into = e.Observed
	case "transition":
		e.Transition = &Step{}
		into = e.Transition
	case "halted":
		into = &halted{}
	case "adopted":
		into = &adopted{}
	case "resumed":
		into = &Rollback{}
	default:
		return wire.Fail(wire.Drift, "ledger_damaged")
	}
	if wire.Decode([]byte(body), into) != nil {
		return wire.Fail(wire.Drift, "ledger_damaged")
	}
	return nil
}
