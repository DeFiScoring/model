package orchestration

import (
	"errors"
	"io/fs"
	"os"
	"path/filepath"
	"strconv"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Mark names a store and a state that it reached.
type Mark struct {
	Store      *string `json:"store"`
	Generation int64   `json:"generation"`
}

func (m Mark) is(store string) bool { return m.Store != nil && *m.Store == store }

// readAnchor returns nil when there is no anchor.
func readAnchor(file string) (*Mark, error) {
	b, err := os.ReadFile(file)
	if errors.Is(err, fs.ErrNotExist) {
		return nil, nil
	}
	if err != nil {
		return nil, wire.Fail(wire.Unavailable, "anchor_unreadable")
	}
	if v, err := wire.Parse(b); err == nil {
		o, _ := v.(map[string]any)
		store, ok1 := o["store"].(string)
		n, ok2 := o["generation"].(float64)
		if ok1 && ok2 && n >= 0 && n <= 1<<53-1 && n == float64(int64(n)) {
			return &Mark{&store, int64(n)}, nil
		}
	}
	return nil, wire.Fail(wire.Drift, "anchor_damaged")
}

// writeAnchor replaces the file in one step. The caller holds the write lock of the database.
func writeAnchor(file string, m Mark, at func(string)) error {
	b, err := wire.Canonical(m)
	if err != nil {
		return err
	}
	bad := func(error) error { return wire.Fail(wire.Unavailable, "anchor_not_writable") }
	tmp := file + "." + strconv.Itoa(os.Getpid()) + ".tmp"
	f, err := os.OpenFile(tmp, os.O_CREATE|os.O_WRONLY|os.O_TRUNC, 0o600)
	if err != nil {
		return bad(err)
	}
	_, err = f.Write(b)
	if err = errors.Join(err, f.Sync(), f.Close()); err != nil {
		return bad(err)
	}
	at("anchor_written")
	if err := os.Rename(tmp, file); err != nil {
		return bad(err)
	}
	return nil
}

// inside is true when b is a or lies below it.
func inside(a, b string) bool {
	rel, err := filepath.Rel(a, b)
	return err == nil && rel != ".." && !strings.HasPrefix(rel, ".."+string(filepath.Separator))
}

// realDir resolves the links of a directory that exists, so that a link cannot hide where a file is.
func realDir(file string) string {
	abs, err := filepath.Abs(file)
	if err != nil {
		return file
	}
	if dir, err := filepath.EvalSymlinks(filepath.Dir(abs)); err == nil {
		return dir
	}
	return filepath.Dir(abs)
}

// AnchorFile is the place of the rollback anchor: in DSI_ANCHOR_DIR, or in a directory next to DSI_HOME.
// It is never inside DSI_HOME or a Git checkout, so it does not go back in time together with the database.
func AnchorFile(name string, env wire.Env) (string, error) {
	home, err := wire.StateRoot(env)
	if err != nil {
		return "", err
	}
	want := env("DSI_ANCHOR_DIR")
	if want == "" {
		want = home + "-anchor"
	}
	dir, err := wire.StateRoot(func(k string) string {
		if k == "DSI_HOME" {
			return want
		}
		return ""
	})
	if err != nil {
		return "", err
	}
	if inside(home, dir) || inside(dir, home) {
		return "", wire.Fail(wire.Refused, "anchor_inside_private_state")
	}
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return "", wire.Fail(wire.Unavailable, "state_dir_not_writable")
	}
	return filepath.Join(dir, name+".anchor.json"), nil
}
