package orchestration

import (
	"database/sql"
	"os"
	"path/filepath"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// oldStore builds the store that the first implementation wrote. DSI_OLD_STORE names a directory with a real one.
func oldStore(t *testing.T) (file, anchor string) {
	t.Helper()
	dir := t.TempDir()
	file, anchor = filepath.Join(dir, "db", "t.sqlite"), filepath.Join(dir, "anchor.json")
	check(t, os.Mkdir(filepath.Dir(file), 0o700))
	if from := os.Getenv("DSI_OLD_STORE"); from != "" {
		copyFile(t, filepath.Join(from, "db", "t.sqlite"), file)
		copyFile(t, filepath.Join(from, "anchor.json"), anchor)
		return file, anchor
	}
	var v struct {
		Schema, Source, Note, Anchor string
		SQL                          []string
	}
	check(t, decodeLoose(bytesOf(t, "testdata/old-store.v1.json"), &v))
	check(t, os.WriteFile(anchor, []byte(v.Anchor), 0o600))
	db := must(sql.Open("sqlite3", file))(t)
	c := must(db.Conn(bg))(t)
	for _, q := range v.SQL {
		must(c.ExecContext(bg, q))(t)
	}
	check(t, c.Close())
	check(t, db.Close())
	return file, anchor
}

func TestAStoreOfTheOldCodeOpensAndContinues(t *testing.T) {
	t.Parallel()
	file, anchor := oldStore(t)
	s := must(Open(bg, file, Options{Anchor: anchor, Authenticate: asGiven}))(t)
	defer func() { _ = s.Close() }()
	if must(s.Rollback(bg))(t) != nil {
		t.Fatal("it looks rolled back")
	}
	states := map[string]string{}
	for _, x := range must(s.List(bg))(t) {
		states[x.ID] = x.State
	}
	equal(t, states, doc{"task.done": Verified, "task.sealed": Running, "task.open": Running, "task.next": Scoped, "task.h1": Running, "task.h2": Proposed})
	// The stored bytes of a task are those that this code writes.
	docs := []string{}
	check(t, s.look(bg, func(c *conn) (err error) { docs, err = column(c, "SELECT doc FROM tasks"); return err }))
	for _, d := range docs {
		x := must(storedTask(d))(t)
		if b := must(wire.Canonical(x))(t); string(b) != d {
			t.Errorf("%s\n%s", b, d)
		}
	}
	// The missing review, the known and the unknown write, the subtask and the waiting line go on.
	c := must(s.Candidate(bg, "task.sealed"))(t)
	equal(t, c.Context, doc{"facts": []string{"x"}})
	equal(t, get(t, s, "task.sealed").Title, "Prüfung 😀")
	fails[Task](t, "already_reviewed")(s.Review(bg, "task.sealed", "verification", verify(get(t, s, "task.sealed"), c.Digest, "allow"), at(5)))
	equal(t, review(t, s, "task.sealed", "security", secure(c.Digest, "allow"), at(5)).State, Verified)
	k := get(t, s, "task.open").Lease.FencingToken
	equal(t, must(s.BeginEffect(bg, "task.open", writer, k, "one", doc{"v": 1}, at(5)))(t), doc{"run": false, "result": doc{"wrote": "x"}})
	add(t, s, task("late"))
	equal(t, must(s.Turn(bg, "task.late", Want{Worktree: "wt.task.open", Actor: writer, Ticket: 99}, at(5)))(t).Ahead, 1)
	fails[Begun](t, "effect_uncertain")(s.BeginEffect(bg, "task.open", writer, k, "two", doc{"v": 2}, at(5)))
	effects := map[string]any{"two": doc{"done": false}}
	must(s.Resolve(bg, "task.open", human(ReturnSubject(get(t, s, "task.open"), effects), "allow", "task"), effects, at(6)))(t)
	equal(t, begin(t, s, "task.next", "wt.task.open", writer, 1000, at(7)), k+1)
	h := must(s.Candidate(bg, "task.h1"))(t)
	g := verify(get(t, s, "task.h1"), h.Digest, "allow")
	g.Receipt = with(g.Receipt.(doc), doc{"subject": doc{"kind": "task", "digest": h.Digest}, "author": who(analyst("1"))})
	equal(t, review(t, s, "task.h1", "verification", g, at(8)).State, Verified)
}
