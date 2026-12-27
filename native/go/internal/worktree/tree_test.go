package worktree

import (
	"context"
	"encoding/base64"
	"errors"
	"io/fs"
	"os"
	"os/exec"
	"path/filepath"
	"strconv"
	"strings"
	"syscall"
	"testing"

	json "encoding/json/v2"

	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

var bg = context.Background()

func check(t testing.TB, err error) {
	t.Helper()
	if err != nil {
		t.Fatal(err)
	}
}

func refused(t testing.TB, err error, code string) {
	t.Helper()
	if err == nil || wire.CodeOf(err) != code {
		t.Errorf("got %v, want %s", err, code)
	}
}

func equal(t testing.TB, got, want any) {
	t.Helper()
	if a, b := wire.MustDigest(got), wire.MustDigest(want); a != b {
		t.Errorf("got %v, want %v", got, want)
	}
}

type stored struct {
	mode fs.FileMode
	body []byte
}

func read(t testing.TB, v []any) stored {
	t.Helper()
	b, err := base64.StdEncoding.DecodeString(v[1].(string))
	check(t, err)
	return stored{mode: fs.FileMode(v[0].(float64)), body: b}
}

func put(t testing.TB, dir, name string, mode fs.FileMode, body []byte) {
	t.Helper()
	p := filepath.Join(dir, name)
	check(t, os.MkdirAll(filepath.Dir(p), 0o755))
	check(t, os.WriteFile(p, body, 0o600))
	check(t, os.Chmod(p, mode))
}

func odd(t testing.TB, dir, kind, name string) {
	t.Helper()
	p := filepath.Join(dir, name)
	switch kind {
	case "binary":
		put(t, dir, name, 0o644, []byte{1, 0, 2})
	case "latin":
		put(t, dir, name, 0o644, []byte{0xe9})
	case "link":
		check(t, os.RemoveAll(p))
		check(t, os.Symlink("/etc/hostname", p))
	case "dirlink":
		check(t, os.Symlink("/etc", p))
	case "hard":
		put(t, dir, name, 0o644, []byte("x"))
		check(t, os.Link(p, p+"2"))
	case "setuid":
		put(t, dir, name, 0o755|fs.ModeSetuid, []byte("x"))
	case "sticky":
		put(t, dir, name, 0o644|fs.ModeSticky, []byte("x"))
	case "bad":
		put(t, dir, name, 0o644, []byte("x"))
	case "empty":
		check(t, os.Mkdir(p, 0o755))
	case "many":
		for i := range 12 {
			put(t, dir, filepath.Join(name, strconv.Itoa(i)), 0o644, []byte("x"))
		}
	case "big":
		put(t, dir, name, 0o644, []byte(strings.Repeat("x", 700)))
	case "fifo":
		check(t, syscall.Mkfifo(p, 0o644))
	}
}

// DSI_TREE_VECTORS names another file of the same form, for a longer run.
func TestTheOldCodeGivesTheSameAnswers(t *testing.T) {
	t.Parallel()
	file := "testdata/parity.v1.json"
	if f := os.Getenv("DSI_TREE_VECTORS"); f != "" {
		file = f
	}
	raw, err := os.ReadFile(file)
	check(t, err)
	var v struct {
		Paths [][2]string `json:"paths"`
		Cases []struct {
			Base    map[string][]any `json:"base"`
			Files   map[string][]any `json:"files"`
			Odd     []string         `json:"odd"`
			Limits  struct{ Files, Bytes, Visited int }
			Ignore  []string `json:"ignore"`
			Tree    string   `json:"tree"`
			Changes int      `json:"changes"`
			Digest  string   `json:"digest"`
			Error   string   `json:"error"`
		} `json:"cases"`
	}
	check(t, json.Unmarshal(raw, &v, json.MatchCaseInsensitiveNames(true)))
	for _, p := range v.Paths {
		if got := CheckRelativePath(p[0]); got != p[1] {
			t.Errorf("%q: %q, the old code said %q", p[0], got, p[1])
		}
	}
	for i, c := range v.Cases {
		dir, base := t.TempDir(), map[string]File{}
		for name, x := range c.Base {
			f := read(t, x)
			base[name] = File{f.mode, wire.SHA256Hex(f.body), f.body}
		}
		if got := TreeDigest(base); got != c.Tree {
			t.Errorf("case %d: tree %s", i, got)
		}
		for name, x := range c.Files {
			f := read(t, x)
			put(t, dir, name, f.mode, f.body)
		}
		if c.Odd != nil {
			odd(t, dir, c.Odd[0], c.Odd[1])
		}
		got, err := Harvest(bg, dir, base, HarvestOptions{c.Limits.Files, int64(c.Limits.Bytes), c.Limits.Visited, c.Ignore})
		text := ""
		var typed *wire.Error
		if errors.As(err, &typed) {
			text = string(typed.Kind) + ":" + typed.Code
		}
		if text != c.Error || err == nil && (len(got) != c.Changes || wire.MustDigest(got) != c.Digest) {
			t.Errorf("case %d %v: %q %v, the old code said %q", i, c.Odd, text, got, c.Error)
		}
	}
	t.Logf("%d paths, %d directories", len(v.Paths), len(v.Cases))
}

// synthetic makes a repository with one commit for each map of files. It returns the commits.
func synthetic(t testing.TB, commits ...map[string]string) (repo gitread.Repo, git func(...string) string, shas []string) {
	t.Helper()
	dir := t.TempDir()
	git = func(args ...string) string {
		t.Helper()
		c := exec.Command("git", append([]string{"-C", dir}, args...)...)
		c.Env = []string{"PATH=" + os.Getenv("PATH"), "HOME=" + dir, "GIT_CONFIG_NOSYSTEM=1", "GIT_AUTHOR_NAME=a", "GIT_AUTHOR_EMAIL=a@example.invalid", "GIT_COMMITTER_NAME=a", "GIT_COMMITTER_EMAIL=a@example.invalid", "GIT_AUTHOR_DATE=2026-01-01T00:00:00Z", "GIT_COMMITTER_DATE=2026-01-01T00:00:00Z"}
		out, err := c.CombinedOutput()
		if err != nil {
			t.Fatalf("git %s: %s", args[0], out)
		}
		return strings.TrimSpace(string(out))
	}
	git("init", "-q", "-b", "main")
	for _, files := range commits {
		for name, text := range files {
			mode := fs.FileMode(0o644)
			if strings.HasSuffix(name, ".sh") {
				mode = 0o755
			}
			put(t, dir, name, mode, []byte(text))
		}
		git("add", "-A", "-f")
		git("commit", "-qm", "synthetic")
		shas = append(shas, git("rev-parse", "HEAD"))
	}
	return gitread.Repo{Dir: dir}, git, shas
}

func TestAHostileRepositoryRunsNothingWhileItIsRead(t *testing.T) {
	t.Parallel()
	flag := filepath.Join(t.TempDir(), "ran")
	repo, git, shas := synthetic(t, map[string]string{"a.txt": "original", ".gitattributes": "a.txt filter=x export-subst\n", ".env": "SYNTHETIC=1", "run.sh": "x"}, map[string]string{"a.txt": "replacement"})
	for _, k := range []string{"filter.x.smudge", "core.fsmonitor", "core.sshCommand"} {
		git("config", k, "touch "+flag)
	}
	git("replace", shas[0], shas[1])
	r, err := ReadRevision(bg, repo, shas[0], nil)
	check(t, err)
	equal(t, string(r.Files["a.txt"].Content), "original") // replacement objects are ignored
	equal(t, r.Masked, []string{".env"})
	equal(t, []int{int(r.Files["a.txt"].Mode), int(r.Files["run.sh"].Mode)}, []int{0o644, 0o755})
	if _, err := os.Lstat(flag); err == nil {
		t.Error("something ran")
	}
	for _, sha := range []string{"main", "HEAD", shas[0][:12], ""} {
		_, err := ReadRevision(bg, repo, sha, nil)
		refused(t, err, "revision_not_pinned")
	}
	_, err = ReadRevision(bg, repo, git("rev-parse", shas[0]+"^{tree}"), nil)
	refused(t, err, "revision_not_commit")
	_, err = ReadRevision(bg, repo, strings.Repeat("0", 40), nil)
	refused(t, err, "git_read_failed")
	check(t, os.Symlink("/etc/passwd", filepath.Join(repo.Dir, "link")))
	git("add", "link")
	git("commit", "-qm", "link")
	_, err = ReadRevision(bg, repo, git("rev-parse", "HEAD"), nil)
	refused(t, err, "tree_entry_unsupported")
}
