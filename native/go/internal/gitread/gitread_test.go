package gitread

import (
	"context"
	"os"
	"os/exec"
	"path/filepath"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

func git(t *testing.T, dir string, args ...string) {
	t.Helper()
	cmd := exec.Command("git", append([]string{"-C", dir, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"}, args...)...)
	if out, err := cmd.CombinedOutput(); err != nil {
		t.Fatalf("%v %s", args, out)
	}
}

func TestReadsObjectsOnly(t *testing.T) {
	dir, ctx := t.TempDir(), context.Background()
	git(t, dir, "init", "-q")
	write := func(name, text string) {
		p := filepath.Join(dir, name)
		if err := os.MkdirAll(filepath.Dir(p), 0o755); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(p, []byte(text), 0o644); err != nil {
			t.Fatal(err)
		}
	}
	write("a/é.txt", "one\n")
	write("b", "")
	write("bad\xff", "x")
	git(t, dir, "add", "-A")
	git(t, dir, "commit", "-qm", "1")
	r := Repo{dir}
	first, err := r.ResolveCommit(ctx, "HEAD")
	if err != nil {
		t.Fatal(err)
	}
	tree, err := r.ListTree(ctx, first)
	if err != nil || len(tree) != 3 || tree[0].Path != "a/é.txt" || !tree[0].ValidPath || tree[2].Path != "badÿ" || tree[2].ValidPath || tree[1].Bytes != 0 {
		t.Fatalf("%+v %v", tree, err)
	}
	blobs, err := r.ReadBlobs(ctx, []string{tree[0].OID, tree[1].OID, tree[0].OID})
	if err != nil || string(blobs[tree[0].OID]) != "one\n" || len(blobs[tree[1].OID]) != 0 || len(blobs) != 2 {
		t.Fatalf("%q %v", blobs, err)
	}
	// The files in the work tree do not matter.
	write("a/é.txt", "changed\n")
	git(t, dir, "rm", "-q", "--cached", "b")
	git(t, dir, "commit", "-qm", "2")
	second, _ := r.ResolveCommit(ctx, "HEAD")
	ch, err := r.ChangedPaths(ctx, first, second)
	if err != nil || len(ch) != 1 || ch[0] != (Change{"D", "b"}) {
		t.Fatalf("%+v %v", ch, err)
	}
	if ok, _ := r.IsAncestor(ctx, first, second); !ok {
		t.Error("the first commit is an ancestor")
	}
	if ok, _ := r.IsAncestor(ctx, second, first); ok {
		t.Error("the second commit is no ancestor")
	}
	if b, _ := r.MergeBase(ctx, first, second); b != first {
		t.Error(b)
	}
	for rev, want := range map[string]string{"": "bad_revision", "--all": "bad_revision", "missing": "unknown_revision", tree[0].OID: "unknown_revision"} {
		if _, err := r.ResolveCommit(ctx, rev); wire.CodeOf(err) != want {
			t.Errorf("%q: %v", rev, err)
		}
	}
	for oid, want := range map[string]string{"0000000000000000000000000000000000000001": "object_missing", first: "object_missing", "HEAD": "bad_object_id"} {
		if _, err := r.ReadBlobs(ctx, []string{oid}); wire.CodeOf(err) != want {
			t.Errorf("%q: %v", oid, err)
		}
	}
	stopped, cancel := context.WithCancel(ctx)
	cancel()
	if _, err := r.ListTree(stopped, first); wire.CodeOf(err) != "cancelled" {
		t.Error(err)
	}
}
