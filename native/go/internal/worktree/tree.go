package worktree

import (
	"bytes"
	"context"
	"errors"
	"io"
	"io/fs"
	"maps"
	"os"
	"path"
	"regexp"
	"slices"
	"strings"
	"syscall"
	"unicode/utf8"

	"github.com/DeFiScoring/model/native/go/internal/evalpath"
	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Bounds of one tree, and of its changes.
const (
	maxFiles = 50
	maxBytes = 512 << 10

	MaxTreeFiles = 20000
	MaxTreeBytes = 256 << 20
)

var revision = regexp.MustCompile(`^[0-9a-f]{40}$`)

// File is one plain file. Mode is 0o644 or 0o755.
type File struct {
	Mode    fs.FileMode
	Digest  string
	Content []byte
}

// Revision holds the files of a commit. Masked lists files that were left out because of their names or folders.
type Revision struct {
	SHA    string
	Files  map[string]File
	Masked []string
}

// ReadRevision reads the files of a full commit ID from the object database. Nothing of the repository runs.
// leaveOut are folders of the repository that no agent may see, besides the ones that Hidden always names.
func ReadRevision(ctx context.Context, repo gitread.Repo, sha string, leaveOut []string) (Revision, error) {
	if !revision.MatchString(sha) {
		return Revision{}, wire.Fail(wire.Refused, "revision_not_pinned")
	}
	unread := func(err error) error {
		if wire.CodeOf(err) == "cancelled" {
			return err
		}
		return wire.Fail(wire.Unavailable, "git_read_failed")
	}
	kind, _, err := repo.Read(ctx, nil, nil, "cat-file", "-t", sha)
	if err != nil {
		return Revision{}, unread(err)
	}
	if strings.TrimSpace(string(kind)) != "commit" {
		return Revision{}, wire.Fail(wire.Refused, "revision_not_commit")
	}
	tree, err := repo.ListTree(ctx, sha)
	if err != nil {
		return Revision{}, unread(err)
	}
	r := Revision{SHA: sha, Files: map[string]File{}, Masked: []string{}}
	var oids []string
	var size int64
	entries := []gitread.Entry{}
	// A file with a secret name is never read, here and in the runner, so it holds no other file back.
	held := evalpath.Blobs(slices.DeleteFunc(slices.Clone(tree), func(e gitread.Entry) bool { return CheckRelativePath(e.Path) == "path_credential" }))
	for _, e := range tree {
		why := CheckRelativePath(e.Path)
		// This comes first, also for a path that would be left out, because the runner refuses such a commit as a whole.
		if why != "" && why != "path_credential" || !e.ValidPath {
			return Revision{}, wire.Fail(wire.Refused, "tree_path_unsupported")
		}
		if why == "path_credential" || Hidden(e.Path, leaveOut) {
			r.Masked = append(r.Masked, e.Path)
			continue
		}
		if e.Type != "blob" || e.Mode != "100644" && e.Mode != "100755" {
			return Revision{}, wire.Fail(wire.Refused, "tree_entry_unsupported", e.Path)
		}
		if held[e.OID] {
			r.Masked = append(r.Masked, e.Path)
			continue
		}
		size += e.Bytes
		entries, oids = append(entries, e), append(oids, e.OID)
	}
	if len(entries) > MaxTreeFiles || size > MaxTreeBytes {
		return Revision{}, wire.Fail(wire.Refused, "tree_too_large")
	}
	blobs, err := repo.ReadBlobs(ctx, oids)
	if err != nil {
		return Revision{}, unread(err)
	}
	for _, e := range entries {
		content := blobs[e.OID]
		if int64(len(content)) != e.Bytes {
			return Revision{}, unread(nil)
		}
		f := File{0o644, wire.SHA256Hex(content), content}
		if e.Mode == "100755" {
			f.Mode = 0o755
		}
		r.Files[e.Path] = f
	}
	return r, nil
}

func sorted[V any](m map[string]V) []string { return slices.SortedFunc(maps.Keys(m), wire.Compare) }

// TreeDigest names a set of files with their modes and content.
func TreeDigest(files map[string]File) string {
	type line struct {
		Path   string `json:"path"`
		Mode   int    `json:"mode"`
		Digest string `json:"digest"`
	}
	lines := []line{}
	for _, p := range sorted(files) {
		lines = append(lines, line{p, int(files[p].Mode), files[p].Digest})
	}
	return wire.MustDigest(lines)
}

// writeTree writes new files below a root, which cannot be left, also not through a link.
func writeTree(ctx context.Context, root *os.Root, files map[string]File) error {
	for _, p := range sorted(files) {
		if ctx.Err() != nil {
			return context.Cause(ctx)
		}
		if err := root.MkdirAll(path.Dir(p), 0o755); err != nil {
			return err
		}
		f, err := root.OpenFile(p, os.O_CREATE|os.O_EXCL|os.O_WRONLY, files[p].Mode)
		if err != nil {
			return err
		}
		_, err = f.Write(files[p].Content)
		if err := errors.Join(err, f.Chmod(files[p].Mode), f.Close()); err != nil {
			return err
		}
	}
	return nil
}

// Change is one changed file. A removed one has no mode and no content.
type Change struct {
	Path    string  `json:"path"`
	Mode    *string `json:"mode"`
	Content *string `json:"content"`
}

// HarvestOptions bound a harvest. A zero takes the default. Ignore names paths that are not looked at.
type HarvestOptions struct {
	Files   int   // maxFiles
	Bytes   int64 // maxBytes
	Visited int   // 50000
	Ignore  []string
}

// Harvest is the difference between a finished directory and its base. Call it only when no process can write there.
// It refuses everything that is not a small set of plain UTF-8 files: links, devices, setuid bits, odd names and binary data.
func Harvest(ctx context.Context, dir string, base map[string]File, o HarvestOptions) ([]Change, error) {
	if o.Files == 0 {
		o.Files = maxFiles
	}
	if o.Bytes == 0 {
		o.Bytes = maxBytes
	}
	if o.Visited == 0 {
		o.Visited = 50000
	}
	root, err := os.OpenRoot(dir)
	if err != nil {
		return nil, wire.Fail(wire.Unavailable, "output_not_readable")
	}
	defer func() { _ = root.Close() }()
	h := harvest{ctx: ctx, root: root, base: base, o: o, seen: map[string]bool{}, changes: []Change{}}
	if err := h.walk(""); err != nil {
		var typed *wire.Error
		if !errors.As(err, &typed) {
			err = wire.Fail(wire.Unavailable, "output_not_readable")
		}
		return nil, err
	}
	for p := range base {
		if !h.seen[p] && !slices.Contains(o.Ignore, p) {
			h.changes = append(h.changes, Change{Path: p})
		}
	}
	if len(h.changes) > o.Files || h.bytes > o.Bytes {
		return nil, tooLarge()
	}
	slices.SortFunc(h.changes, func(a, b Change) int { return wire.Compare(a.Path, b.Path) })
	return h.changes, nil
}

func tooLarge() error { return wire.Fail(wire.Refused, "output_too_large") }

type harvest struct {
	ctx     context.Context
	root    *os.Root
	base    map[string]File
	o       HarvestOptions
	seen    map[string]bool
	changes []Change
	bytes   int64
	visited int
}

func (h *harvest) names(rel string) ([]string, error) {
	if rel == "" {
		rel = "."
	}
	d, err := h.root.Open(rel)
	if err != nil {
		return nil, err
	}
	defer func() { _ = d.Close() }()
	names := []string{}
	for { // in parts, because the number of files is not known
		more, err := d.Readdirnames(1024)
		if names = append(names, more...); h.visited+len(names) > h.o.Visited {
			return nil, tooLarge()
		}
		if errors.Is(err, io.EOF) {
			slices.SortFunc(names, wire.Compare)
			return names, nil
		}
		if err != nil {
			return nil, err
		}
	}
}

func (h *harvest) walk(rel string) error {
	names, err := h.names(rel)
	if err != nil {
		return err
	}
	for _, name := range names {
		if h.ctx.Err() != nil {
			return wire.Fail(wire.Unavailable, "cancelled")
		}
		p := path.Join(rel, name)
		h.visited++
		if slices.Contains(h.o.Ignore, p) {
			continue
		}
		if CheckRelativePath(p) != "" {
			return wire.Fail(wire.Refused, "output_path_refused") // without the name, which can hold anything
		}
		st, err := h.root.Lstat(p)
		if err != nil {
			return err
		}
		if st.IsDir() {
			if err := h.walk(p); err != nil {
				return err
			}
			continue
		}
		if err := h.file(p, st); err != nil {
			return err
		}
	}
	return nil
}

func (h *harvest) file(p string, st fs.FileInfo) error {
	if st.Mode()&fs.ModeSymlink != 0 {
		return wire.Fail(wire.Refused, "output_symlink", p)
	}
	raw, ok := st.Sys().(*syscall.Stat_t)
	if !ok || !st.Mode().IsRegular() || raw.Nlink != 1 || st.Mode()&(fs.ModeSetuid|fs.ModeSetgid|fs.ModeSticky) != 0 {
		return wire.Fail(wire.Refused, "output_special_file", p)
	}
	h.seen[p] = true
	mode, text := fs.FileMode(0o644), "100644"
	if st.Mode()&0o100 != 0 {
		mode, text = 0o755, "100755"
	}
	was, known := h.base[p]
	if st.Size() > h.o.Bytes && (!known || st.Size() != int64(len(was.Content))) {
		return tooLarge()
	}
	f, err := h.root.OpenFile(p, os.O_RDONLY|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0)
	if err != nil {
		return err
	}
	defer func() { _ = f.Close() }()
	if now, err := f.Stat(); err != nil || !os.SameFile(st, now) {
		return wire.Fail(wire.Refused, "output_special_file", p) // somebody still writes there
	}
	content, err := io.ReadAll(io.LimitReader(f, st.Size()+1))
	if err != nil {
		return err
	}
	if known && was.Mode == mode && bytes.Equal(was.Content, content) {
		return nil
	}
	h.bytes += int64(len(content))
	if bytes.IndexByte(content, 0) >= 0 || !utf8.Valid(content) {
		return wire.Fail(wire.Refused, "output_binary", p)
	}
	whole := string(content)
	h.changes = append(h.changes, Change{p, &text, &whole})
	return nil
}
