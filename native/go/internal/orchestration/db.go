package orchestration

import (
	"context"
	"database/sql"
	"errors"
	"fmt"
	"math/rand/v2"
	"net/url"
	"strconv"
	"time"

	"github.com/mattn/go-sqlite3"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// lockWait is how long a change waits for another process before it gives up.
const lockWait = 10 * time.Second

// readers bounds the parallel reads of one store.
const readers = 4

// conn is one SQLite connection with its prepared statements. Only one goroutine uses it at a time.
type conn struct {
	c     *sql.Conn
	stmts map[string]*sql.Stmt
}

// always is for work that must not stop halfway. A context ends the wait for a lock, and never a change that has begun.
var always = context.Background()

func (c *conn) stmt(q string) (*sql.Stmt, error) {
	if s := c.stmts[q]; s != nil {
		return s, nil
	}
	s, err := c.c.PrepareContext(always, q)
	if err == nil {
		c.stmts[q] = s
	}
	return s, err
}

func (c *conn) run(q string, args ...any) (sql.Result, error) {
	s, err := c.stmt(q)
	if err != nil {
		return nil, err
	}
	return s.ExecContext(always, args...)
}

func (c *conn) exec(q string, args ...any) error {
	_, err := c.run(q, args...)
	return err
}

// one reads one row and is false when there is none.
func (c *conn) one(q string, args []any, into ...any) (bool, error) {
	s, err := c.stmt(q)
	if err != nil {
		return false, err
	}
	err = s.QueryRowContext(always, args...).Scan(into...)
	if errors.Is(err, sql.ErrNoRows) {
		return false, nil
	}
	return err == nil, err
}

func (c *conn) has(q string, args ...any) (bool, error) {
	var x int64
	return c.one(q, args, &x)
}

func (c *conn) count(q string, args ...any) (int64, error) {
	var n int64
	_, err := c.one(q, args, &n)
	return n, err
}

// all reads every row before it returns, so that the next statement can run on the connection.
func all[T any](c *conn, q string, args []any, scan func(func(...any) error) (T, error)) ([]T, error) {
	s, err := c.stmt(q)
	if err != nil {
		return nil, err
	}
	rows, err := s.QueryContext(always, args...)
	if err != nil {
		return nil, err
	}
	defer func() { _ = rows.Close() }()
	out := []T{}
	for rows.Next() {
		v, err := scan(rows.Scan)
		if err != nil {
			return nil, err
		}
		out = append(out, v)
	}
	return out, rows.Err()
}

func column(c *conn, q string, args ...any) ([]string, error) {
	return all(c, q, args, func(scan func(...any) error) (s string, err error) { return s, scan(&s) })
}

func openDB(file string) *sql.DB {
	// As a URI, so that a character of the path is never read as an option.
	name := (&url.URL{Scheme: "file", Opaque: (&url.URL{Path: file}).EscapedPath()}).String()
	db, err := sql.Open("sqlite3", name+"?_busy_timeout="+strconv.FormatInt(lockWait.Milliseconds(), 10))
	if err != nil {
		panic(err) // only an unknown driver name fails here
	}
	db.SetMaxOpenConns(1 + readers)
	db.SetMaxIdleConns(0)
	return db
}

func dial(ctx context.Context, db *sql.DB, pragmas ...string) (*conn, error) {
	raw, err := db.Conn(ctx)
	if err != nil {
		return nil, err
	}
	c := &conn{raw, map[string]*sql.Stmt{}}
	for _, p := range pragmas {
		if _, err := raw.ExecContext(always, p); err != nil {
			_ = raw.Close()
			return nil, err
		}
	}
	return c, nil
}

// patience is how long SQLite itself waits for a lock. The pragma acts when it is compiled, so a cached statement would do nothing.
func (c *conn) patience(d time.Duration) error {
	_, err := c.c.ExecContext(always, "PRAGMA busy_timeout = "+strconv.FormatInt(d.Milliseconds(), 10))
	return err
}

func (c *conn) close() error {
	for _, s := range c.stmts {
		_ = s.Close()
	}
	return c.c.Close()
}

func isBusy(err error) bool {
	var e sqlite3.Error
	return errors.As(err, &e) && e.Code == sqlite3.ErrBusy
}

var errBusy = wire.Fail(wire.Unavailable, "store_is_busy")

func cancelled() error { return wire.Fail(wire.Unavailable, "cancelled") }

// dbError keeps typed failures and gives a lock that never came its code. The text of any other error stays inside the program.
func dbError(err error) error {
	var typed *wire.Error
	switch {
	case err == nil || errors.As(err, &typed):
		return err
	case isBusy(err):
		return errBusy
	}
	return fmt.Errorf("orchestration: store: %w", err)
}

// recorded is a refusal that also changes the state: tx commits the change first and then returns the refusal.
type recorded struct{ error }

func (r recorded) Unwrap() error { return r.error }

func noted(kind wire.Kind, code string) error { return recorded{wire.Fail(kind, code)} }

// locked runs fn in one transaction that holds the write lock from its start.
// At once: another process that holds the lock is an answer. SQLite itself sleeps up to 100 ms between tries, in no order.
func (s *Store) locked(ctx context.Context, atOnce bool, fn func(*conn) error) error {
	select {
	case s.writing <- struct{}{}: // goroutines that wait on a channel are served in order
	case <-ctx.Done():
		return cancelled()
	}
	defer func() { <-s.writing }()
	if s.w == nil {
		return wire.Fail(wire.Unavailable, "store_is_closed")
	}
	if err := s.begin(ctx, atOnce); err != nil {
		return err
	}
	open := true
	defer func() { // also after a panic in fn
		if open {
			_ = s.w.exec("ROLLBACK")
		}
		_ = s.w.patience(0)
	}()
	err := s.w.patience(lockWait)
	if err == nil {
		err = fn(s.w)
	}
	if err != nil {
		return dbError(err)
	}
	s.at("before_commit")
	if err := s.w.exec("COMMIT"); err != nil {
		return dbError(err)
	}
	open = false
	s.at("after_commit")
	return nil
}

func (s *Store) begin(ctx context.Context, atOnce bool) error {
	end := time.Now().Add(lockWait)
	for {
		if ctx.Err() != nil {
			return cancelled()
		}
		err := s.w.exec("BEGIN IMMEDIATE")
		if err == nil || !isBusy(err) {
			return dbError(err)
		}
		if atOnce || time.Now().After(end) {
			return errBusy
		}
		if !nap(ctx, time.Millisecond+rand.N(2*time.Millisecond), nil) {
			return cancelled()
		}
	}
}

// look reads from one moment. Without this, two reads can see the state before and after a change of another process.
func (s *Store) look(ctx context.Context, fn func(*conn) error) error {
	var c *conn
	select {
	case c = <-s.readers:
	case <-ctx.Done():
		return cancelled()
	}
	defer func() { s.readers <- c }()
	if s.closed.Load() {
		return wire.Fail(wire.Unavailable, "store_is_closed")
	}
	if c == nil {
		var err error
		if c, err = dial(ctx, s.db, "PRAGMA query_only = ON"); err != nil {
			c = nil
			return dbError(err)
		}
	}
	if err := c.exec("BEGIN DEFERRED"); err != nil {
		return dbError(err)
	}
	defer func() { _ = c.exec("ROLLBACK") }() // nothing was changed
	return dbError(fn(c))
}

// nap waits, and is false when the context ended. A change that arrives on wake ends it early.
func nap(ctx context.Context, d time.Duration, wake <-chan struct{}) bool {
	t := time.NewTimer(d)
	defer t.Stop()
	select {
	case <-ctx.Done():
		return false
	case <-t.C:
	case <-wake:
	}
	return true
}
