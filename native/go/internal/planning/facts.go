package planning

import (
	"bytes"
	"context"
	"slices"
	"strings"
	"sync"

	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// maxKeptBytes bounds the file contents that stay in memory for citations.
const maxKeptBytes = 64 << 20

// blobStore keeps contents that were read once, because each citation needs the exact bytes again.
type blobStore struct {
	git   gitread.Repo
	mu    sync.Mutex
	known map[string][]byte
	size  int
}

func (s *blobStore) keep(blobs map[string][]byte) {
	s.mu.Lock()
	defer s.mu.Unlock()
	for oid, b := range blobs {
		if _, ok := s.known[oid]; !ok && s.size+len(b) <= maxKeptBytes {
			s.known[oid] = b
			s.size += len(b)
		}
	}
}

func (s *blobStore) get(ctx context.Context, oid string) ([]byte, error) {
	s.mu.Lock()
	b, ok := s.known[oid]
	s.mu.Unlock()
	if ok {
		return b, nil
	}
	read, err := s.git.ReadBlobs(ctx, []string{oid})
	if err != nil {
		return nil, err
	}
	s.keep(read)
	return read[oid], nil
}

// memo remembers the answers of Git for one revision. Objects never change, so an answer stays right.
type memo[V any] struct {
	mu    sync.Mutex
	known map[string]V
}

func (m *memo[V]) get(key string, f func() (V, error)) (V, error) {
	m.mu.Lock()
	v, ok := m.known[key]
	m.mu.Unlock()
	if ok {
		return v, nil
	}
	v, err := f()
	if err != nil {
		return v, err
	}
	m.mu.Lock()
	defer m.mu.Unlock()
	if m.known == nil {
		m.known = map[string]V{}
	}
	m.known[key] = v
	return v, nil
}

// Facts are what planning knows about one revision, with lookups that read Git again. Those are not part of the digest.
// Facts are safe for concurrent use.
type Facts struct {
	Data   FactsData
	Digest string

	git       gitread.Repo
	blobs     blobStore
	held      map[string]bool // blobs with evaluation content, which are read under no name
	all       []string        // every path of the tree, sorted
	paths     []string        // the paths that planning reads, sorted
	bySymbol  map[string][]int
	position  map[string]int
	undoing   []int
	movedFrom map[string]bool
	removed   map[string]bool
	ancestors memo[map[string]bool]
	inside    memo[*bool]
	then      memo[blobThen]
}

func (f *Facts) prepare() (err error) {
	f.bySymbol, f.position, f.movedFrom, f.removed = map[string][]int{}, map[string]int{}, map[string]bool{}, map[string]bool{}
	for i, s := range f.Data.Symbols {
		f.bySymbol[s.Name] = append(f.bySymbol[s.Name], i)
		if last := s.Name[strings.LastIndexByte(s.Name, '.')+1:]; last != s.Name {
			f.bySymbol[last] = append(f.bySymbol[last], i)
		}
	}
	for i, c := range f.Data.Commits {
		f.position[c.SHA] = i
		if len(c.Reverts) > 0 || len(c.RevertsPulls) > 0 {
			f.undoing = append(f.undoing, i)
		}
		for _, x := range c.Files {
			switch x.Status {
			case "R":
				f.movedFrom[*x.Previous] = true
			case "D":
				f.removed[x.Path] = true
			}
		}
	}
	if f.Digest, err = wire.Digest(f.Data); err != nil {
		return wire.Fail(wire.Failed, "facts_not_canonical")
	}
	return nil
}

func (f *Facts) symbols(name string) []Symbol {
	var out []Symbol
	for _, i := range f.bySymbol[name] {
		out = append(out, f.Data.Symbols[i])
	}
	return out
}

func folder(path string) string {
	if strings.HasSuffix(path, "/") {
		return path
	}
	return path + "/"
}

// within are the paths of a sorted list that start with a prefix. They stand next to each other.
func within(list []string, prefix string) []string {
	from, _ := slices.BinarySearchFunc(list, prefix, wire.Compare)
	to := from
	for to < len(list) && strings.HasPrefix(list[to], prefix) {
		to++
	}
	return list[from:to]
}

// Under are the files of a scope: an exact path, or a directory.
func (f *Facts) Under(scope string) []string {
	if _, ok := f.Data.Files[scope]; ok {
		return []string{scope}
	}
	return within(f.paths, folder(scope))
}

// Exists tells whether the revision holds a path, also one that planning does not read.
func (f *Facts) Exists(path string) bool {
	if _, ok := slices.BinarySearchFunc(f.all, path, wire.Compare); ok {
		return true
	}
	prefix := folder(path)
	from, _ := slices.BinarySearchFunc(f.all, prefix, wire.Compare)
	return from < len(f.all) && strings.HasPrefix(f.all[from], prefix)
}

// renamed is the path today of a file that was renamed after a commit, or after any commit when since is "". It is "" when it
// was not, or when another file took its old name.
func (f *Facts) renamed(path, since string) string {
	if !f.movedFrom[path] {
		return ""
	}
	from := len(f.Data.Commits)
	if since != "" {
		i, ok := f.position[since]
		if !ok {
			return ""
		}
		from = i
	}
	p, moved := path, false
	for _, c := range slices.Backward(f.Data.Commits[:from]) {
		for _, x := range c.Files {
			switch {
			case x.Status == "R" && *x.Previous == p:
				p, moved = x.Path, true
			case x.Path == p && x.Status == "D":
				return ""
			case since == "" && moved && x.Path == path && x.Status != "D":
				return ""
			}
		}
	}
	if _, ok := f.Data.Files[p]; !moved || !ok {
		return ""
	}
	return p
}

// left tells whether history shows that a path was here and went away.
func (f *Facts) left(path string) bool { return f.removed[path] || f.movedFrom[path] }

// covered tells whether every later commit was read, so that a missing revert means that there is none.
func (f *Facts) covered(sha string) bool {
	_, ok := f.position[sha]
	return ok || !slices.Contains(f.Data.Gaps, "history_truncated")
}

func cancelled(err error) bool { return wire.CodeOf(err) == "cancelled" }

// contains is true, false, or nil when the commit is not in this clone. One Git process answers for all commits of the history.
func (f *Facts) contains(ctx context.Context, sha string) (*bool, error) {
	known, err := f.ancestors.get("", func() (map[string]bool, error) {
		b, _, err := f.git.Read(ctx, nil, nil, "rev-list", f.Data.Commit)
		if err != nil {
			return nil, err
		}
		return setOf(strings.Split(string(b), "\n")), nil
	})
	if err != nil {
		return nil, err
	}
	yes := true
	if shaForm.MatchString(sha) && known[sha] {
		return &yes, nil
	}
	return f.inside.get(sha, func() (*bool, error) {
		full, err := f.git.ResolveCommit(ctx, sha)
		ok := err == nil && full == sha
		if ok {
			ok, err = f.git.IsAncestor(ctx, sha, f.Data.Commit)
		}
		if cancelled(err) {
			return nil, err
		}
		if err != nil {
			return nil, nil
		}
		return &ok, nil
	})
}

// revertOf is the commit that undid this one and still stands, or "". A revert can itself be reverted, any number of times.
func (f *Facts) revertOf(sha string, pull int) string {
	var find func(target string, number, before int) string
	find = func(target string, number, before int) string {
		for _, i := range f.undoing {
			if i >= before {
				break
			}
			c := &f.Data.Commits[i]
			hit := slices.Contains(c.Reverts, target) || number > 0 && slices.ContainsFunc(c.RevertsPulls, func(r PullRef) bool {
				return r.Number == number && (r.Repo == nil || sameRepo(*r.Repo, f.Data.Repo))
			})
			if !hit {
				continue
			}
			own := 0
			if c.Pull != nil {
				own = *c.Pull
			}
			if find(c.SHA, own, i) == "" {
				return c.SHA
			}
		}
		return ""
	}
	before, ok := f.position[sha]
	if !ok {
		before = len(f.Data.Commits)
	}
	return find(sha, pull, before)
}

// blobThen is the blob of a path at another commit. known is false when that commit is not in this clone.
type blobThen struct {
	known bool
	blob  string
}

func (f *Facts) blobAt(ctx context.Context, sha, path string) (blobThen, error) {
	return f.then.get(sha+":"+path, func() (blobThen, error) {
		commit, err := f.git.ResolveCommit(ctx, sha)
		if cancelled(err) {
			return blobThen{}, err
		}
		if err != nil {
			return blobThen{}, nil
		}
		b, code, err := f.git.Read(ctx, nil, []int{0, 1, 128}, "rev-parse", "--verify", "--quiet", "--end-of-options", commit+":"+path)
		if err != nil {
			return blobThen{}, err
		}
		if code != 0 {
			return blobThen{known: true}, nil
		}
		return blobThen{true, strings.TrimSpace(string(b))}, nil
	})
}

// citation cites bytes of a file at the revision.
func (f *Facts) citation(path, blob string, b []byte, start, stop int) (*Source, error) {
	line := func(n int) int { return 1 + bytes.Count(b[:n], []byte{'\n'}) }
	c := &Citation{Schema: "dsi.citation.v1", Kind: "git", Repo: f.Data.Repo, Commit: f.Data.Commit, Path: path, Blob: blob, StartLine: line(start), EndLine: line(stop - 1), StartByte: start, EndByte: stop, SpanSHA256: wire.SHA256Hex(b[start:stop])}
	if err := wire.AssertContract("citation", c); err != nil {
		return nil, err
	}
	return &Source{Git: c}, nil
}

func (f *Facts) content(ctx context.Context, path string) (string, []byte, error) {
	x, ok := f.Data.Files[path]
	if !ok {
		return "", nil, wire.Fail(wire.Usage, "path_not_in_revision")
	}
	b, err := f.blobs.get(ctx, x.Blob)
	return x.Blob, b, err
}

// Cite makes a Citation for a span of the decoded text of a file, or for its first line. It is nil when the text cannot be cited.
func (f *Facts) Cite(ctx context.Context, path string, span *Span) (*Source, error) {
	blob, b, err := f.content(ctx, path)
	if err != nil {
		return nil, err
	}
	text := decodeText(b)
	if len(b) == 0 || len(text) != len(b) {
		return nil, nil
	}
	start, stop := 0, len(b)
	if span != nil {
		start = len(cutUnits(text, span.Start))
		stop = len(cutUnits(text, span.End))
	} else if n := bytes.IndexByte(b, '\n'); n >= 0 {
		stop = max(1, n)
	}
	if stop <= start {
		return nil, nil
	}
	return f.citation(path, blob, b, start, stop)
}

// CiteBytes makes a Citation for a byte span of the code index.
func (f *Facts) CiteBytes(ctx context.Context, path string, span ByteSpan) (*Source, error) {
	blob, b, err := f.content(ctx, path)
	if err != nil {
		return nil, err
	}
	if span.Start < 0 || span.End <= span.Start || span.End > len(b) {
		return nil, nil
	}
	return f.citation(path, blob, b, span.Start, span.End)
}

// Check is "" when a citation still resolves in this repository, otherwise a reason.
func (f *Facts) Check(ctx context.Context, c *Citation) (string, error) {
	if c.Repo != f.Data.Repo {
		return "other_repository", nil
	}
	then, err := f.blobAt(ctx, c.Commit, c.Path)
	if err != nil {
		return "", err
	}
	if !then.known {
		return "commit_not_available", nil
	}
	if then.blob != c.Blob {
		return "blob_mismatch", nil
	}
	if f.held[c.Blob] || Excluded(c.Path) {
		return "path_not_read_by_planning", nil
	}
	b, err := f.blobs.get(ctx, c.Blob)
	if err != nil {
		return "", err
	}
	if c.StartByte < 0 || c.StartByte > c.EndByte || c.EndByte > len(b) || wire.SHA256Hex(b[c.StartByte:c.EndByte]) != c.SpanSHA256 {
		return "span_mismatch", nil
	}
	return "", nil
}

// sourceProblem is "" when a source still says the same, otherwise a reason.
func sourceProblem(ctx context.Context, src Source, s *Snapshot, facts func(repo string) *Facts) (string, error) {
	if src.Git == nil {
		if s == nil {
			s = &Snapshot{}
		}
		return s.LocatorProblem(src.GitHub), nil
	}
	if wire.AssertContract("citation", src.Git) != nil {
		return "bad_citation", nil
	}
	f := facts(src.Git.Repo)
	if f == nil {
		return "repository_not_available", nil
	}
	return f.Check(ctx, src.Git)
}
