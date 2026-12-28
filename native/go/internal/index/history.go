package index

import (
	"context"
	"slices"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/githubsnapshot"
	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// HistoryLimits bounds the commits that are read and the length of each list. Since is a UTC time in milliseconds, 0 for no bound.
type HistoryLimits struct {
	Commits int
	Since   int64
	List    int
	Workers int
}

// DefaultHistory is the usual limit.
var DefaultHistory = HistoryLimits{Commits: 2000, List: 20}

const (
	minTogether  = 3  // files that changed together less often are not listed
	bulkCommit   = 30 // a commit with more files, such as a rename of a directory, says little about any two of them
	subjectLimit = 200
)

// HistoryGap says why an answer can lack something. Count is the number of commits or files that it concerns.
type HistoryGap struct {
	Count  int    `json:"count"`
	Reason string `json:"reason"`
}

// HistoryScope says what was read. Complete is true only when every reachable commit was read.
type HistoryScope struct {
	Commit      string       `json:"commit"`
	CommitLimit int          `json:"commit_limit"`
	Commits     int          `json:"commits_read"`
	Complete    bool         `json:"complete"`
	Gaps        []HistoryGap `json:"gaps"`
	Merges      int          `json:"merges_read"`
	Repo        string       `json:"repo"`
	Schema      string       `json:"schema"`
	Since       *string      `json:"since"`
}

// FileCommit is one commit that touched a file. Name is the name of the file at that time. Subject is cleaned, untrusted text,
// and nil when the commit also touched a file that the policy withholds.
type FileCommit struct {
	At          *string `json:"at"`
	Commit      string  `json:"commit"`
	Merge       bool    `json:"merge"`
	Name        string  `json:"name"`
	RenamedFrom string  `json:"renamed_from,omitzero"`
	Status      string  `json:"status"`
	Subject     *string `json:"subject"`
}

// Companion is a file that changed in the same commits. Changes counts its own commits.
type Companion struct {
	Changes  int    `json:"changes"`
	Path     string `json:"path"`
	Together int    `json:"together"`
}

// FileHistory is the history of one file, also when the question named a symbol in it. ElsewhereSameName counts commits that touched one of the
// names but are not on the way of this file: an earlier file of that name, or a branch where the file still had its old name.
type FileHistory struct {
	Commits           []FileCommit `json:"commits"`
	Companions        []Companion  `json:"companions"`
	CompanionsLeftOut int          `json:"companions_left_out"`
	CountedChanges    int          `json:"counted_changes"`
	ElsewhereSameName int          `json:"elsewhere_same_name"`
	LeftOut           int          `json:"left_out"`
	Names             []string     `json:"names"`
	Path              string       `json:"path"`
	Symbol            string       `json:"symbol,omitzero"`
	Total             int          `json:"total"`
}

// LastChange is the newest commit read that touched a file. Commit is nil when there is none, and the gaps say why.
type LastChange struct {
	At     *string `json:"at"`
	Commit *string `json:"commit"`
	Path   string  `json:"path"`
	Status string  `json:"status,omitzero"`
}

// Pair is two files that changed in the same commits. It is a count and no dependency.
type Pair struct {
	A        string `json:"a"`
	AChanges int    `json:"a_changes"`
	B        string `json:"b"`
	BChanges int    `json:"b_changes"`
	Together int    `json:"together"`
}

// HistoryOverview is the history of the whole repository, for the files of the index.
type HistoryOverview struct {
	HistoryScope
	Digest       string       `json:"digest,omitzero"`
	LastChanges  []LastChange `json:"last_changes"`
	Pairs        []Pair       `json:"pairs"`
	PairsLeftOut int          `json:"pairs_left_out"`
}

// FilesHistory is the history of the files that a question named.
type FilesHistory struct {
	HistoryScope
	Digest string        `json:"digest,omitzero"`
	Files  []FileHistory `json:"files"`
}

// History is what was read of the commits up to the commit of an index.
type History struct {
	x       *Index
	limits  HistoryLimits
	commits []gitread.Commit
	rules   *Rules
	held    map[string]bool // files of the index that are evaluation material, also under another name
	scope   HistoryScope
	counted []int // commits that count for files that change together
	bulk    int
	changes map[string]int // counted commits for each file
}

// ReadHistory reads the commits up to the commit of an index. It reads Git objects only.
func ReadHistory(ctx context.Context, repo gitread.Repo, x *Index, l HistoryLimits) (*History, error) {
	if l.List < 1 || l.List > 10_000 {
		return nil, wire.Fail(wire.Usage, "bad_limit")
	}
	commits, err := repo.History(ctx, x.Commit, gitread.HistoryOptions{MaxCommits: l.Commits, Since: (l.Since + 999) / 1000, Workers: l.Workers})
	if err != nil {
		return nil, err
	}
	rules, err := DefaultPolicy().Compile()
	if err != nil {
		return nil, err
	}
	h := &History{x: x, limits: l, commits: commits, rules: rules, held: map[string]bool{}, changes: map[string]int{}}
	for _, e := range x.Excluded {
		h.held[e.Path] = e.Reason == heldOut
	}
	h.scope = HistoryScope{Schema: "dsi.code-history.v1", Repo: x.Repo, Commit: x.Commit, CommitLimit: l.Commits, Gaps: []HistoryGap{}}
	if l.Since > 0 {
		s := wire.FormatUTC(l.Since)
		h.scope.Since = &s
	}
	states := map[gitread.State]int{}
	for i := range commits {
		c := &commits[i]
		states[c.State]++
		if c.State != gitread.Read {
			continue
		}
		h.scope.Commits++
		if len(c.Parents) > 1 {
			h.scope.Merges++
			continue
		}
		if len(c.Touched) > bulkCommit {
			h.bulk++
			continue
		}
		h.counted = append(h.counted, i)
		for _, p := range h.present(c) {
			h.changes[p]++
		}
	}
	for _, g := range []HistoryGap{{states[gitread.OverLimit], "commit_limit"}, {states[gitread.TooOld], "older_than_since"}, {states[gitread.Boundary], "shallow_clone"}} {
		h.gap(g.Reason, g.Count)
	}
	h.scope.Complete = len(h.scope.Gaps) == 0
	h.gap("bulk_commits_not_counted_together", h.bulk)
	return h, nil
}

func (h *History) gap(reason string, n int) {
	if n > 0 {
		h.scope.Gaps = append(h.scope.Gaps, HistoryGap{n, reason})
	}
}

// with is the scope with the gaps of one answer.
func (h *History) with(more ...HistoryGap) HistoryScope {
	s := h.scope
	s.Gaps = slices.Clone(s.Gaps)
	for _, g := range more {
		if g.Count > 0 {
			s.Gaps = append(s.Gaps, g)
		}
	}
	return s
}

// present lists the files of a commit that the index has, each once and sorted. Files that are gone or withheld are not named.
func (h *History) present(c *gitread.Commit) []string {
	out := []string{}
	for _, t := range c.Touched {
		if _, ok := h.x.Files[t.Path]; ok {
			out = append(out, t.Path)
		}
	}
	return slices.Compact(out)
}

func when(seconds int64) *string {
	if seconds < 0 || seconds > 253_402_300_799 { // the year 9999
		return nil
	}
	s := wire.FormatUTC(seconds * 1000)
	return &s
}

// subject is nil when the commit touched a withheld file, because the text can tell what is in it.
func (h *History) subject(c *gitread.Commit) *string {
	for _, t := range c.Touched {
		if h.withheld(t.Path) || t.From != "" && h.withheld(t.From) {
			return nil
		}
	}
	s := githubsnapshot.Line(c.Subject, subjectLimit)
	return &s
}

func (h *History) withheld(path string) bool {
	why := h.rules.ExcludedPath(path)
	return why == heldOut || why == secretFile || h.held[path]
}

// Overview gives the last change of every file and the files that often change together.
func (h *History) Overview() (*HistoryOverview, error) {
	var shown shownPaths
	r := &HistoryOverview{LastChanges: []LastChange{}, Pairs: []Pair{}}
	last := map[string]LastChange{}
	for i := range h.commits {
		c := &h.commits[i]
		for _, t := range c.Touched {
			if _, ok := last[t.Path]; !ok {
				last[t.Path] = LastChange{At: when(c.Time), Commit: &c.ID, Status: t.Status}
			}
		}
	}
	unknown := 0
	for _, p := range sortedKeys(h.x.Files) {
		l, ok := last[p]
		if !ok {
			unknown++
		}
		l.Path = shown.path(p)
		r.LastChanges = append(r.LastChanges, l)
	}
	together := map[[2]string]int{}
	for _, i := range h.counted {
		files := h.present(&h.commits[i])
		for k, a := range files {
			for _, b := range files[k+1:] {
				together[[2]string{a, b}]++
			}
		}
	}
	for k, n := range together {
		if n >= minTogether {
			r.Pairs = append(r.Pairs, Pair{A: k[0], B: k[1], Together: n, AChanges: h.changes[k[0]], BChanges: h.changes[k[1]]})
		}
	}
	slices.SortFunc(r.Pairs, func(a, b Pair) int {
		if a.Together != b.Together {
			return b.Together - a.Together
		}
		if c := wire.Compare(a.A, b.A); c != 0 {
			return c
		}
		return wire.Compare(a.B, b.B)
	})
	n := min(len(r.Pairs), h.limits.List)
	r.PairsLeftOut, r.Pairs = len(r.Pairs)-n, r.Pairs[:n:n]
	for i := range r.Pairs {
		r.Pairs[i].A, r.Pairs[i].B = shown.path(r.Pairs[i].A), shown.path(r.Pairs[i].B)
	}
	r.HistoryScope = h.with(HistoryGap{unknown, "last_change_not_in_range"}, HistoryGap{shown.altered, "altered_paths"})
	var err error
	r.Digest, err = wire.Digest(r)
	return r, err
}

// place splits PATH or PATH#SYMBOL and refuses what the index does not have.
func place(x *Index, target string) (path, symbol string, err error) {
	path, symbol, _ = strings.Cut(target, "#")
	if _, ok := x.Files[path]; !ok {
		return "", "", wire.Fail(wire.Usage, "path_not_indexed")
	}
	if symbol != "" && !slices.ContainsFunc(x.Symbols, func(s SymbolAt) bool { return s.Path == path && s.Name == symbol }) {
		return "", "", wire.Fail(wire.Usage, "symbol_not_indexed")
	}
	return path, symbol, nil
}

// Files gives the history of files (PATH) or of the files of symbols (PATH#SYMBOL).
func (h *History) Files(targets []string) (*FilesHistory, error) {
	var shown shownPaths
	r := &FilesHistory{Files: []FileHistory{}}
	silent, withheld := 0, 0
	for _, t := range targets {
		path, symbol, err := place(h.x, t)
		if err != nil {
			return nil, err
		}
		f := h.follow(path, &shown)
		f.Symbol = githubsnapshot.Line(symbol, 200)
		list := h.companions(path)
		f.CountedChanges = h.changes[path]
		n := min(len(list), h.limits.List)
		f.CompanionsLeftOut, f.Companions = len(list)-n, list[:n:n]
		for i := range f.Companions {
			f.Companions[i].Path = shown.path(f.Companions[i].Path)
		}
		if f.Total == 0 {
			silent++
		}
		for _, c := range f.Commits {
			if c.Subject == nil {
				withheld++
			}
		}
		r.Files = append(r.Files, f)
	}
	r.HistoryScope = h.with(HistoryGap{silent, "files_without_a_commit_in_range"}, HistoryGap{withheld, "subjects_withheld"}, HistoryGap{shown.altered, "altered_paths"})
	var err error
	r.Digest, err = wire.Digest(r)
	return r, err
}

// follow walks from the commit of the index to its ancestors and carries the name that the file has at each commit. A certain rename changes the
// name for the parents. The commit that added the file ends the way, so an earlier file of the same name is not mixed in.
func (h *History) follow(path string, shown *shownPaths) FileHistory {
	f := FileHistory{Path: shown.path(path), Commits: []FileCommit{}}
	at := map[string][]string{h.x.Commit: {path}}
	names, on := []string{path}, map[string]bool{}
	for i := range h.commits { // children come before parents
		c := &h.commits[i]
		here := at[c.ID]
		delete(at, c.ID)
		for _, name := range here {
			before := name
			for _, t := range c.Touched {
				if t.Path != name {
					continue
				}
				if t.Status == "D" { // The name was given up here and used again later, on another way.
					continue
				}
				e := FileCommit{At: when(c.Time), Commit: c.ID, Merge: len(c.Parents) > 1, Name: shown.path(name), Status: t.Status}
				if t.From != "" {
					before, e.RenamedFrom = t.From, shown.path(t.From)
					if !slices.Contains(names, before) {
						names = append(names, before)
					}
				} else if t.Status == "A" {
					before = ""
				}
				on[c.ID] = true
				if f.Total++; f.Total <= h.limits.List {
					e.Subject = h.subject(c)
					f.Commits = append(f.Commits, e)
				}
			}
			if before == "" {
				continue
			}
			for _, p := range c.Parents {
				if !slices.Contains(at[p], before) {
					at[p] = append(at[p], before)
				}
			}
		}
	}
	f.LeftOut = f.Total - len(f.Commits)
	for i := range h.commits {
		c := &h.commits[i]
		if !on[c.ID] && slices.ContainsFunc(c.Touched, func(t gitread.Touch) bool {
			return slices.Contains(names, t.Path) || t.From != "" && slices.Contains(names, t.From)
		}) {
			f.ElsewhereSameName++
		}
	}
	f.Names = []string{}
	for _, n := range names {
		f.Names = append(f.Names, shown.path(n))
	}
	return f
}

// companions lists the files that changed at least minTogether times in the same commit as a file, the most frequent first.
func (h *History) companions(path string) []Companion {
	together := map[string]int{}
	for _, i := range h.counted {
		files := h.present(&h.commits[i])
		if !slices.Contains(files, path) {
			continue
		}
		for _, p := range files {
			if p != path {
				together[p]++
			}
		}
	}
	out := []Companion{}
	for _, p := range sortedKeys(together) {
		if together[p] >= minTogether {
			out = append(out, Companion{Path: p, Together: together[p], Changes: h.changes[p]})
		}
	}
	slices.SortStableFunc(out, func(a, b Companion) int { return b.Together - a.Together })
	return out
}
