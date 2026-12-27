package worktree

import (
	"context"
	"errors"
	"io/fs"
	"maps"
	"os"
	"path"
	"regexp"
	"slices"
	"strings"
	"unicode/utf8"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// RunCommand is the command of the isolated runner (#115). The runner itself asks the authority for each job. This package has no right to
// execute anything and asks for none.
const RunCommand = "run"

// evaluation names the paths with cases or answers that no agent may see. They are the rules of the runner (is_evaluation in dsi-isolation),
// word for word, for lower case. With any other rule the digests of the trees differ, and the runner refuses the job.
var evaluation = regexp.MustCompile(`(^|/)(held[-_]?outs?|hold[-_]?outs?|eval[-_]answers|blind|evals?|evaluations?|answers|answer[-_]keys?)/` +
	`|(^|/)answer-key[^/]*$|(^|/)(answer_keys?|eval[-_]answers)([^/a-z][^/]*)?$` +
	`|(^|/)(held[-_]?outs?|hold[-_]?outs?|blind|answers|answer[-_]keys?|eval[-_]answers)[-_.](v?[0-9]+|sets?|data|cases?)/` +
	`|^tools/intel/(bench|replay/data)/` +
	`|(^|/)eval(uation)?s?[-_](sets?|data(sets?)?|cases?|tasks?)(/|\.(jsonl?|csv|tsv|ya?ml|md|txt)$)`)

// lower changes ASCII letters only, as the runner does. Another letter that looks the same is another name.
func lower(s string) string {
	b := []byte(s)
	for i, c := range b {
		if 'A' <= c && c <= 'Z' {
			b[i] = c + 'a' - 'A'
		}
	}
	return string(b)
}

// Hidden tells whether a path is left out of every tree, because of its name or because it is below one of the folders of the host.
func Hidden(p string, leaveOut []string) bool {
	return evaluation.MatchString(lower(strings.TrimPrefix(p, "docs/evaluation/"))) || slices.ContainsFunc(leaveOut, func(f string) bool {
		f = strings.TrimSuffix(f, "/")
		return p == f || strings.HasPrefix(p, f+"/")
	})
}

// Command is one program with its arguments, and never a shell line. The program is a full path inside the jail.
type Command struct {
	Argv   []string
	Dir    string           // below /work, which it is without a value
	Limits map[string]int64 // as the runner names them. It has defaults, and refuses a wall_ms (60000) that is not below the time limit of the message
	Forget bool             // leaves the tree as it was, for example after a test run that writes many files
}

// Result is what the runner says about one job. Err tells whether the command did what it should.
type Result struct {
	Status        string         `json:"status"`
	Code          *string        `json:"code"`
	ExitCode      *int64         `json:"exit_code"`
	ExitSignal    *int64         `json:"exit_signal"`
	Stdout        string         `json:"stdout"` // raw text of an untrusted program
	Stderr        string         `json:"stderr"`
	Truncated     bool           `json:"truncated"`
	Receipt       map[string]any `json:"receipt"`
	TreeDigest    string         `json:"tree_digest"`
	FencingToken  *int64         `json:"fencing_token"`
	LeftOut       map[string]any `json:"left_out"`
	Changes       []Change       `json:"changes"`
	ChangesDigest *string        `json:"changes_digest"`
}

// Err is nil only when the command ran to its end with exit code 0.
func (r Result) Err() error {
	switch {
	case r.Status != "completed" && r.Code != nil && *r.Code != "":
		return wire.Fail(wire.Refused, *r.Code)
	case r.Status != "completed":
		return wire.Fail(wire.Refused, "job_not_completed")
	case r.ExitCode == nil || *r.ExitCode != 0:
		return wire.Fail(wire.Refused, "command_failed")
	}
	return nil
}

// job is one request. It names no folder of the host.
type job struct {
	session bridge.Session
	lease   *bridge.WriteLease // nil for somebody who only looks
	base    Revision
	changes []Change
	command Command
}

// overlay returns the files after some changes.
func overlay(base map[string]File, changes []Change) map[string]File {
	out := map[string]File{}
	maps.Copy(out, base)
	for _, c := range changes {
		if c.Content == nil {
			delete(out, c.Path)
			continue
		}
		f := File{0o644, wire.SHA256Hex([]byte(*c.Content)), []byte(*c.Content)}
		if *c.Mode == "100755" {
			f.Mode = 0o755
		}
		out[c.Path] = f
	}
	return out
}

// checkChanges looks at changes that another program sent, as strictly as Harvest looks at a directory.
func checkChanges(changes []Change, start map[string]File, leaveOut []string) error {
	seen, size := map[string]bool{}, 0
	for _, c := range changes {
		_, known := start[c.Path]
		switch {
		case CheckRelativePath(c.Path) != "":
			return wire.Fail(wire.Refused, "output_path_refused")
		case Hidden(c.Path, leaveOut):
			return wire.Fail(wire.Refused, "output_path_left_out")
		case seen[c.Path], (c.Mode == nil) != (c.Content == nil), c.Mode == nil && !known, c.Mode != nil && *c.Mode != "100644" && *c.Mode != "100755":
			return wire.Fail(wire.Unavailable, "answer_malformed")
		case c.Content != nil && (strings.IndexByte(*c.Content, 0) >= 0 || !utf8.ValidString(*c.Content)):
			return wire.Fail(wire.Refused, "output_binary", c.Path)
		}
		if seen[c.Path] = true; c.Content != nil {
			size += len(*c.Content)
		}
	}
	if len(changes) > maxFiles || size > maxBytes {
		return tooLarge()
	}
	return nil
}

// ask sends one job. The answer counts only for the tree, the lease and the changes that it names itself.
func ask(ctx context.Context, runner bridge.Caller, j job, leaveOut []string) (Result, error) {
	if runner == nil {
		return Result{}, wire.Fail(wire.Unavailable, "runner_not_connected")
	}
	start := overlay(j.base.Files, j.changes)
	tree := TreeDigest(start)
	input := map[string]any{
		"session": j.session.Token, "actor": j.session.Actor, "task_id": j.session.Task, "purpose": j.session.Purpose, "lease": nil, "base_sha": j.base.SHA, "tree_digest": tree,
		"changes": j.changes, "argv": j.command.Argv, "cwd": "/work", "limits": map[string]int64{}, "return_changes": !j.command.Forget,
	}
	if j.changes == nil {
		input["changes"] = []Change{}
	}
	if j.command.Argv == nil {
		input["argv"] = []string{}
	}
	if j.command.Dir != "" {
		input["cwd"] = j.command.Dir
	}
	if j.command.Limits != nil {
		input["limits"] = j.command.Limits
	}
	if j.lease != nil {
		input["lease"] = map[string]any{"worktree_id": j.lease.Worktree, "fencing_token": j.lease.Token}
	}
	var r Result
	if err := runner.Call(ctx, RunCommand, input, &r); err != nil {
		return Result{}, err
	}
	if r.TreeDigest != tree || r.Receipt["base_sha"] != j.base.SHA || (r.FencingToken == nil) != (j.lease == nil) || j.lease != nil && *r.FencingToken != j.lease.Token {
		return Result{}, wire.Fail(wire.Refused, "job_for_something_else")
	}
	if r.Status == "" || (r.ChangesDigest == nil) != j.command.Forget || j.command.Forget && r.Changes != nil {
		return Result{}, wire.Fail(wire.Unavailable, "answer_malformed")
	}
	if !j.command.Forget {
		if sum, err := wire.Digest(append([]Change{}, r.Changes...)); err != nil || sum != *r.ChangesDigest {
			return Result{}, wire.Fail(wire.Unavailable, "answer_malformed")
		}
	}
	return r, checkChanges(r.Changes, start, leaveOut)
}

// Check runs a command on a commit with changes, for somebody who only looks: a verifier with a session of its own and without a lease.
// Nothing of the run is kept except the result. leaveOut holds the same folders as the host gives to the runner.
func Check(ctx context.Context, runner bridge.Caller, s bridge.Session, base Revision, changes []Change, c Command, leaveOut []string) (Result, error) {
	c.Forget = true
	if err := checkChanges(changes, base.Files, leaveOut); err != nil {
		return Result{}, err
	}
	return ask(ctx, runner, job{s, nil, base, changes, c}, leaveOut)
}

// Execute has the runner do one command on a copy of the tree, and takes over what it changed. The runner asks the authority for this job
// with the session and the lease of the attempt, and ends it with the lease. A job that ended early or failed is a Result without an error,
// see Err, and changes nothing here unless its command ran to the end.
func (t *Tree) Execute(ctx context.Context, runner bridge.Caller, c Command) (Result, error) {
	done, err := t.use(false)
	if err != nil {
		return Result{}, err
	}
	defer done()
	if err := t.job.Covered(ctx); err != nil {
		return Result{}, err
	}
	changes, err := t.changes(ctx, HarvestOptions{})
	if err != nil {
		return Result{}, err
	}
	lease := t.job.WriteLease()
	r, err := ask(ctx, runner, job{t.job.Session(), &lease, t.base, changes, c}, t.m.LeaveOut)
	if err == nil {
		err = t.job.Covered(ctx) // the job took time
	}
	if err != nil {
		return Result{}, err
	}
	if r.Status != "completed" || len(r.Changes) == 0 {
		return r, nil
	}
	if err := apply(t.Dir, r.Changes); err != nil {
		// Half of the changes are no tree.
		t.mu.Lock()
		t.closed = true
		t.mu.Unlock()
		return Result{}, errors.Join(wire.Fail(wire.Unavailable, "worktree_not_written"), t.drop())
	}
	return r, nil
}

// changes are the present ones of the directory.
func (t *Tree) changes(ctx context.Context, o HarvestOptions) ([]Change, error) {
	changes, err := Harvest(ctx, t.Dir, t.base.Files, o)
	if err != nil {
		return nil, err
	}
	if slices.ContainsFunc(changes, func(c Change) bool { return Hidden(c.Path, t.m.LeaveOut) }) {
		return nil, wire.Fail(wire.Refused, "output_path_left_out")
	}
	return changes, nil
}

// apply writes checked changes into a directory in which nobody else works. Files that go come first, because a folder can take their name.
func apply(dir string, changes []Change) error {
	root, err := os.OpenRoot(dir)
	if err != nil {
		return err
	}
	defer func() { _ = root.Close() }()
	for _, c := range changes {
		// What stays in the way of a new file makes the write fail.
		if err := root.Remove(c.Path); err != nil && c.Content == nil && !errors.Is(err, fs.ErrNotExist) {
			return err
		}
		for p := path.Dir(c.Path); c.Content == nil && p != "." && root.Remove(p) == nil; p = path.Dir(p) { // only an empty one goes
		}
	}
	return writeTree(context.Background(), root, overlay(nil, changes))
}
