package repair

import (
	"context"
	"slices"
	"unicode/utf8"

	"github.com/DeFiScoring/model/native/go/internal/jsre"
	"github.com/DeFiScoring/model/native/go/internal/orchestration"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Small repairs without a model. Each proposal is only a guess until the tests run, so the number of runs is bounded.

// Minimize finds a small subset that still passes, by delta debugging: no single part can be left out.
// first returns the position of the first list that passes, or -1.
func Minimize[T any](items []T, first func(lists [][]T) int) []T {
	cur := items
	for n := 2; len(cur) > 1; {
		size := (len(cur) + n - 1) / n
		chunks := slices.Collect(slices.Chunk(cur, size))
		if i := first(chunks); i >= 0 {
			cur, n = chunks[i], 2
			continue
		}
		if len(chunks) > 2 {
			rests := make([][]T, len(chunks))
			for i := range chunks {
				rests[i] = slices.Concat(slices.Concat(chunks[:i]...), slices.Concat(chunks[i+1:]...))
			}
			if i := first(rests); i >= 0 {
				cur, n = rests[i], max(2, n-1)
				continue
			}
		}
		if n >= len(cur) {
			break
		}
		n = min(len(cur), n*2)
	}
	return cur
}

// Edit is a line with one token changed.
type Edit struct {
	Rule string `json:"rule"` // property_name or operator
	Text string `json:"text"`
}

var (
	comment  = jsre.Compile(`^\s*(?:\/\/|\*|\/\*)`, "")
	property = jsre.Compile(`\b([A-Za-z_$][\w$]*):\s*([A-Za-z_$][\w$]*\??\.)([A-Za-z_$][\w$]*)\b`, "")
	swaps    = []struct {
		re *jsre.RE
		to string
	}{
		{jsre.Compile(` > (?!=)`, ""), " < "}, {jsre.Compile(` < (?!=)`, ""), " > "}, {jsre.Compile(` > (?!=)`, ""), " >= "}, {jsre.Compile(` >= `, ""), " > "}, {jsre.Compile(` < (?!=)`, ""), " <= "},
		{jsre.Compile(` <= `, ""), " < "}, {jsre.Compile(` === `, ""), " !== "}, {jsre.Compile(` !== `, ""), " === "}, {jsre.Compile(` && `, ""), " || "}, {jsre.Compile(` \|\| `, ""), " ?? "},
		{jsre.Compile(` \?\? `, ""), " || "}, {jsre.Compile(` \+ 1\b`, ""), ""}, {jsre.Compile(` - 1\b`, ""), ""},
	}
)

// LineEdits lists the one-token edits of a line. A property that is copied from one with another name comes first.
func LineEdits(line string) []Edit {
	out := []Edit{}
	if comment.Test(line) {
		return out
	}
	for _, m := range property.FindAll(line) {
		if from, to := m.Groups[3], m.Groups[1].Text; from.Text != to {
			out = append(out, Edit{"property_name", line[:from.Start] + to + line[from.End:]})
		}
	}
	for _, s := range swaps {
		for _, m := range s.re.FindAll(line) {
			out = append(out, Edit{"operator", line[:m.Start] + s.to + line[m.End:]})
		}
	}
	return out
}

// Alternative is an edit that passes the test. Nothing shows that it is the one that is meant.
type Alternative struct {
	Method  string
	Changes map[string]string
}

// Reverted counts the changed regions since the last good commit that a proposal takes back.
type Reverted struct {
	Kept int
	Of   int
}

// Proposal is one repair, or without a Method only the edits that a person must choose from.
type Proposal struct {
	Alternative
	Runs         int
	Reverted     *Reverted
	Complete     bool // false when the search stopped at its limit, so another edit can pass too
	Alternatives []Alternative
}

// Search is the input of Propose.
type Search struct {
	Name     string
	Files    map[string]string // the tree with the failing test
	Good     map[string]string // the tree of the last commit where the test passed, or nil
	TestFile string
	Target   Signature
	Known    []Signature // all failures of the test file before the change
	Suspects []Suspect
	Scope    orchestration.Scope
	Budget   orchestration.Budget
	MaxRuns  int // 0 means 60
	Workers  int
}

type part struct {
	path string
	hunk Hunk
}

// Propose looks for the first repair that removes the failure and adds none. It returns nil when there is none.
func Propose(ctx context.Context, tools Toolchain, s Search) (*Proposal, error) {
	if s.MaxRuns == 0 {
		s.MaxRuns = 60
	}
	runs := 0
	var broken error
	allowed := func(path string) bool { return writes(s.Scope, path) && !IsVerifier(path) }
	// ask runs the test on each list of changes in order, until stop is told true. Only the answers that it takes count as runs.
	ask := func(list []map[string]string, take func(i int, ok bool) bool) {
		type answer struct {
			ok  bool
			err error
		}
		inOrder(ctx, min(len(list), s.MaxRuns-runs), s.Workers, func(ctx context.Context, i int) (a answer) {
			a.err = WithReplica(s.Name, overlay(s.Files, list[i]), func(dir string) error {
				a.ok = repairs(tools.RunTestFile(ctx, dir, s.TestFile), s.Target, s.Known)
				return nil
			})
			return a
		}, func(i int, a answer) bool {
			runs++
			if broken = a.err; broken != nil {
				return false
			}
			return take(i, a.ok)
		})
	}
	fits := func(changes map[string]string) bool {
		n := 0
		for p, after := range changes {
			n += ChangedLines(s.Files[p], after)
		}
		return int64(len(changes)) <= s.Budget.MaxFiles && int64(n) <= s.Budget.MaxChangedLines
	}
	stopped := func() error {
		if broken != nil {
			return broken
		}
		return cancelled(ctx)
	}

	if s.Good != nil {
		var parts []part
		for _, path := range sortedKeys(s.Files) {
			old, known := s.Good[path]
			if !known || old == s.Files[path] || !allowed(path) || !utf8.ValidString(old) || !utf8.ValidString(s.Files[path]) {
				continue
			}
			for _, h := range Hunks(s.Files[path], old) {
				parts = append(parts, part{path, h})
			}
		}
		build := func(list []part) map[string]string {
			by := map[string][]Hunk{}
			for _, p := range list {
				by[p.path] = append(by[p.path], p.hunk)
			}
			out := map[string]string{}
			for p, h := range by {
				text, err := ApplyHunks(s.Files[p], h)
				if err != nil {
					panic(err) // the parts of one comparison never overlap
				}
				out[p] = text
			}
			return out
		}
		first := func(lists [][]part) int {
			changes := make([]map[string]string, len(lists))
			for i, l := range lists {
				changes[i] = build(l)
			}
			found := -1
			if stopped() == nil {
				ask(changes, func(i int, ok bool) bool {
					if ok {
						found = i
					}
					return !ok
				})
			}
			return found
		}
		if len(parts) > 0 && first([][]part{parts}) == 0 {
			least := Minimize(parts, first)
			if err := stopped(); err != nil {
				return nil, err
			}
			if changes := build(least); fits(changes) {
				return &Proposal{Alternative: Alternative{"revert_minimal_hunks", changes}, Runs: runs, Reverted: &Reverted{len(least), len(parts)}, Complete: true}, nil
			}
		}
		if err := stopped(); err != nil {
			return nil, err
		}
	}

	queue := edits(s, allowed)
	var tries []Alternative
	var lists []map[string]string
	for _, q := range queue {
		l := lines(s.Files[q.path])
		text, err := ApplyHunks(s.Files[q.path], []Hunk{{q.line, q.line + 1, []string{q.Text}}})
		if err != nil || q.line >= len(l) {
			continue
		}
		if c := map[string]string{q.path: text}; fits(c) {
			tries, lists = append(tries, Alternative{"template_" + q.Rule, c}), append(lists, c)
		}
	}
	// An operator edit carries no sign of intent and can fit the test by chance, so it is only ever listed for a person.
	// A property that takes the value of its own name does carry one, if no other edit passes.
	var passing []Alternative
	ask(lists, func(i int, ok bool) bool {
		if ok {
			passing = append(passing, tries[i])
		}
		return len(passing) < 5
	})
	if err := stopped(); err != nil || len(passing) == 0 {
		return nil, err
	}
	if len(passing) == 1 && passing[0].Method == "template_property_name" {
		return &Proposal{Alternative: passing[0], Runs: runs, Complete: runs < s.MaxRuns}, nil
	}
	return &Proposal{Alternatives: passing, Runs: runs}, nil
}

// repairs is true when the failure is gone, the test itself passed and no failure is new.
func repairs(r Run, target Signature, known []Signature) bool {
	if r.State == Broken || !slices.ContainsFunc(r.Tests, func(t Test) bool { return t.Name == target.Test && t.State == Passed }) {
		return false
	}
	return !slices.ContainsFunc(FailuresOf(r), func(f Signature) bool { return f.Digest == target.Digest || !has(known, f.Digest) })
}

type attempt struct {
	Edit
	path        string
	line, order int
}

// edits lists the one-token edits of the suspects, the most likely first.
func edits(s Search, allowed func(string) bool) []attempt {
	type key struct {
		path string
		line int
		text string
	}
	seen := map[key]bool{}
	var queue []attempt
	for rank, x := range s.Suspects {
		text, ok := s.Files[x.Path]
		if !ok || !allowed(x.Path) || !utf8.ValidString(text) {
			continue
		}
		l := lines(text)
		for i := max(0, x.Line-1); i < min(x.EndLine, len(l)); i++ {
			for _, e := range LineEdits(l[i]) {
				if k := (key{x.Path, i, e.Text}); !seen[k] {
					seen[k] = true
					order := 100 + rank
					if e.Rule == "property_name" {
						order = rank
					}
					queue = append(queue, attempt{e, x.Path, i, order})
				}
			}
		}
	}
	slices.SortStableFunc(queue, func(a, b attempt) int {
		if a.order != b.order {
			return a.order - b.order
		}
		if c := wire.Compare(a.path, b.path); c != 0 {
			return c
		}
		return a.line - b.line
	})
	return queue
}
