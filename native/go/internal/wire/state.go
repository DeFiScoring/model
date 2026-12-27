package wire

import (
	"errors"
	"io/fs"
	"os"
	"path/filepath"
	"slices"
)

// Stores are the private directories. The blind evaluation store is not among them and cannot be asked for.
var Stores = []string{"research", "code-index", "attempts", "verified", "financial", "receipts", "tasks", "github", "authority", "runner"}

// Env reads one environment variable. Tests pass their own.
type Env func(string) string

// realPath resolves the links of the deepest directory that exists, so a link cannot hide a checkout.
func realPath(dir string) (string, error) {
	head, err := filepath.Abs(dir)
	if err != nil {
		return "", err
	}
	tail := ""
	for {
		_, err := os.Stat(head)
		if err == nil {
			break
		}
		if !errors.Is(err, fs.ErrNotExist) || head == filepath.Dir(head) {
			return "", err
		}
		tail, head = filepath.Join(filepath.Base(head), tail), filepath.Dir(head)
	}
	if head, err = filepath.EvalSymlinks(head); err != nil {
		return "", err
	}
	return filepath.Join(head, tail), nil
}

// StateRoot is the directory of all private state. A place inside a Git checkout is refused.
func StateRoot(env Env) (string, error) {
	dir := env("DSI_HOME")
	if dir == "" {
		base := env("XDG_STATE_HOME")
		if base == "" {
			home := env("HOME")
			if home == "" {
				return "", Fail(Unavailable, "home_directory_unknown")
			}
			base = filepath.Join(home, ".local", "state")
		}
		dir = filepath.Join(base, "dsi")
	}
	root, err := realPath(dir)
	if err != nil {
		return "", Fail(Unavailable, "state_dir_unreadable")
	}
	for d := root; ; d = filepath.Dir(d) {
		if _, err := os.Lstat(filepath.Join(d, ".git")); err == nil {
			return "", Fail(Refused, "state_dir_inside_checkout")
		}
		if d == filepath.Dir(d) {
			return root, nil
		}
	}
}

// StoreDir returns one store, created for its owner only.
func StoreDir(name string, env Env) (string, error) {
	if !slices.Contains(Stores, name) {
		if name == "blind" {
			return "", Fail(Refused, "unknown_store", "the blind store is under separate custody")
		}
		return "", Fail(Refused, "unknown_store")
	}
	root, err := StateRoot(env)
	if err != nil {
		return "", err
	}
	dir := filepath.Join(root, name)
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return "", Fail(Unavailable, "state_dir_not_writable")
	}
	return dir, nil
}
