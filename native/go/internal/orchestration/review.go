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
func (s *Store) trusted(ctx context.Context, envelope any, purpose string, now int64, id string) (Checked, error) {
	if s.authenticate == nil || envelope == nil {
		return Checked{Value: envelope}, nil
	}
	about := Asked{Purpose: purpose, Now: now}
	if id != "" {
		t, err := s.Get(ctx, id)
		if err != nil {
			return Checked{}, err
		}
		about.Task = &AskedTask{t.ID, t.Target.Repo, t.Target.BaseSHA}
	}
	return s.authenticate(ctx, envelope, about)
}

// person opens an approval. One that nobody checked must not pass for a person's decision.
func (s *Store) person(ctx context.Context, envelope any, now int64, id string) (Checked, error) {
	if s.authenticate == nil {
		return Checked{}, wire.Fail(wire.Refused, "authenticator_required")
	}
	return s.trusted(ctx, envelope, PurposeHuman, now, id)
}

// AskAuthority makes an Authenticate function that asks the authority service about each envelope.
//
// The envelope is {"value": decision or receipt, "envelope": signed form}. The authority verifies the signed form and says
// whether it stands for exactly this value: its digest, who decided and the outcome. Go compares the answer and opens nothing.
// A late answer is a refusal, as everywhere.
func AskAuthority(a bridge.Authority) Authenticate {
	g := newGate(a, nil, nil, 0)
	return func(ctx context.Context, envelope any, about Asked) (Checked, error) {
		o, _ := envelope.(map[string]any)
		if len(o) != 2 || o["value"] == nil || o["envelope"] == nil {
			return Checked{}, wire.Fail(wire.Refused, "envelope_malformed")
		}
		value := o["value"]
		sum, err := digest(value)
		if err != nil {
			return Checked{}, err
		}
		q := bridge.Question{Kind: about.Purpose, SubjectKind: "value", Subject: sum, About: map[string]any{"at": wire.FormatUTC(about.Now), "task": about.Task}, Envelope: o["envelope"]}
		var who, outcome string
		if about.Purpose == PurposeReceipt {
			var r Receipt
			if len(wire.Problems("receipt", value)) > 0 || recode(value, &r) != nil {
				return Checked{}, wire.Fail(wire.Refused, "receipt_required")
			}
			who, outcome, q.Exclude = r.Verifier.ID, r.Result, r.Author.ID
		} else {
			if len(wire.Problems("decision", value)) > 0 {
				return Checked{}, wire.Fail(wire.Usage, "invalid_decision")
			}
			d := decided(value)
			who, outcome = d.DecidedBy.ID, d.Outcome
		}
		q.Actor = who
		r, err := ask(ctx, g, func(ctx context.Context) (bridge.Ruling, error) { return g.authority.Verify(ctx, q) })
		if err != nil {
			return Checked{}, err
		}
		out := Checked{Value: value}
		if r.Ticket != "" {
			out.Settle = func(ctx context.Context, used bool) error {
				_, err := ask(ctx, g, func(ctx context.Context) (struct{}, error) {
					return struct{}{}, g.authority.Settle(ctx, r.Ticket, used)
				})
				return err
			}
		}
		if r.Reason != "" || r.DecidedBy != who || r.Outcome != outcome {
			_ = out.settle(ctx, false)
			if wire.IsReason(r.Reason) {
				return Checked{}, wire.Fail(wire.Refused, r.Reason)
			}
			return Checked{}, wire.Fail(wire.Refused, "ruling_for_something_else")
		}
		return out, nil
	}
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
	decision, err := s.trusted(ctx, given.Decision, PurposeReview, now, id)
	if err != nil {
		return Task{}, err
	}
	receipt, err := s.trusted(ctx, given.Receipt, PurposeReceipt, now, id)
	if err != nil {
		_ = decision.settle(ctx, false)
		return Task{}, err
	}
	t, err := tx(ctx, s, func(c *conn) (Task, error) { return s.review(c, id, kind, given, decision.Value, receipt.Value, now) })
	used := committed(err)
	return t, errors.Join(err, decision.settle(ctx, used), receipt.settle(ctx, used))
}

func (s *Store) review(c *conn, id, kind string, given Given, decision, receipt any, now int64) (Task, error) {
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
	decision, err := s.person(ctx, envelope, now, id)
	if err != nil {
		return Task{}, err
	}
	t, err := tx(ctx, s, func(c *conn) (Task, error) { return s.resolve(c, id, envelope, decision.Value, effects, now) })
	return t, errors.Join(err, decision.settle(ctx, committed(err)))
}

func (s *Store) resolve(c *conn, id string, envelope, decision any, effects map[string]any, now int64) (Task, error) {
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
	involved, err := column(c, "SELECT actor AS id FROM authors WHERE task_id = ? UNION SELECT reviewer FROM reviews WHERE task_id = ?", id, id)
	if err != nil {
		return Task{}, err
	}
	if slices.ContainsFunc(involved, func(a string) bool { return same(a, who) }) {
		return Task{}, wire.Fail(wire.Refused, "not_independent")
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
