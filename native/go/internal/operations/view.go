package operations

// Operation is one announced effect of a workflow.
type Operation struct {
	Key         string  `json:"key"`
	Kind        Kind    `json:"kind"`
	Args        Args    `json:"args"`
	State       string  `json:"state"` // pending, confirmed, rejected, absent or unknown
	Attempts    int     `json:"attempts"`
	Tries       int     `json:"tries"`     // attempts since a person last restarted the workflow
	Ambiguous   bool    `json:"ambiguous"` // at least one reply was unclear
	Certain     bool    `json:"certain"`   // nothing of it can arrive any more
	Result      *Result `json:"result"`
	Code        string  `json:"code"`
	Via         string  `json:"via"`
	Grant       string  `json:"grant"`
	AnnouncedAt int64   `json:"announced_at"`
}

func (o *Operation) unclear() bool { return o.State == "pending" || o.State == "unknown" }

// Operations are in the order in which they were first announced.
type Operations []*Operation

// Get finds an operation by its key, or nil.
func (o Operations) Get(key string) *Operation {
	for _, x := range o {
		if x.Key == key {
			return x
		}
	}
	return nil
}

// Result is what the service answered to an effect.
type Result struct {
	Target  string `json:"target"`
	Number  int64  `json:"number,omitzero"`
	ID      int64  `json:"id,omitzero"`
	Attempt int64  `json:"attempt,omitzero"`
}

// Effect is something that a workflow made and that is still there.
type Effect struct {
	Key    string `json:"key"`
	Kind   Kind   `json:"kind"`
	Target string `json:"target"`
}

// Lease says which worker may move a workflow.
type Lease struct {
	Holder    string `json:"holder"`
	Fence     int64  `json:"fence"`
	ExpiresAt int64  `json:"expires_at"`
}

// Delivery is an inbound event. Only its digest is kept, because nothing in it is believed.
type Delivery struct {
	Delivery      string `json:"delivery"`
	Type          string `json:"type"`
	PayloadDigest string `json:"payload_digest"`
}

// Rollback is the approval of a person to undo a workflow.
type Rollback struct {
	Approval Approval `json:"approval"`
}

// Proposal starts a workflow.
type Proposal struct {
	Task         Task    `json:"task"`
	Issue        int64   `json:"issue"`
	Dependencies []int64 `json:"dependencies"`
	Author       Actor   `json:"author"`
	AuthorPerson string  `json:"author_person"`
	Repo         string  `json:"repo"`
	BaseSHA      string  `json:"base_sha"`
	BaseBranch   string  `json:"base_branch"`
}

// View is the state of one workflow, worked out from its events. Text that is not known yet is empty.
type View struct {
	Proposal
	ID        string
	State     string
	Seq       int64 // last event
	CreatedAt int64
	UpdatedAt int64
	EnteredAt int64 // when the workflow came into this state

	Ops      Operations
	Live     []Effect
	Residue  []Effect // without a target: a comment, a request for a review or a rerun stays visible
	Observed []Delivery

	Candidates []string // patch digests
	Round      int
	Reruns     int
	Reopened   int
	Releases   int
	Reviewers  []Reviewer

	Lease       *Lease
	HistoryLost bool // a restored ledger was accepted, so there may be effects that no event names
	RollingBack *Rollback

	Escalations   int
	EscalatedFrom string
	EscalatedSeq  int64
	Reason        string

	Branch        string
	Head          string
	PatchDigest   string
	CandidateAt   int64
	Files         []FileChange
	Pull          int64
	Receipt       *Receipt
	Verdict       *Verdict
	Failure       string
	Analysis      *Analysis
	Release       *Release
	ReleaseDigest string
	AskedAt       *int64 // since when a person is asked about the release
}

// apply folds one event into the view.
func (v *View) apply(e *Event) {
	v.Seq, v.UpdatedAt = e.Seq, e.At
	switch {
	case e.Created != nil:
		v.Proposal, v.State, v.EnteredAt, v.CreatedAt = *e.Created, "task_proposed", e.At, e.At
	case e.Lease != nil:
		v.Lease = e.Lease
		if e.Lease.Holder == adoptionHolder {
			v.HistoryLost, v.RollingBack = true, nil
		}
	case e.Intent != nil:
		b := e.Intent
		o := v.Ops.Get(b.Key)
		if o == nil {
			o = &Operation{Key: b.Key, Kind: b.Kind, Args: b.Args}
			v.Ops = append(v.Ops, o)
		}
		o.State, o.Grant, o.AnnouncedAt, o.Certain = "pending", b.Grant, e.At, false
		o.Attempts++
		o.Tries++
	case e.Outcome != nil:
		v.outcome(e.Outcome)
	case e.Looked != nil:
		for _, k := range e.Looked.Keys {
			if o := v.Ops.Get(k); o != nil {
				o.Certain = true
			}
		}
	case e.Rollback != nil:
		v.RollingBack = e.Rollback
	case e.Observed != nil:
		v.Observed = append(v.Observed, *e.Observed)
	case e.Transition != nil:
		v.transition(e.Transition, e.Seq, e.At)
	}
}

func (v *View) outcome(b *Outcome) {
	o := v.Ops.Get(b.Key)
	if o == nil {
		return
	}
	o.State, o.Result, o.Code, o.Via = b.State, b.Result, value(b.Code), b.Via
	o.Ambiguous, o.Certain = o.Ambiguous || b.Ambiguous, b.State == "confirmed"
	if b.State != "confirmed" || b.Result == nil {
		return
	}
	spec := specs[o.Kind]
	if spec.ReversedBy != "" {
		v.Live = append(v.Live, Effect{o.Key, o.Kind, b.Result.Target})
	}
	if spec.Reverses != "" {
		var left []Effect
		for _, l := range v.Live {
			if l.Kind != spec.Reverses || l.Target != b.Result.Target {
				left = append(left, l)
			}
		}
		v.Live = left
	}
	if spec.Residue {
		v.Residue = append(v.Residue, Effect{Key: o.Key, Kind: o.Kind})
	}
}

func (v *View) transition(b *Step, seq, at int64) {
	f := &b.Facts
	switch b.Event {
	case "escalate":
		v.EscalatedFrom, v.Reason, v.EscalatedSeq = v.State, f.Reason, seq
		v.Escalations++
	case "propose_branch":
		v.Branch, v.Head = f.Branch, v.BaseSHA
	case "prepare_commit", "revise":
		v.CandidateAt, v.Head, v.PatchDigest, v.Files = at, f.Head, f.PatchDigest, f.Files
		v.Reruns, v.Reopened, v.Failure, v.ReleaseDigest, v.Receipt, v.AskedAt = 0, 0, "", "", nil, nil
		v.Candidates = append(v.Candidates, f.PatchDigest)
		if b.Event == "revise" {
			v.Round++
		}
	case "pass_tests", "fail_tests":
		v.Receipt = f.Receipt
	case "open_draft":
		v.Pull = f.Pull
	case "request_review", "replace_reviewers":
		v.Reviewers = f.Reviewers
	case "accept_review", "request_changes":
		v.Verdict = f.Verdict
	case "reopen_review":
		v.Verdict = f.Verdict
		v.Reopened++
	case "fail_ci":
		if v.Analysis = f.Analysis; f.Analysis != nil {
			v.Failure = f.Analysis.Kind
		}
	case "rerun_ci":
		v.Reruns++
	case "prepare_release":
		if v.Release = f.Release; f.Release != nil {
			v.ReleaseDigest = f.Release.ReleaseDigest
		}
		v.Releases++
	case "await_decision":
		// The wait for a person counts from the first request for this candidate, also when a review is renewed meanwhile.
		if v.AskedAt == nil {
			v.AskedAt = &at
		}
	case "resume":
		v.Reason, v.AskedAt, v.Reopened = "", nil, 0
		if b.To == "decision_pending" {
			v.AskedAt = &at
		}
		for _, o := range v.Ops {
			o.Tries = 0
		}
	case "abort":
		v.Reason = f.Reason
	}
	v.State, v.EnteredAt = b.To, at
}

func value(s *string) string {
	if s == nil {
		return ""
	}
	return *s
}

// optional is nil for an empty text, which the stored format writes as null.
func optional(s string) *string {
	if s == "" {
		return nil
	}
	return &s
}
