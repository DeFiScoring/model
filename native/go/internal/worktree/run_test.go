package worktree

import (
	"context"
	json "encoding/json/v2"
	"errors"
	"fmt"
	"maps"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/orchestration"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

type object = map[string]any

// runner is a stand-in for the isolated runner with the same messages. It works in a directory of its own without any isolation, so it only
// fits a test.
type runner struct {
	w      *world
	work   func(ctx context.Context, dir string) error
	answer func(object) // changes the answer
	mu     sync.Mutex
	asked  []object
}

func (w *world) runner(work func(ctx context.Context, dir string) error) *runner {
	return &runner{w: w, work: work}
}

func (r *runner) Call(ctx context.Context, command string, in, out any) error {
	v, err := wire.Generic(in)
	if err != nil || command != "run" {
		return wire.Fail(wire.Usage, "unknown_command")
	}
	q := v.(object)
	r.mu.Lock()
	r.asked = append(r.asked, q)
	r.mu.Unlock()
	base, err := ReadRevision(ctx, r.w.repo, q["base_sha"].(string), r.w.m.LeaveOut)
	if err != nil {
		return err
	}
	var changes []Change
	b, _ := wire.Canonical(q["changes"])
	if err := wire.Decode(b, &changes); err != nil {
		return err
	}
	start := overlay(base.Files, changes)
	if q["tree_digest"] != TreeDigest(start) {
		return wire.Fail(wire.Refused, "tree_mismatch")
	}
	dir := r.w.t.TempDir()
	root, err := os.OpenRoot(dir)
	if err != nil {
		return err
	}
	defer func() { _ = root.Close() }()
	if err := writeTree(ctx, root, start); err != nil {
		return err
	}
	if err := r.work(ctx, dir); err != nil {
		return err
	}
	a := object{
		"status": "completed", "code": nil, "exit_code": 0, "exit_signal": nil, "stdout": "done", "stderr": "", "truncated": false, "receipt": object{"base_sha": base.SHA}, "tree_digest": TreeDigest(start),
		"fencing_token": nil, "left_out": object{"credentials": len(base.Masked), "protected": 0}, "changes": nil, "changes_digest": nil,
	}
	if l, ok := q["lease"].(object); ok {
		a["fencing_token"] = l["fencing_token"]
	}
	if q["return_changes"] == true {
		made, err := Harvest(ctx, dir, start, HarvestOptions{})
		if err != nil {
			return err
		}
		a["changes"], a["changes_digest"] = made, wire.MustDigest(made)
	}
	if r.answer != nil {
		r.answer(a)
	}
	b, err = wire.Canonical(a)
	if err != nil {
		return err
	}
	return wire.Decode(b, out)
}

// inTree runs fn with an open tree of a task.
func (w *world) inTree(id string, fn func(ctx context.Context, j *orchestration.Job, tree *Tree)) {
	w.t.Helper()
	w.add(id)
	err := w.with(id, "wt."+id, writer, time.Minute, func(ctx context.Context, j *orchestration.Job) {
		tree, err := w.m.Open(ctx, j, w.repo)
		check(w.t, err)
		fn(ctx, j, tree)
	})
	if !errors.Is(err, errStop) {
		w.t.Fatal(err)
	}
}

func sh(line string) Command { return Command{Argv: []string{"/bin/sh", "-c", line}} }

func TestOneJobStartsWithWhatTheOneBeforeLeft(t *testing.T) {
	t.Parallel()
	w := newWorld(t)
	w.inTree("a", func(ctx context.Context, j *orchestration.Job, tree *Tree) {
		put(t, tree.Dir, "own.txt", 0o644, []byte("of this program"))
		first := w.runner(func(_ context.Context, dir string) error {
			// A folder takes the name of a file, and a file the name of a folder.
			check(t, os.Remove(filepath.Join(dir, "a.txt")))
			put(t, dir, "a.txt/x", 0o755, []byte("x"))
			check(t, os.RemoveAll(filepath.Join(dir, "src")))
			put(t, dir, "src", 0o644, []byte("s"))
			return nil
		})
		r, err := tree.Execute(ctx, first, sh("first"))
		check(t, err)
		equal(t, len(r.Changes), 4)
		second := w.runner(func(_ context.Context, dir string) error {
			for name, want := range map[string]string{"a.txt/x": "x", "src": "s", "own.txt": "of this program"} {
				if b, err := os.ReadFile(filepath.Join(dir, name)); err != nil || string(b) != want {
					t.Error(name, string(b), err)
				}
			}
			put(t, dir, "n", 0o644, nil)
			return nil
		})
		forget := sh("second")
		forget.Forget, forget.Dir, forget.Limits = true, "/work/sub", map[string]int64{"wall_ms": 5}
		r, err = tree.Execute(ctx, second, forget)
		check(t, err)
		equal(t, r.Changes == nil && r.ChangesDigest == nil, true)
		if _, err := os.Lstat(filepath.Join(tree.Dir, "n")); err == nil {
			t.Error("a change was kept")
		}
		s, l := j.Session(), j.WriteLease()
		q := second.asked[0]
		equal(t, len(q["changes"].([]any)), 5)
		delete(q, "changes")
		delete(q, "tree_digest")
		equal(t, q, object{
			"session": s.Token, "actor": s.Actor, "task_id": "task.a", "purpose": s.Purpose, "lease": object{"worktree_id": "wt.a", "fencing_token": l.Token}, "base_sha": w.sha,
			"argv": []string{"/bin/sh", "-c", "second"}, "cwd": "/work/sub", "limits": object{"wall_ms": 5}, "return_changes": false,
		})
		done, err := tree.Finish(ctx, HarvestOptions{})
		check(t, err)
		names := []string{}
		for _, c := range done.Files {
			names = append(names, c.Path)
		}
		equal(t, names, []string{"a.txt", "a.txt/x", "own.txt", "src", "src/b.txt"})
	})
	// Only the runner asks for the right to execute.
	for _, c := range w.fake.Calls("authorize") {
		equal(t, c.Action.Operation, "worktree_write")
	}
	w.empty()
}

func TestAnAnswerForSomethingElseChangesNothing(t *testing.T) {
	t.Parallel()
	w := newWorld(t)
	made := func(c ...object) func(object) {
		return func(a object) { a["changes"], a["changes_digest"] = c, wire.MustDigest(c) }
	}
	text := func(p, body string) object { return object{"path": p, "mode": "100644", "content": body} }
	many := []object{}
	for i := range 51 {
		many = append(many, text(fmt.Sprint("m", i), "x"))
	}
	set := func(k string, v any) func(object) { return func(a object) { a[k] = v } }
	for _, x := range []struct {
		code   string
		answer func(object)
	}{
		{"job_for_something_else", set("tree_digest", strings.Repeat("0", 64))}, {"job_for_something_else", set("fencing_token", 99)}, {"job_for_something_else", set("fencing_token", nil)},
		{"job_for_something_else", set("receipt", object{"base_sha": strings.Repeat("0", 40)})}, {"job_for_something_else", set("receipt", nil)},
		{"answer_malformed", set("status", "")}, {"answer_malformed", set("changes_digest", strings.Repeat("0", 64))}, {"answer_malformed", set("changes_digest", nil)}, {"answer_malformed", set("changes", nil)},
		{"output_path_refused", made(text("../x", "x"))}, {"output_path_refused", made(text("/etc/x", "x"))}, {"output_path_refused", made(text(".env", "x"))}, {"output_path_left_out", made(text("e/HoldOut/x", "x"))},
		{"output_path_left_out", made(text("own/x", "x"))}, {"answer_malformed", made(text("b", "1"), text("b", "2"))}, {"answer_malformed", made(object{"path": "b", "mode": "120000", "content": "a.txt"})},
		{"answer_malformed", made(object{"path": "b", "mode": nil, "content": "x"})}, {"answer_malformed", made(object{"path": "unknown", "mode": nil, "content": nil})}, {"output_binary", made(text("b", "a\x00"))},
		{"output_too_large", made(many...)}, {"output_too_large", made(text("b", strings.Repeat("x", maxBytes+1)))},
	} {
		w2 := newWorld(t)
		w2.m.LeaveOut = []string{"own/"}
		w2.inTree("a", func(ctx context.Context, _ *orchestration.Job, tree *Tree) {
			r := w2.runner(edit(t))
			r.answer = x.answer
			_, err := tree.Execute(ctx, r, sh("x"))
			refused(t, err, x.code)
			done, err := tree.Finish(ctx, HarvestOptions{})
			check(t, err)
			equal(t, len(done.Files), 0)
		})
	}
	w.inTree("b", func(ctx context.Context, _ *orchestration.Job, tree *Tree) {
		// Two files that cannot both exist. The tree is gone after that.
		r := w.runner(edit(t))
		r.answer = made(text("n", "x"), text("n/x", "x"))
		_, err := tree.Execute(ctx, r, sh("x"))
		refused(t, err, "worktree_not_written")
		_, err = tree.Finish(ctx, HarvestOptions{})
		refused(t, err, "worktree_closed")
		w.empty()
	})
}

// The runner answers well, but the task was taken away while the job ran.
func TestAJobThatOutlivedItsLeaseChangesNothing(t *testing.T) {
	t.Parallel()
	w := newWorld(t)
	w.add("a")
	ran := make(chan struct{})
	err := w.with("a", "wt.a", writer, time.Minute, func(ctx context.Context, j *orchestration.Job) {
		defer close(ran)
		tree, err := w.m.Open(ctx, j, w.repo)
		check(t, err)
		_, err = tree.Execute(ctx, w.runner(func(ctx context.Context, dir string) error {
			_, err := w.store.Cancel(bg, "task.a", lead, wall())
			return errors.Join(err, edit(t)(ctx, dir))
		}), sh("x"))
		refused(t, err, "lease_lost")
		if b, err := os.ReadFile(filepath.Join(tree.Dir, "a.txt")); err != nil || string(b) != "a\n" {
			t.Error("the late result was taken over", string(b), err)
		}
	})
	<-ran
	if err == nil {
		t.Error("the run ended well")
	}
}

func TestAJobThatFailedIsAResultAndNoSuccess(t *testing.T) {
	t.Parallel()
	w := newWorld(t)
	for i, x := range []struct {
		code string
		exit any
		name any
		stat string
		kept int
	}{{"", 0, nil, "completed", 3}, {"command_failed", 3, nil, "completed", 3}, {"command_failed", nil, nil, "completed", 3}, {"output_limit", nil, "output_limit", "limit", 0}, {"halted", nil, "halted", "cancelled", 0}, {"job_not_completed", 0, nil, "refused", 0}} {
		w.inTree(string(rune('a'+i)), func(ctx context.Context, _ *orchestration.Job, tree *Tree) {
			r := w.runner(edit(t))
			r.answer = func(a object) { a["status"], a["code"], a["exit_code"] = x.stat, x.name, x.exit }
			got, err := tree.Execute(ctx, r, sh("x"))
			check(t, err)
			if code := wire.CodeOf(got.Err()); got.Err() == nil && x.code != "" || got.Err() != nil && code != x.code {
				t.Errorf("%v: %v", x, got.Err())
			}
			done, err := tree.Finish(ctx, HarvestOptions{})
			check(t, err)
			equal(t, len(done.Files), x.kept)
		})
	}
}

// sharedList is the list of the index. The runner and the Python readers are tested with it as well. The other paths show where the runner's
// rule differs from a rule for all letters or for ordinary code.
func sharedList(t *testing.T) (held, open []string) {
	t.Helper()
	b, err := os.ReadFile("../index/testdata/evaluation-paths.v1.json")
	check(t, err)
	var v struct {
		Held []string `json:"held"`
		Open []string `json:"open"`
		More []string `json:"assistant"`
	}
	check(t, json.Unmarshal(b, &v))
	if len(v.Held) < 94 || len(v.Open) < 28 || len(v.More) < 9 {
		t.Fatal("the list is too short")
	}
	return append(v.Held, "src/evaluation/x.mjs", "Docs/evaluation/x.md", "answer-keyx.md", "y/BLIND/x"), slices.Concat(v.Open, v.More, []string{"y/blind"})
}

func TestATreeLeavesOutTheSharedList(t *testing.T) {
	t.Parallel()
	held, open := sharedList(t)
	for _, p := range held {
		equal(t, []any{p, Hidden(p, nil)}, []any{p, true})
	}
	for _, p := range append(open, "an\u017fwers/x", "b\u0130ind/x") {
		equal(t, []any{p, Hidden(p, nil), Hidden(p, []string{p})}, []any{p, false, true})
	}
}

// sharedCommit holds every path of the shared list that a commit for the runner can have.
func sharedCommit(t *testing.T) (repo gitread.Repo, sha string, open []string) {
	t.Helper()
	held, open := sharedList(t)
	files := map[string]string{}
	for _, p := range held {
		if !strings.Contains(p, `\`) {
			files[p] = "canary"
		}
	}
	for _, p := range open {
		files[p] = "fine"
	}
	repo, _, shas := synthetic(t, files)
	return repo, shas[0], open
}

func TestACommitShowsTheOpenPathsOfTheSharedList(t *testing.T) {
	t.Parallel()
	repo, sha, open := sharedCommit(t)
	r, err := ReadRevision(bg, repo, sha, nil)
	check(t, err)
	slices.Sort(open)
	equal(t, slices.Sorted(maps.Keys(r.Files)), open)
	// The runner has the same digest: a_commit_shows_the_open_paths_of_the_shared_list in dsi-isolation. With another one it refuses every job.
	equal(t, TreeDigest(r.Files), "b39b5ef5b5b7c1ddd4de97b3239b3cd247a33b71156d65f50a93b8519d6a89d9")
	// The runner refuses a commit with a path that it cannot use, whether the path would be left out or not.
	for _, p := range []string{`eval\a.md`, `x\a.md`, "eval/\u00fc.md"} {
		repo, _, shas := synthetic(t, map[string]string{p: "canary"})
		_, err := ReadRevision(bg, repo, shas[0], nil)
		refused(t, err, "tree_path_unsupported")
	}
}

// A copy of a hidden file is as secret as the file. Nobody may write over it either, because nobody was told that it is there.
func TestACopyOfAHiddenFileReachesNobody(t *testing.T) {
	t.Parallel()
	w := newWorld(t)
	repo, _, shas := synthetic(t, map[string]string{
		"a.txt": "a", "eval/x": "canary", "docs/copy": "canary", "eval/none": "", "none": "", "own/y": "host", "y": "host", "eval/.env": "SYNTHETIC=1", "env.txt": "SYNTHETIC=1",
	})
	w.repo, w.sha, w.m.LeaveOut = repo, shas[0], []string{"own/"}
	w.inTree("a", func(ctx context.Context, _ *orchestration.Job, tree *Tree) {
		// The rule for bytes is about evaluation content. A file with a secret name is never read, so it is compared with nothing, as in the runner.
		equal(t, tree.Masked, []string{"docs/copy", "eval/.env", "eval/none", "eval/x", "own/y"})
		_, err := tree.Execute(ctx, w.runner(func(_ context.Context, dir string) error {
			return errors.Join(os.Mkdir(filepath.Join(dir, "docs"), 0o700), os.WriteFile(filepath.Join(dir, "docs/copy"), []byte("x"), 0o600))
		}), Command{Argv: []string{"true"}})
		refused(t, err, "output_path_left_out")
	})
}

func TestHiddenFoldersReachNobodyAndCannotBeMade(t *testing.T) {
	t.Parallel()
	w := newWorld(t)
	repo, _, shas := synthetic(t, map[string]string{"a.txt": "a", "eval/HoldOut/x": "canary", "blind/x": "canary", "own/x": "canary", "owned/x": "fine", ".env": "SYNTHETIC=1"})
	w.repo, w.sha, w.m.LeaveOut = repo, shas[0], []string{"own/"}
	w.inTree("a", func(ctx context.Context, _ *orchestration.Job, tree *Tree) {
		equal(t, tree.Masked, []string{".env", "blind/x", "eval/HoldOut/x", "own/x"})
		_, err := tree.Execute(ctx, w.runner(func(_ context.Context, dir string) error {
			_, err := os.Lstat(filepath.Join(dir, "owned/x"))
			return err
		}), sh("x"))
		check(t, err)
		put(t, tree.Dir, "own/new", 0o644, []byte("x"))
		_, err = tree.Execute(ctx, w.runner(edit(t)), sh("x"))
		refused(t, err, "output_path_left_out")
		_, err = tree.Finish(ctx, HarvestOptions{})
		refused(t, err, "output_path_left_out")
	})
	w.empty()
}

// A verifier has a session of its own and no lease. It gets the result of a candidate and no files.
func TestAVerifierRunsACandidateWithoutALease(t *testing.T) {
	t.Parallel()
	w := newWorld(t)
	base, err := ReadRevision(bg, w.repo, w.sha, nil)
	check(t, err)
	s := bridge.Session{Token: "token", Actor: bridge.Actor{ID: "actor.v", Role: "test-simulation-engineer", Kind: "tool"}, Purpose: "verify", Task: "task.a"}
	mode, body := "100644", "b"
	patch := []Change{{"a.txt", &mode, &body}, {Path: "gone.txt"}}
	seen := []int{}
	r := w.runner(func(_ context.Context, dir string) error {
		names, err := os.ReadDir(dir)
		check(t, err)
		seen = append(seen, len(names))
		put(t, dir, "report", 0o644, []byte("x"))
		return nil
	})
	got, err := Check(bg, r, s, base, patch, sh("test"), nil)
	check(t, err)
	check(t, got.Err())
	equal(t, []any{len(got.Changes), r.asked[0]["lease"], r.asked[0]["session"], r.asked[0]["return_changes"]}, []any{0, nil, "token", false})
	for code, c := range map[string]Change{"output_path_refused": {Path: "../x"}, "output_path_left_out": {"blind/x", &mode, &body}, "answer_malformed": {Path: "nothing"}} {
		_, err = Check(bg, r, s, base, []Change{c}, sh("test"), nil)
		refused(t, err, code)
	}
	r.answer = func(a object) { a["fencing_token"] = 1 }
	_, err = Check(bg, r, s, base, nil, Command{}, nil)
	refused(t, err, "job_for_something_else")
	equal(t, r.asked[1]["argv"], []string{})
	equal(t, seen, []int{2, 3})
	equal(t, len(w.fake.Calls("")), 0) // Go asked for nothing
}
