package worktree

import (
	"context"
	"errors"
	"io/fs"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"sync"
	"syscall"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/orchestration"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// OpExecute is the operation that the authority grants before each execution.
const OpExecute = "sandbox_execute"

// Manager keeps the trees below one private directory: <name>/lease.json and <name>/<token>. The name is a digest of the worktree ID.
// Each lease has a directory of its own, so a late worker of an older lease never writes into the tree of the next one.
type Manager struct{ dir string }

// NewManager uses a directory, for example wire.StoreDir("worktrees", env). It creates it when it does not exist.
func NewManager(dir string) (*Manager, error) {
	if !filepath.IsAbs(dir) {
		return nil, wire.Fail(wire.Usage, "state_dir_not_absolute")
	}
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return nil, wire.Fail(wire.Unavailable, "state_dir_not_writable")
	}
	return &Manager{dir}, nil
}

// journal says whose tree this is. It is written before the tree, so a crash in between is noticed.
type journal struct {
	Schema   string `json:"schema"`
	Worktree string `json:"worktree"`
	Task     string `json:"task"`
	Holder   string `json:"holder"`
	Token    int64  `json:"token"` // of the store. The higher one is the newer lease
	Right    int64  `json:"right"` // token of the authority
	BaseSHA  string `json:"base_sha"`
}

const journalSchema = "dsi.worktree-lease.v1"

var nameForm = regexp.MustCompile(`^[0-9a-f]{32}$`)

func (m *Manager) place(worktree string) string {
	return filepath.Join(m.dir, wire.MustDigest(worktree)[:32])
}

// readJournal is nil when there is none, or when a crash left an unfinished one.
func readJournal(dir string) *journal {
	b, err := os.ReadFile(filepath.Join(dir, "lease.json"))
	if err != nil {
		return nil
	}
	var j journal
	if wire.Decode(b, &j) != nil || j.Schema != journalSchema {
		return nil
	}
	return &j
}

func writeJournal(dir string, j journal) error {
	b, err := wire.Canonical(j)
	if err != nil {
		return err
	}
	f, err := os.CreateTemp(dir, "lease.*.new")
	if err != nil {
		return err
	}
	_, err = f.Write(b)
	if err = errors.Join(err, f.Sync(), f.Close()); err == nil {
		err = os.Rename(f.Name(), filepath.Join(dir, "lease.json"))
	}
	if err != nil {
		_ = os.Remove(f.Name())
		return err
	}
	return syncDir(dir)
}

func syncDir(dir string) error {
	d, err := os.Open(dir)
	if err != nil {
		return err
	}
	return errors.Join(d.Sync(), d.Close())
}

// lock is for the short moments in which a tree is made or removed. The kernel gives it back after a crash.
func (m *Manager) lock(place string) (free func(), err error) {
	f, err := os.OpenFile(place+".lock", os.O_CREATE|os.O_RDWR|syscall.O_NOFOLLOW, 0o600)
	if err != nil {
		return nil, wire.Fail(wire.Unavailable, "state_dir_not_writable")
	}
	if err := syscall.Flock(int(f.Fd()), syscall.LOCK_EX|syscall.LOCK_NB); err != nil {
		_ = f.Close()
		return nil, wire.Fail(wire.Refused, "workspace_busy")
	}
	// Unlocked first: a process that was just started can still hold a copy of the file for a moment.
	return func() { _ = syscall.Flock(int(f.Fd()), syscall.LOCK_UN); _ = f.Close() }, nil
}

// remove deletes a directory, also when a command took away the right to write in it. It follows no link.
func remove(dir string) error {
	err := os.RemoveAll(dir)
	if err == nil {
		return nil
	}
	_ = filepath.WalkDir(dir, func(p string, d fs.DirEntry, _ error) error {
		if d != nil && d.IsDir() {
			_ = os.Chmod(p, 0o700) //nolint:gosec // a directory needs the x bit
		}
		return nil
	})
	if os.RemoveAll(dir) != nil {
		return wire.Fail(wire.Unavailable, "worktree_not_removed")
	}
	return nil
}

// Tree is the directory of one lease. Its methods refuse after Finish or Abandon.
type Tree struct {
	Dir        string // absolute. Files only, without a Git directory
	BaseDigest string
	Masked     []string // files of the commit that were left out because of their names

	m      *Manager
	job    *orchestration.Job
	place  string
	token  int64
	base   map[string]File
	mu     sync.Mutex
	busy   bool
	closed bool
}

// Open writes the files of the task's commit into a new directory for the lease that the job holds.
// A tree of an older lease is removed. A tree of this or a newer lease is a refusal.
func (m *Manager) Open(ctx context.Context, job *orchestration.Job, repo gitread.Repo) (*Tree, error) {
	if err := job.Covered(ctx); err != nil {
		return nil, err
	}
	rev, err := ReadRevision(ctx, repo, job.Task.Target.BaseSHA)
	if err != nil {
		return nil, err
	}
	place := m.place(job.Worktree())
	free, err := m.lock(place)
	if err != nil {
		return nil, err
	}
	defer free()
	if old := readJournal(place); old != nil {
		switch {
		case old.Token > job.Token:
			return nil, wire.Fail(wire.Refused, "lease_not_current")
		case old.Token == job.Token:
			return nil, wire.Fail(wire.Refused, "workspace_busy")
		}
	}
	if err := remove(place); err != nil {
		return nil, err
	}
	// Under the lock, so nobody with a newer lease was here in the meantime.
	if err := job.Covered(ctx); err != nil {
		return nil, err
	}
	t := &Tree{Dir: filepath.Join(place, strconv.FormatInt(job.Token, 10)), BaseDigest: TreeDigest(rev.Files), Masked: rev.Masked, m: m, job: job, place: place, token: job.Token, base: rev.Files}
	err = os.Mkdir(place, 0o700)
	if err == nil {
		err = writeJournal(place, journal{journalSchema, job.Worktree(), job.Task.ID, job.Holder(), job.Token, job.WriteLease().Token, rev.SHA})
	}
	if err == nil {
		err = os.Mkdir(t.Dir, 0o700)
	}
	if err == nil {
		err = writeTree(ctx, t.Dir, rev.Files)
	}
	if err != nil {
		_ = remove(place)
		var typed *wire.Error
		if errors.As(err, &typed) {
			return nil, typed
		}
		if ctx.Err() != nil {
			return nil, wire.Fail(wire.Unavailable, "cancelled")
		}
		return nil, wire.Fail(wire.Unavailable, "worktree_not_written")
	}
	return t, nil
}

// use marks the tree as busy for one operation. The last one also closes it.
func (t *Tree) use(final bool) (done func(), err error) {
	t.mu.Lock()
	defer t.mu.Unlock()
	switch {
	case t.closed:
		return nil, wire.Fail(wire.Refused, "worktree_closed")
	case t.busy:
		return nil, wire.Fail(wire.Refused, "workspace_busy")
	}
	t.busy, t.closed = true, final
	return func() { t.mu.Lock(); defer t.mu.Unlock(); t.busy = false }, nil
}

// Execution is what the isolated runner gets. It must check the lease itself, too: this program only prepared the directory.
type Execution struct {
	Lease      bridge.WriteLease `json:"lease"`
	Directory  string            `json:"directory"`
	BaseSHA    string            `json:"base_sha"`
	BaseDigest string            `json:"base_digest"`
	Request    any               `json:"request"`
}

// Execute has the runner do one request in the tree: only with a grant for exactly this request, and only while the lease holds.
// The context of a step ends when the lease is lost, and then the call ends too. Nothing outside of the tree can have changed,
// so after a failure the tree is thrown away and the attempt is repeated.
func (t *Tree) Execute(ctx context.Context, runner bridge.Caller, key string, request, out any) error {
	done, err := t.use(false)
	if err != nil {
		return err
	}
	defer done()
	if runner == nil {
		return wire.Fail(wire.Unavailable, "runner_not_connected")
	}
	settle, err := t.job.Authorize(ctx, OpExecute, key, []string{"worktree/"}, map[string]any{"base": t.BaseDigest, "request": request})
	if err != nil {
		return err
	}
	defer settle()
	if err := runner.Call(ctx, OpExecute, Execution{t.job.WriteLease(), t.Dir, t.job.Task.Target.BaseSHA, t.BaseDigest, request}, out); err != nil {
		return err
	}
	return t.job.Covered(ctx)
}

// Output is what a finished tree hands over.
type Output struct {
	BaseSHA      string   `json:"base_sha"`
	Files        []Change `json:"files"`
	FilesDigest  string   `json:"files_digest"`
	FencingToken int64    `json:"fencing_token"` // of the authority
}

// Finish checks the directory and hands the changes over, when the authority still accepts output of this lease.
// It always removes the tree, except when an operation still runs in it.
func (t *Tree) Finish(ctx context.Context, o HarvestOptions) (Output, error) {
	done, err := t.use(true)
	if err != nil {
		return Output{}, err
	}
	defer done()
	files, err := Harvest(ctx, t.Dir, t.base, o)
	if err == nil {
		err = t.job.Accept(ctx)
	}
	if gone := t.drop(); err == nil {
		err = gone
	}
	if err != nil {
		return Output{}, err
	}
	return Output{t.job.Task.Target.BaseSHA, files, wire.MustDigest(files), t.job.WriteLease().Token}, nil
}

// Abandon removes the tree without looking at it. A second call does nothing.
func (t *Tree) Abandon() error {
	done, err := t.use(true)
	if wire.CodeOf(err) == "worktree_closed" {
		return nil
	}
	if err != nil {
		return err
	}
	defer done()
	return t.drop()
}

// drop removes the tree of this lease, and never the one of a newer lease.
func (t *Tree) drop() error {
	free, err := t.m.lock(t.place)
	if err != nil {
		return err // somebody with a newer lease is removing it now
	}
	defer free()
	if j := readJournal(t.place); j == nil || j.Token != t.token {
		return nil
	}
	return remove(t.place)
}

// Sweep removes the trees that no lease covers any more, for example after a crash. It returns the removed and the kept names.
func (m *Manager) Sweep(ctx context.Context, s *orchestration.Store, now int64) (removed, kept []string, err error) {
	entries, err := os.ReadDir(m.dir)
	if err != nil {
		return nil, nil, wire.Fail(wire.Unavailable, "state_dir_not_readable")
	}
	for _, e := range entries {
		if !e.IsDir() && filepath.Ext(e.Name()) == ".lock" {
			continue // an empty file. Removing it could give the lock to two processes
		}
		if !e.IsDir() || !nameForm.MatchString(e.Name()) {
			return removed, kept, wire.Fail(wire.Unavailable, "state_dir_unexpected")
		}
		gone, err := m.sweepOne(ctx, s, filepath.Join(m.dir, e.Name()), now)
		if err != nil {
			return removed, kept, err
		}
		if gone {
			removed = append(removed, e.Name())
		} else {
			kept = append(kept, e.Name())
		}
	}
	return removed, kept, nil
}

func (m *Manager) sweepOne(ctx context.Context, s *orchestration.Store, place string, now int64) (gone bool, err error) {
	free, err := m.lock(place)
	if wire.CodeOf(err) == "workspace_busy" {
		return false, nil // somebody is making it
	}
	if err != nil {
		return false, err
	}
	defer free()
	if j := readJournal(place); j != nil {
		err := s.Covers(ctx, j.Task, j.Worktree, j.Holder, j.Token, now)
		switch wire.CodeOf(err) {
		case "lease_lost", "unknown_task", "store_rolled_back":
		default:
			if err != nil {
				return false, err // the store did not answer, so nobody knows
			}
			return false, nil
		}
	}
	return true, remove(place)
}
