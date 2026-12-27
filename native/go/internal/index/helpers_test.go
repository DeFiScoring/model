package index

import (
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/gitread"
)

// testRepo is a synthetic Git repository. Its author and dates are fixed, so commit IDs are the same in every run.
type testRepo struct {
	t    testing.TB
	repo gitread.Repo
}

func newRepo(t testing.TB) *testRepo {
	r := &testRepo{t, gitread.Repo{Dir: t.TempDir()}}
	r.git("init", "-q", "-b", "main")
	return r
}

func (r *testRepo) git(args ...string) string {
	r.t.Helper()
	cmd := exec.Command("git", append([]string{"-C", r.repo.Dir}, args...)...)
	cmd.Env = []string{
		"PATH=" + os.Getenv("PATH"), "HOME=/nonexistent", "GIT_CONFIG_NOSYSTEM=1", "GIT_CONFIG_GLOBAL=/dev/null",
		"GIT_AUTHOR_NAME=Synthetic", "GIT_AUTHOR_EMAIL=synthetic@example.invalid", "GIT_AUTHOR_DATE=2026-01-01T00:00:00Z",
		"GIT_COMMITTER_NAME=Synthetic", "GIT_COMMITTER_EMAIL=synthetic@example.invalid", "GIT_COMMITTER_DATE=2026-01-01T00:00:00Z",
	}
	out, err := cmd.CombinedOutput()
	if err != nil {
		r.t.Fatalf("git %v: %v\n%s", args, err, out)
	}
	return strings.TrimSpace(string(out))
}

type tree map[string]any

// commit writes files and commits them. nil deletes a file, and {"link": target} makes a link.
func (r *testRepo) commit(files tree) string {
	r.t.Helper()
	for name, content := range files {
		path := filepath.Join(r.repo.Dir, name)
		err := os.MkdirAll(filepath.Dir(path), 0o755)
		switch c := content.(type) {
		case nil:
			err = os.RemoveAll(path)
		case string:
			err = os.WriteFile(path, []byte(c), 0o644)
		case map[string]any:
			err = os.Symlink(c["link"].(string), path)
		}
		if err != nil {
			r.t.Fatal(err)
		}
	}
	r.git("add", "-A")
	r.git("commit", "-q", "--allow-empty", "--no-verify", "-m", "change")
	return r.git("rev-parse", "HEAD")
}
