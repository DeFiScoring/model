package orchestration

import (
	"context"
	"errors"
	"io"
	"io/fs"
	"os"
	"path/filepath"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// States of a restored copy. The recovery check of the Python stores uses the same ones.
const (
	copyCurrent  = "current"  // as new as the anchor
	copyUnproven = "unproven" // nobody can tell how old it is
	copyRefused  = "refused"  // older than the anchor, another store or damaged
)

// RestoredStore says whether a copy of the task store can be used, and what was open in it.
type RestoredStore struct {
	Store      string  `json:"store"`
	State      string  `json:"state"`
	Code       *string `json:"code"`
	Entries    *int64  `json:"entries"`    // tasks
	Unfinished *int64  `json:"unfinished"` // tasks that had not ended
	Leases     *int64  `json:"leases"`     // tasks that a worker held when the copy was made. None of them holds after an adoption
}

type restoredReport struct {
	Schema string          `json:"schema"`
	State  string          `json:"state"`
	Code   *string         `json:"code"`
	Stores []RestoredStore `json:"stores"`
}

// CheckRestored compares the task store in the restored folder home with the anchor in the folder that stayed on the machine. It opens neither the copy nor the anchor for writing: SQLite
// may have to repair a database after a crash, so it reads a private copy of the copy.
func CheckRestored(ctx context.Context, home, anchors string) (r RestoredStore, err error) {
	file, anchor := filepath.Join(home, "tasks", "tasks.sqlite"), filepath.Join(anchors, "tasks.anchor.json")
	r = RestoredStore{Store: "tasks", State: copyRefused}
	is := func(state, code string) (RestoredStore, error) {
		r.State, r.Code = state, &code
		if code == "" {
			r.Code = nil
		}
		return r, nil
	}
	dir, err := os.MkdirTemp("", "dsi-restored-")
	if err != nil {
		return r, wire.Fail(wire.Unavailable, "no_temporary_directory")
	}
	defer func() { err = errors.Join(err, os.RemoveAll(dir)) }()
	mine := filepath.Join(dir, "tasks.sqlite")
	for _, end := range []string{"", "-journal", "-wal"} {
		switch e := copyPlain(file+end, mine+end); {
		case errors.Is(e, fs.ErrNotExist) && end == "":
			return is(copyRefused, "store_missing")
		case e != nil && !errors.Is(e, fs.ErrNotExist):
			return is(copyRefused, "store_unreadable")
		}
	}
	m, err := r.read(ctx, mine)
	if err != nil {
		if ctx.Err() != nil {
			return r, cancelled()
		}
		return is(copyRefused, "store_unreadable")
	}
	a, err := readAnchor(anchor)
	switch {
	case err != nil:
		return is(copyRefused, wire.CodeOf(err))
	case a == nil:
		return is(copyUnproven, "no_anchor")
	case m == nil || !a.is(m.store):
		return is(copyRefused, "another_store")
	case a.Generation > m.generation:
		return is(copyRefused, "store_rolled_back")
	case m.generation > a.Generation+1:
		// A crash leaves one change that the anchor does not know. More of them mean that the anchor is an old one itself.
		return is(copyUnproven, "anchor_older")
	case inside(realDir(filepath.Join(home, "x")), realDir(anchor)):
		// It came out of the copy, so it agrees with it at any age.
		return is(copyUnproven, "anchor_inside_copy")
	}
	return is(copyCurrent, "")
}

// read counts what is in the database. Any row that this version cannot read makes the whole copy unusable.
func (r *RestoredStore) read(ctx context.Context, file string) (m *meta, err error) {
	db := openDB(file)
	defer func() { err = errors.Join(err, db.Close()) }()
	c, err := dial(ctx, db)
	if err != nil {
		return nil, err
	}
	defer func() { err = errors.Join(err, c.close()) }()
	sound, err := column(c, "PRAGMA integrity_check")
	if err != nil {
		return nil, err
	}
	if len(sound) != 1 || sound[0] != "ok" {
		return nil, wire.Fail(wire.Drift, "store_damaged")
	}
	if m, err = readMeta(c); err != nil {
		return nil, err
	}
	rows, err := all(c, rowColumns, nil, scanRow)
	if err != nil {
		return nil, err
	}
	entries, unfinished, leases := int64(len(rows)), int64(0), int64(0)
	for _, x := range rows {
		if !x.doc.Ended() {
			unfinished++
		}
		if x.doc.State == Leased || x.doc.State == Running {
			leases++
		}
	}
	r.Entries, r.Unfinished, r.Leases = &entries, &unfinished, &leases
	return m, nil
}

// copyPlain copies a regular file. A link in a restored folder can lead anywhere, so it is not followed.
func copyPlain(from, to string) error {
	st, err := os.Lstat(from)
	if err != nil {
		return err
	}
	if !st.Mode().IsRegular() {
		return errors.New("not a regular file")
	}
	in, err := os.Open(from)
	if err != nil {
		return err
	}
	defer func() { _ = in.Close() }()
	out, err := os.OpenFile(to, os.O_CREATE|os.O_EXCL|os.O_WRONLY, 0o600)
	if err != nil {
		return err
	}
	_, err = io.Copy(out, in)
	return errors.Join(err, out.Close())
}

// restored is the action of the command. Exit code 0 is current, 1 is unproven and 3 is refused, as in `dsi-intelligence restored check`.
func restored(ctx context.Context, home, anchors string) (restoredReport, int, error) {
	for _, dir := range []string{home, anchors} {
		if st, err := os.Stat(dir); err != nil || !st.IsDir() {
			return restoredReport{}, 0, wire.Fail(wire.Usage, "folder_missing", "the restored folder and the folder of the kept anchor")
		}
	}
	r, err := CheckRestored(ctx, home, anchors)
	if err != nil {
		return restoredReport{}, 0, err
	}
	exit := map[string]wire.Kind{copyCurrent: "ok", copyUnproven: "failed", copyRefused: wire.Refused}[r.State]
	return restoredReport{"dsi.restore-check.v1", r.State, r.Code, []RestoredStore{r}}, wire.Exit[exit], nil
}
