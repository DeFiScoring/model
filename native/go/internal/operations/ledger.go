package operations

import (
	"context"
	"database/sql"
	"errors"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"sync"

	_ "github.com/mattn/go-sqlite3" // the driver "sqlite3"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

const (
	global         = "@ledger"
	adoptionHolder = "@adoption"
	ledgerFile     = "operations.sqlite"
	anchorFile     = "operations-anchor.sqlite"
)

var zero = strings.Repeat("0", 64)

// The schema is stored in the file as text, so it stays exactly as the first implementation wrote it.
const ledgerDDL = `
CREATE TABLE events (seq INTEGER PRIMARY KEY, wf TEXT NOT NULL, type TEXT NOT NULL, ref TEXT, at INTEGER NOT NULL, body TEXT NOT NULL, prev TEXT NOT NULL, hash TEXT NOT NULL) STRICT;
CREATE INDEX events_wf ON events (wf, seq);
CREATE UNIQUE INDEX events_ref ON events (ref) WHERE ref IS NOT NULL;
CREATE TRIGGER events_no_update BEFORE UPDATE ON events BEGIN SELECT RAISE(ABORT, 'append_only'); END;
CREATE TRIGGER events_no_delete BEFORE DELETE ON events BEGIN SELECT RAISE(ABORT, 'append_only'); END;`

const anchorDDL = `CREATE TABLE anchor.floor (id INTEGER PRIMARY KEY CHECK (id = 1), seq INTEGER NOT NULL, hash TEXT NOT NULL, generation INTEGER NOT NULL, fence INTEGER NOT NULL) STRICT`

// Ledger is the append-only record of all workflows. Workflow state is only ever worked out from it, so there is no second copy to
// disagree with.
//
// Each event carries the hash of the one before it. The last hash is also kept in a second file, the anchor, that is committed in the
// same transaction and must not share a backup with the ledger. A ledger that is behind its anchor was restored from an old copy: it
// refuses every change until a person adopts it. The anchor also keeps what must never go back: the generation of approvals and the
// last fence.
//
// A Ledger may be used by many goroutines and its files by many processes. It asks the authority inside its transactions, so the
// authority must not call back into it.
type Ledger struct {
	authority Authority
	actor     string

	mu     sync.Mutex
	db     *sql.DB
	conn   *sql.Conn // ATTACH belongs to one connection
	stmts  map[string]*sql.Stmt
	read   link
	views  map[string]*seen
	opened []string // tickets of approvals that this transaction used
	owed   []owed
}

type link struct {
	seq  int64
	hash string
}

type seen struct {
	v    *View
	hash string
}

// owed is an answer that the authority has not received yet.
type owed struct {
	ticket   string
	recorded bool
}

// LedgerOptions says where a ledger lives and whom it asks.
type LedgerOptions struct {
	// Dir and AnchorDir must be separate and must not be backed up together.
	Dir, AnchorDir string
	// Authority confirms every approval. Without one, nothing can be approved.
	Authority Authority
	// Actor is who asks the authority.
	Actor string
}

// OpenLedger opens or creates a ledger.
func OpenLedger(ctx context.Context, o LedgerOptions) (*Ledger, error) {
	dir, err1 := filepath.Abs(o.Dir)
	anchorDir, err2 := filepath.Abs(o.AnchorDir)
	if o.Dir == "" || o.AnchorDir == "" || err1 != nil || err2 != nil || dir == anchorDir {
		return nil, wire.Fail(wire.Usage, "anchor_not_separate")
	}
	file, anchor := filepath.Join(dir, ledgerFile), filepath.Join(anchorDir, anchorFile)
	// An empty file is what a crash during the very first start leaves behind.
	has := func(f string) bool { s, err := os.Stat(f); return err == nil && s.Size() > 0 }
	if has(file) != has(anchor) {
		if _, err := os.Stat(file + "-journal"); err != nil {
			if has(anchor) {
				return nil, wire.Fail(wire.Drift, "ledger_missing")
			}
			return nil, wire.Fail(wire.Unavailable, "anchor_missing")
		}
	}
	unreadable := wire.Fail(wire.Unavailable, "ledger_unreadable")
	for _, d := range []string{dir, anchorDir} {
		if os.MkdirAll(d, 0o700) != nil || os.Chmod(d, 0o700) != nil {
			return nil, unreadable
		}
	}
	db, err := sql.Open("sqlite3", (&url.URL{Scheme: "file", Path: file, OmitHost: true}).String())
	if err != nil {
		return nil, unreadable
	}
	l := &Ledger{authority: o.Authority, actor: o.Actor, db: db, stmts: map[string]*sql.Stmt{}, read: link{0, zero}, views: map[string]*seen{}}
	if l.conn, err = db.Conn(ctx); err == nil {
		err = l.prepare(ctx, anchor)
	}
	if err != nil {
		_ = l.Close()
		return nil, unreadable
	}
	return l, nil
}

func (l *Ledger) prepare(ctx context.Context, anchor string) error {
	do := func(q string, args ...any) error { _, err := l.conn.ExecContext(ctx, q, args...); return err }
	// Rollback-journal mode: SQLite commits two attached files together only in this mode.
	if err := do("PRAGMA busy_timeout = 10000; PRAGMA journal_mode = DELETE; PRAGMA synchronous = FULL; PRAGMA trusted_schema = OFF;"); err != nil {
		return err
	}
	if err := do("ATTACH DATABASE ? AS anchor", anchor); err != nil {
		return err
	}
	if err := do("PRAGMA anchor.journal_mode = DELETE; PRAGMA anchor.synchronous = FULL;"); err != nil {
		return err
	}
	ready := func() (bool, error) {
		var n int
		err := l.conn.QueryRowContext(ctx, "SELECT count(*) FROM sqlite_schema WHERE name = 'events'").Scan(&n)
		return n > 0, err
	}
	if ok, err := ready(); err != nil {
		return err
	} else if !ok {
		if err := do("BEGIN IMMEDIATE"); err != nil {
			return err
		}
		err := func() error {
			// Another process can have made the tables meanwhile.
			if ok, err := ready(); ok || err != nil {
				return err
			}
			if err := do(ledgerDDL); err != nil {
				return err
			}
			if err := do(anchorDDL); err != nil {
				return err
			}
			return do("INSERT INTO anchor.floor VALUES (1, 0, ?, 1, 0)", zero)
		}()
		if err == nil {
			err = do("COMMIT")
		}
		if err != nil {
			_, _ = l.conn.ExecContext(context.WithoutCancel(ctx), "ROLLBACK")
			return err
		}
	}
	_, err := l.floor(ctx)
	return err
}

// Close ends the use of the files. What the authority was not told stays open there until Recover.
func (l *Ledger) Close() error {
	l.mu.Lock()
	defer l.mu.Unlock()
	for _, s := range l.stmts {
		_ = s.Close()
	}
	l.stmts = map[string]*sql.Stmt{}
	if l.conn != nil {
		_ = l.conn.Close()
	}
	return l.db.Close()
}

// stmt prepares a statement once. It belongs to the one connection.
func (l *Ledger) stmt(ctx context.Context, q string) (*sql.Stmt, error) {
	if s := l.stmts[q]; s != nil {
		return s, nil
	}
	s, err := l.conn.PrepareContext(ctx, q)
	if err != nil {
		return nil, storeError(ctx, err)
	}
	l.stmts[q] = s
	return s, nil
}

func (l *Ledger) exec(ctx context.Context, q string, args ...any) error {
	s, err := l.stmt(ctx, q)
	if err != nil {
		return err
	}
	_, err = s.ExecContext(ctx, args...)
	return storeError(ctx, err)
}

// one reads a single row. It is false when there is none.
func (l *Ledger) one(ctx context.Context, q string, args []any, into ...any) (bool, error) {
	s, err := l.stmt(ctx, q)
	if err != nil {
		return false, err
	}
	if err = s.QueryRowContext(ctx, args...).Scan(into...); errors.Is(err, sql.ErrNoRows) {
		return false, nil
	}
	return err == nil, storeError(ctx, err)
}

// storeError gives a failure of the database a stable code. Its text can hold content and is dropped.
func storeError(ctx context.Context, err error) error {
	switch {
	case err == nil:
		return nil
	case ctx.Err() != nil:
		return ctx.Err()
	case strings.Contains(err.Error(), "UNIQUE"):
		return wire.Fail(wire.Refused, "already_recorded")
	case strings.Contains(err.Error(), "locked"):
		return wire.Fail(wire.Unavailable, "ledger_busy")
	}
	return wire.Fail(wire.Unavailable, "ledger_failed")
}

type floor struct {
	link
	generation, fence int64
}

func (l *Ledger) floor(ctx context.Context) (f floor, err error) {
	ok, err := l.one(ctx, "SELECT seq, hash, generation, fence FROM anchor.floor", nil, &f.seq, &f.hash, &f.generation, &f.fence)
	if err == nil && !ok {
		err = wire.Fail(wire.Drift, "ledger_damaged")
	}
	return f, err
}

func (l *Ledger) last(ctx context.Context) (link, error) {
	at := link{0, zero}
	_, err := l.one(ctx, "SELECT seq, hash FROM events ORDER BY seq DESC LIMIT 1", nil, &at.seq, &at.hash)
	return at, err
}

func (l *Ledger) hashAt(ctx context.Context, seq int64) (h string, err error) {
	_, err = l.one(ctx, "SELECT hash FROM events WHERE seq = ?", []any{seq}, &h)
	return h, err
}

// nextFence gives the next fence for all workflows together. It survives a restored ledger, so no old worker ever holds a current one.
func (l *Ledger) nextFence(ctx context.Context) (int64, error) {
	if err := l.exec(ctx, "UPDATE anchor.floor SET fence = fence + 1"); err != nil {
		return 0, err
	}
	f, err := l.floor(ctx)
	return f.fence, err
}

func (l *Ledger) restored(ctx context.Context) (bool, error) {
	f, err := l.floor(ctx)
	if err != nil {
		return false, err
	}
	at, err := l.last(ctx)
	return f.link != at, err
}

// Restored is true when this file is not the one that the anchor saw last.
func (l *Ledger) Restored(ctx context.Context) (bool, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.restored(ctx)
}

type row struct {
	Seq  int64   `json:"seq"`
	WF   string  `json:"wf"`
	Type string  `json:"type"`
	Ref  *string `json:"ref"`
	At   int64   `json:"at"`
	Body string  `json:"body"`
	Prev string  `json:"prev"`
	hash string
}

func (r *row) digest() (string, error) { return wire.Digest(r) }

// rows calls f for each event of a query over whole rows. The callback must not use the database.
func (l *Ledger) rows(ctx context.Context, q string, args []any, f func(*row) error) error {
	s, err := l.stmt(ctx, q)
	if err != nil {
		return err
	}
	rows, err := s.QueryContext(ctx, args...)
	if err != nil {
		return storeError(ctx, err)
	}
	defer func() { _ = rows.Close() }()
	for rows.Next() {
		var r row
		if err := rows.Scan(&r.Seq, &r.WF, &r.Type, &r.Ref, &r.At, &r.Body, &r.Prev, &r.hash); err != nil {
			return storeError(ctx, err)
		}
		if err := f(&r); err != nil {
			return err
		}
	}
	return storeError(ctx, rows.Err())
}

const columns = "SELECT seq, wf, type, ref, at, body, prev, hash FROM events "

// chain checks every event after `from` against its own hash and the one before it. It returns the last good one, and the place of the first bad one or 0.
func (l *Ledger) chain(ctx context.Context, from link) (at link, broken int64, err error) {
	stop := errors.New("broken")
	at = from
	err = l.rows(ctx, columns+"WHERE seq > ? ORDER BY seq", []any{from.seq}, func(r *row) error {
		if h, err := r.digest(); err != nil || r.Seq != at.seq+1 || r.Prev != at.hash || h != r.hash {
			broken = r.Seq
			return stop
		}
		at = link{r.Seq, r.hash}
		return nil
	})
	if errors.Is(err, stop) {
		err = nil
	}
	return at, broken, err
}

// intact checks every event that this process has not checked yet. The anchor holds only the last hash, so it does not show a
// changed row. A row that was checked earlier is read again only by a new process.
func (l *Ledger) intact(ctx context.Context) error {
	from := l.read
	if from.seq > 0 {
		h, err := l.hashAt(ctx, from.seq)
		if err != nil {
			return err
		}
		if h != from.hash {
			from = link{0, zero}
		}
	}
	at, broken, err := l.chain(ctx, from)
	if err != nil {
		return err
	}
	if broken != 0 {
		return wire.Fail(wire.Drift, "ledger_damaged")
	}
	l.read = at
	return nil
}

// tx runs f in one transaction over both files. The lock is taken before anything is read, so two processes never decide on the same state.
func (l *Ledger) tx(ctx context.Context, allowRestored bool, f func() error) error {
	l.mu.Lock()
	defer l.mu.Unlock()
	if err := l.exec(ctx, "BEGIN IMMEDIATE"); err != nil {
		if ctx.Err() != nil {
			return ctx.Err()
		}
		return wire.Fail(wire.Unavailable, "ledger_busy")
	}
	// Past this point the transaction must end, whatever happens to the caller.
	always := context.WithoutCancel(ctx)
	err := func() error {
		if !allowRestored {
			old, err := l.restored(ctx)
			if err != nil {
				return err
			}
			if old {
				return wire.Fail(wire.Drift, "history_was_restored")
			}
			if err := l.intact(ctx); err != nil {
				return err
			}
		}
		if err := f(); err != nil {
			return err
		}
		return ctx.Err()
	}()
	if err == nil {
		err = l.exec(always, "COMMIT")
	}
	if err != nil {
		_ = l.exec(always, "ROLLBACK")
		l.views = map[string]*seen{}
	}
	l.settle(always, err == nil)
	if c := wire.CodeOf(err); c == "ledger_failed" || c == "ledger_busy" {
		return wire.Fail(wire.Unavailable, "ledger_write_failed")
	}
	return err
}

// settle tells the authority whether the step behind each used approval is recorded. An answer that it does not take is kept and sent again.
func (l *Ledger) settle(ctx context.Context, recorded bool) {
	for _, t := range l.opened {
		l.owed = append(l.owed, owed{t, recorded})
	}
	l.opened = nil
	var left []owed
	for _, o := range l.owed {
		if l.authority.Finish(ctx, o.ticket, o.recorded) != nil {
			left = append(left, o)
		}
	}
	l.owed = left
}

// OpenApproval is a used approval of which the authority does not know whether its step was recorded.
type OpenApproval struct {
	Ticket   string
	Decision string // ID of the decision
}

// Recover settles approvals after a crash between the two records: this ledger knows what happened. It repeats nothing. It holds the write
// lock while it answers. Every approval is used under that lock, so no other process can still be about to record one of them. The
// service lists open approvals only on its command line, so the caller must bring them.
func (l *Ledger) Recover(ctx context.Context, open []OpenApproval) error {
	if l.authority == nil {
		return bridge.ErrNoAuthority
	}
	return l.tx(ctx, false, func() error {
		for _, o := range open {
			var n int
			done, err := l.one(ctx, "SELECT 1 FROM events WHERE ref = ?", []any{"approval:" + o.Decision}, &n)
			if err != nil {
				return err
			}
			if err := l.authority.Finish(ctx, o.Ticket, done); err != nil {
				return err
			}
		}
		return nil
	})
}

// Owed counts the answers that the authority has not taken yet. They are sent again after the next change.
func (l *Ledger) Owed() int {
	l.mu.Lock()
	defer l.mu.Unlock()
	return len(l.owed)
}

func (l *Ledger) append(ctx context.Context, wf, kind string, at int64, body any, ref string, moveAnchor bool) (int64, error) {
	if at < -maxTime || at > maxTime {
		return 0, wire.Fail(wire.Usage, "invalid_time")
	}
	b, err := wire.Canonical(body)
	if err != nil {
		return 0, wire.Fail(wire.Usage, "invalid_event")
	}
	last, err := l.last(ctx)
	if err != nil {
		return 0, err
	}
	r := row{Seq: last.seq + 1, WF: wf, Type: kind, Ref: optional(ref), At: at, Body: string(b), Prev: last.hash}
	hash, err := r.digest()
	if err != nil {
		return 0, wire.Fail(wire.Usage, "invalid_event")
	}
	if err := l.exec(ctx, "INSERT INTO events VALUES (?, ?, ?, ?, ?, ?, ?, ?)", r.Seq, r.WF, r.Type, r.Ref, r.At, r.Body, r.Prev, hash); err != nil {
		return 0, err
	}
	if moveAnchor {
		if err := l.exec(ctx, "UPDATE anchor.floor SET seq = ?, hash = ?", r.Seq, hash); err != nil {
			return 0, err
		}
	}
	return r.Seq, nil
}

const maxTime = 1<<53 - 1

func (l *Ledger) events(ctx context.Context, wf string, after int64) ([]*Event, error) {
	var out []*Event
	err := l.rows(ctx, columns+"WHERE wf = ? AND seq > ? ORDER BY seq", []any{wf, after}, func(r *row) error {
		e := &Event{Seq: r.Seq, Workflow: r.WF, Type: r.Type, Ref: value(r.Ref), At: r.At}
		out = append(out, e)
		return e.read(r.Body)
	})
	return out, err
}

// Events returns what is recorded about one workflow, in order.
func (l *Ledger) Events(ctx context.Context, wf string) ([]*Event, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.events(ctx, wf, 0)
}

func (l *Ledger) workflows(ctx context.Context) ([]string, error) {
	out := []string{}
	err := l.rows(ctx, columns+"WHERE type = 'created' ORDER BY wf", nil, func(r *row) error { out = append(out, r.WF); return nil })
	return out, err
}

// Workflows lists the IDs of all workflows.
func (l *Ledger) Workflows(ctx context.Context) ([]string, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.workflows(ctx)
}

// Recorded tells whether something with a unique reference is in the ledger, for example a used approval.
func (l *Ledger) Recorded(ctx context.Context, ref string) (bool, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	var n int
	return l.one(ctx, "SELECT 1 FROM events WHERE ref = ?", []any{ref}, &n)
}

// view returns the cached view, which only this file may touch.
func (l *Ledger) view(ctx context.Context, wf string) (*View, error) {
	c := l.views[wf]
	if c != nil {
		// The file can be replaced under an open handle. A cached view is worth something only while its last event is still there.
		h, err := l.hashAt(ctx, c.v.Seq)
		if err != nil {
			return nil, err
		}
		if h != c.hash {
			c = nil
		}
	}
	if c == nil {
		c = &seen{v: &View{ID: wf}}
	}
	delete(l.views, wf)
	events, err := l.events(ctx, wf, c.v.Seq)
	if err != nil {
		return nil, err
	}
	for _, e := range events {
		c.v.apply(e)
	}
	if c.v.State == "" {
		return nil, wire.Fail(wire.Usage, "unknown_workflow")
	}
	if c.hash, err = l.hashAt(ctx, c.v.Seq); err != nil {
		return nil, err
	}
	l.views[wf] = c
	return c.v, nil
}

// View is a copy of the state of a workflow. Changing it changes nothing.
func (l *Ledger) View(ctx context.Context, wf string) (*View, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	old, err := l.restored(ctx)
	if err == nil && !old {
		err = l.intact(ctx)
	}
	if err != nil {
		return nil, err
	}
	v, err := l.view(ctx, wf)
	if err != nil {
		return nil, err
	}
	return clone(v), nil
}

// Status of the whole ledger. Halted: nobody may start an effect. Generation: approvals given before the last adoption are void.
type Status struct {
	Halted     bool
	Generation int64
}

func (l *Ledger) status(ctx context.Context) (Status, error) {
	f, err := l.floor(ctx)
	if err != nil {
		return Status{Halted: true}, err
	}
	var kind string
	_, err = l.one(ctx, "SELECT type FROM events WHERE wf = ? AND type IN ('halted', 'adopted', 'resumed') ORDER BY seq DESC LIMIT 1", []any{global}, &kind)
	return Status{kind == "halted" || kind == "adopted" || err != nil, f.generation}, err
}

// Status tells whether all work is stopped.
func (l *Ledger) Status(ctx context.Context) (Status, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.status(ctx)
}

func (l *Ledger) running(ctx context.Context) error {
	s, err := l.status(ctx)
	if err == nil && s.Halted {
		err = wire.Fail(wire.Refused, "emergency_stop")
	}
	return err
}

func held(v *View, fence, now int64) error {
	if v.Lease == nil || v.Lease.Fence != fence {
		return wire.Fail(wire.Drift, "lease_lost")
	}
	if now >= v.Lease.ExpiresAt {
		return wire.Fail(wire.Drift, "lease_expired")
	}
	return nil
}

var workflowID = regexp.MustCompile(`^wf\.[a-z0-9-]{1,80}$`)

// Create records a new workflow.
func (l *Ledger) Create(ctx context.Context, wf string, p Proposal, now int64) error {
	if !workflowID.MatchString(wf) {
		return wire.Fail(wire.Usage, "invalid_workflow_id")
	}
	if len(wire.Problems("task", p.Task)) > 0 {
		return wire.Fail(wire.Usage, "invalid_task")
	}
	return l.tx(ctx, false, func() error {
		if err := l.running(ctx); err != nil {
			return err
		}
		_, err := l.append(ctx, wf, "created", now, p, "workflow:"+wf, true)
		return err
	})
}

// Acquire makes a worker the only one that may move a workflow. The fence only rises, so a worker that was replaced can write nothing more.
func (l *Ledger) Acquire(ctx context.Context, wf, holder string, ttl, now int64) (fence int64, err error) {
	err = l.tx(ctx, false, func() error {
		v, err := l.view(ctx, wf)
		if err != nil {
			return err
		}
		if v.Lease != nil && v.Lease.Holder != holder && now < v.Lease.ExpiresAt {
			return wire.Fail(wire.Refused, "workflow_is_leased")
		}
		if fence, err = l.nextFence(ctx); err != nil {
			return err
		}
		_, err = l.append(ctx, wf, "lease", now, Lease{holder, fence, now + ttl}, "", true)
		return err
	})
	if err != nil {
		return 0, err
	}
	return fence, nil
}

// Signed is a decision by a person and what it is for: release, resume, rollback, close, adopt or resume_all.
type Signed struct {
	Envelope any
	Action   string
}

// Said is what reviewers said on the pull request. The ledger judges it itself, so no caller can claim an approved review.
type Said struct {
	Envelopes []any
	// Threads carry no signature, so the caller is believed on them. Nil means that nobody looked, and then nothing is approved.
	Threads []Thread
}

var approvalFor = map[string]string{"complete": "release", "escalate": "release", "resume": "resume", "close": "close"}

// Transition tries to move a workflow and returns its new state. A denial changes nothing and has its reason as code.
func (l *Ledger) Transition(ctx context.Context, wf string, fence int64, event string, given Facts, now int64, signed *Signed, said Said) (to string, err error) {
	err = l.tx(ctx, false, func() error {
		v, err := l.view(ctx, wf)
		if err != nil {
			return err
		}
		if err := held(v, fence, now); err != nil {
			return err
		}
		if err := l.running(ctx); err != nil && event != "escalate" {
			return err
		}
		if given.Approval != nil {
			return wire.Fail(wire.Refused, "approval_claimed")
		}
		if signed != nil && approvalFor[event] != signed.Action {
			return wire.Fail(wire.Refused, "approval_for_something_else")
		}
		facts, ref := given, ""
		if signed != nil {
			a, r, err := l.signed(ctx, *signed, v)
			if err != nil {
				return err
			}
			facts.Approval, ref = &a, r
		} else if event == "roll_back" && v.RollingBack != nil {
			facts.Approval = &v.RollingBack.Approval
		}
		next, denied := Check(v, event, &facts)
		if denied != "" {
			return wire.Fail(wire.Refused, denied, event)
		}
		if given.Receipt != nil {
			if done, ok := wire.UTCMillis(given.Receipt.FinishedAt); !ok || done > now {
				return wire.Fail(wire.Refused, "receipt_from_the_future")
			}
		}
		if given.Verdict != nil && given.Verdict.Status == "approved" {
			if err := l.ownVerdict(ctx, v, given.Verdict, said, now); err != nil {
				return err
			}
		}
		if event == "complete" {
			if v.AskedAt == nil || now-*v.AskedAt >= WaitDecision {
				return wire.Fail(wire.Refused, "no_human_decision")
			}
			if !releaseEvidenceMatches(v, given.CI, given.Verdict) {
				return wire.Fail(wire.Refused, "release_evidence_changed")
			}
		}
		to = next
		_, err = l.append(ctx, wf, "transition", now, Step{event, v.State, next, facts}, ref, true)
		return err
	})
	if err != nil {
		return "", err
	}
	return to, nil
}

func (l *Ledger) ownVerdict(ctx context.Context, v *View, given *Verdict, said Said, now int64) error {
	if l.authority == nil {
		return wire.Fail(wire.Refused, "no_authority")
	}
	if said.Threads == nil {
		said.Threads = []Thread{{ID: "not_given"}}
	}
	f, err := l.floor(ctx)
	if err != nil {
		return err
	}
	own, err := Judge(ctx, Hearing{v, said.Envelopes, said.Threads, l.authority, l.actor, f.generation, now})
	if err != nil {
		return err
	}
	if own.Status != "approved" || !sameJSON(own.Accepted, given.Accepted) {
		return wire.Fail(wire.Refused, "review_claimed")
	}
	return nil
}

// Announcement is an effect that is about to be sent.
type Announcement struct {
	Key   string
	Kind  Kind
	Args  Args
	Grant string
}

// Intend announces an effect before it is sent. It returns the number of the attempt.
func (l *Ledger) Intend(ctx context.Context, wf string, fence int64, a Announcement, now int64) (attempt int, err error) {
	err = l.tx(ctx, false, func() error {
		v, err := l.view(ctx, wf)
		if err != nil {
			return err
		}
		if err := l.running(ctx); err != nil {
			return err
		}
		if err := held(v, fence, now); err != nil {
			return err
		}
		spec, ok := specs[a.Kind]
		undo := spec.Reverses != ""
		o := v.Ops.Get(a.Key)
		switch {
		case !ok:
			return wire.Fail(wire.Refused, "operation_disabled")
		case ModeOf(v.State) == Terminal:
			return wire.Fail(wire.Refused, "workflow_is_finished")
		case v.State == "escalated" && (v.RollingBack == nil || !undo):
			return wire.Fail(wire.Refused, "workflow_is_escalated")
		case o != nil && o.State != "rejected" && o.State != "absent":
			return wire.Fail(wire.Refused, "operation_"+o.State)
		// An undo is tried a few times per request of a person. A limit here would make a failed rollback final.
		case !undo && o != nil && o.Tries >= MaxAttempts:
			return wire.Fail(wire.Refused, "attempts_exhausted")
		case !undo && len(v.Ops) >= MaxOperations:
			return wire.Fail(wire.Refused, "operation_budget_exhausted")
		}
		attempt = 1
		if o != nil {
			attempt = o.Attempts + 1
		}
		_, err = l.append(ctx, wf, "intent", now, Intent{a.Key, a.Kind, a.Args, a.Grant, attempt}, "intent:"+a.Key+":"+strconv.Itoa(attempt), true)
		return err
	})
	if err != nil {
		return 0, err
	}
	return attempt, nil
}

func (l *Ledger) holds(ctx context.Context, wf string, fence, now int64) (bool, error) {
	v, err := l.view(ctx, wf)
	return err == nil && held(v, fence, now) == nil, err
}

// Holds tells whether this worker is still the one.
func (l *Ledger) Holds(ctx context.Context, wf string, fence, now int64) (bool, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.holds(ctx, wf, fence, now)
}

// Refusal is asked right before sending: may this worker still send this attempt? It is "" or the reason why not.
func (l *Ledger) Refusal(ctx context.Context, wf string, fence int64, key string, attempt int, now int64) (string, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	if old, err := l.restored(ctx); err != nil {
		return "", err
	} else if old {
		return "history_was_restored", nil
	}
	if err := l.intact(ctx); err != nil {
		return "", err
	}
	if s, err := l.status(ctx); err != nil {
		return "", err
	} else if s.Halted {
		return "emergency_stop", nil
	}
	if ok, err := l.holds(ctx, wf, fence, now); err != nil {
		return "", err
	} else if !ok {
		return "lease_lost", nil
	}
	v, err := l.view(ctx, wf)
	if err != nil {
		return "", err
	}
	if o := v.Ops.Get(key); o == nil || o.State != "pending" || o.Attempts != attempt {
		return "attempt_replaced", nil
	}
	return "", nil
}

// Settlement is what happened to an announced effect.
// State confirmed: it happened. rejected: it certainly did not. absent: it is not there and may be sent again. unknown: a person must look.
type Settlement struct {
	State     string
	Result    *Result
	Code      string
	Via       string
	Ambiguous bool
	// Attempt keeps the late reply of an old worker from closing a newer attempt. Zero means any.
	Attempt int
}

// Settle records what happened to an announced effect. It needs no lease and works during a stop, because hiding an effect is worse. An
// effect that turns up after all corrects "absent" and an unclear "rejected".
func (l *Ledger) Settle(ctx context.Context, wf, key string, s Settlement, now int64) error {
	if !slices.Contains([]string{"confirmed", "rejected", "absent", "unknown"}, s.State) || (s.State == "confirmed") != (s.Result != nil) {
		return wire.Fail(wire.Usage, "invalid_outcome")
	}
	return l.tx(ctx, false, func() error {
		v, err := l.view(ctx, wf)
		if err != nil {
			return err
		}
		o := v.Ops.Get(key)
		if o == nil {
			return wire.Fail(wire.Usage, "outcome_without_intent")
		}
		if s.Attempt != 0 && s.Attempt != o.Attempts && s.State != "confirmed" {
			return nil
		}
		surfaced := s.State == "confirmed" && (o.State == "absent" || o.State == "rejected" && o.Ambiguous)
		if !o.unclear() && !surfaced {
			if o.State == s.State {
				return nil
			}
			return wire.Fail(wire.Refused, "outcome_already_recorded")
		}
		_, err = l.append(ctx, wf, "outcome", now, Outcome{key, s.State, s.Result, optional(s.Code), s.Via, s.Ambiguous}, "", true)
		return err
	})
}

// Looked closes a last look: whatever was unclear and is not there will not come any more. Too early is refused.
func (l *Ledger) Looked(ctx context.Context, wf string, now int64) error {
	return l.tx(ctx, false, func() error {
		v, err := l.view(ctx, wf)
		if err != nil {
			return err
		}
		var keys []string
		for _, o := range v.Ops {
			if o.Ambiguous && !o.Certain {
				if o.unclear() || now-o.AnnouncedAt < SettledMS {
					return wire.Fail(wire.Refused, "outcome_not_settled")
				}
				keys = append(keys, o.Key)
			}
		}
		if len(keys) == 0 {
			return nil
		}
		_, err = l.append(ctx, wf, "looked", now, Looked{keys}, "", true)
		return err
	})
}

// Observe records an inbound delivery once. It is false for a repeat. The same ID with other content is refused.
func (l *Ledger) Observe(ctx context.Context, wf string, d Delivery, now int64) (fresh bool, err error) {
	err = l.tx(ctx, false, func() error {
		ref := "delivery:" + d.Delivery
		var body string
		old, err := l.one(ctx, "SELECT body FROM events WHERE ref = ?", []any{ref}, &body)
		if err != nil {
			return err
		}
		if old {
			var was Delivery
			if wire.Decode([]byte(body), &was) != nil || was.PayloadDigest != d.PayloadDigest {
				return wire.Fail(wire.Refused, "delivery_id_reused")
			}
			return nil
		}
		if _, err := l.view(ctx, wf); err != nil {
			return err
		}
		fresh = true
		_, err = l.append(ctx, wf, "observed", now, d, ref, true)
		return err
	})
	return fresh && err == nil, err
}

// signed asks the authority about an approval. The ledger works out itself what must have been signed, so no caller can claim an approval
// or choose its subject. Each one is used once: its ID is unique in the ledger.
func (l *Ledger) signed(ctx context.Context, s Signed, v *View) (Approval, string, error) {
	none := func(code string) (Approval, string, error) { return Approval{}, "", wire.Fail(wire.Refused, code) }
	if l.authority == nil {
		return none("no_authority")
	}
	f, err := l.floor(ctx)
	if err != nil {
		return Approval{}, "", err
	}
	q := Question{Kind: "human-approval", SubjectKind: "task", Actor: l.actor, Epoch: f.generation, Envelope: s.Envelope}
	at := About{}
	if v != nil {
		at = about(v)
		at.Question = &v.Escalations
	}
	at.Action = s.Action
	switch s.Action {
	case "release":
		q.SubjectKind, q.Subject, q.Exclude, at.ExcludePerson = "release", v.ReleaseDigest, v.Author.ID, v.AuthorPerson
	case "adopt":
		q.Subject, err = l.adoptionSubject(ctx)
	case "resume_all":
		q.Subject, err = l.stopSubject(ctx)
	default:
		q.Subject = ResolutionSubject(v, s.Action)
	}
	if err != nil {
		return Approval{}, "", err
	}
	q.About = at
	d, ok := readSigned(s.Envelope)
	if !ok {
		return none("approval_malformed")
	}
	code, ticket, err := ask(ctx, l.authority, q, d)
	if ticket != "" {
		l.opened = append(l.opened, ticket)
	}
	if err != nil {
		return Approval{}, "", err
	}
	if code != "" {
		return none("approval_" + code)
	}
	// An answer from before the question, for example one that was signed before a "no" and a restart, answers another one.
	if s.Action == "release" && v.AskedAt != nil && d.from < *v.AskedAt {
		return none("approval_before_the_question")
	}
	whole, err := wire.Digest(s.Envelope)
	if err != nil {
		return none("approval_malformed")
	}
	return Approval{Verified: true, By: d.by.ID, ByKind: d.by.Kind, Outcome: d.outcome, Digest: whole, Simulated: true}, "approval:" + d.id, nil
}

func (l *Ledger) allowed(ctx context.Context, s Signed, v *View) (Approval, string, error) {
	a, ref, err := l.signed(ctx, s, v)
	if err == nil && a.Outcome != "allow" {
		err = wire.Fail(wire.Refused, "person_allowed_it")
	}
	return a, ref, err
}

// StartRollback records that a person wants a stopped workflow undone. Only then can an undo be announced.
func (l *Ledger) StartRollback(ctx context.Context, wf string, fence int64, envelope any, now int64) error {
	return l.tx(ctx, false, func() error {
		v, err := l.view(ctx, wf)
		if err != nil {
			return err
		}
		if err := l.running(ctx); err != nil {
			return err
		}
		if err := held(v, fence, now); err != nil {
			return err
		}
		if v.State != "escalated" {
			return wire.Fail(wire.Refused, "transition_not_allowed")
		}
		if v.RollingBack != nil {
			return wire.Fail(wire.Refused, "rollback_in_progress")
		}
		a, ref, err := l.allowed(ctx, Signed{envelope, "rollback"}, v)
		if err != nil {
			return err
		}
		_, err = l.append(ctx, wf, "rollback", now, Rollback{a}, ref, true)
		return err
	})
}

// Halt stops all work at once. It needs no approval, and repeating it is harmless. On a restored copy the anchor stays, so the copy still
// needs adoption.
func (l *Ledger) Halt(ctx context.Context, by, reason string, now int64) error {
	return l.tx(ctx, true, func() error {
		s, err := l.status(ctx)
		if err != nil || s.Halted {
			return err
		}
		old, err := l.restored(ctx)
		if err != nil {
			return err
		}
		_, err = l.append(ctx, global, "halted", now, halted{by, reason}, "", !old)
		return err
	})
}

// ResumeAll ends a stop with the approval of a person.
func (l *Ledger) ResumeAll(ctx context.Context, envelope any, now int64) error {
	return l.tx(ctx, false, func() error {
		s, err := l.status(ctx)
		if err != nil {
			return err
		}
		if !s.Halted {
			return wire.Fail(wire.Refused, "not_stopped")
		}
		a, ref, err := l.allowed(ctx, Signed{envelope, "resume_all"}, nil)
		if err != nil {
			return err
		}
		_, err = l.append(ctx, global, "resumed", now, Rollback{a}, ref, true)
		return err
	})
}

// Adopt accepts a restored copy. Its later history is lost, so every unfinished workflow goes to a person, every announced effect becomes
// unknown, approvals of the old generation are void and the ledger stays stopped until a person resumes it. It returns those workflows.
func (l *Ledger) Adopt(ctx context.Context, envelope any, now int64) (open []string, err error) {
	err = l.tx(ctx, true, func() error {
		old, err := l.restored(ctx)
		if err != nil {
			return err
		}
		if !old {
			return wire.Fail(wire.Refused, "history_is_current")
		}
		last, broken, err := l.chain(ctx, link{0, zero})
		if err != nil {
			return err
		}
		if broken != 0 {
			return wire.Fail(wire.Refused, "ledger_damaged")
		}
		a, ref, err := l.allowed(ctx, Signed{envelope, "adopt"}, nil)
		if err != nil {
			return err
		}
		f, err := l.floor(ctx)
		if err != nil {
			return err
		}
		if _, err := l.append(ctx, global, "adopted", now, adopted{a, last.seq, f.seq, f.hash, f.generation + 1}, ref, true); err != nil {
			return err
		}
		if err := l.exec(ctx, "UPDATE anchor.floor SET generation = generation + 1"); err != nil {
			return err
		}
		flows, err := l.workflows(ctx)
		if err != nil {
			return err
		}
		open = []string{}
		for _, wf := range flows {
			v, err := l.view(ctx, wf)
			if err != nil {
				return err
			}
			if ModeOf(v.State) == Terminal {
				continue
			}
			open = append(open, wf)
			if err := l.adoptOne(ctx, v, now); err != nil {
				return err
			}
		}
		return nil
	})
	if err != nil {
		return nil, err
	}
	return open, nil
}

func (l *Ledger) adoptOne(ctx context.Context, v *View, now int64) error {
	lost := "history_was_restored"
	for _, o := range v.Ops {
		if o.State == "pending" {
			if _, err := l.append(ctx, v.ID, "outcome", now, Outcome{o.Key, "unknown", nil, &lost, "adoption", true}, "", true); err != nil {
				return err
			}
		}
	}
	// Whoever held the lease acted on history that no longer exists.
	fence, err := l.nextFence(ctx)
	if err != nil {
		return err
	}
	if _, err := l.append(ctx, v.ID, "lease", now, Lease{adoptionHolder, fence, now}, "", true); err != nil {
		return err
	}
	if v.State == "escalated" {
		return nil
	}
	_, err = l.append(ctx, v.ID, "transition", now, Step{"escalate", v.State, "escalated", Facts{Reason: lost}}, "", true)
	return err
}

// Health is the result of a complete check of the ledger.
type Health struct {
	OK       bool   `json:"ok"`
	Events   int64  `json:"events"`
	Head     string `json:"head"`
	BrokenAt *int64 `json:"broken_at"`
	Restored bool   `json:"restored"`
	Floor    string `json:"floor"`
}

func (l *Ledger) verify(ctx context.Context) (h Health, err error) {
	_, broken, err := l.chain(ctx, link{0, zero})
	if err != nil {
		return h, err
	}
	if broken != 0 {
		h.BrokenAt = &broken
	}
	last, err := l.last(ctx)
	if err != nil {
		return h, err
	}
	f, err := l.floor(ctx)
	h.Events, h.Head, h.Floor, h.Restored = last.seq, last.hash, f.hash, f.link != last
	h.OK = err == nil && broken == 0 && !h.Restored
	return h, err
}

// Verify checks every event from the first one on.
func (l *Ledger) Verify(ctx context.Context) (Health, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.verify(ctx)
}

func (l *Ledger) adoptionSubject(ctx context.Context) (string, error) {
	h, err := l.verify(ctx)
	if err != nil {
		return "", err
	}
	return wire.Digest(map[string]any{"schema": "dsi.adoption.v1", "events": h.Events, "head": h.Head, "floor": h.Floor})
}

func (l *Ledger) stopSubject(ctx context.Context) (string, error) {
	h, err := l.verify(ctx)
	if err != nil {
		return "", err
	}
	return wire.Digest(map[string]any{"schema": "dsi.resume-all.v1", "events": h.Events, "head": h.Head})
}

// AdoptionSubject is what a person signs to adopt a restored copy: exactly this state of both files.
func (l *Ledger) AdoptionSubject(ctx context.Context) (string, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.adoptionSubject(ctx)
}

// StopSubject is what a person signs to end a stop: this ledger as it is now. Anything recorded meanwhile needs a new look.
func (l *Ledger) StopSubject(ctx context.Context) (string, error) {
	l.mu.Lock()
	defer l.mu.Unlock()
	return l.stopSubject(ctx)
}

// ResolutionSubject is what a person signs to move a stopped workflow: this action in exactly this state.
func ResolutionSubject(v *View, action string) string {
	live, unclear := []string{}, []string{}
	for _, x := range v.Live {
		live = append(live, x.Target)
	}
	for _, o := range v.Ops {
		if o.unclear() {
			unclear = append(unclear, o.Key)
		}
	}
	slices.SortFunc(live, wire.Compare)
	slices.SortFunc(unclear, wire.Compare)
	s := map[string]any{"schema": "dsi.resolution.v1", "workflow": v.ID, "action": action, "seq": nil, "reason": nil, "live": live, "unclear": unclear}
	if v.EscalatedSeq != 0 {
		s["seq"] = v.EscalatedSeq
	}
	if v.Reason != "" {
		s["reason"] = v.Reason
	}
	return wire.MustDigest(s)
}
