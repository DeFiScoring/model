// Package repair takes a failing test to a sealed and reviewed candidate patch, or to an explained stop.
//
// The result is a proposal. Nothing here writes to a repository, a branch or GitHub, and nothing here approves a patch.
// The repository under repair holds JavaScript with node:test. Its tests run through a Toolchain in a disposable copy.
package repair

import (
	"fmt"
	"slices"
	"strings"
	"unicode/utf8"

	"github.com/DeFiScoring/model/native/go/internal/evalpath"
	"github.com/DeFiScoring/model/native/go/internal/jsre"
	"github.com/DeFiScoring/model/native/go/internal/orchestration"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Hunk replaces the base lines [From, To) with Lines.
type Hunk struct {
	From  int      `json:"from"`
	To    int      `json:"to"`
	Lines []string `json:"lines"`
}

// lines cuts after every line feed. An empty text has no line.
func lines(text string) []string {
	if text == "" {
		return nil
	}
	out := strings.SplitAfter(text, "\n")
	if out[len(out)-1] == "" {
		out = out[:len(out)-1]
	}
	return out
}

// maxCells bounds the table of the comparison. A larger middle part counts as one change.
const maxCells = 4_000_000

// Hunks lists the changed regions between two texts.
func Hunks(before, after string) []Hunk {
	a, b := lines(before), lines(after)
	s := 0
	for s < len(a) && s < len(b) && a[s] == b[s] {
		s++
	}
	e := 0
	for e < len(a)-s && e < len(b)-s && a[len(a)-1-e] == b[len(b)-1-e] {
		e++
	}
	x, y := a[s:len(a)-e], b[s:len(b)-e]
	if len(x)*len(y) > maxCells {
		return []Hunk{{s, s + len(x), y}}
	}
	// Longest common subsequence of the middle part.
	w := len(y) + 1
	t := make([]uint32, (len(x)+1)*w)
	for i := len(x) - 1; i >= 0; i-- {
		for j := len(y) - 1; j >= 0; j-- {
			if x[i] == y[j] {
				t[i*w+j] = t[(i+1)*w+j+1] + 1
			} else {
				t[i*w+j] = max(t[(i+1)*w+j], t[i*w+j+1])
			}
		}
	}
	out := []Hunk{}
	same := func(i, j int) bool { return i < len(x) && j < len(y) && x[i] == y[j] }
	for i, j := 0, 0; i < len(x) || j < len(y); {
		if same(i, j) {
			i++
			j++
			continue
		}
		h := Hunk{From: s + i, Lines: []string{}}
		for (i < len(x) || j < len(y)) && !same(i, j) {
			if j >= len(y) || i < len(x) && t[(i+1)*w+j] >= t[i*w+j+1] {
				i++
			} else {
				h.Lines = append(h.Lines, y[j])
				j++
			}
		}
		h.To = s + i
		out = append(out, h)
	}
	return out
}

// ApplyHunks makes the changes in a text. Regions that overlap are refused.
func ApplyHunks(before string, list []Hunk) (string, error) {
	l := lines(before)
	list = slices.Clone(list)
	slices.SortStableFunc(list, func(p, q Hunk) int {
		if p.From != q.From {
			return p.From - q.From
		}
		return p.To - q.To
	})
	var out strings.Builder
	at := 0
	for _, h := range list {
		if h.From < at {
			return "", wire.Fail(wire.Usage, "overlapping_hunks")
		}
		if h.To < h.From || h.To > len(l) {
			return "", wire.Fail(wire.Usage, "hunk_outside_the_text")
		}
		for _, s := range l[at:h.From] {
			out.WriteString(s)
		}
		for _, s := range h.Lines {
			out.WriteString(s)
		}
		at = h.To
	}
	for _, s := range l[at:] {
		out.WriteString(s)
	}
	return out.String(), nil
}

const contextLines = 3

// Unified is a diff that `git apply` accepts. A nil before means a new file.
func Unified(path string, before *string, after string) string {
	old := deref(before)
	a, list := lines(old), Hunks(old, after)
	if len(list) == 0 {
		return ""
	}
	var groups [][]Hunk
	for _, h := range list {
		if n := len(groups); n > 0 && h.From-groups[n-1][len(groups[n-1])-1].To <= contextLines*2 {
			groups[n-1] = append(groups[n-1], h)
		} else {
			groups = append(groups, []Hunk{h})
		}
	}
	var out, body strings.Builder
	put := func(sign, l string) {
		body.WriteString(sign)
		body.WriteString(l)
		if !strings.HasSuffix(l, "\n") {
			body.WriteString("\n\\ No newline at end of file\n")
		}
	}
	if before == nil {
		fmt.Fprintf(&out, "diff --git a/%s b/%s\nnew file mode 100644\n--- /dev/null\n+++ b/%s\n", path, path, path)
	} else {
		fmt.Fprintf(&out, "diff --git a/%s b/%s\n--- a/%s\n+++ b/%s\n", path, path, path, path)
	}
	shift := 0
	for _, g := range groups {
		from, to := max(0, g[0].From-contextLines), min(len(a), g[len(g)-1].To+contextLines)
		at, added, removed := from, 0, 0
		body.Reset()
		for _, h := range g {
			for ; at < h.From; at++ {
				put(" ", a[at])
			}
			for ; at < h.To; at++ {
				put("-", a[at])
				removed++
			}
			for _, l := range h.Lines {
				put("+", l)
				added++
			}
		}
		for ; at < to; at++ {
			put(" ", a[at])
		}
		oldN, newN := to-from, to-from+added-removed
		oldAt, newAt := from, from+shift
		if oldN > 0 {
			oldAt++
		}
		if newN > 0 {
			newAt++
		}
		fmt.Fprintf(&out, "@@ -%d,%d +%d,%d @@\n%s", oldAt, oldN, newAt, newN, body.String())
		shift += added - removed
	}
	return out.String()
}

// ChangedLines counts added and removed lines.
func ChangedLines(before, after string) int {
	n := 0
	for _, h := range Hunks(before, after) {
		n += h.To - h.From + len(h.Lines)
	}
	return n
}

// Files that decide whether a patch is good. A patch that touches one of them could approve itself.
var verifierRules = compileAll("i",
	`(?:^|\/)(?:test|tests|__tests__)\/`, `\.(?:test|spec)\.[cm]?[jt]sx?$`, `^\.github\/`, `(?:^|\/)package(?:-lock)?\.json$`, `(?:^|\/)\.npmrc$`, `(?:^|\/)eslint\.config\.`, `^contracts\/`,
	`(?:^|\/)(?:tsconfig[^/]*|jsconfig)\.json$`, `(?:^|\/)(?:vitest|vite|jest|mocha|playwright|babel|c8|nyc)\.config\.`, `(?:^|\/)\.(?:eslintrc|mocharc|babelrc|c8rc|nycrc)(?:\.|$)`, `(?:^|\/)(?:fixtures?|__snapshots__)\/`, `^scripts\/(?:check|test|verify|lint|ci)\b`)

func compileAll(flags string, patterns ...string) []*jsre.RE {
	out := make([]*jsre.RE, len(patterns))
	for i, p := range patterns {
		out[i] = jsre.Compile(p, flags)
	}
	return out
}

func anyMatch(rules []*jsre.RE, text string) bool {
	return slices.ContainsFunc(rules, func(re *jsre.RE) bool { return re.Test(text) })
}

// IsVerifier tells whether a file judges the code: a test, a fixture, a contract or the configuration of a check.
func IsVerifier(path string) bool { return anyMatch(verifierRules, path) }

// Tree holds the files of one commit by path. A text holds the exact bytes, also when they are not UTF-8.
type Tree struct {
	Commit string
	Files  map[string]string
	Blobs  map[string]string
	Modes  map[string]string
}

// PatchFile is one changed or new file with its complete new text.
type PatchFile struct {
	Path         string  `json:"path"`
	BeforeBlob   *string `json:"before_blob"` // null for a new file
	Mode         string  `json:"mode"`
	After        string  `json:"after"`
	ChangedLines int     `json:"changed_lines"`
	Diff         string  `json:"diff"`
}

// Patch is a dsi.patch.v1. Its digest names these exact bytes.
type Patch struct {
	Schema  string      `json:"schema"`
	Repo    string      `json:"repo"`
	BaseSHA string      `json:"base_sha"`
	Files   []PatchFile `json:"files"`
}

// Digest is the SHA-256 of the canonical patch.
func (p Patch) Digest() (string, error) { return wire.Digest(p) }

// WholeQuestion starts the question that belongs to every patch. No list of checks shows that nothing else changed, so somebody must read the change.
const WholeQuestion = "Did you read the whole change?"

// Use says that one file uses another one. To is empty when the edge leads to no file.
type Use struct{ From, To string }

// WholeChange asks a person to read the change and names the files that use it. uses is empty when nobody has an index.
func WholeChange(files []PatchFile, uses []Use) string {
	var changed, users []string
	for _, f := range files {
		if !IsVerifier(f.Path) {
			changed = append(changed, f.Path)
		}
	}
	for _, u := range uses {
		if slices.Contains(changed, u.To) && !slices.Contains(changed, u.From) && !slices.Contains(users, u.From) && !IsVerifier(u.From) {
			users = append(users, u.From)
		}
	}
	slices.SortFunc(users, wire.Compare)
	some := func(l []string) string {
		if len(l) > 5 {
			return fmt.Sprintf("%s and %d more", strings.Join(l[:5], ", "), len(l)-5)
		}
		return strings.Join(l, ", ")
	}
	where, who := "test files only", ""
	if len(changed) > 0 {
		where = some(changed)
	}
	if len(users) > 0 {
		who = some(users) + plural(len(users), " uses it and was", " use it and were") + " not compared with the old code. "
	}
	return WholeQuestion + " It is in " + where + ". " + who + "Checks and tests cannot show that nothing else changed."
}

func plural(n int, one, many string) string {
	if n > 1 {
		return many
	}
	return one
}

// clearPath is false for a path with an empty part, "." or "..", a backslash or a control character.
func clearPath(p string) bool {
	for part := range strings.SplitSeq(p, "/") {
		if part == "" || part == "." || part == ".." {
			return false
		}
	}
	return !strings.ContainsFunc(p, func(r rune) bool { return r < 0x20 || r == 0x7f || r == '\\' })
}

// MakePatch builds the patch document. A nil text would remove the file. A patch can only change or add files, so that is refused, and a rename with it.
func MakePatch(repo, base string, tree Tree, changes map[string]*string) (Patch, error) {
	out := Patch{Schema: "dsi.patch.v1", Repo: repo, BaseSHA: base, Files: []PatchFile{}}
	for _, path := range sortedKeys(changes) {
		after := changes[path]
		switch {
		case !clearPath(path):
			return Patch{}, wire.Fail(wire.Refused, "patch_path_unclear")
		case after == nil:
			return Patch{}, wire.Fail(wire.Refused, "patch_deletes_a_file")
		case !utf8.ValidString(*after) || !utf8.ValidString(tree.Files[path]) || !utf8.ValidString(path):
			return Patch{}, wire.Fail(wire.Refused, "patch_of_a_binary_file")
		}
		before := lookup(tree.Files, path)
		if before != nil && *before == *after {
			continue
		}
		out.Files = append(out.Files, PatchFile{Path: path, BeforeBlob: lookup(tree.Blobs, path), Mode: modeOf(tree, path), After: *after, ChangedLines: ChangedLines(deref(before), *after), Diff: Unified(path, before, *after)})
	}
	return out, nil
}

func modeOf(t Tree, path string) string {
	if m, ok := t.Modes[path]; ok {
		return m
	}
	return "100644"
}

// Candidate is the same change as the independent verifier of #18 takes it: complete files on a pinned base.
type Candidate struct {
	Repo    string          `json:"repo"`
	BaseSHA string          `json:"base_sha"`
	Files   []CandidateFile `json:"files"`
}

// CandidateFile is one complete file of a Candidate.
type CandidateFile struct {
	Path    string `json:"path"`
	Mode    string `json:"mode"`
	Content string `json:"content"`
}

// Candidate returns the change without what Go derived from it.
func (p Patch) Candidate() Candidate {
	c := Candidate{p.Repo, p.BaseSHA, []CandidateFile{}}
	for _, f := range p.Files {
		c.Files = append(c.Files, CandidateFile{f.Path, f.Mode, f.After})
	}
	return c
}

func writes(s orchestration.Scope, path string) bool {
	return wire.InScope(path, s.Write) && !wire.InScope(path, s.Exclude)
}

// Limits are the parts of a task that a patch must respect.
type Limits struct {
	TaskID  string
	Repo    string
	BaseSHA string
	Scope   orchestration.Scope
	Budget  orchestration.Budget
}

// LimitsOf takes them from a task.
func LimitsOf(t orchestration.Task) Limits {
	return Limits{t.ID, t.Target.Repo, t.Target.BaseSHA, t.Scope, t.Budget}
}

var testDir = jsre.Compile(`(?:^|\/)tests?\/`, "")

// PatchProblems lists the reasons to refuse a patch before anything runs.
func PatchProblems(patch Patch, task Limits, tree Tree) []string {
	found := map[string]bool{}
	add := func(when bool, code string) {
		if when {
			found[code] = true
		}
	}
	add(patch.BaseSHA != task.BaseSHA || patch.Repo != task.Repo, "patch_for_another_revision")
	add(len(patch.Files) == 0, "empty_patch")
	add(int64(len(patch.Files)) > task.Budget.MaxFiles, "too_many_files")
	n, seen, held := 0, map[string]bool{}, evalpath.Paths(tree.Files)
	for _, f := range patch.Files {
		before, blob := lookup(tree.Files, f.Path), lookup(tree.Blobs, f.Path)
		n += ChangedLines(deref(before), f.After)
		add(seen[f.Path], "file_named_twice")
		seen[f.Path] = true
		add(!writes(task.Scope, f.Path), "outside_write_scope")
		add(held[f.Path] || Restricted(f.Path), "restricted_file")
		add((f.BeforeBlob == nil) != (blob == nil) || deref(f.BeforeBlob) != deref(blob), "stale_file")
		add(f.Mode != modeOf(tree, f.Path), "changes_file_mode")
		add(f.Diff != Unified(f.Path, before, f.After), "diff_does_not_match_content")
		// A new regression test is allowed. A change to anything that already judges the code is not.
		add(IsVerifier(f.Path) && (f.BeforeBlob != nil || !testDir.Test(f.Path)), "edit_to_verifier")
	}
	add(int64(n) > task.Budget.MaxChangedLines, "too_many_lines")
	return sortedKeys(found)
}

// Patched returns the files with the patch in place. The tree stays as it is.
func Patched(tree Tree, patch Patch) map[string]string {
	files := make(map[string]string, len(tree.Files)+len(patch.Files))
	for p, t := range tree.Files {
		files[p] = t
	}
	for _, f := range patch.Files {
		files[f.Path] = f.After
	}
	return files
}
