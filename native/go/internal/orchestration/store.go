package orchestration

import (
	"context"
	"crypto/rand"
	"database/sql"
	"errors"
	"fmt"
	"maps"
	"math"
	"os"
	"slices"
	"strings"
	"sync"
	"sync/atomic"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// The tables are those of the first implementation, byte for byte.
const schema = `
CREATE TABLE IF NOT EXISTS meta (one INTEGER PRIMARY KEY CHECK (one = 1), store TEXT NOT NULL, generation INTEGER NOT NULL, fence_floor INTEGER NOT NULL) STRICT;
CREATE TABLE IF NOT EXISTS tasks (id TEXT PRIMARY KEY, doc TEXT NOT NULL, attempts INTEGER NOT NULL DEFAULT 0, not_before INTEGER NOT NULL DEFAULT 0, started_ms INTEGER, runner TEXT, candidate TEXT, candidate_body TEXT, context TEXT, comparison TEXT) STRICT;
CREATE TABLE IF NOT EXISTS fences (worktree TEXT PRIMARY KEY, token INTEGER NOT NULL) STRICT;
CREATE TABLE IF NOT EXISTS locks (task_id TEXT PRIMARY KEY, worktree TEXT NOT NULL UNIQUE) STRICT;
CREATE TABLE IF NOT EXISTS waiters (seq INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL UNIQUE, worktree TEXT NOT NULL, until INTEGER NOT NULL) STRICT;
CREATE TABLE IF NOT EXISTS authors (task_id TEXT NOT NULL, actor TEXT NOT NULL, PRIMARY KEY (task_id, actor)) STRICT;
CREATE TABLE IF NOT EXISTS effects (task_id TEXT NOT NULL, key TEXT NOT NULL, input TEXT NOT NULL, token INTEGER NOT NULL, result TEXT, PRIMARY KEY (task_id, key)) STRICT;
CREATE TABLE IF NOT EXISTS reviews (task_id TEXT NOT NULL, kind TEXT NOT NULL, reviewer TEXT NOT NULL, outcome TEXT NOT NULL, decision TEXT NOT NULL, receipt TEXT, authenticated INTEGER NOT NULL, PRIMARY KEY (task_id, kind)) STRICT;
CREATE TABLE IF NOT EXISTS decisions (task_id TEXT NOT NULL, digest TEXT NOT NULL, PRIMARY KEY (digest, task_id)) STRICT;
CREATE TABLE IF NOT EXISTS events (seq INTEGER PRIMARY KEY AUTOINCREMENT, task_id TEXT NOT NULL, at TEXT NOT NULL, actor TEXT NOT NULL, type TEXT NOT NULL, detail TEXT NOT NULL) STRICT;
`

// Limits bound a store. A zero takes the default. Every process that uses one store must give the same limits.
type Limits struct {
	MaxAttempts int64            // 3: then a person decides
	BackoffMS   int64            // 1000: doubled for each attempt
	MaxChildren int64            // 4 for each task
	MaxRunning  int64            // 4 held tasks
	MaxTokens   int64            // 200000 reserved by held tasks
	MaxWaiting  int64            // 64 places for one worktree
	MaxBacklog  int64            // 1024 tasks that wait, for Admit
	MaxProfile  map[string]int64 // held tasks for each profile. A profile that is not named has no limit of its own
	ReviewMS    int64            // 86400000: how long a sealed candidate waits
}

func (l Limits) defaults() Limits {
	for _, x := range []struct {
		v *int64
		d int64
	}{{&l.MaxAttempts, 3}, {&l.BackoffMS, 1000}, {&l.MaxChildren, 4}, {&l.MaxRunning, 4}, {&l.MaxTokens, 200000}, {&l.MaxWaiting, 64}, {&l.MaxBacklog, 1024}, {&l.ReviewMS, 86400000}} {
		if *x.v == 0 {
			*x.v = x.d
		}
	}
	l.MaxProfile = maps.Clone(l.MaxProfile)
	return l
}

// Purposes that an Authenticate function is asked for.
const (
	PurposeReview  = "review"
	PurposeReceipt = "receipt"
	PurposeHuman   = "human-approval"
)

// Asked is what an envelope is meant for, from the facts of the store. Whoever signs a decision for this store signs these.
type Asked struct {
	Purpose string
	Now     int64
	// Operation is what the authority calls it: task_review, task_resolve or store_adopt.
	Operation string
	Task      *AskedTask // nil when a restored store is adopted
	Subject   Subject
	// Input is the digest of everything else that the decision settles: the kind of a review and its receipt, or the state of the task
	// and what happened to its open writes.
	Input string
	Patch *string
	// Authors made the candidate or reviewed it already. None of them can decide, under any name.
	Authors []string
	// Recorded tells whether the store already has the change. Nil when it cannot be known.
	Recorded func(ctx context.Context) (bool, error) `json:"-"`
}

// AskedTask names the task of a decision. The digest of a patch does not name it, so the check can compare this with what was signed.
type AskedTask struct {
	ID      string `json:"id"`
	Repo    string `json:"repo"`
	BaseSHA string `json:"base_sha"`
}

// Checked is the decision or the receipt that was in an envelope.
type Checked struct {
	Value any
	// Settle tells the authority whether the store used it. It can be nil.
	Settle func(ctx context.Context, recorded bool) error
}

// Authenticate opens an envelope, or refuses it.
type Authenticate func(ctx context.Context, envelope any, about Asked) (Checked, error)

// Options of a store.
type Options struct {
	// Anchor is a file outside the backup of the database. It shows when the database is older than what was already done,
	// so that a restored copy cannot bring back a lease or a canceled task.
	Anchor string
	// Without Authenticate, reviews are accepted as given and marked as not authenticated, and nothing that needs a person's approval is accepted.
	Authenticate Authenticate
	// DigestOf is the digest of a candidate, when the verifier names it in another way than wire.Digest.
	DigestOf func(body any) (string, error)
	Limits   Limits
}

// Store is the durable task state. Every change is one SQLite transaction, so a crash leaves the state before or after it.
// The store decides who may write and when. It runs no task, model or command. Many goroutines and processes can use it.
type Store struct {
	db           *sql.DB
	w            *conn // only inside locked
	writing      chan struct{}
	readers      chan *conn
	closed       atomic.Bool
	anchor       string
	authenticate Authenticate
	digestOf     func(any) (string, error)
	limits       Limits
	hook         func(point string) // only tests set it, to end the process at a point

	mu     sync.Mutex
	change chan struct{} // closed after each change of this process
}

func (s *Store) at(point string) {
	if s.hook != nil {
		s.hook(point)
	}
}

// Changed is closed after the next change that this process makes. Changes of other processes are not seen.
func (s *Store) Changed() <-chan struct{} {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.change
}

func (s *Store) announce() {
	s.mu.Lock()
	defer s.mu.Unlock()
	close(s.change)
	s.change = make(chan struct{})
}

// Open opens a store, and creates it when neither the database nor its anchor exists.
func Open(ctx context.Context, file string, o Options) (*Store, error) {
	if o.Anchor == "" {
		return nil, wire.Fail(wire.Usage, "anchor_required")
	}
	// Next to the database, any backup of that directory would hold both.
	if inside(realDir(file), realDir(o.Anchor)) {
		return nil, wire.Fail(wire.Refused, "anchor_beside_database")
	}
	// SQLite would create it for everyone. Task goals and candidates are private.
	if f, err := os.OpenFile(file, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0o600); err == nil {
		_ = f.Close()
	}
	s := &Store{
		db: openDB(file), writing: make(chan struct{}, 1), readers: make(chan *conn, readers), change: make(chan struct{}),
		anchor: o.Anchor, authenticate: o.Authenticate, digestOf: o.DigestOf, limits: o.Limits.defaults(),
	}
	if s.digestOf == nil {
		s.digestOf = digest
	}
	for range readers {
		s.readers <- nil
	}
	var err error
	if s.w, err = dial(ctx, s.db, "PRAGMA synchronous = FULL", "PRAGMA foreign_keys = ON", "PRAGMA busy_timeout = 0"); err != nil {
		_ = s.db.Close()
		return nil, dbError(err)
	}
	err = s.locked(ctx, false, func(c *conn) error {
		if _, err := c.c.ExecContext(always, schema); err != nil {
			return err
		}
		m, err := readMeta(c)
		if err != nil || m != nil {
			return err
		}
		if a, err := readAnchor(s.anchor); err != nil || a != nil {
			return err
		}
		return c.exec("INSERT INTO meta VALUES (1, ?, 0, 0)", newID())
	})
	if err != nil {
		return nil, errors.Join(err, s.Close())
	}
	return s, nil
}

// newID is a random UUID, version 4.
func newID() string {
	var b [16]byte
	_, _ = rand.Read(b[:]) // it never fails
	b[6], b[8] = b[6]&15|64, b[8]&63|128
	return fmt.Sprintf("%x-%x-%x-%x-%x", b[:4], b[4:6], b[6:8], b[8:10], b[10:])
}

// Close waits for the running calls and closes the database. Later calls are refused.
func (s *Store) Close() error {
	s.writing <- struct{}{}
	defer func() { <-s.writing }()
	if s.w == nil {
		return nil
	}
	s.closed.Store(true)
	err := s.w.close()
	s.w = nil
	for range readers {
		if c := <-s.readers; c != nil {
			err = errors.Join(err, c.close())
		}
		defer func() { s.readers <- nil }()
	}
	return errors.Join(err, s.db.Close())
}

type meta struct {
	store      string
	generation int64
	floor      int64
}

func readMeta(c *conn) (*meta, error) {
	var m meta
	ok, err := c.one("SELECT store, generation, fence_floor FROM meta", nil, &m.store, &m.generation, &m.floor)
	if !ok {
		return nil, err
	}
	return &m, nil
}

var errRolledBack = wire.Fail(wire.Drift, "store_rolled_back", "a person must adopt it")

// current compares the database and the anchor under the write lock, and moves the anchor up to what is committed.
func (s *Store) current(c *conn) error {
	m, err := readMeta(c)
	if err != nil {
		return err
	}
	a, err := readAnchor(s.anchor)
	switch {
	case err != nil:
		return err
	case m == nil || a != nil && (!a.is(m.store) || a.Generation > m.generation):
		return errRolledBack
	case a == nil && m.generation > 0:
		return wire.Fail(wire.Drift, "anchor_missing")
	case a == nil || a.Generation < m.generation:
		return writeAnchor(s.anchor, Mark{&m.store, m.generation}, s.at)
	}
	return nil
}

// late is a failure after the change was committed. The next change moves the anchor.
type late struct{ error }

func (l late) Unwrap() error { return l.error }

// committed tells whether the change of a tx is in the database, by its error.
func committed(err error) bool { return err == nil || errors.As(err, new(late)) }

// tx is one protected change: a new generation, and then the anchor. When it returns no error, the change is durable.
func tx[T any](ctx context.Context, s *Store, fn func(*conn) (T, error)) (T, error) {
	var out, none T
	var keep recorded
	err := s.locked(ctx, false, func(c *conn) error {
		if err := s.current(c); err != nil {
			return err
		}
		var err error
		if out, err = fn(c); err != nil && !errors.As(err, &keep) {
			return err
		}
		return c.exec("UPDATE meta SET generation = generation + 1")
	})
	if err != nil {
		return none, err
	}
	s.announce()
	if err := s.locked(always, false, s.current); err != nil {
		return none, late{err}
	}
	if keep.error != nil {
		return none, keep.error
	}
	return out, nil
}

func period(n int64) error {
	if n <= 0 || n > 86400000 {
		return wire.Fail(wire.Usage, "invalid_period")
	}
	return nil
}

const maxTime = 253402300799999 // the end of the year 9999, which is the last one that the contract can write

func stamp(now int64) (string, error) {
	if now < 0 || now > maxTime {
		return "", wire.Fail(wire.Usage, "invalid_time")
	}
	return wire.FormatUTC(now), nil
}

func millis(s string) int64 { n, _ := wire.UTCMillis(s); return n }

type row struct {
	id         string
	doc        Task
	attempts   int64
	notBefore  int64
	startedMS  int64
	runner     string
	candidate  string // digest, or "" before the seal
	comparison sql.NullString
}

const rowColumns = "SELECT id, doc, attempts, not_before, started_ms, runner, candidate, comparison FROM tasks "

func scanRow(scan func(...any) error) (*row, error) {
	var r row
	var doc string
	var started sql.NullInt64
	var runner, candidate sql.NullString
	err := scan(&r.id, &doc, &r.attempts, &r.notBefore, &started, &runner, &candidate, &r.comparison)
	if err != nil {
		return nil, err
	}
	r.startedMS, r.runner, r.candidate = started.Int64, runner.String, candidate.String
	r.doc, err = storedTask(doc)
	return &r, err
}

func getRow(c *conn, id string) (*row, error) {
	rows, err := all(c, rowColumns+"WHERE id = ?", []any{id}, scanRow)
	if err != nil {
		return nil, err
	}
	if len(rows) == 0 {
		return nil, wire.Fail(wire.Usage, "unknown_task")
	}
	return rows[0], nil
}

func heldRows(c *conn) ([]*row, error) {
	return all(c, rowColumns+"WHERE json_extract(doc, '$.state') IN ('leased', 'running') ORDER BY id", nil, scanRow)
}

// either is the failure of a question, or else the refusal that its answer gives.
func either(err, refusal error) error {
	if err != nil {
		return err
	}
	return refusal
}

type detail = map[string]any

func event(c *conn, id string, now int64, actor, kind string, d detail) error {
	if d == nil {
		d = detail{}
	}
	text, err := canonical(d)
	if err != nil {
		return err
	}
	return c.exec("INSERT INTO events (task_id, at, actor, type, detail) VALUES (?, ?, ?, ?, ?)", id, wire.FormatUTC(now), actor, kind, text)
}

func clockBack() error { return wire.Fail(wire.Drift, "clock_moved_back") }

func wrongState(r *row) error { return wire.Fail(wire.Refused, "wrong_state", r.doc.State) }

// save writes the changed document of a row with one event.
func save(c *conn, r *row, now int64, change func(*Task), actor, kind string, d detail) error {
	at, err := stamp(now)
	if err != nil {
		return err
	}
	if now < millis(r.doc.UpdatedAt) {
		return clockBack()
	}
	change(&r.doc)
	r.doc.UpdatedAt = at
	if err := wire.AssertContract("task", r.doc); err != nil {
		return err
	}
	text, err := canonical(r.doc)
	if err != nil {
		return err
	}
	if err := c.exec("UPDATE tasks SET doc = ? WHERE id = ?", text, r.id); err != nil {
		return err
	}
	if r.doc.Ended() {
		if err := errors.Join(c.exec("DELETE FROM locks WHERE task_id = ?", r.id), c.exec("DELETE FROM waiters WHERE task_id = ?", r.id)); err != nil {
			return err
		}
	}
	full := detail{"state": r.doc.State}
	maps.Copy(full, d)
	return event(c, r.id, now, actor, kind, full)
}

func finish(c *conn, r *row, now int64, state, reason, actor string, d detail) error {
	return save(c, r, now, func(t *Task) { t.State, t.TerminalReason, t.Lease = state, ptr(reason), nil }, actor, reason, d)
}

func toHuman(c *conn, r *row, now int64, reason, actor string, d detail) error {
	return save(c, r, now, func(t *Task) { t.State, t.Lease = AwaitingHuman, nil }, actor, reason, d)
}

func toQueue(c *conn, r *row, now int64, kind, actor string) error {
	return save(c, r, now, func(t *Task) { t.State, t.Lease = Scoped, nil }, actor, kind, nil)
}

// ---- reading

// Get returns one task.
func (s *Store) Get(ctx context.Context, id string) (t Task, err error) {
	err = s.look(ctx, func(c *conn) error {
		r, err := getRow(c, id)
		if err == nil {
			t = r.doc
		}
		return err
	})
	return t, err
}

// List returns every task in the order of the IDs.
func (s *Store) List(ctx context.Context) (out []Task, err error) {
	err = s.look(ctx, func(c *conn) error {
		docs, err := column(c, "SELECT doc FROM tasks ORDER BY id")
		for _, d := range docs {
			t, err := storedTask(d)
			if err != nil {
				return err
			}
			out = append(out, t)
		}
		return err
	})
	return out, err
}

// Event is one line of the history of a task.
type Event struct {
	Seq    int64  `json:"seq"`
	At     string `json:"at"`
	Actor  string `json:"actor"`
	Type   string `json:"type"`
	Detail any    `json:"detail"`
}

// Events returns the history of a task.
func (s *Store) Events(ctx context.Context, id string) (out []Event, err error) {
	err = s.look(ctx, func(c *conn) error {
		out, err = all(c, "SELECT seq, at, actor, type, detail FROM events WHERE task_id = ? ORDER BY seq", []any{id}, func(scan func(...any) error) (e Event, err error) {
			var d string
			if err = scan(&e.Seq, &e.At, &e.Actor, &e.Type, &d); err == nil {
				e.Detail, err = wire.Parse([]byte(d))
			}
			return e, err
		})
		return err
	})
	return out, err
}

// Review is one recorded review. Decision and Receipt are as they were given.
type Review struct {
	Kind          string `json:"kind"`
	Reviewer      string `json:"reviewer"`
	Outcome       string `json:"outcome"`
	Decision      any    `json:"decision"`
	Receipt       any    `json:"receipt"`
	Authenticated bool   `json:"authenticated"`
}

// Reviews returns the reviews of a task in the order of their kinds.
func (s *Store) Reviews(ctx context.Context, id string) (out []Review, err error) {
	err = s.look(ctx, func(c *conn) error {
		out, err = all(c, "SELECT kind, reviewer, outcome, decision, receipt, authenticated FROM reviews WHERE task_id = ? ORDER BY kind", []any{id}, func(scan func(...any) error) (r Review, err error) {
			var d string
			var receipt sql.NullString
			if err = scan(&r.Kind, &r.Reviewer, &r.Outcome, &d, &receipt, &r.Authenticated); err != nil {
				return r, err
			}
			if r.Decision, err = wire.Parse([]byte(d)); err == nil && receipt.Valid {
				r.Receipt, err = wire.Parse([]byte(receipt.String))
			}
			return r, err
		})
		return err
	})
	return out, err
}

// Candidate is a sealed result. Context says how it was made and is not what reviewers sign.
type Candidate struct {
	Digest  string `json:"digest"`
	Body    any    `json:"body"`
	Context any    `json:"context"`
}

// Candidate returns a fresh copy of the sealed candidate, or nil. Changing it changes nothing here.
func (s *Store) Candidate(ctx context.Context, id string) (out *Candidate, err error) {
	err = s.look(ctx, func(c *conn) error {
		r, err := getRow(c, id)
		if err != nil || r.candidate == "" {
			return err
		}
		var body, made string
		if _, err := c.one("SELECT candidate_body, context FROM tasks WHERE id = ?", []any{id}, &body, &made); err != nil {
			return err
		}
		b, err1 := wire.Parse([]byte(body))
		x, err2 := wire.Parse([]byte(made))
		out = &Candidate{r.candidate, b, x}
		return errors.Join(err1, err2)
	})
	return out, err
}

// ---- a restored database

// Rollback is what a person approves to take a restored database into use.
type Rollback struct {
	Restored Mark `json:"restored"`
	Anchor   Mark `json:"anchor"`
}

// Rollback is nil when nothing was rolled back.
func (s *Store) Rollback(ctx context.Context) (out *Rollback, err error) {
	// The anchor first: it never names more than what is committed, so another writer in between looks like no rollback.
	a, err := readAnchor(s.anchor)
	if err != nil {
		return nil, err
	}
	err = s.look(ctx, func(c *conn) error {
		m, err := readMeta(c)
		if err == nil {
			out = rolledBack(m, a)
		}
		return err
	})
	return out, err
}

func rolledBack(m *meta, a *Mark) *Rollback {
	var restored Mark
	if m != nil {
		restored = Mark{&m.store, m.generation}
	}
	if a == nil || m != nil && a.is(m.store) && a.Generation <= m.generation {
		return nil
	}
	return &Rollback{restored, *a}
}

// AdoptRestored takes a restored database into use. All unfinished work goes to a person, because it can have ended since the
// backup. Later fencing tokens are above every token that was ever given out.
func (s *Store) AdoptRestored(ctx context.Context, envelope any, now int64) error {
	at, err := stamp(now)
	if err != nil {
		return err
	}
	if s.authenticate == nil {
		return wire.Fail(wire.Refused, "authenticator_required")
	}
	about, err := s.AskAdoption(ctx)
	if err != nil {
		return err
	}
	checked, err := s.person(ctx, envelope, now, about)
	if err != nil {
		return err
	}
	err = s.locked(ctx, false, func(c *conn) error {
		a, err := readAnchor(s.anchor)
		if err != nil {
			return err
		}
		m, err := readMeta(c)
		if err != nil {
			return err
		}
		subject := rolledBack(m, a)
		if subject == nil {
			return wire.Fail(wire.Refused, "nothing_was_restored")
		}
		if ok, why := wire.DecisionAllows(checked.Value, wire.Asked{Kind: PurposeHuman, SubjectKind: "evidence", Subject: *subject, At: at}); !ok {
			return wire.Fail(wire.Refused, why)
		}
		if m == nil || !a.is(m.store) {
			return wire.Fail(wire.Refused, "another_store")
		}
		// Each grant was one generation, so no token can be higher than the anchor. The next commit is unknown to it.
		floor := a.Generation + 1
		if err := errors.Join(c.exec("UPDATE meta SET generation = ?, fence_floor = MAX(fence_floor, ?)", floor, floor), c.exec("DELETE FROM locks"), c.exec("DELETE FROM waiters")); err != nil {
			return err
		}
		ids, err := column(c, "SELECT id FROM tasks")
		if err != nil {
			return err
		}
		who := decided(checked.Value).DecidedBy.ID
		for _, id := range ids {
			r, err := getRow(c, id)
			if err == nil && !r.doc.Ended() {
				err = toHuman(c, r, now, "restored_from_backup", who, nil)
			}
			if err != nil {
				return err
			}
		}
		return nil
	})
	if err == nil {
		s.announce()
		if err = s.locked(always, false, s.current); err != nil {
			err = late{err}
		}
	}
	return errors.Join(err, checked.settle(ctx, committed(err)))
}

// Status is a task with what the store knows beside its document.
type Status struct {
	Task      Task
	Attempts  int64 // how often it was leased or started since a person returned it
	NotBefore int64 // milliseconds. No attempt before this time
	Sealed    bool
	Epoch     int64 // of the store
}

// Status returns one task with its attempts.
func (s *Store) Status(ctx context.Context, id string) (out Status, err error) {
	err = s.look(ctx, func(c *conn) error {
		r, err := getRow(c, id)
		if err != nil {
			return err
		}
		m, err := readMeta(c)
		if err != nil || m == nil {
			return either(err, errRolledBack)
		}
		out = Status{r.doc, r.attempts, r.notBefore, r.candidate != "", m.floor}
		return nil
	})
	return out, err
}

// Waiting is a task that could start now as far as time, dependencies and its parent go.
type Waiting struct {
	Task  Task
	Owner string // the parent, or else the repository
	Order int64  // a task that was added later has a higher number
}

// A task can only depend on tasks admitted earlier. Distinct recursive rows let two paths to the same
// failed prerequisite share a result. Awaiting human review can still resolve, so only terminal failures are roots.
const blockedDependencies = `WITH RECURSIVE pending AS MATERIALIZED (
	SELECT id, rowid AS position, doc FROM tasks
	WHERE json_extract(doc, '$.state') IN ('proposed', 'scoped') AND json_extract(doc, '$.updated_at') <= ?1
), dependencies AS MATERIALIZED (
	SELECT task.id, prerequisite.value AS prerequisite FROM pending task, json_each(task.doc, '$.depends_on') prerequisite
), blocked(id) AS (
	SELECT d.id FROM dependencies d JOIN tasks t ON t.id = d.prerequisite
	WHERE json_extract(t.doc, '$.state') IN ('rejected', 'expired') AND json_extract(t.doc, '$.updated_at') <= ?1
	UNION
	SELECT d.id FROM dependencies d JOIN blocked b ON b.id = d.prerequisite
) `

// expireBlocked frees backlog space for tasks whose prerequisites can never pass. Recheck under the write lock.
func (s *Store) expireBlocked(ctx context.Context, now int64) error {
	at, err := stamp(now)
	if err != nil {
		return err
	}
	var anyBlocked bool
	err = s.look(ctx, func(c *conn) error {
		var err error
		anyBlocked, err = c.has(blockedDependencies+"SELECT 1 FROM blocked LIMIT 1", at)
		return err
	})
	if err != nil || !anyBlocked {
		return err
	}
	_, err = tx(ctx, s, func(c *conn) (struct{}, error) {
		ids, err := column(c, blockedDependencies+"SELECT p.id FROM blocked b JOIN pending p ON p.id = b.id ORDER BY p.position", at)
		if err != nil {
			return struct{}{}, err
		}
		for _, id := range ids {
			r, err := getRow(c, id)
			if err == nil {
				err = finish(c, r, now, Expired, "dependency_failed", "store", nil)
			}
			if err != nil {
				return struct{}{}, err
			}
		}
		return struct{}{}, nil
	})
	return err
}

// Backlog returns tasks that could start, at most perOwner of each owner and limit in all. The oldest of every owner come first,
// so one owner with many tasks cannot hide the tasks of another.
func (s *Store) Backlog(ctx context.Context, now, perOwner, limit int64) (out []Waiting, err error) {
	err = s.look(ctx, func(c *conn) error {
		out, err = all(c, `SELECT doc, owner, n FROM (
	SELECT doc, owner, n, ROW_NUMBER() OVER (PARTITION BY owner ORDER BY n) AS place FROM (
		SELECT doc, rowid AS n, COALESCE(json_extract(doc, '$.parent'), LOWER(json_extract(doc, '$.target.repo'))) AS owner FROM tasks t
		WHERE json_extract(doc, '$.state') = 'scoped' AND not_before <= ?
		AND NOT EXISTS (SELECT 1 FROM json_each(t.doc, '$.depends_on') d JOIN tasks x ON x.id = d.value WHERE json_extract(x.doc, '$.state') <> 'verified')
		AND NOT EXISTS (SELECT 1 FROM tasks p WHERE p.id = json_extract(t.doc, '$.parent') AND json_extract(p.doc, '$.state') IN ('verified', 'rejected', 'expired'))
	)) WHERE place <= ? ORDER BY place, n LIMIT ?`, []any{now, perOwner, limit}, func(scan func(...any) error) (w Waiting, err error) {
			var doc string
			if err = scan(&doc, &w.Owner, &w.Order); err == nil {
				w.Task, err = storedTask(doc)
			}
			return w, err
		})
		return err
	})
	return out, err
}

// Held returns the tasks that are leased or running, also those of other processes.
func (s *Store) Held(ctx context.Context) (out []Task, err error) {
	err = s.look(ctx, func(c *conn) error {
		held, err := heldRows(c)
		for _, r := range held {
			out = append(out, r.doc)
		}
		return err
	})
	return out, err
}

// Unreviewed returns sealed tasks that wait for a review and to which nothing happened since a time. Their run can have died.
func (s *Store) Unreviewed(ctx context.Context, since int64) (out []Task, err error) {
	err = s.look(ctx, func(c *conn) error {
		docs, err := column(c, `SELECT doc FROM tasks t WHERE candidate IS NOT NULL AND json_extract(doc, '$.state') = 'running'
	AND (SELECT at FROM events e WHERE e.task_id = t.id ORDER BY seq DESC LIMIT 1) <= ? ORDER BY rowid`, wire.FormatUTC(since))
		for _, d := range docs {
			t, err := storedTask(d)
			if err != nil {
				return err
			}
			out = append(out, t)
		}
		return err
	})
	return out, err
}

// Epoch changes only when a restored database was adopted.
func (s *Store) Epoch(ctx context.Context) (n int64, err error) {
	err = s.look(ctx, func(c *conn) error {
		m, err := readMeta(c)
		if m != nil {
			n = m.floor
		}
		return err
	})
	return n, err
}

// ---- new tasks

func steers(a Actor) bool {
	return a.Kind != "model" && (a.Role == "lead-orchestrator" || a.Role == "human-owner")
}

// Propose adds a task. Only the orchestrator adds tasks, and a child cannot have children. So an agent cannot create agents.
func (s *Store) Propose(ctx context.Context, t Task, actor Actor, now int64) (Task, error) {
	return tx(ctx, s, func(c *conn) (Task, error) { return t, s.propose(c, t, actor, now, nil) })
}

func (s *Store) propose(c *conn, t Task, actor Actor, now int64, comparison any) error {
	refuse := func(code string) error { return wire.Fail(wire.Refused, code) }
	if _, err := stamp(now); err != nil {
		return err
	}
	if err := wire.AssertContract("task", t); err != nil {
		return err
	}
	if actor.Role != "lead-orchestrator" || actor.Kind == "model" {
		return refuse("only_the_orchestrator_adds_tasks")
	}
	if t.State != Proposed || t.Lease != nil || t.Checkpoint != nil {
		return wire.Fail(wire.Usage, "task_not_new")
	}
	p, ok := Profiles[t.Profile]
	if !ok {
		return refuse("not_an_agent_profile")
	}
	if t.Mode == Write && !p.MayWrite {
		return refuse("profile_cannot_write")
	}
	if there, err := c.has("SELECT 1 FROM tasks WHERE id = ?", t.ID); err != nil || there {
		return either(err, refuse("task_exists"))
	}
	if t.Parent != nil {
		parent, err := getRow(c, *t.Parent)
		if err != nil {
			return err
		}
		n, err := c.count("SELECT COUNT(*) FROM tasks WHERE json_extract(doc, '$.parent') = ?", *t.Parent)
		switch {
		case err != nil:
			return err
		case parent.doc.Parent != nil:
			return refuse("no_nested_subtasks")
		case parent.doc.Ended():
			return refuse("parent_is_finished")
		case t.Mode == Write:
			return refuse("subtasks_are_read_only")
		case n >= s.limits.MaxChildren:
			return refuse("too_many_subtasks")
		}
	}
	// A dependency must exist already, so a cycle cannot be formed.
	for _, d := range t.DependsOn {
		if _, err := getRow(c, d); err != nil {
			return err
		}
	}
	text, err := canonical(t)
	if err != nil {
		return err
	}
	if err := c.exec("INSERT INTO tasks (id, doc, comparison) VALUES (?, ?, ?)", t.ID, text, comparison); err != nil {
		return err
	}
	return event(c, t.ID, now, actor.ID, "proposed", detail{"digest": wire.SHA256Hex([]byte(text))})
}

// FanOut adds two to four read-only hypotheses for one stated question. Without a comparison there is no reason to fan out.
func (s *Store) FanOut(ctx context.Context, tasks []Task, comparison string, actor Actor, now int64) ([]Task, error) {
	if strings.TrimSpace(comparison) == "" {
		return nil, wire.Fail(wire.Refused, "comparison_required")
	}
	if len(tasks) < 2 || slices.ContainsFunc(tasks, func(t Task) bool {
		return t.Parent == nil || *t.Parent == "" || tasks[0].Parent == nil || *t.Parent != *tasks[0].Parent || t.Mode != ReadOnly
	}) {
		return nil, wire.Fail(wire.Refused, "bad_fan_out")
	}
	// All of them or none.
	return tx(ctx, s, func(c *conn) ([]Task, error) {
		for _, t := range tasks {
			if err := s.propose(c, t, actor, now, comparison); err != nil {
				return nil, err
			}
		}
		return tasks, nil
	})
}

// Accept lets a proposed task into the queue.
func (s *Store) Accept(ctx context.Context, id string, actor Actor, now int64) (Task, error) {
	if !steers(actor) {
		return Task{}, wire.Fail(wire.Refused, "only_the_orchestrator_accepts_tasks")
	}
	return tx(ctx, s, func(c *conn) (Task, error) { return s.accept(c, id, actor, now) })
}

func (s *Store) accept(c *conn, id string, actor Actor, now int64) (Task, error) {
	r, err := getRow(c, id)
	if err != nil {
		return Task{}, err
	}
	if r.doc.State != Proposed {
		return Task{}, wrongState(r)
	}
	err = toQueue(c, r, now, "scoped", actor.ID)
	return r.doc, err
}

// admissionOrder puts parents and prerequisites first without changing the order
// of a batch that was already sorted. References outside the batch are resolved
// by propose against the durable store.
func admissionOrder(tasks []Task) ([]int, error) {
	index := make(map[string]int, len(tasks))
	for i, t := range tasks {
		if _, exists := index[t.ID]; exists {
			return nil, wire.Fail(wire.Refused, "task_exists")
		}
		index[t.ID] = i
	}

	const (
		visiting = 1
		visited  = 2
	)
	state := make([]uint8, len(tasks))
	order := make([]int, 0, len(tasks))
	var visit func(int) bool
	visit = func(i int) bool {
		switch state[i] {
		case visiting:
			return false
		case visited:
			return true
		}
		state[i] = visiting
		t := tasks[i]
		if t.Parent != nil {
			if parent, inBatch := index[*t.Parent]; inBatch && !visit(parent) {
				return false
			}
		}
		for _, dependency := range t.DependsOn {
			if prerequisite, inBatch := index[dependency]; inBatch && !visit(prerequisite) {
				return false
			}
		}
		state[i] = visited
		order = append(order, i)
		return true
	}
	for i := range tasks {
		if !visit(i) {
			return nil, wire.Fail(wire.Refused, "task_dependency_cycle")
		}
	}
	return order, nil
}

// Admit adds and accepts tasks in one change: all of them or none. It refuses when more than MaxBacklog tasks would wait,
// so a caller that adds faster than the work is done has to wait. Every process that uses Admit shares this bound.
func (s *Store) Admit(ctx context.Context, tasks []Task, actor Actor, now int64) ([]Task, error) {
	return tx(ctx, s, func(c *conn) ([]Task, error) {
		n, err := c.count("SELECT COUNT(*) FROM tasks WHERE json_extract(doc, '$.state') IN ('proposed', 'scoped')")
		if err != nil {
			return nil, err
		}
		if n+int64(len(tasks)) > s.limits.MaxBacklog {
			return nil, wire.Fail(wire.Unavailable, "backlog_is_full")
		}
		order, err := admissionOrder(tasks)
		if err != nil {
			return nil, err
		}
		out := make([]Task, len(tasks))
		for _, i := range order {
			t := tasks[i]
			if err := s.propose(c, t, actor, now, nil); err != nil {
				return nil, err
			}
			done, err := s.accept(c, t.ID, actor, now)
			if err != nil {
				return nil, err
			}
			out[i] = done
		}
		return out, nil
	})
}

// ---- who may work now

func (s *Store) ready(c *conn, r *row, now int64, looking bool) error {
	if r.doc.State != Scoped {
		return wrongState(r)
	}
	if now < r.notBefore {
		return wire.Fail(wire.Refused, "retry_too_soon")
	}
	for _, d := range r.doc.DependsOn {
		other, err := getRow(c, d)
		if err != nil {
			return err
		}
		if other.doc.Ended() && other.doc.State != Verified {
			return wire.Fail(wire.Refused, "dependency_failed", d)
		}
		if other.doc.State != Verified {
			return wire.Fail(wire.Refused, "dependency_not_finished", d)
		}
	}
	if r.doc.Parent != nil {
		parent, err := getRow(c, *r.doc.Parent)
		if err != nil {
			return err
		}
		if parent.doc.Ended() {
			return wire.Fail(wire.Refused, "parent_is_finished")
		}
	}
	held, err := heldRows(c)
	if err != nil {
		return err
	}
	var active, tokens, profile int64
	for _, h := range held {
		if looking {
			if why, err := s.due(c, h, now); err != nil || why != "" {
				if err != nil {
					return err
				}
				continue
			}
		}
		active++
		tokens += h.doc.Budget.MaxTokens
		if h.doc.Profile == r.doc.Profile {
			profile++
		}
	}
	limit, bounded := s.limits.MaxProfile[r.doc.Profile]
	switch {
	case active >= s.limits.MaxRunning:
		return wire.Fail(wire.Unavailable, "no_free_slot")
	case tokens+r.doc.Budget.MaxTokens > s.limits.MaxTokens:
		return wire.Fail(wire.Unavailable, "token_reserve_exhausted")
	case bounded && profile >= limit:
		return wire.Fail(wire.Unavailable, "profile_is_busy")
	}
	return nil
}

func (s *Store) countAttempt(c *conn, r *row, now int64) error {
	r.attempts++
	wait := s.limits.BackoffMS
	for i := int64(1); i < r.attempts && wait < maxTime/2; i++ {
		wait *= 2
	}
	return c.exec("UPDATE tasks SET attempts = ?, not_before = ? WHERE id = ?", r.attempts, now+wait, r.id)
}

// due is why a held task ends or goes back to the queue at this time, or "". A sealed candidate waits for its reviews, but not for ever.
func (s *Store) due(c *conn, r *row, now int64) (string, error) {
	if r.candidate != "" {
		var at string
		if _, err := c.one("SELECT at FROM events WHERE task_id = ? AND type = 'candidate_sealed'", []any{r.id}, &at); err != nil {
			return "", err
		}
		if now-millis(at) > s.limits.ReviewMS {
			return "review", nil
		}
		return "", nil
	}
	if r.doc.State == Running && now-r.startedMS > r.doc.Budget.MaxWallMS {
		return "wall", nil
	}
	// A task that waits for a person because of an open write has no lease, but it keeps the worktree until the person decides.
	if r.doc.Lease != nil && now >= millis(r.doc.Lease.ExpiresAt) {
		return "lease", nil
	}
	return "", nil
}

// covers: "src/a" can be a file or a directory, so for two writers it covers everything below it as well.
func covers(a, b string) bool {
	return strings.TrimSuffix(a, "/") == strings.TrimSuffix(b, "/") || strings.HasPrefix(b, strings.TrimSuffix(a, "/")+"/")
}

func overlaps(a, b []string) bool {
	return slices.ContainsFunc(a, func(x string) bool {
		return slices.ContainsFunc(b, func(y string) bool { return covers(x, y) || covers(y, x) })
	})
}

func sameScope(a, b Task) bool {
	return strings.EqualFold(a.Target.Repo, b.Target.Repo) && overlaps(a.Scope.Write, b.Scope.Write)
}

// Want is a request for a worktree.
type Want struct {
	Worktree string
	Actor    Actor
	TTLMS    int64
	Ticket   int64 // place in the waiting line, or 0
}

// free refuses when the task cannot have the worktree now. It only reads, so a waiter can ask without the write lock.
// looking: work that the next sweep would end counts as ended. The grant itself never assumes that.
func (s *Store) free(c *conn, r *row, w Want, now int64, looking bool) error {
	if r.doc.Mode != Write {
		return wire.Fail(wire.Refused, "read_only_task_has_no_lease")
	}
	if w.Actor.Role != r.doc.Profile {
		return wire.Fail(wire.Refused, "wrong_profile")
	}
	if err := s.ready(c, r, now, looking); err != nil {
		return err
	}
	ticket := w.Ticket
	if ticket == 0 {
		ticket = math.MaxInt64
	}
	if ahead, err := c.has("SELECT 1 FROM waiters WHERE worktree = ? AND until > ? AND seq < ? AND task_id <> ?", w.Worktree, now, ticket, r.id); err != nil || ahead {
		return either(err, wire.Fail(wire.Refused, "worktree_is_awaited"))
	}
	type lock struct{ task, worktree string }
	locks, err := all(c, "SELECT task_id, worktree FROM locks", nil, func(scan func(...any) error) (l lock, err error) { return l, scan(&l.task, &l.worktree) })
	if err != nil {
		return err
	}
	for _, l := range locks {
		other, err := getRow(c, l.task)
		if err != nil {
			return err
		}
		if looking {
			if why, err := s.due(c, other, now); err != nil {
				return err
			} else if why != "" {
				continue
			}
		}
		if l.worktree == w.Worktree {
			return wire.Fail(wire.Refused, "worktree_is_leased")
		}
		if sameScope(other.doc, r.doc) {
			return wire.Fail(wire.Refused, "scope_has_a_writer")
		}
	}
	return nil
}

// Lease gives a worktree to one writer. Each grant has a higher fencing token, so an older holder can be recognized.
// Tasks that wait in the line of the worktree go first. LeaseWhenFree waits there.
func (s *Store) Lease(ctx context.Context, id string, w Want, now int64) (Lease, error) {
	if err := period(w.TTLMS); err != nil {
		return Lease{}, err
	}
	if _, err := s.Sweep(ctx, now); err != nil {
		return Lease{}, err
	}
	return tx(ctx, s, func(c *conn) (Lease, error) {
		r, err := getRow(c, id)
		if err != nil {
			return Lease{}, err
		}
		if err := s.free(c, r, w, now, false); err != nil {
			return Lease{}, err
		}
		m, err := readMeta(c)
		if err != nil {
			return Lease{}, err
		}
		last, err := c.count("SELECT token FROM fences WHERE worktree = ?", w.Worktree)
		if err != nil {
			return Lease{}, err
		}
		token := max(last, m.floor) + 1
		err = errors.Join(
			c.exec("INSERT INTO fences VALUES (?, ?) ON CONFLICT (worktree) DO UPDATE SET token = excluded.token", w.Worktree, token),
			c.exec("INSERT INTO locks VALUES (?, ?)", id, w.Worktree),
			c.exec("DELETE FROM waiters WHERE task_id = ?", id),
			c.exec("INSERT OR IGNORE INTO authors VALUES (?, ?)", id, strings.ToLower(w.Actor.ID)),
			s.countAttempt(c, r, now),
		)
		if err != nil {
			return Lease{}, err
		}
		end, err := stamp(now + w.TTLMS)
		if err != nil {
			return Lease{}, err
		}
		lease := Lease{w.Worktree, w.Actor.ID, token, end}
		return lease, save(c, r, now, func(t *Task) { t.State, t.Lease = Leased, &lease }, w.Actor.ID, "leased", detail{"token": token, "worktree": w.Worktree})
	})
}

// ---- the waiting line of a worktree

// Enqueue takes a place in the line, valid for holdMS. A place is no permission: it only decides who goes first.
// It is not part of the protected history, so it costs one commit and no new generation.
func (s *Store) Enqueue(ctx context.Context, id, worktree string, actor Actor, holdMS, now int64) (ticket int64, err error) {
	if err := period(holdMS); err != nil {
		return 0, err
	}
	if _, err := stamp(now); err != nil {
		return 0, err
	}
	err = s.locked(ctx, true, func(c *conn) error {
		if err := s.current(c); err != nil {
			return err
		}
		r, err := getRow(c, id)
		switch {
		case err != nil:
			return err
		case r.doc.Mode != Write:
			return wire.Fail(wire.Refused, "read_only_task_has_no_lease")
		case actor.Role != r.doc.Profile:
			return wire.Fail(wire.Refused, "wrong_profile")
		case r.doc.State != Scoped:
			return wrongState(r)
		}
		if err := c.exec("DELETE FROM waiters WHERE until <= ?", now); err != nil {
			return err
		}
		if waits, err := c.has("SELECT 1 FROM waiters WHERE task_id = ?", id); err != nil || waits {
			return either(err, wire.Fail(wire.Refused, "task_is_waiting"))
		}
		if n, err := c.count("SELECT COUNT(*) FROM waiters WHERE worktree = ?", worktree); err != nil || n >= s.limits.MaxWaiting {
			return either(err, wire.Fail(wire.Unavailable, "queue_is_full"))
		}
		res, err := c.run("INSERT INTO waiters (task_id, worktree, until) VALUES (?, ?, ?)", id, worktree, now+holdMS)
		if err == nil {
			ticket, err = res.LastInsertId()
		}
		return err
	})
	return ticket, err
}

// Stay keeps a place. It is false when the place ran out and somebody removed it.
func (s *Store) Stay(ctx context.Context, ticket, holdMS, now int64) (kept bool, err error) {
	err = s.locked(ctx, false, func(c *conn) error {
		res, err := c.run("UPDATE waiters SET until = ? WHERE seq = ?", now+holdMS, ticket)
		if err == nil {
			n, _ := res.RowsAffected()
			kept = n == 1
		}
		return err
	})
	return kept, err
}

// Leave gives a place up.
func (s *Store) Leave(ctx context.Context, ticket int64) error {
	defer s.announce()
	return s.locked(ctx, false, func(c *conn) error { return c.exec("DELETE FROM waiters WHERE seq = ?", ticket) })
}

// Turn is what a waiter sees: how many go first, and why Lease would refuse now, or nil.
type Turn struct {
	Ahead   int64
	Refusal *wire.Error
}

// Turn looks without the write lock.
func (s *Store) Turn(ctx context.Context, id string, w Want, now int64) (t Turn, err error) {
	err = s.look(ctx, func(c *conn) error {
		if t.Ahead, err = c.count("SELECT COUNT(*) FROM waiters WHERE worktree = ? AND until > ? AND seq < ?", w.Worktree, now, w.Ticket); err != nil {
			return err
		}
		r, err := getRow(c, id)
		if err == nil {
			err = s.free(c, r, w, now, true)
		}
		if errors.As(err, &t.Refusal) {
			return nil
		}
		return err
	})
	return t, err
}

// ---- work

// holds refuses a caller that does not hold the task now. A late worker with an old token stops here.
func holds(r *row, actor string, token, now int64) error {
	if l := r.doc.Lease; r.doc.Mode == Write {
		if l == nil || l.Holder != actor || l.FencingToken != token || now >= millis(l.ExpiresAt) {
			return wire.Fail(wire.Drift, "lease_lost")
		}
	} else if r.runner != actor {
		return wire.Fail(wire.Drift, "lease_lost")
	}
	return nil
}

// Covers tells whether a lease of this worktree is current: its task, holder and token. It only reads.
func (s *Store) Covers(ctx context.Context, id, worktree, holder string, token, now int64) error {
	return s.look(ctx, func(c *conn) error {
		r, err := getRow(c, id)
		if err != nil {
			return err
		}
		if r.doc.Mode != Write || r.doc.Lease == nil || r.doc.Lease.Worktree != worktree || r.candidate != "" {
			return wire.Fail(wire.Drift, "lease_lost")
		}
		return holds(r, holder, token, now)
	})
}

// forward: announced writes and sealing leave the task as it is, so the last event shows how late it was already.
func forward(c *conn, r *row, now int64) error {
	if _, err := stamp(now); err != nil {
		return err
	}
	var at string
	if _, err := c.one("SELECT at FROM events WHERE task_id = ? ORDER BY seq DESC LIMIT 1", []any{r.id}, &at); err != nil {
		return err
	}
	if now < max(millis(r.doc.UpdatedAt), millis(at)) {
		return clockBack()
	}
	return nil
}

func working(c *conn, id string, actor Actor, token, now int64) (*row, error) {
	r, err := getRow(c, id)
	if err != nil {
		return nil, err
	}
	if r.doc.State != Running {
		return nil, wrongState(r)
	}
	if err := holds(r, actor.ID, token, now); err != nil {
		return nil, err
	}
	if r.candidate != "" {
		return nil, wire.Fail(wire.Refused, "candidate_is_sealed")
	}
	return r, forward(c, r, now)
}

// overBudget ends a task that used its wall time. It counts from the first start, across restarts.
func overBudget(c *conn, r *row, now int64, actor Actor) error {
	if now-r.startedMS <= r.doc.Budget.MaxWallMS {
		return nil
	}
	if err := finish(c, r, now, Expired, "wall_budget_exhausted", actor.ID, nil); err != nil {
		return err
	}
	return noted(wire.Refused, "wall_budget_exhausted")
}

// Start begins the work. A write task needs its lease and token first. A read-only task has token 0.
func (s *Store) Start(ctx context.Context, id string, actor Actor, token, now int64) (Task, error) {
	return tx(ctx, s, func(c *conn) (Task, error) {
		r, err := getRow(c, id)
		if err != nil {
			return Task{}, err
		}
		if r.doc.Mode == Write {
			if r.doc.State != Leased {
				return Task{}, wrongState(r)
			}
			err = holds(r, actor.ID, token, now)
		} else {
			err = s.startReader(c, r, actor, now)
		}
		if err != nil {
			return Task{}, err
		}
		if err := c.exec("UPDATE tasks SET runner = ?, started_ms = COALESCE(started_ms, ?) WHERE id = ?", actor.ID, now, id); err != nil {
			return Task{}, err
		}
		err = save(c, r, now, func(t *Task) { t.State = Running }, actor.ID, "started", nil)
		return r.doc, err
	})
}

func (s *Store) startReader(c *conn, r *row, actor Actor, now int64) error {
	if actor.Role != r.doc.Profile {
		return wire.Fail(wire.Refused, "wrong_profile")
	}
	if err := s.ready(c, r, now, false); err != nil {
		return err
	}
	who := strings.ToLower(actor.ID)
	if r.comparison.Valid {
		// One actor that answers twice confirms nothing.
		if twice, err := c.has("SELECT 1 FROM tasks t JOIN authors a ON a.task_id = t.id WHERE t.id <> ? AND t.comparison = ? AND json_extract(t.doc, '$.parent') = ? AND a.actor = ?", r.id, r.comparison.String, *r.doc.Parent, who); err != nil || twice {
			return either(err, wire.Fail(wire.Refused, "hypotheses_need_separate_actors"))
		}
	}
	return errors.Join(s.countAttempt(c, r, now), c.exec("INSERT OR IGNORE INTO authors VALUES (?, ?)", r.id, who))
}

// Renew keeps a lease for ttlMS from now. A read-only task has none and gets nil, but its wall time is checked.
func (s *Store) Renew(ctx context.Context, id string, actor Actor, token, ttlMS, now int64) (*Lease, error) {
	if err := period(ttlMS); err != nil {
		return nil, err
	}
	return tx(ctx, s, func(c *conn) (*Lease, error) {
		r, err := working(c, id, actor, token, now)
		if err != nil {
			return nil, err
		}
		if err := overBudget(c, r, now, actor); err != nil || r.doc.Mode != Write {
			return nil, err
		}
		end, err := stamp(now + ttlMS)
		if err != nil {
			return nil, err
		}
		err = save(c, r, now, func(t *Task) { l := *t.Lease; l.ExpiresAt = end; t.Lease = &l }, actor.ID, "renewed", nil)
		return r.doc.Lease, err
	})
}

// Checkpoint saves the next step. A later holder continues after it.
func (s *Store) Checkpoint(ctx context.Context, id string, actor Actor, token, step int64, stateDigest string, now int64) (Task, error) {
	return tx(ctx, s, func(c *conn) (Task, error) {
		r, err := working(c, id, actor, token, now)
		if err != nil {
			return Task{}, err
		}
		if err := overBudget(c, r, now, actor); err != nil {
			return Task{}, err
		}
		next := int64(1)
		if r.doc.Checkpoint != nil {
			next = r.doc.Checkpoint.Step + 1
		}
		if step != next {
			return Task{}, wire.Fail(wire.Drift, "checkpoint_out_of_order")
		}
		if step > r.doc.Budget.MaxSteps {
			if err := finish(c, r, now, Expired, "step_budget_exhausted", actor.ID, nil); err != nil {
				return Task{}, err
			}
			return Task{}, noted(wire.Refused, "step_budget_exhausted")
		}
		err = save(c, r, now, func(t *Task) { t.Checkpoint = &Checkpoint{step, stateDigest, wire.FormatUTC(now)} }, actor.ID, "checkpoint", detail{"step": step})
		return r.doc, err
	})
}

// Sweep ends tasks past their wall budget and reclaims expired leases. A task keeps its checkpoint. After the last attempt a
// person decides. When nothing is due it only reads, so waiting tasks do not hold up the others.
func (s *Store) Sweep(ctx context.Context, now int64) ([]string, error) {
	if _, err := stamp(now); err != nil {
		return nil, err
	}
	if back, err := s.Rollback(ctx); err != nil {
		return nil, err
	} else if back != nil {
		return nil, errRolledBack
	}
	due := false
	err := s.look(ctx, func(c *conn) error {
		held, err := heldRows(c)
		for _, r := range held {
			why, err := s.due(c, r, now)
			if err != nil {
				return err
			}
			due = due || why != ""
		}
		return err
	})
	if err != nil || !due {
		return []string{}, err
	}
	return tx(ctx, s, func(c *conn) ([]string, error) {
		held, err := heldRows(c)
		if err != nil {
			return nil, err
		}
		out := []string{}
		for _, r := range held {
			why, err := s.due(c, r, now)
			if err != nil {
				return nil, err
			}
			switch why {
			case "":
				continue
			case "review":
				err = finish(c, r, now, Expired, "review_overdue", "store", nil)
			case "wall":
				err = finish(c, r, now, Expired, "wall_budget_exhausted", "store", nil)
			default:
				err = s.giveBack(c, r, now, "lease_expired", "store")
			}
			if err != nil {
				return nil, err
			}
			out = append(out, r.id)
		}
		return out, nil
	})
}

func (s *Store) giveBack(c *conn, r *row, now int64, kind, actor string) error {
	if err := c.exec("DELETE FROM locks WHERE task_id = ?", r.id); err != nil {
		return err
	}
	if r.attempts >= s.limits.MaxAttempts {
		return toHuman(c, r, now, "retries_exhausted", actor, nil)
	}
	return toQueue(c, r, now, kind, actor)
}

// Release gives up a held task after a failure, under the same retry limit as a lost lease.
func (s *Store) Release(ctx context.Context, id string, actor Actor, token, now int64) (Task, error) {
	return tx(ctx, s, func(c *conn) (Task, error) {
		r, err := working(c, id, actor, token, now)
		if err != nil {
			return Task{}, err
		}
		err = s.giveBack(c, r, now, "released", actor.ID)
		return r.doc, err
	})
}

// Cancel ends a task and its unfinished subtasks. Their holders lose the right to write at once.
func (s *Store) Cancel(ctx context.Context, id string, actor Actor, now int64) (Task, error) {
	if !steers(actor) {
		return Task{}, wire.Fail(wire.Refused, "not_allowed_to_cancel")
	}
	return tx(ctx, s, func(c *conn) (Task, error) {
		r, err := getRow(c, id)
		if err != nil || r.doc.Ended() {
			if r == nil {
				return Task{}, err
			}
			return r.doc, err
		}
		if err := forward(c, r, now); err != nil {
			return Task{}, err
		}
		kids, err := column(c, "SELECT id FROM tasks WHERE json_extract(doc, '$.parent') = ?", id)
		if err != nil {
			return Task{}, err
		}
		for _, k := range kids {
			child, err := getRow(c, k)
			if err == nil && !child.doc.Ended() {
				err = finish(c, child, now, Expired, "parent_cancelled", actor.ID, nil)
			}
			if err != nil {
				return Task{}, err
			}
		}
		err = finish(c, r, now, Expired, "cancelled", actor.ID, nil)
		return r.doc, err
	})
}
