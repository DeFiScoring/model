package repair

import (
	"context"
	"crypto/rand"
	"errors"
	"io/fs"
	"os"
	"path"
	"path/filepath"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/jsre"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

const (
	maxFiles = 2000
	maxBytes = 20_000_000
)

var unsafeEntry = jsre.Compile(`(?:^|\/)(?:\.{1,2}|\.git)(?:\/|$)|[\u0000-\u001f\\]`, "i")

// ReadTree reads the files of a commit from Git objects. A link or a submodule refuses the replica.
func ReadTree(ctx context.Context, repo gitread.Repo, rev string) (Tree, error) {
	commit, err := repo.ResolveCommit(ctx, rev)
	if err != nil {
		return Tree{}, err
	}
	entries, err := repo.ListTree(ctx, commit)
	if err != nil {
		return Tree{}, err
	}
	total := int64(0)
	for _, e := range entries {
		total += max(e.Bytes, 0)
	}
	if len(entries) > maxFiles || total > maxBytes {
		return Tree{}, wire.Fail(wire.Refused, "replica_too_large")
	}
	oids := make([]string, len(entries))
	for i, e := range entries {
		if !e.ValidPath || e.Type != "blob" || e.Mode == "120000" || unsafeEntry.Test(e.Path) {
			return Tree{}, wire.Fail(wire.Refused, "replica_has_unsafe_entry")
		}
		oids[i] = e.OID
	}
	blobs, err := repo.ReadBlobs(ctx, oids)
	if err != nil {
		return Tree{}, err
	}
	t := Tree{commit, make(map[string]string, len(entries)), make(map[string]string, len(entries)), make(map[string]string, len(entries))}
	for _, e := range entries {
		t.Files[e.Path], t.Blobs[e.Path], t.Modes[e.Path] = string(blobs[e.OID]), e.OID, e.Mode
	}
	return t, nil
}

// privateDir makes a new directory. Its name always has the same length, because a message can hold it and is cut at a length.
func privateDir() (string, error) {
	base, err := filepath.EvalSymlinks(os.TempDir())
	if err != nil {
		return "", err
	}
	if base, err = filepath.Abs(base); err != nil {
		return "", err
	}
	for {
		dir := filepath.Join(base, "dsi-replica-"+rand.Text()[:6])
		if err := os.Mkdir(dir, 0o700); !errors.Is(err, fs.ErrExist) {
			return dir, err
		}
	}
}

// WithReplica writes files to a new private directory, calls fn and always removes the directory.
// Only synthetic repositories may run here until the runner of #14 is qualified.
func WithReplica(name string, files map[string]string, fn func(dir string) error) (err error) {
	if !strings.HasPrefix(name, "example/") {
		return wire.Fail(wire.Refused, "replica_not_synthetic", "real code needs the qualified runner of #14")
	}
	for p := range files {
		if c := path.Clean(p); p == "" || path.IsAbs(p) || c == "." || c == ".." || strings.HasPrefix(c, "../") {
			return wire.Fail(wire.Refused, "replica_has_unsafe_entry")
		}
	}
	dir, err := privateDir()
	if err != nil {
		return wire.Fail(wire.Unavailable, "replica_not_writable")
	}
	defer func() {
		if os.RemoveAll(dir) != nil && err == nil {
			err = wire.Fail(wire.Failed, "replica_not_removed")
		}
	}()
	if err := writeFiles(dir, files); err != nil {
		return err
	}
	return fn(dir)
}

func writeFiles(dir string, files map[string]string) error {
	root, err := os.OpenRoot(dir)
	if err != nil {
		return wire.Fail(wire.Unavailable, "replica_not_writable")
	}
	defer func() { _ = root.Close() }()
	for _, p := range sortedKeys(files) {
		err := root.MkdirAll(path.Dir(path.Clean(p)), 0o755)
		if err == nil {
			err = create(root, path.Clean(p), files[p])
		}
		if err != nil {
			return wire.Fail(wire.Unavailable, "replica_not_writable")
		}
	}
	return nil
}

func create(root *os.Root, name, text string) error {
	f, err := root.OpenFile(name, os.O_WRONLY|os.O_CREATE|os.O_EXCL, 0o644)
	if err != nil {
		return err
	}
	_, err = f.WriteString(text)
	return errors.Join(err, f.Close())
}
