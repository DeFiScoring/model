package orchestration

import (
	"bytes"
	"context"
	"errors"
	"os"
	"path/filepath"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// machine has a store in use, its anchor and a copy that was made of the store.
type machine struct {
	testing.TB
	home, anchors, copy string
	env                 wire.Env
	s                   *Store
}

func newMachine(t testing.TB) *machine {
	t.Helper()
	dir := t.TempDir()
	m := &machine{TB: t, home: filepath.Join(dir, "home"), anchors: filepath.Join(dir, "home-anchor"), copy: filepath.Join(dir, "copy")}
	m.env = variables("DSI_HOME", m.home, "HOME", dir)
	must(wire.StoreDir("tasks", m.env))(t)
	m.s = must(Open(bg, filepath.Join(m.home, "tasks", "tasks.sqlite"), Options{Anchor: must(AnchorFile("tasks", m.env))(t)}))(t)
	t.Cleanup(func() { _ = m.s.Close() })
	return m
}

func (m *machine) backup() {
	m.Helper()
	check(m.TB, os.RemoveAll(m.copy))
	check(m.TB, os.CopyFS(m.copy, os.DirFS(m.home)))
}

// files is every file below the folders with its content.
func files(t testing.TB, dirs ...string) map[string]string {
	t.Helper()
	out := map[string]string{}
	for _, dir := range dirs {
		check(t, filepath.WalkDir(dir, func(p string, d os.DirEntry, err error) error {
			if err == nil && d.Type().IsRegular() {
				out[p] = wire.SHA256Hex(bytesOf(t, p))
			}
			return err
		}))
	}
	return out
}

// said runs the command and shows that it changed nothing.
func (m *machine) said(anchors string) (int, map[string]any) {
	m.Helper()
	before := files(m.TB, m.home, m.anchors, m.copy)
	var out bytes.Buffer
	code, err := Command.Run(bg, []string{"restored", m.copy, "--anchor", anchors}, wire.IO{Out: &out, Err: &out, Env: variables("HOME", m.home)})
	check(m.TB, err)
	equal(m.TB, files(m.TB, m.home, m.anchors, m.copy), before)
	return code, must(wire.Parse(out.Bytes()))(m.TB).(map[string]any)
}

func (m *machine) is(code int, state string, why any) map[string]any {
	m.Helper()
	got, r := m.said(m.anchors)
	store := r["stores"].([]any)[0].(map[string]any)
	equal(m.TB, []any{got, r["schema"], r["state"], r["code"], store["state"], store["code"]}, []any{code, "dsi.restore-check.v1", state, why, state, why})
	return store
}

func TestTheNewestCopyIsCurrentAndSaysWhatWasOpen(t *testing.T) {
	t.Parallel()
	m := newMachine(t)
	for _, id := range []string{"a", "b", "c"} {
		must(m.s.Propose(bg, task(id), lead, at(0)))(t)
	}
	must(m.s.Accept(bg, "task.a", lead, at(0)))(t)
	must(m.s.Lease(bg, "task.a", Want{Worktree: "wt.1", Actor: writer, TTLMS: 60000}, at(1)))(t)
	must(m.s.Cancel(bg, "task.c", owner, at(1)))(t)
	m.backup()
	store := m.is(0, "current", nil)
	equal(t, []any{store["entries"], store["unfinished"], store["leases"]}, []any{3.0, 2.0, 1.0})
	m.is(0, "current", nil) // a second look says the same
}

func TestAnOlderCopyIsRefusedAndNoWorkerCanUseItsLease(t *testing.T) {
	t.Parallel()
	m := newMachine(t)
	must(m.s.Propose(bg, task("a"), lead, at(0)))(t)
	must(m.s.Accept(bg, "task.a", lead, at(0)))(t)
	l := must(m.s.Lease(bg, "task.a", Want{Worktree: "wt.1", Actor: writer, TTLMS: 60000}, at(1)))(t)
	m.backup()
	must(m.s.Cancel(bg, "task.a", owner, at(2)))(t)
	equal(t, m.is(3, "refused", "store_rolled_back")["leases"], 1.0)
	// The check is not what protects the store. Whoever skips it is refused by the store itself.
	old := must(Open(bg, filepath.Join(m.copy, "tasks", "tasks.sqlite"), Options{Anchor: filepath.Join(m.anchors, "tasks.anchor.json")}))(t)
	defer func() { _ = old.Close() }()
	_, err := old.Start(bg, "task.a", writer, l.FencingToken, at(3))
	refused(t, err, "store_rolled_back")
}

func TestACopyThatNobodyCanDate(t *testing.T) {
	t.Parallel()
	m := newMachine(t)
	anchor := filepath.Join(m.anchors, "tasks.anchor.json")
	must(m.s.Propose(bg, task("z"), lead, at(0)))(t)
	first := bytesOf(t, anchor)
	must(m.s.Propose(bg, task("a"), lead, at(0)))(t)
	m.backup()
	// One change that the anchor does not know is what a crash leaves.
	last := bytesOf(t, anchor)
	check(t, os.WriteFile(anchor, first, 0o600))
	m.is(0, "current", nil)
	check(t, os.WriteFile(anchor, last, 0o600))
	for _, id := range []string{"b", "c"} {
		must(m.s.Propose(bg, task(id), lead, at(0)))(t)
	}
	m.backup()
	check(t, os.WriteFile(anchor, last, 0o600))
	m.is(1, "unproven", "anchor_older")
	check(t, os.Remove(anchor))
	m.is(1, "unproven", "no_anchor")
	// An anchor that was restored with the copy agrees with it at any age.
	inside := filepath.Join(m.copy, "marks")
	check(t, os.Mkdir(inside, 0o700))
	mark := must(wire.Canonical(must(readMark(m.copy))(t)))(t)
	check(t, os.WriteFile(filepath.Join(inside, "tasks.anchor.json"), mark, 0o600))
	code, r := m.said(inside)
	equal(t, []any{code, r["code"]}, []any{1, "anchor_inside_copy"})
}

// readMark is what an anchor of the copy would say.
func readMark(home string) (Mark, error) {
	db := openDB(filepath.Join(home, "tasks", "tasks.sqlite"))
	defer func() { _ = db.Close() }()
	c, err := dial(bg, db)
	if err != nil {
		return Mark{}, err
	}
	defer func() { _ = c.close() }()
	m, err := readMeta(c)
	if err != nil {
		return Mark{}, err
	}
	return Mark{&m.store, m.generation}, nil
}

func TestDamageAndOtherStoresAreRefused(t *testing.T) {
	t.Parallel()
	m, other := newMachine(t), newMachine(t)
	for _, x := range []*machine{m, other} {
		must(x.s.Propose(bg, task("a"), lead, at(0)))(t)
		x.backup()
	}
	file, anchor := filepath.Join(m.copy, "tasks", "tasks.sqlite"), filepath.Join(m.anchors, "tasks.anchor.json")
	good, mark := bytesOf(t, file), bytesOf(t, anchor)
	code, r := m.said(other.anchors)
	equal(t, []any{code, r["code"]}, []any{3, "another_store"})
	for _, bad := range [][]byte{good[:len(good)/2], good[:10], []byte("not a database, but long enough to look at"), {}} {
		check(t, os.WriteFile(file, bad, 0o600))
		code, r := m.said(m.anchors)
		equal(t, []any{code, r["state"]}, []any{3, "refused"})
	}
	// Every row can be read, but the count of free pages in the header is wrong.
	odd := bytes.Clone(good)
	odd[39]++
	check(t, os.WriteFile(file, odd, 0o600))
	m.is(3, "refused", "store_unreadable")
	check(t, os.Remove(file))
	m.is(3, "refused", "store_missing")
	// A link could lead to the store in use.
	check(t, os.Symlink(filepath.Join(m.home, "tasks", "tasks.sqlite"), file))
	m.is(3, "refused", "store_unreadable")
	check(t, os.Remove(file))
	check(t, os.WriteFile(file, good, 0o600))
	check(t, os.WriteFile(anchor, []byte("{}"), 0o600))
	m.is(3, "refused", "anchor_damaged")
	check(t, os.WriteFile(anchor, mark, 0o600))
	m.is(0, "current", nil)
}

func TestACopyThatWasCutDuringAChange(t *testing.T) {
	t.Parallel()
	m := newMachine(t)
	must(m.s.Propose(bg, task("a"), lead, at(0)))(t)
	// A change that is larger than the cache reaches the file before it is confirmed. Only the journal beside it can take it back.
	stop := errors.New("synthetic")
	err := m.s.locked(bg, false, func(c *conn) error {
		for _, q := range []string{"PRAGMA cache_size = 5", "UPDATE meta SET generation = generation + 50", "CREATE TABLE large (x)", "INSERT INTO large VALUES (zeroblob(3000000))"} {
			if err := c.exec(q); err != nil {
				return err
			}
		}
		m.backup()
		return stop
	})
	if !errors.Is(err, stop) {
		t.Fatal(err)
	}
	m.is(0, "current", nil)
	check(t, os.Remove(filepath.Join(m.copy, "tasks", "tasks.sqlite-journal")))
	if _, r := m.said(m.anchors); r["state"] == "current" {
		t.Error("the unconfirmed change never reached the file, so this shows nothing")
	}
}

func TestTheRestoredActionNeedsItsFolders(t *testing.T) {
	t.Parallel()
	m := newMachine(t)
	m.backup()
	for _, x := range []struct {
		args []string
		code string
	}{
		{[]string{"restored"}, "usage:argument_required"}, {[]string{"restored", m.copy}, "usage:anchor_required"},
		{[]string{"restored", m.copy, "--anchor"}, "usage:bad_option"}, {[]string{"restored", m.copy + "x", "--anchor=" + m.anchors}, "usage:folder_missing"},
		{[]string{"restored", m.copy, "--anchor=" + m.anchors + "x"}, "usage:folder_missing"},
	} {
		_, err := Command.Run(bg, x.args, wire.IO{Env: m.env})
		equal(t, kindCode(err), x.code)
	}
	ctx, stop := context.WithCancel(bg)
	stop()
	fails[RestoredStore](t, "cancelled")(CheckRestored(ctx, m.copy, m.anchors))
}
