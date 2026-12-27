package orchestration

import (
	"context"
	"errors"
	"maps"
	"regexp"
	"slices"
	"strings"
	"unicode"

	json "encoding/json/v2"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/githubsnapshot"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

func same(a, b string) bool { return strings.ToLower(a) == strings.ToLower(b) } //nolint:staticcheck // the rule of the format, not Unicode folding

func (c Checked) settle(ctx context.Context, recordedIt bool) error {
	if c.Settle == nil {
		return nil
	}
	if err := c.Settle(context.WithoutCancel(ctx), recordedIt); err != nil && recordedIt {
		return wire.Fail(wire.Unavailable, "decision_not_settled", "the change is recorded here")
	}
	return nil
}

// trusted opens an envelope. Without Authenticate it is taken as it is.
func (s *Store) trusted(ctx context.Context, envelope any, about Asked, now int64) (Checked, error) {
	if s.authenticate == nil || envelope == nil {
		return Checked{Value: envelope}, nil
	}
	about.Now = now
	return s.authenticate(ctx, envelope, about)
}

// person opens an approval. One that nobody checked must not pass for a person's decision.
func (s *Store) person(ctx context.Context, envelope any, now int64, about Asked) (Checked, error) {
	if s.authenticate == nil {
		return Checked{}, wire.Fail(wire.Refused, "authenticator_required")
	}
	return s.trusted(ctx, envelope, about, now)
}

// The operations of the authority that this store acts on.
const (
	OpReview  = "task_review"
	OpResolve = "task_resolve"
	OpAdopt   = "store_adopt"
)

// AskReview is what a review of a candidate decides. The receipt is part of it, as it goes to the store, so the signature of the
// reviewer covers the receipt too. The store adds the authors.
func AskReview(t Task, kind, candidate string, receipt any) (Asked, error) {
	var paper any
	if receipt != nil {
		sum, err := digest(receipt)
		if err != nil {
			return Asked{}, err
		}
		paper = sum
	}
	a := askAbout(t, OpReview, Subject{candidateKind(t), candidate})
	var err error
	a.Purpose = PurposeReview
	a.Input, err = digest(map[string]any{"kind": kind, "candidate": candidate, "receipt": paper})
	return a, err
}

func askAbout(t Task, operation string, subject Subject) Asked {
	a := Asked{Purpose: PurposeHuman, Operation: operation, Task: &AskedTask{t.ID, t.Target.Repo, t.Target.BaseSHA}, Subject: subject}
	if subject.Kind == "patch" {
		a.Patch = &subject.Digest
	}
	return a
}

// involved lists everyone who worked on a task or judged it. The authority compares persons, so two names
// of one person are one reviewer.
func involved(c *conn, id string) ([]string, error) {
	return column(c, "SELECT actor AS id FROM authors WHERE task_id = ? UNION SELECT reviewer FROM reviews WHERE task_id = ? ORDER BY id", id, id)
}

func askReview(c *conn, r *row, kind string, receipt any) (Asked, error) {
	a, err := AskReview(r.doc, kind, r.candidate, receipt)
	if err == nil {
		a.Authors, err = involved(c, r.doc.ID)
	}
	return a, err
}

func askResolve(c *conn, r *row, effects map[string]any) (Asked, error) {
	if effects == nil {
		effects = map[string]any{}
	}
	subject := Subject{candidateKind(r.doc), r.candidate}
	if r.candidate == "" {
		sum, err := digest(ReturnSubject(r.doc, effects))
		if err != nil {
			return Asked{}, err
		}
		subject = Subject{"task", sum}
	}
	state, err := digest(r.doc)
	if err != nil {
		return Asked{}, err
	}
	a := askAbout(r.doc, OpResolve, subject)
	if a.Input, err = digest(map[string]any{"subject": subject, "state": state, "effects": effects}); err == nil {
		a.Authors, err = involved(c, r.doc.ID)
	}
	return a, err
}

func (s *Store) asking(ctx context.Context, id string, fn func(*conn, *row) (Asked, error)) (a Asked, err error) {
	err = s.look(ctx, func(c *conn) error {
		r, err := getRow(c, id)
		if err == nil {
			a, err = fn(c, r)
		}
		return err
	})
	return a, err
}

// AskResolve is what a person signs to settle a stopped task, with what happened to each open write.
func (s *Store) AskResolve(ctx context.Context, id string, effects map[string]any) (Asked, error) {
	return s.asking(ctx, id, func(c *conn, r *row) (Asked, error) { return askResolve(c, r, effects) })
}

// AskAdoption is what a person signs to take a restored database into use.
func (s *Store) AskAdoption(ctx context.Context) (Asked, error) {
	back, err := s.Rollback(ctx)
	if err != nil {
		return Asked{}, err
	}
	if back == nil {
		return Asked{}, wire.Fail(wire.Refused, "nothing_was_restored")
	}
	sum, err := digest(back)
	return Asked{Purpose: PurposeHuman, Operation: OpAdopt, Subject: Subject{"evidence", sum}, Input: sum}, err
}

// unchanged refuses when the facts of the store are not those that the authority was asked about.
func unchanged(asked, now Asked) error {
	asked.Now = 0
	x, err1 := digest(asked)
	y, err2 := digest(now)
	if err := either(err1, err2); err != nil {
		return err
	}
	if x != y {
		return wire.Fail(wire.Drift, "changed_since_the_question")
	}
	return nil
}

// Host names the service that acts on decisions, as the trust policy of the authority knows it.
type Host struct {
	Actor   string
	Purpose string
	Issue   func(task string) int64 // of a task. 0 is refused by the authority
	Store   AskedTask               // stands for the store itself when a restored one is adopted
}

// Request is the form in which the authority is asked, and in which a decision is signed.
func (h Host) Request(a Asked) bridge.DecisionRequest {
	about := h.Store
	if a.Task != nil {
		about = *a.Task
	}
	var issue int64
	if h.Issue != nil {
		issue = h.Issue(about.ID)
	}
	authors := a.Authors
	if len(authors) == 0 { // the authority wants a name
		authors = []string{h.Actor}
	}
	return bridge.DecisionRequest{
		Operation: a.Operation, Audience: "scheduler", Purpose: h.Purpose, Actor: h.Actor, Task: about.ID, Issue: issue, Repo: about.Repo, Revision: about.BaseSHA,
		InputDigest: a.Input, PatchDigest: a.Patch, Subject: bridge.Subject(a.Subject), Authors: authors,
	}
}

// AskAuthority makes an Authenticate function that has the authority use up each signed decision for exactly this change of the store.
//
// The authority opens the envelope and returns the decision in it. Go reads no envelope. A receipt has no question of its own: the
// decision that the authority accepted covers its digest, and the store takes it only from the verifier who signed that decision.
// When the store has made the change or refused it, the authority is told. A late answer is a refusal, as everywhere.
func AskAuthority(d bridge.Decisions, h Host) Authenticate {
	if d == nil {
		d = bridge.None{}
	}
	g := newGate(nil, nil, nil, 0)
	return func(ctx context.Context, envelope any, about Asked) (Checked, error) {
		if about.Purpose == PurposeReceipt {
			return Checked{Value: envelope}, nil
		}
		if about.Subject.Digest == "" {
			return Checked{}, wire.Fail(wire.Refused, "nothing_to_review")
		}
		q := h.Request(about)
		if about.Recorded != nil {
			if there, err := about.Recorded(ctx); err != nil {
				return Checked{}, err
			} else if there {
				return Checked{}, already(ctx, g, d, h, q)
			}
		}
		begin := func(ctx context.Context) (bridge.Begun, error) { return d.Begin(ctx, q, envelope) }
		b, err := ask(ctx, g, begin)
		if err == nil && b.State != bridge.Started {
			if err = earlier(ctx, g, d, h, b.OpKey); err == nil {
				b, err = ask(ctx, g, begin)
			}
		}
		if err != nil {
			return Checked{}, err
		}
		if b.State != bridge.Started {
			return Checked{}, wire.Fail(wire.Refused, "decision_"+b.State)
		}
		out := Checked{Value: b.Ruling.Decision, Settle: func(ctx context.Context, used bool) error { return finished(ctx, g, d, q, b.Ticket, used) }}
		if _, err := ask(ctx, g, func(ctx context.Context) (struct{}, error) { return struct{}{}, d.Ready(ctx, b.Ticket) }); err != nil {
			_ = out.settle(ctx, false)
			return Checked{}, err
		}
		return out, nil
	}
}

// earlier looks at a decision that somebody began to use before, and that the store does not have. Without an error it may be tried again.
func earlier(ctx context.Context, g gate, d bridge.Decisions, h Host, opKey string) error {
	state, err := ask(ctx, g, func(ctx context.Context) (string, error) { return d.Reconcile(ctx, opKey, bridge.NotDone, h.Actor) })
	switch {
	case err != nil:
		return err
	case state == "": // whoever began still has time
		return wire.Fail(wire.Unavailable, "decision_in_progress")
	case state != bridge.NotDone:
		return wire.Fail(wire.Refused, "decision_"+state)
	}
	return nil
}

// already is for a change that the store has already: the answer after the change was lost. The authority hears about it now.
func already(ctx context.Context, g gate, d bridge.Decisions, h Host, q bridge.DecisionRequest) error {
	var key string
	state, err := ask(ctx, g, func(ctx context.Context) (state string, err error) {
		key, state, err = d.Outcome(ctx, q)
		return state, err
	})
	if err == nil && state != "" && state != bridge.Done {
		_, err = ask(ctx, g, func(ctx context.Context) (string, error) { return d.Reconcile(ctx, key, bridge.Done, h.Actor) })
	}
	return either(err, wire.Fail(wire.Refused, "already_reviewed"))
}

// finished tells the authority how the use of a decision ended. When the answer is lost, it asks what is recorded and tells it again.
func finished(ctx context.Context, g gate, d bridge.Decisions, q bridge.DecisionRequest, t bridge.Ticket, used bool) error {
	want := bridge.NotDone
	if used {
		want = bridge.Done
	}
	finish := func(ctx context.Context) (string, error) { return d.Finish(ctx, t, want) }
	got, err := ask(ctx, g, finish)
	if err != nil {
		if got, err = ask(ctx, g, func(ctx context.Context) (string, error) { _, state, err := d.Outcome(ctx, q); return state, err }); err != nil || got != want {
			got, err = ask(ctx, g, finish)
		}
	}
	if err == nil && got != want {
		err = wire.Fail(wire.Drift, "recorded_otherwise")
	}
	return err
}

// Subject names what a decision or a receipt is about.
type Subject struct {
	Kind   string `json:"kind"`
	Digest string `json:"digest"`
}

// Decision holds the members of dsi.decision.v1 that the store reads.
type Decision struct {
	Kind      string  `json:"kind"`
	Subject   Subject `json:"subject"`
	Outcome   string  `json:"outcome"`
	DecidedBy Actor   `json:"decided_by"`
	DecidedAt string  `json:"decided_at"`
	ExpiresAt string  `json:"expires_at"`
}

// Receipt holds the members of dsi.receipt.v1 that the store reads.
type Receipt struct {
	TaskID      string  `json:"task_id"`
	Subject     Subject `json:"subject"`
	Repo        string  `json:"repo"`
	BaseSHA     string  `json:"base_sha"`
	Author      Actor   `json:"author"`
	Verifier    Actor   `json:"verifier"`
	Independent bool    `json:"independent"`
	Result      string  `json:"result"`
}

func recode(v, into any) error {
	b, err := wire.Canonical(v)
	if err != nil {
		return err
	}
	return json.Unmarshal(b, into)
}

// decided reads what it can. A caller that needs a valid decision asks wire.Problems first.
func decided(v any) (d Decision) {
	_ = recode(v, &d)
	return d
}

// ---- writes of a task

// Begun tells whether the caller has to do the write now, or else its recorded result.
type Begun struct {
	Run    bool `json:"run"`
	Result any  `json:"result"`
}

func effectKey(key string) error {
	// The key stays in the history and is printed.
	if key == "" || strings.ContainsFunc(key, unicode.IsControl) || githubsnapshot.Sanitize(key, 200).Text != key {
		return wire.Fail(wire.Usage, "invalid_effect_key")
	}
	return nil
}

type effectRow struct {
	input  string
	result *string
}

func getEffect(c *conn, id, key string) (*effectRow, error) {
	rows, err := all(c, "SELECT input, result FROM effects WHERE task_id = ? AND key = ?", []any{id, key}, func(scan func(...any) error) (*effectRow, error) {
		var e effectRow
		return &e, scan(&e.input, &e.result)
	})
	if err != nil || len(rows) == 0 {
		return nil, err
	}
	return rows[0], nil
}

// BeginEffect announces a write before it happens. Run is true once. After a crash the same key returns the recorded result, or,
// when no result was recorded, stops for a person: the write may or may not have happened.
func (s *Store) BeginEffect(ctx context.Context, id string, actor Actor, token int64, key string, input any, now int64) (Begun, error) {
	if err := effectKey(key); err != nil {
		return Begun{}, err
	}
	sum, err := digest(input)
	if err != nil {
		return Begun{}, err
	}
	return tx(ctx, s, func(c *conn) (Begun, error) {
		r, err := working(c, id, actor, token, now)
		if err != nil {
			return Begun{}, err
		}
		if r.doc.Mode != Write {
			return Begun{}, wire.Fail(wire.Refused, "read_only_task_cannot_write")
		}
		if err := overBudget(c, r, now, actor); err != nil {
			return Begun{}, err
		}
		old, err := getEffect(c, id, key)
		if err != nil {
			return Begun{}, err
		}
		if old == nil {
			if err := c.exec("INSERT INTO effects (task_id, key, input, token) VALUES (?, ?, ?, ?)", id, key, sum, token); err != nil {
				return Begun{}, err
			}
			return Begun{Run: true}, event(c, id, now, actor.ID, "effect_begun", detail{"key": key})
		}
		if old.input != sum {
			return Begun{}, wire.Fail(wire.Refused, "effect_key_reused")
		}
		if old.result != nil {
			v, err := wire.Parse([]byte(*old.result))
			return Begun{Result: v}, err
		}
		if err := toHuman(c, r, now, "effect_uncertain", actor.ID, detail{"key": key}); err != nil {
			return Begun{}, err
		}
		return Begun{}, noted(wire.Refused, "effect_uncertain")
	})
}

// EffectKnown tells whether a write was announced before, with any outcome. Then BeginEffect does not run it.
func (s *Store) EffectKnown(ctx context.Context, id, key string) (known bool, err error) {
	err = s.look(ctx, func(c *conn) error {
		e, err := getEffect(c, id, key)
		known = e != nil
		return err
	})
	return known, err
}

// CompleteEffect records the result of an announced write. Only the holder that announced it can do that.
func (s *Store) CompleteEffect(ctx context.Context, id string, actor Actor, token int64, key string, result any, now int64) error {
	text, err := canonical(result)
	if err != nil {
		return err
	}
	_, err = tx(ctx, s, func(c *conn) (struct{}, error) {
		var none struct{}
		if _, err := working(c, id, actor, token, now); err != nil {
			return none, err
		}
		res, err := c.run("UPDATE effects SET result = ? WHERE task_id = ? AND key = ? AND token = ? AND result IS NULL", text, id, key, token)
		if err != nil {
			return none, err
		}
		if n, _ := res.RowsAffected(); n != 1 {
			return none, wire.Fail(wire.Refused, "effect_not_open")
		}
		return none, event(c, id, now, actor.ID, "effect_done", detail{"key": key})
	})
	return err
}

// ---- the candidate

// contained: a candidate that lists files stays inside the scope and the budget of its task. Of any other form the store knows nothing.
func contained(t Task, body any) error {
	o, _ := body.(map[string]any)
	if t.Mode != Write || o == nil {
		return nil
	}
	unclear := wire.Fail(wire.Refused, "candidate_path_unclear")
	files, listed := o["files"]
	list, isList := files.([]any)
	// The two known forms are a list of files and no list at all. A list in another form could hide what it changes.
	if _, changes := o["changes"]; changes || listed && !isList {
		return unclear
	}
	paths := map[string]bool{}
	add := func(v any) bool {
		p, ok := v.(string)
		paths[p] = true
		return ok && !strings.Contains(p, "\\") && !slices.ContainsFunc(strings.Split(p, "/"), func(x string) bool { return x == "" || x == "." || x == ".." })
	}
	for _, f := range list {
		entry, isEntry := f.(map[string]any)
		ok := false
		if isEntry {
			ok = add(entry["path"]) && (entry["previous_path"] == nil || add(entry["previous_path"]))
		} else {
			ok = add(f)
		}
		// One entry that names its file in another way could hide a change.
		if !ok {
			return unclear
		}
	}
	if int64(len(paths)) > t.Budget.MaxFiles {
		return wire.Fail(wire.Refused, "candidate_too_large")
	}
	for p := range paths {
		if !wire.InScope(p, t.Scope.Write) || slices.ContainsFunc(t.Scope.Exclude, func(x string) bool { return covers(x, p) }) {
			return wire.Fail(wire.Refused, "candidate_outside_scope")
		}
	}
	return nil
}

var hex64 = regexp.MustCompile(`^[0-9a-f]{64}$`)

// Submit seals the result. From here the author can change nothing, and reviewers judge these exact bytes.
// The digest covers the candidate only. made says how it was made and is not what reviewers sign. Nil is an empty object.
func (s *Store) Submit(ctx context.Context, id string, actor Actor, token int64, body, made any, now int64) (string, error) {
	text, err := canonical(body)
	if err != nil {
		return "", err
	}
	if made == nil {
		made = map[string]any{}
	}
	how, err := canonical(made)
	if err != nil {
		return "", err
	}
	return tx(ctx, s, func(c *conn) (string, error) {
		r, err := working(c, id, actor, token, now)
		if err != nil {
			return "", err
		}
		if err := overBudget(c, r, now, actor); err != nil {
			return "", err
		}
		if open, err := c.has("SELECT 1 FROM effects WHERE task_id = ? AND result IS NULL", id); err != nil || open {
			return "", either(err, wire.Fail(wire.Refused, "effect_not_closed"))
		}
		plain, err := wire.Parse([]byte(text))
		if err != nil {
			return "", wire.Fail(wire.Usage, "value_not_canonical")
		}
		if err := contained(r.doc, plain); err != nil {
			return "", err
		}
		d, err := s.digestOf(plain)
		if err != nil {
			return "", err
		}
		if !hex64.MatchString(d) {
			return "", wire.Fail(wire.Internal, "bad_candidate_digest")
		}
		if err := c.exec("UPDATE tasks SET candidate = ?, candidate_body = ?, context = ? WHERE id = ?", d, text, how, id); err != nil {
			return "", err
		}
		return d, event(c, id, now, actor.ID, "candidate_sealed", detail{"digest": d})
	})
}

// ---- reviews

func required(t Task) []string {
	if t.Mode == Write {
		return []string{"verification", "security"}
	}
	return []string{"verification"}
}

func candidateKind(t Task) string {
	if t.Mode == Write {
		return "patch"
	}
	return "evidence"
}

// Given is what a reviewer returns: envelopes, or the plain values when the store has no Authenticate function.
type Given struct {
	Decision any `json:"decision"`
	Receipt  any `json:"receipt"` // only for a verification
}

type outcome struct{ kind, reviewer, outcome string }

func outcomes(c *conn, id string) ([]outcome, error) {
	return all(c, "SELECT kind, reviewer, outcome FROM reviews WHERE task_id = ? ORDER BY kind", []any{id}, func(scan func(...any) error) (o outcome, err error) {
		return o, scan(&o.kind, &o.reviewer, &o.outcome)
	})
}

func isAuthor(c *conn, id, actor string) (bool, error) {
	authors, err := column(c, "SELECT actor FROM authors WHERE task_id = ?", id)
	return slices.ContainsFunc(authors, func(a string) bool { return same(a, actor) }), err
}

// Review records one review. A second one of the same kind, or by an author or the other reviewer, is refused.
func (s *Store) Review(ctx context.Context, id, kind string, given Given, now int64) (Task, error) {
	if _, err := stamp(now); err != nil {
		return Task{}, err
	}
	about, err := s.asking(ctx, id, func(c *conn, r *row) (Asked, error) { return askReview(c, r, kind, given.Receipt) })
	if err != nil {
		return Task{}, err
	}
	about.Recorded = func(ctx context.Context) (bool, error) { return s.reviewed(ctx, id, kind) }
	decision, err := s.trusted(ctx, given.Decision, about, now)
	if err != nil {
		return Task{}, err
	}
	receipt, err := s.trusted(ctx, given.Receipt, Asked{Purpose: PurposeReceipt, Task: about.Task}, now)
	if err != nil {
		_ = decision.settle(ctx, false)
		return Task{}, err
	}
	t, err := tx(ctx, s, func(c *conn) (Task, error) {
		return s.review(c, id, kind, given, decision.Value, receipt.Value, about, now)
	})
	used := committed(err)
	return t, errors.Join(err, decision.settle(ctx, used), receipt.settle(ctx, used))
}

// reviewed tells whether the store has a review of this kind. There is one for each task and it never changes, so a second reviewer who
// signs the same question comes too late as well.
func (s *Store) reviewed(ctx context.Context, id, kind string) (there bool, err error) {
	err = s.look(ctx, func(c *conn) error {
		there, err = c.has("SELECT 1 FROM reviews WHERE task_id = ? AND kind = ?", id, kind)
		return err
	})
	return there, err
}

func (s *Store) review(c *conn, id, kind string, given Given, decision, receipt any, about Asked, now int64) (Task, error) {
	refuse := func(code string) (Task, error) { return Task{}, wire.Fail(wire.Refused, code) }
	r, err := getRow(c, id)
	if err != nil {
		return Task{}, err
	}
	need := required(r.doc)
	if r.doc.State != Running || r.candidate == "" {
		return refuse("nothing_to_review")
	}
	if err := forward(c, r, now); err != nil {
		return Task{}, err
	}
	if why, err := s.due(c, r, now); err != nil {
		return Task{}, err
	} else if why == "review" {
		if err := finish(c, r, now, Expired, "review_overdue", "store", nil); err != nil {
			return Task{}, err
		}
		return Task{}, noted(wire.Refused, "review_overdue")
	}
	if !slices.Contains(need, kind) {
		return refuse("review_not_required")
	}
	d := decided(decision)
	if len(wire.Problems("decision", decision)) > 0 || d.Kind != "review" {
		return Task{}, wire.Fail(wire.Usage, "invalid_decision")
	}
	who := d.DecidedBy
	if !MayReview(who.Role, kind) {
		return refuse("role_cannot_review")
	}
	if author, err := isAuthor(c, id, who.ID); err != nil || author {
		return Task{}, either(err, wire.Fail(wire.Refused, "author_cannot_review"))
	}
	others, err := outcomes(c, id)
	if err != nil {
		return Task{}, err
	}
	if slices.ContainsFunc(others, func(o outcome) bool { return o.kind == kind }) {
		return refuse("already_reviewed")
	}
	if slices.ContainsFunc(others, func(o outcome) bool { return same(o.reviewer, who.ID) }) {
		return refuse("reviewer_identity_reused")
	}
	if d.Subject != (Subject{candidateKind(r.doc), r.candidate}) {
		return Task{}, wire.Fail(wire.Drift, "review_of_another_candidate")
	}
	if now < millis(d.DecidedAt) || now >= millis(d.ExpiresAt) {
		return Task{}, wire.Fail(wire.Drift, "review_not_current")
	}
	if kind == "verification" && d.Outcome == "allow" {
		if err := checkReceipt(c, r, receipt, who); err != nil {
			return Task{}, err
		}
	}
	if facts, err := askReview(c, r, kind, given.Receipt); err != nil {
		return Task{}, err
	} else if err := unchanged(about, facts); err != nil {
		return Task{}, err
	}
	if err := once(c, r, decision, given.Decision); err != nil {
		return Task{}, err
	}
	text, err := canonical(given.Decision)
	if err != nil {
		return Task{}, err
	}
	var paper any
	if given.Receipt != nil {
		if paper, err = canonical(given.Receipt); err != nil {
			return Task{}, err
		}
	}
	checked := 0
	if s.authenticate != nil {
		checked = 1
	}
	if err := c.exec("INSERT INTO reviews VALUES (?, ?, ?, ?, ?, ?, ?)", id, kind, who.ID, d.Outcome, text, paper, checked); err != nil {
		return Task{}, err
	}
	if err := event(c, id, now, who.ID, "reviewed", detail{"kind": kind, "outcome": d.Outcome}); err != nil {
		return Task{}, err
	}
	full, err := outcomes(c, id)
	if err != nil || len(full) < len(need) {
		return r.doc, err
	}
	return r.doc, s.conclude(c, r, full, now)
}

// conclude decides after the last required review.
func (s *Store) conclude(c *conn, r *row, full []outcome, now int64) error {
	every := func(want string) bool {
		return !slices.ContainsFunc(full, func(o outcome) bool { return o.outcome != want })
	}
	switch {
	case every("allow"):
		research, err := compare(c, r.id)
		if err != nil {
			return err
		}
		if research != nil && !research.agreed {
			return toHuman(c, r, now, research.reason, "store", detail{"answers": research.list()})
		}
		reason := "reviews_passed"
		if s.authenticate == nil {
			reason = "unsigned_reviews_passed"
		}
		return finish(c, r, now, Verified, reason, "store", nil)
	case every("deny"):
		return finish(c, r, now, Rejected, "reviews_denied", "store", nil)
	}
	said := map[string]any{}
	for _, o := range full {
		said[o.kind] = o.outcome
	}
	return toHuman(c, r, now, "reviews_disagree", "store", detail{"outcomes": said})
}

func checkReceipt(c *conn, r *row, receipt any, who Actor) error {
	var x Receipt
	if receipt == nil || len(wire.Problems("receipt", receipt)) > 0 || recode(receipt, &x) != nil {
		return wire.Fail(wire.Refused, "receipt_required")
	}
	if x.TaskID != r.doc.ID || x.Subject.Digest != r.candidate || x.Repo != r.doc.Target.Repo || x.BaseSHA != r.doc.Target.BaseSHA {
		return wire.Fail(wire.Drift, "receipt_for_another_candidate")
	}
	if !x.Independent || !same(x.Verifier.ID, who.ID) {
		return wire.Fail(wire.Refused, "receipt_not_independent")
	}
	if author, err := isAuthor(c, r.id, x.Author.ID); err != nil || !author {
		return either(err, wire.Fail(wire.Refused, "receipt_names_another_author"))
	}
	if x.Result != "passed" {
		return wire.Fail(wire.Refused, "receipt_not_passed")
	}
	return nil
}

// once: the same patch can belong to two tasks. A decision made for one piece of work says nothing about another.
// It compares what was decided, not the envelope, because an envelope can be written in more than one way.
// A database from before this table holds the envelopes of its reviews, so those are compared too.
func once(c *conn, r *row, decision, envelope any) error {
	d, err := digest(decision)
	if err != nil {
		return err
	}
	text, err := canonical(envelope)
	if err != nil {
		return err
	}
	about := func(t Task) string { return wire.MustDigest([]any{t.Target, t.Scope, t.Title, t.Goal}) }
	if r.doc.Mode == Write {
		docs, err := column(c, "SELECT t.doc FROM decisions x JOIN tasks t ON t.id = x.task_id WHERE x.digest = ? AND x.task_id <> ? UNION ALL SELECT t.doc FROM reviews x JOIN tasks t ON t.id = x.task_id WHERE x.decision = ? AND x.task_id <> ?", d, r.id, text, r.id)
		if err != nil {
			return err
		}
		for _, doc := range docs {
			t, err := storedTask(doc)
			if err != nil {
				return err
			}
			if about(t) != about(r.doc) {
				return wire.Fail(wire.Refused, "decision_of_another_task")
			}
		}
	}
	return c.exec("INSERT OR IGNORE INTO decisions VALUES (?, ?)", r.id, d)
}

// ReturnSubject is what a person signs to return a stopped task. With unfinished writes it includes what happened to each of them.
func ReturnSubject(t Task, effects map[string]any) any {
	if len(effects) == 0 {
		return t
	}
	return map[string]any{"task": t, "effects": effects}
}

// done is what a person said about one write: whether it happened.
func done(effects map[string]any, key string) (did, said bool) {
	o, _ := effects[key].(map[string]any)
	did, said = o["done"].(bool)
	return did, said
}

// Resolve lets a person settle a stopped task. For a sealed candidate a person can settle a disagreement, but cannot replace a
// missing review or a failed verification. Otherwise approval returns the task to the queue, and the person states what happened to
// each uncertain write: {key: {"done": true, "result": ...}} or {key: {"done": false}}.
func (s *Store) Resolve(ctx context.Context, id string, envelope any, effects map[string]any, now int64) (Task, error) {
	if _, err := stamp(now); err != nil {
		return Task{}, err
	}
	about, err := s.AskResolve(ctx, id, effects)
	if err != nil {
		return Task{}, err
	}
	decision, err := s.person(ctx, envelope, now, about)
	if err != nil {
		return Task{}, err
	}
	t, err := tx(ctx, s, func(c *conn) (Task, error) { return s.resolve(c, id, envelope, decision.Value, about, effects, now) })
	return t, errors.Join(err, decision.settle(ctx, committed(err)))
}

func (s *Store) resolve(c *conn, id string, envelope, decision any, about Asked, effects map[string]any, now int64) (Task, error) {
	r, err := getRow(c, id)
	if err != nil {
		return Task{}, err
	}
	if r.doc.State != AwaitingHuman {
		return Task{}, wrongState(r)
	}
	d := decided(decision)
	open := []string{}
	if r.candidate == "" {
		if open, err = column(c, "SELECT key FROM effects WHERE task_id = ? AND result IS NULL ORDER BY key", id); err != nil {
			return Task{}, err
		}
	}
	stated := map[string]any{}
	if d.Outcome == "allow" {
		for _, k := range open {
			if _, said := done(effects, k); !said {
				return Task{}, wire.Fail(wire.Refused, "effect_outcome_required", k)
			}
			stated[k] = effects[k]
		}
	}
	subject := Subject{candidateKind(r.doc), r.candidate}
	if r.candidate == "" {
		sum, err := digest(ReturnSubject(r.doc, stated))
		if err != nil {
			return Task{}, err
		}
		subject = Subject{"task", sum}
	}
	if len(wire.Problems("decision", decision)) == 0 && d.Subject != subject {
		return Task{}, wire.Fail(wire.Refused, "subject_changed")
	}
	denied := d.Outcome == "deny"
	// The digest was compared above. The shared check covers kind, person, outcome and time.
	o, _ := decision.(map[string]any)
	if o == nil {
		o = map[string]any{}
		_ = recode(decision, &o)
	}
	shown := maps.Clone(o)
	if shown == nil {
		shown = map[string]any{}
	}
	shown["subject"] = map[string]any{"kind": subject.Kind, "digest": wire.MustDigest(subject)}
	if denied {
		shown["outcome"] = "allow"
	}
	if ok, why := wire.DecisionAllows(shown, wire.Asked{Kind: PurposeHuman, SubjectKind: subject.Kind, Subject: subject, At: wire.FormatUTC(now)}); !ok {
		return Task{}, wire.Fail(wire.Refused, why)
	}
	who := d.DecidedBy.ID
	facts, err := askResolve(c, r, effects)
	if err != nil {
		return Task{}, err
	}
	if slices.ContainsFunc(facts.Authors, func(a string) bool { return same(a, who) }) {
		return Task{}, wire.Fail(wire.Refused, "not_independent")
	}
	if err := unchanged(about, facts); err != nil {
		return Task{}, err
	}
	if err := once(c, r, decision, envelope); err != nil {
		return Task{}, err
	}
	if denied {
		err := finish(c, r, now, Rejected, "human_denied", who, nil)
		return r.doc, err
	}
	if r.candidate != "" {
		reviews, err := outcomes(c, id)
		if err != nil {
			return Task{}, err
		}
		if len(reviews) < len(required(r.doc)) {
			return Task{}, wire.Fail(wire.Refused, "review_missing")
		}
		if slices.ContainsFunc(reviews, func(o outcome) bool { return o.kind == "verification" && o.outcome != "allow" }) {
			return Task{}, wire.Fail(wire.Refused, "verification_did_not_pass")
		}
		err = finish(c, r, now, Verified, "human_approved", who, nil)
		return r.doc, err
	}
	for _, k := range open {
		if did, _ := done(effects, k); did {
			text, err := canonical(effects[k].(map[string]any)["result"])
			if err != nil {
				return Task{}, err
			}
			err = c.exec("UPDATE effects SET result = ? WHERE task_id = ? AND key = ?", text, id, k)
			if err != nil {
				return Task{}, err
			}
		} else if err := c.exec("DELETE FROM effects WHERE task_id = ? AND key = ?", id, k); err != nil {
			return Task{}, err
		}
	}
	err = errors.Join(c.exec("DELETE FROM locks WHERE task_id = ?", id), c.exec("UPDATE tasks SET attempts = 0, not_before = 0, runner = NULL, started_ms = NULL WHERE id = ?", id))
	if err != nil {
		return Task{}, err
	}
	err = toQueue(c, r, now, "human_returned", who)
	return r.doc, err
}

// ---- research

type answer struct{ id, question, value string }

type research struct {
	agreed, finished bool
	reason           string
	answers          []answer // of the verified subtasks. A value is canonical text
	questions        int
}

func parsed(text string) any {
	v, _ := wire.Parse([]byte(text)) // the store wrote it
	return v
}

func (r *research) list() []any {
	out := []any{}
	for _, a := range r.answers {
		out = append(out, map[string]any{"id": a.id, "question": a.question, "answer": parsed(a.value)})
	}
	return out
}

// compare gives the research of a task, or nil when it has none. Every question needs one answer that all its hypotheses gave.
func compare(c *conn, parent string) (*research, error) {
	type kid struct {
		id, question string
		body         *string
		state        string
	}
	kids, err := all(c, "SELECT id, comparison, candidate_body, json_extract(doc, '$.state') FROM tasks WHERE json_extract(doc, '$.parent') = ? AND comparison IS NOT NULL ORDER BY id", []any{parent}, func(scan func(...any) error) (k kid, err error) {
		return k, scan(&k.id, &k.question, &k.body, &k.state)
	})
	if err != nil || len(kids) < 2 {
		return nil, err
	}
	r := &research{finished: true, reason: "incomplete_research"}
	first, conflict, silent := map[string]string{}, false, false
	questions := map[string]bool{}
	for _, k := range kids {
		questions[k.question] = true
		r.finished = r.finished && ended(k.state)
		if k.state != Verified || k.body == nil {
			continue
		}
		body, _ := parsed(*k.body).(map[string]any)
		text, err := canonical(body["answer"])
		if err != nil {
			return nil, err
		}
		if was, ok := first[k.question]; ok && was != text {
			conflict = true
		} else {
			first[k.question] = text
		}
		silent = silent || text == "null"
		r.answers = append(r.answers, answer{k.id, k.question, text})
	}
	r.questions = len(questions)
	if conflict {
		r.reason = "conflicting_research"
	}
	r.agreed = len(r.answers) == len(kids) && !conflict && !silent
	return r, nil
}

// Agreement is the result of a comparison. From names the subtasks that gave an answer.
type Agreement struct {
	Agreed bool     `json:"agreed"`
	Answer any      `json:"answer"`
	From   []string `json:"from"`
}

// Reconcile compares verified subtasks that answered one question. Different answers go to a person with both sides. With several
// questions, Answer maps each one to its answer. A parent cannot become verified while this comparison fails.
func (s *Store) Reconcile(ctx context.Context, parentID string, now int64) (Agreement, error) {
	if _, err := stamp(now); err != nil {
		return Agreement{}, err
	}
	return tx(ctx, s, func(c *conn) (Agreement, error) {
		parent, err := getRow(c, parentID)
		if err != nil {
			return Agreement{}, err
		}
		r, err := compare(c, parentID)
		switch {
		case err != nil:
			return Agreement{}, err
		case r == nil:
			return Agreement{}, wire.Fail(wire.Refused, "nothing_to_compare")
		case !r.finished:
			return Agreement{}, wire.Fail(wire.Refused, "subtasks_not_finished")
		}
		out := Agreement{Agreed: r.agreed, From: []string{}}
		by := map[string]any{}
		for _, a := range r.answers {
			out.From = append(out.From, a.id)
			by[a.question] = parsed(a.value)
		}
		if r.agreed {
			if out.Answer = any(by); r.questions == 1 {
				out.Answer = by[r.answers[0].question]
			}
			return out, nil
		}
		if !parent.doc.Ended() && parent.doc.State != AwaitingHuman {
			if err := c.exec("DELETE FROM locks WHERE task_id = ?", parentID); err != nil {
				return Agreement{}, err
			}
			err = toHuman(c, parent, now, r.reason, "store", detail{"answers": r.list()})
		}
		return out, err
	})
}
