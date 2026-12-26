package orchestration

import (
	"context"
	"database/sql"
	"os"
	"path/filepath"
	"strconv"
	"sync/atomic"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

type vectorOp struct {
	Op      string         `json:"op"`
	A       string         `json:"a"`
	ID      string         `json:"id"`
	Task    *Task          `json:"task"`
	Tasks   []Task         `json:"tasks"`
	Q       string         `json:"q"`
	WT      string         `json:"wt"`
	TTL     int64          `json:"ttl"`
	Ticket  int64          `json:"ticket"`
	Token   int64          `json:"token"`
	Step    int64          `json:"step"`
	Key     string         `json:"key"`
	Input   any            `json:"input"`
	Body    any            `json:"body"`
	Made    any            `json:"made"`
	Kind    string         `json:"kind"`
	Given   any            `json:"given"`
	Effects map[string]any `json:"effects"`
	At      int64          `json:"at"`
	R       string         `json:"r"`
	E       string         `json:"e"`
}

type vectors struct {
	Schema, Source, Note string
	Start                int64
	Actors               map[string]Actor
	Tables               map[string]string
	Sequences            []struct {
		Auth   bool
		Limits struct{ MaxAttempts, BackoffMs, MaxChildren, MaxRunning, MaxTokens, MaxWaiting, ReviewMs int64 }
		Ops    []vectorOp
		Dump   map[string]any
	}
}

func apply(ctx context.Context, s *Store, v *vectors, o vectorOp) (any, error) {
	now, a := v.Start+o.At, v.Actors[o.A]
	switch o.Op {
	case "propose":
		return s.Propose(ctx, *o.Task, a, now)
	case "fan":
		return s.FanOut(ctx, o.Tasks, o.Q, a, now)
	case "accept":
		return s.Accept(ctx, o.ID, a, now)
	case "lease":
		return s.Lease(ctx, o.ID, Want{o.WT, a, o.TTL, o.Ticket}, now)
	case "enqueue":
		return s.Enqueue(ctx, o.ID, o.WT, a, o.TTL, now)
	case "stay":
		return s.Stay(ctx, o.Ticket, o.TTL, now)
	case "leave":
		return nil, s.Leave(ctx, o.Ticket)
	case "turn":
		t, err := s.Turn(ctx, o.ID, Want{Worktree: o.WT, Actor: a, Ticket: o.Ticket}, now)
		if t.Refusal != nil {
			return []any{t.Ahead, t.Refusal.Code}, err
		}
		return []any{t.Ahead, nil}, err
	case "start":
		return s.Start(ctx, o.ID, a, o.Token, now)
	case "renew":
		return s.Renew(ctx, o.ID, a, o.Token, o.TTL, now)
	case "checkpoint":
		return s.Checkpoint(ctx, o.ID, a, o.Token, o.Step, sha('d'), now)
	case "begin":
		return s.BeginEffect(ctx, o.ID, a, o.Token, o.Key, o.Input, now)
	case "complete":
		return nil, s.CompleteEffect(ctx, o.ID, a, o.Token, o.Key, o.Input, now)
	case "submit":
		return s.Submit(ctx, o.ID, a, o.Token, o.Body, o.Made, now)
	case "review":
		g := o.Given.(map[string]any)
		return s.Review(ctx, o.ID, o.Kind, Given{g["decision"], g["receipt"]}, now)
	case "resolve":
		return s.Resolve(ctx, o.ID, o.Given, o.Effects, now)
	case "cancel":
		return s.Cancel(ctx, o.ID, a, now)
	case "sweep":
		return s.Sweep(ctx, now)
	case "release":
		return s.Release(ctx, o.ID, a, o.Token, now)
	case "reconcile":
		return s.Reconcile(ctx, o.ID, now)
	}
	panic(o.Op)
}

// table reads whole rows by their column names.
func table(t testing.TB, db *sql.DB, q string) []any {
	t.Helper()
	rows, err := db.Query(q)
	check(t, err)
	defer func() { _ = rows.Close() }()
	names, err := rows.Columns()
	check(t, err)
	out := []any{}
	for rows.Next() {
		cells := make([]any, len(names))
		at := make([]any, len(names))
		for i := range cells {
			at[i] = &cells[i]
		}
		check(t, rows.Scan(at...))
		o := map[string]any{}
		for i, n := range names {
			if b, ok := cells[i].([]byte); ok {
				cells[i] = string(b)
			}
			o[n] = cells[i]
		}
		out = append(out, o)
	}
	check(t, rows.Err())
	return out
}

// The vectors hold random operations with the answers of the first store and the digest of every table at the end.
// DSI_PARITY_VECTORS names another file of the same form, for a longer run.
func TestTheOldStoreGivesTheSameAnswersAndTheSameDatabase(t *testing.T) {
	t.Parallel()
	file := "testdata/parity.v1.json"
	if f := os.Getenv("DSI_PARITY_VECTORS"); f != "" {
		file = f
	}
	raw, err := os.ReadFile(file)
	check(t, err)
	var v vectors
	check(t, decodeLoose(raw, &v))
	var ops atomic.Int64
	t.Cleanup(func() { t.Logf("%d sequences, %d operations", len(v.Sequences), ops.Load()) })
	for i, q := range v.Sequences {
		t.Run(strconv.Itoa(i), func(t *testing.T) {
			t.Parallel()
			l := q.Limits
			o := Options{Limits: Limits{MaxAttempts: l.MaxAttempts, BackoffMS: l.BackoffMs, MaxChildren: l.MaxChildren, MaxRunning: l.MaxRunning, MaxTokens: l.MaxTokens, MaxWaiting: l.MaxWaiting, ReviewMS: l.ReviewMs}}
			if q.Auth {
				o.Authenticate = asGiven
			}
			x := openWith(t, o)
			for n, op := range q.Ops {
				ops.Add(1)
				got, err := apply(t.Context(), x.s, &v, op)
				if op.E == "TypeError" { // the old store crashed when it looked at a worktree that a person has to free
					if err != nil {
						t.Fatalf("operation %d %s: %v", n, op.Op, err)
					}
					continue
				}
				if err != nil {
					if have := kindCode(err); have != op.E {
						t.Fatalf("operation %d %s %s: %s, the old store said %q %s", n, op.Op, op.ID, have, op.E, op.R)
					}
					continue
				}
				text, err := wire.Canonical(got)
				check(t, err)
				if have := wire.SHA256Hex(text)[:12]; op.E != "" || have != op.R && string(text) != op.R {
					t.Fatalf("operation %d %s %s: %s, the old store said %q %s", n, op.Op, op.ID, text, op.E, op.R)
				}
			}
			check(t, x.s.Close())
			db, err := sql.Open("sqlite3", filepath.ToSlash(x.file))
			check(t, err)
			defer func() { _ = db.Close() }()
			for name, query := range v.Tables {
				text, err := wire.Canonical(table(t, db, query))
				check(t, err)
				if want, ok := q.Dump[name].(string); ok && wire.SHA256Hex(text)[:16] != want {
					t.Errorf("table %s differs: %s", name, text)
				} else if !ok {
					old, _ := wire.Canonical(q.Dump[name])
					if string(old) != string(text) {
						t.Errorf("table %s differs:\n%s\n%s", name, text, old)
					}
				}
			}
		})
	}
}
