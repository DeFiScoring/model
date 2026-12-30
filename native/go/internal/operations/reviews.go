package operations

import (
	"cmp"
	"context"
	"regexp"
	"slices"
	"strings"
	"sync"
	"unicode"
	"unicode/utf8"

	"golang.org/x/text/cases"
	"golang.org/x/text/language"
	"golang.org/x/text/unicode/norm"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// The two roles that must approve a change.
const (
	CodeReviewer     = "independent-code-reviewer"
	SecurityReviewer = "security-reviewer"
)

// RequiredRoles lists the roles that must approve a change.
var RequiredRoles = [...]string{CodeReviewer, SecurityReviewer}

func lower(s string) string {
	for i := range len(s) {
		if s[i] >= utf8.RuneSelf {
			return cases.Lower(language.Und).String(s) // a Caser has state, so each call makes its own
		}
	}
	return strings.ToLower(s)
}

// Plain is one spelling for an ID or a person: no letter case, no width, no spaces and nothing invisible.
func Plain(s string) string {
	return lower(strings.Map(func(r rune) rune {
		if isSpace(r) || unicode.In(r, unicode.Cf, unicode.Zs) {
			return -1
		}
		return r
	}, norm.NFKC.String(s)))
}

// Same tells whether two spellings mean one ID or one person.
func Same(a, b string) bool { return Plain(a) == Plain(b) }

// Account is one registered reviewer or verifier. Person joins the accounts of one person or model.
type Account struct {
	ID        string   `json:"id"`
	Person    string   `json:"person"`
	Role      string   `json:"role"`
	Kind      string   `json:"kind"`
	Expertise []string `json:"expertise"` // path prefixes
	Load      int      `json:"load"`
}

// Selection asks for the reviewers of a change.
type Selection struct {
	Registry             []Account
	AuthorID, AuthorName string // the account and the person behind it
	Paths                []string
	Excluded             []string // persons
	Keep                 []string // account IDs that stay if they still fit
	// Revoked asks whether an account lost the right to review. Nil means that none did.
	Revoked func(id string) (bool, error)
}

// SelectReviewers returns one reviewer for each required role and the roles that nobody can fill. The choice depends only on its input.
func SelectReviewers(s Selection) (chosen []Reviewer, missing []string, err error) {
	chosen, missing = []Reviewer{}, []string{}
	score := func(a Account) int {
		n := 0
		for _, p := range s.Paths {
			if slices.ContainsFunc(a.Expertise, func(e string) bool { return strings.HasPrefix(p, e) }) {
				n++
			}
		}
		return n
	}
	for _, role := range RequiredRoles {
		var pool []Account
		for _, a := range s.Registry {
			fits := a.Role == role && !Same(a.ID, s.AuthorID) && !Same(a.Person, s.AuthorName) && score(a) > 0 &&
				!slices.ContainsFunc(s.Excluded, func(p string) bool { return Same(p, a.Person) }) &&
				!slices.ContainsFunc(chosen, func(c Reviewer) bool { return Same(c.Person, a.Person) })
			if fits {
				pool = append(pool, a)
			}
		}
		// Whoever is kept comes first, in the order of the registry.
		kept := func(a Account) bool { return slices.Contains(s.Keep, a.ID) }
		slices.SortStableFunc(pool, func(a, b Account) int {
			switch {
			case kept(a) && kept(b):
				return 0
			case kept(a):
				return -1
			case kept(b):
				return 1
			}
			return cmp.Or(cmp.Compare(score(b), score(a)), cmp.Compare(a.Load, b.Load), wire.Compare(a.ID, b.ID))
		})
		found := false
		for _, a := range pool {
			// The authority is asked only about somebody who would be chosen.
			if s.Revoked != nil {
				gone, err := s.Revoked(a.ID)
				if err != nil {
					return nil, nil, err
				}
				if gone {
					continue
				}
			}
			chosen, found = append(chosen, Reviewer{ID: a.ID, Person: a.Person, Role: role}), true
			break
		}
		if !found {
			missing = append(missing, role)
		}
	}
	return chosen, missing, nil
}

// Thread is a conversation on a pull request.
type Thread struct {
	ID       string `json:"id"`
	Resolved bool   `json:"resolved"`
}

// Accepted is one approval that counts.
type Accepted struct {
	By        string `json:"by"`
	Role      string `json:"role"`
	Decision  string `json:"decision"`
	Digest    string `json:"digest"`
	ExpiresAt string `json:"expires_at"`
}

// Waiting is a reviewer without an approval that counts.
type Waiting struct {
	By        string `json:"by"`
	Role      string `json:"role"`
	Abstained bool   `json:"abstained"`
}

// Objection is a review against the change.
type Objection struct {
	By     string `json:"by"`
	Reason string `json:"reason"`
	Digest string `json:"digest"`
}

// RefusedReview is a review that does not count, with the reason.
type RefusedReview struct {
	By   *string `json:"by"`
	Code string  `json:"code"`
}

// Verdict is the judgement of all reviews for one exact patch.
// Status is approved, changes_requested, rejected or pending.
type Verdict struct {
	Status      string          `json:"status"`
	Head        string          `json:"head"`
	PatchDigest string          `json:"patch_digest"`
	Accepted    []Accepted      `json:"accepted"`
	Waiting     []Waiting       `json:"waiting"`
	Objections  []Objection     `json:"objections"`
	OpenThreads []string        `json:"open_threads"`
	Refused     []RefusedReview `json:"refused"`
}

// signed is the readable part of a signed decision. The authority must refuse an envelope whose readable part differs from the
// signed one. Go reads it only to know whom the authority confirmed and what they said, and compares both with the ruling.
type signed struct {
	epoch                     int64
	id, kind, outcome, reason string
	by                        Actor
	decidedAt, expiresAt      string
	from                      int64
	digest                    string // of the readable decision
}

var signedID = regexp.MustCompile(`^[a-z][a-z0-9]*(?:[._:-][A-Za-z0-9]+)*$`)

func text(v any) string { s, _ := v.(string); return s }

// readSigned reads { epoch, decision } from an envelope. false means that the envelope has another form.
func readSigned(envelope any) (signed, bool) {
	g, err := wire.Generic(envelope)
	if err != nil {
		return signed{}, false
	}
	e, _ := g.(map[string]any)
	d, _ := e["decision"].(map[string]any)
	by, _ := d["decided_by"].(map[string]any)
	s := signed{id: text(d["id"]), kind: text(d["kind"]), outcome: text(d["outcome"]), reason: text(d["reason"]), decidedAt: text(d["decided_at"]), expiresAt: text(d["expires_at"])}
	s.by = Actor{ID: text(by["id"]), Role: text(by["role"]), Kind: text(by["kind"])}
	switch n := e["epoch"].(type) {
	case float64:
		if s.epoch = int64(n); float64(s.epoch) != n {
			return signed{}, false
		}
	case int64:
		s.epoch = n
	case int:
		s.epoch = int64(n)
	default:
		return signed{}, false
	}
	var ok1, ok2 bool
	s.from, ok1 = wire.UTCMillis(s.decidedAt)
	_, ok2 = wire.UTCMillis(s.expiresAt)
	_, known := strictness[s.outcome]
	if !ok1 || !ok2 || !known || !wire.IsReason(s.reason) || !signedID.MatchString(s.id) || len(s.id) > 128 || !signedID.MatchString(s.by.ID) || len(s.by.ID) > 128 || s.by.Role == "" || s.by.Kind == "" {
		return signed{}, false
	}
	s.digest, err = wire.Digest(d)
	return s, err == nil
}

// signerOf is the name that an envelope claims, shortened, or nil. For the list of refused reviews.
func signerOf(envelope any) *string {
	g, _ := wire.Generic(envelope)
	e, _ := g.(map[string]any)
	d, _ := e["decision"].(map[string]any)
	by, _ := d["decided_by"].(map[string]any)
	id, ok := by["id"].(string)
	if !ok {
		return nil
	}
	id = cutUnits(id, 128)
	return &id
}

var strictness = map[string]int{"deny": 2, "abstain": 1, "allow": 0}

// About binds a question to the authority to one place in the lifecycle. The authority compares it with what was signed.
type About struct {
	Action   string `json:"action,omitzero"` // the step that a person decides
	TaskID   string `json:"task_id,omitzero"`
	Issue    int64  `json:"issue,omitzero"`
	Repo     string `json:"repo,omitzero"`
	Revision string `json:"revision,omitzero"`
	// Question counts how often the workflow was stopped, so the same release after a "no" is a new question.
	Question *int `json:"question,omitzero"`
	// ExcludePerson is the person behind the excluded account, who has no other account that may approve.
	ExcludePerson  string `json:"exclude_person,omitzero"`
	Reviewer       string `json:"reviewer,omitzero"`
	ReviewEvidence string `json:"review_evidence,omitzero"`
}

func about(v *View) About {
	return About{TaskID: v.Task.ID, Issue: v.Issue, Repo: v.Repo, Revision: v.BaseSHA}
}

// ReviewQuestion binds the signed patch decision to the candidate commit,
// author, allowed scope, and exact independent verification receipt.
func ReviewQuestion(v *View, actor string, epoch int64) Question {
	at := about(v)
	at.ExcludePerson = v.AuthorPerson
	if v.Receipt != nil && v.Head != "" {
		at.ReviewEvidence = wire.MustDigest(map[string]any{
			"head": v.Head, "scope": v.Task.Scope, "receipt": v.Receipt, "author": v.Author,
		})
	}
	return Question{Kind: "review", SubjectKind: "patch", Subject: v.PatchDigest, Actor: actor, About: at, Exclude: v.Author.ID, Epoch: epoch}
}

// ask returns "" when the authority confirms the envelope, a reason when it does not, and an error when it gave no answer.
func ask(ctx context.Context, a Authority, q Question, s signed) (code, ticket string, err error) {
	r, err := a.Verify(ctx, q)
	if err != nil {
		if bridge.IsRefusal(err) {
			return wire.CodeOf(err), "", nil
		}
		return "", "", err
	}
	if r.Reason != "" {
		return r.Reason, r.Ticket, nil
	}
	if r.DecidedBy != s.by.ID || r.Outcome != s.outcome {
		return "ruling_for_something_else", r.Ticket, nil
	}
	return "", r.Ticket, nil
}

// revoked asks whether an account may still review. Everything except a clear yes counts as revoked, but no answer about the account is an
// error: a halt withdraws nobody.
func revoked(ctx context.Context, a Authority, actor, id string, epoch int64) (bool, error) {
	r, err := a.Verify(ctx, Question{Kind: "review", SubjectKind: "reviewer", Subject: wire.MustDigest(map[string]any{"reviewer": id}), Actor: actor, About: About{Reviewer: id}, Epoch: epoch})
	return err != nil || r.Reason != "" || r.DecidedBy != id, err
}

// Hearing is everything that a judgement depends on.
type Hearing struct {
	View      *View
	Envelopes []any // signed decisions as they came in
	Threads   []Thread
	Authority Authority
	Actor     string // who asks
	Epoch     int64  // generation of the ledger
	Now       int64
}

// parallelQuestions limits how many reviews are checked at the same time. Each one can be a process of the authority.
const parallelQuestions = 8

type heard struct {
	s     signed
	code  string
	over  bool // valid when it was signed, and only its time or its generation is over
	err   error
	known bool
}

func (h Hearing) hear(ctx context.Context, envelope any) (out heard) {
	if out.s, out.known = readSigned(envelope); !out.known {
		out.code = "malformed"
		return out
	}
	q := ReviewQuestion(h.View, h.Actor, h.Epoch)
	q.Envelope = envelope
	if out.code, _, out.err = ask(ctx, h.Authority, q, out.s); out.err != nil {
		return out
	}
	// First which decision of a reviewer is the newest, and only then whether it still holds. Otherwise an approval that
	// ran out would bring back the objection that it had replaced.
	if (out.code == "expired" || out.code == "from_an_earlier_epoch") && out.s.epoch <= h.Epoch && out.s.from <= h.Now {
		q.Epoch, q.Historic = out.s.epoch, true
		var then string
		then, _, out.err = ask(ctx, h.Authority, q, out.s)
		out.over = out.err == nil && then == ""
	}
	return out
}

// Judge decides which reviews count for the exact patch and head of the view.
//
// An objection does not end by waiting: it holds until its author signs something newer or the patch changes, also when its time is
// over or a restored ledger started a new generation. An approval ends in both cases. An authority that does not answer is an error,
// and the caller must not go on.
func Judge(ctx context.Context, h Hearing) (Verdict, error) {
	v := h.View
	out := Verdict{Status: "pending", Head: v.Head, PatchDigest: v.PatchDigest, Accepted: []Accepted{}, Waiting: []Waiting{}, Objections: []Objection{}, OpenThreads: []string{}, Refused: []RefusedReview{}}
	answers := make([]heard, len(h.Envelopes))
	var wg sync.WaitGroup
	free := make(chan struct{}, parallelQuestions)
	for i, e := range h.Envelopes {
		wg.Go(func() {
			free <- struct{}{}
			defer func() { <-free }()
			answers[i] = h.hear(ctx, e)
		})
	}
	wg.Wait()
	type last struct {
		s     signed
		holds bool
	}
	latest := map[string]last{}
	for i, a := range answers {
		if a.err != nil {
			return Verdict{}, a.err
		}
		if a.code != "" && (!a.over || a.s.outcome != "deny") {
			out.Refused = append(out.Refused, RefusedReview{signerOf(h.Envelopes[i]), a.code})
		}
		if a.code != "" && !a.over {
			continue
		}
		old, had := latest[a.s.by.ID]
		// A later review replaces an earlier one. At the same moment the stricter one counts.
		if !had || a.s.from > old.s.from || a.s.from == old.s.from && strictness[a.s.outcome] > strictness[old.s.outcome] {
			latest[a.s.by.ID] = last{a.s, a.code == "" || a.s.outcome == "deny"}
		}
	}
	var all []signed
	for _, l := range latest {
		if l.holds {
			all = append(all, l.s)
		}
	}
	slices.SortFunc(all, func(a, b signed) int { return wire.Compare(a.by.ID, b.by.ID) })
	for _, t := range h.Threads {
		if !t.Resolved {
			out.OpenThreads = append(out.OpenThreads, t.ID)
		}
	}
	slices.SortFunc(out.OpenThreads, wire.Compare)
	for _, r := range v.Reviewers {
		i := slices.IndexFunc(all, func(d signed) bool { return d.by.ID == r.ID })
		if i >= 0 && all[i].outcome == "allow" && all[i].by.Role == r.Role {
			out.Accepted = append(out.Accepted, Accepted{r.ID, r.Role, all[i].id, all[i].digest, all[i].expiresAt})
		} else {
			out.Waiting = append(out.Waiting, Waiting{r.ID, r.Role, i >= 0 && all[i].outcome == "abstain"})
		}
	}
	// An objection by any valid reviewer counts, also when somebody else was assigned.
	rejected := false
	for _, d := range all {
		if d.outcome == "deny" {
			out.Objections = append(out.Objections, Objection{d.by.ID, d.reason, d.digest})
			rejected = rejected || d.reason != "changes_requested"
		}
	}
	covered := true
	for _, role := range RequiredRoles {
		covered = covered && slices.ContainsFunc(out.Accepted, func(a Accepted) bool { return a.Role == role })
	}
	switch {
	case rejected:
		out.Status = "rejected"
	case len(out.Objections) > 0:
		out.Status = "changes_requested"
	case covered && len(out.Waiting) == 0 && len(out.OpenThreads) == 0:
		out.Status = "approved"
	}
	name := func(r RefusedReview) string {
		if r.By == nil {
			return "null " + r.Code
		}
		return *r.By + " " + r.Code
	}
	slices.SortStableFunc(out.Refused, func(a, b RefusedReview) int { return wire.Compare(name(a), name(b)) })
	return out, nil
}
