// Package gitread reads one repository's object database. It never checks out a tree, runs a hook,
// reads user Git configuration or contacts a remote.
//
// It is the Go side of the read-only access that dsi-git (#109) will serve. Callers use Repo, so that the source can change.
package gitread

import (
	"bytes"
	"context"
	"errors"
	"os"
	"os/exec"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

var hex40 = regexp.MustCompile(`^[0-9a-f]{40}$`)

// MaxOutput bounds the answer of one Git command.
const MaxOutput = 1 << 30

var safeConfig = []string{"-c", "core.hooksPath=/dev/null", "-c", "core.fsmonitor=false", "-c", "core.quotePath=false"}

// Repo is a directory with a Git repository.
type Repo struct{ Dir string }

// Entry is one line of a tree. Bytes is -1 for a submodule. ValidPath is false when the path is not UTF-8; it is then Latin-1 text.
type Entry struct {
	Path      string
	Mode      string
	Type      string
	OID       string
	Bytes     int64
	ValidPath bool
}

// Change is one changed path. A rename is a delete and an add.
type Change struct {
	Status string `json:"status"`
	Path   string `json:"path"`
}

// limited does not embed the buffer. Its ReadFrom would take a copy around the limit.
type limited struct {
	buf  bytes.Buffer
	over bool
}

func (l *limited) Write(p []byte) (int, error) {
	if l.buf.Len()+len(p) > MaxOutput {
		l.over = true
		return 0, errors.New("too much output")
	}
	return l.buf.Write(p)
}

// Read runs one Git plumbing command and accepts the listed exit codes, or only 0. Only PATH and HOME come from the caller's environment.
func (r Repo) Read(ctx context.Context, input []byte, ok []int, args ...string) ([]byte, int, error) {
	if len(ok) == 0 {
		ok = []int{0}
	}
	cmd := exec.CommandContext(ctx, "git", slices.Concat(safeConfig, []string{"-C", r.Dir}, args)...)
	cmd.Env = []string{"PATH=" + os.Getenv("PATH"), "HOME=" + os.Getenv("HOME"), "GIT_CONFIG_NOSYSTEM=1", "GIT_CONFIG_GLOBAL=/dev/null", "GIT_TERMINAL_PROMPT=0", "GIT_OPTIONAL_LOCKS=0", "GIT_NO_LAZY_FETCH=1", "GIT_NO_REPLACE_OBJECTS=1", "GIT_ALLOW_PROTOCOL=", "LC_ALL=C"}
	cmd.Stdin = bytes.NewReader(input)
	cmd.WaitDelay = 5 * time.Second
	var out limited
	cmd.Stdout = &out
	err := cmd.Run()
	if ctx.Err() != nil {
		return nil, -1, wire.Fail(wire.Unavailable, "cancelled")
	}
	if out.over {
		return nil, -1, wire.Fail(wire.Failed, "git_output_too_large")
	}
	var exit *exec.ExitError
	if err != nil && !errors.As(err, &exit) {
		return nil, -1, wire.Fail(wire.Unavailable, "git_unavailable")
	}
	code := cmd.ProcessState.ExitCode()
	if !slices.Contains(ok, code) {
		return nil, code, wire.Fail(wire.Failed, "git_failed", args[0]+" exited "+strconv.Itoa(code))
	}
	return out.buf.Bytes(), code, nil
}

// ResolveCommit returns the full commit ID of a revision.
func (r Repo) ResolveCommit(ctx context.Context, rev string) (string, error) {
	if rev == "" || strings.HasPrefix(rev, "-") {
		return "", wire.Fail(wire.Usage, "bad_revision")
	}
	out, code, err := r.Read(ctx, nil, []int{0, 1, 128}, "rev-parse", "--verify", "--quiet", "--end-of-options", rev+"^{commit}")
	if err != nil {
		return "", err
	}
	sha := strings.TrimSpace(string(out))
	if code != 0 || !hex40.MatchString(sha) {
		return "", wire.Fail(wire.Drift, "unknown_revision")
	}
	return sha, nil
}

// ListTree returns every entry of a commit's tree, sorted by path.
func (r Repo) ListTree(ctx context.Context, commit string) ([]Entry, error) {
	if !hex40.MatchString(commit) {
		return nil, wire.Fail(wire.Usage, "bad_object_id")
	}
	out, _, err := r.Read(ctx, nil, nil, "ls-tree", "-r", "-z", "--long", "--full-tree", commit)
	if err != nil {
		return nil, err
	}
	entries := []Entry{}
	for rec := range bytes.SplitSeq(out, []byte{0}) {
		if len(rec) == 0 {
			continue
		}
		head, path, found := bytes.Cut(rec, []byte{'\t'})
		f := strings.Fields(string(head))
		if !found || len(f) != 4 {
			return nil, wire.Fail(wire.Failed, "git_answer_malformed")
		}
		e := Entry{Path: string(path), Mode: f[0], Type: f[1], OID: f[2], Bytes: -1, ValidPath: utf8.Valid(path)}
		if !e.ValidPath {
			latin := make([]rune, len(path))
			for i, b := range path {
				latin[i] = rune(b)
			}
			e.Path = string(latin)
		}
		if f[3] != "-" {
			if e.Bytes, err = strconv.ParseInt(f[3], 10, 64); err != nil {
				return nil, wire.Fail(wire.Failed, "git_answer_malformed")
			}
		}
		entries = append(entries, e)
	}
	slices.SortStableFunc(entries, func(a, b Entry) int { return wire.Compare(a.Path, b.Path) })
	return entries, nil
}

// ReadBlobs reads many blobs in one process. A missing object is a failure and never a silent gap.
func (r Repo) ReadBlobs(ctx context.Context, oids []string) (map[string][]byte, error) {
	blobs := map[string][]byte{}
	var want []string
	for _, o := range oids {
		if !hex40.MatchString(o) {
			return nil, wire.Fail(wire.Usage, "bad_object_id")
		}
		if _, seen := blobs[o]; !seen {
			blobs[o] = nil
			want = append(want, o)
		}
	}
	if len(want) == 0 {
		return blobs, nil
	}
	out, _, err := r.Read(ctx, []byte(strings.Join(want, "\n")+"\n"), nil, "cat-file", "--batch")
	if err != nil {
		return nil, err
	}
	for _, oid := range want {
		head, rest, found := bytes.Cut(out, []byte{'\n'})
		f := strings.Fields(string(head))
		if !found || len(f) != 3 || f[0] != oid || f[1] != "blob" {
			return nil, wire.Fail(wire.Drift, "object_missing", oid)
		}
		n, err := strconv.Atoi(f[2])
		if err != nil || n < 0 || n+1 > len(rest) {
			return nil, wire.Fail(wire.Drift, "object_missing", oid)
		}
		blobs[oid] = rest[:n:n]
		out = rest[n+1:]
	}
	return blobs, nil
}

// IsAncestor tells whether one commit is reachable from another.
func (r Repo) IsAncestor(ctx context.Context, ancestor, descendant string) (bool, error) {
	if !hex40.MatchString(ancestor) || !hex40.MatchString(descendant) {
		return false, wire.Fail(wire.Usage, "bad_object_id")
	}
	_, code, err := r.Read(ctx, nil, []int{0, 1}, "merge-base", "--is-ancestor", ancestor, descendant)
	return code == 0 && err == nil, err
}

// MergeBase returns a common ancestor, or "" when the commits share none.
func (r Repo) MergeBase(ctx context.Context, a, b string) (string, error) {
	if !hex40.MatchString(a) || !hex40.MatchString(b) {
		return "", wire.Fail(wire.Usage, "bad_object_id")
	}
	out, _, err := r.Read(ctx, nil, []int{0, 1}, "merge-base", a, b)
	return strings.TrimSpace(string(out)), err
}

// ChangedPaths lists the changed paths between two commits, sorted by path.
func (r Repo) ChangedPaths(ctx context.Context, from, to string) ([]Change, error) {
	if !hex40.MatchString(from) || !hex40.MatchString(to) {
		return nil, wire.Fail(wire.Usage, "bad_object_id")
	}
	out, _, err := r.Read(ctx, nil, nil, "diff-tree", "-r", "-z", "--no-renames", "--name-status", from, to)
	if err != nil {
		return nil, err
	}
	f := strings.Split(string(out), "\x00")
	changes := []Change{}
	for i := 0; i+1 < len(f); i += 2 {
		if f[i] == "" {
			return nil, wire.Fail(wire.Failed, "git_answer_malformed")
		}
		changes = append(changes, Change{Status: f[i][:1], Path: f[i+1]})
	}
	slices.SortStableFunc(changes, func(a, b Change) int { return wire.Compare(a.Path, b.Path) })
	return changes, nil
}
