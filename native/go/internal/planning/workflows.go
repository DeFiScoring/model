package planning

import (
	"cmp"
	_ "embed"
	"slices"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/jsre"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

//go:embed workflows.v1.json
var workflowsJSON []byte

// Step is one part of a workflow. Writes names what it may change: none, tests, docs or target.
type Step struct {
	ID     string   `json:"id"`
	Title  string   `json:"title"`
	Work   string   `json:"work"`
	After  []string `json:"after"`
	Writes string   `json:"writes"`
	Hours  Hours    `json:"hours"`
}

// Alternative is another way to reach a result, with the reason to choose it.
type Alternative struct {
	Option string `json:"option"`
	When   string `json:"when"`
}

// Workflow holds the fixed rules for one kind of work.
type Workflow struct {
	Label   string `json:"label"`
	Signals struct {
		Paths []string `json:"paths"`
		Words []string `json:"words"`
	} `json:"signals"`
	Risk          string        `json:"risk"`
	Steps         []Step        `json:"steps"`
	Alternatives  []Alternative `json:"alternatives"`
	Security      []string      `json:"security"`
	Performance   []string      `json:"performance"`
	Tests         []string      `json:"tests"`
	Regression    []string      `json:"regression"`
	Rollback      []string      `json:"rollback"`
	Documentation []string      `json:"documentation"`
	Decisions     []string      `json:"decisions"`
	Impact        []string      `json:"impact"`
}

type signals struct {
	paths []*jsre.RE
	words [][]string
}

// Workflows are the kinds of work that planning knows.
var Workflows map[string]Workflow
var signalsOf = map[string]signals{}
var rulesDigest string

func init() {
	var doc struct {
		Schema string              `json:"schema"`
		Note   string              `json:"note"`
		Kinds  map[string]Workflow `json:"kinds"`
	}
	if err := wire.Decode(workflowsJSON, &doc); err != nil {
		panic("planning: the embedded workflows cannot be read")
	}
	v, _ := wire.Parse(workflowsJSON)
	Workflows, rulesDigest = doc.Kinds, wire.MustDigest(v)
	for kind, w := range Workflows {
		var s signals
		for _, p := range w.Signals.Paths {
			s.paths = append(s.paths, jsre.Compile(p, "i"))
		}
		for _, x := range w.Signals.Words {
			s.words = append(s.words, words(x))
		}
		signalsOf[kind] = s
	}
}

func workflow(kind string) (Workflow, error) {
	w, ok := Workflows[kind]
	if !ok {
		return w, wire.Fail(wire.Abstained, "unsupported_workflow")
	}
	return w, nil
}

// Fit tells how many targets and signal words point to a workflow.
type Fit struct {
	Kind  string `json:"kind"`
	Paths int    `json:"paths"`
	Words int    `json:"words"`
}

func fileOf(target string) string { p, _, _ := strings.Cut(target, "#"); return p }

// Classify gives the workflows that fit, best first. Paths count more than words, because anyone can write any word.
// One word alone is no evidence.
func Classify(targets []string, text string) []Fit {
	said, out := setOf(words(text)), []Fit{}
	for kind, s := range signalsOf {
		f := Fit{Kind: kind}
		for _, t := range targets {
			path := shadow(fileOf(t))
			if slices.ContainsFunc(s.paths, func(re *jsre.RE) bool { return re.Test(path) }) {
				f.Paths++
			}
		}
		for _, l := range s.words {
			if !slices.ContainsFunc(l, func(w string) bool { return !said[w] }) {
				f.Words++
			}
		}
		if f.Paths > 0 || f.Words > 1 {
			out = append(out, f)
		}
	}
	slices.SortFunc(out, func(a, b Fit) int {
		return cmp.Or(cmp.Compare(b.Paths, a.Paths), cmp.Compare(b.Words, a.Words), wire.Compare(a.Kind, b.Kind))
	})
	return out
}

// Reached is a file that can feel a change.
type Reached struct {
	Path       string  `json:"path"`
	Confidence float64 `json:"confidence"`
}

// Impact is what a change can reach, by the role of the files.
type Impact struct {
	Sources []Reached `json:"sources"`
	Tests   []Reached `json:"tests"`
	Docs    []Reached `json:"docs"`
	Other   []Reached `json:"other"`
}

// Reach follows the edges of the code index from the targets, up to four steps. Without an index it is nil: the answer is unknown.
func Reach(facts *Facts, targets []string) *Impact {
	const depth, least = 4, 0.3
	if facts == nil || facts.Data.Edges == nil {
		return nil
	}
	type link struct {
		from       string
		confidence float64
	}
	back := map[string][]link{}
	for _, e := range facts.Data.Edges {
		if e.Type == "tested-by" {
			back[e.From] = append(back[e.From], link{e.To, e.Confidence})
		} else {
			back[e.To] = append(back[e.To], link{e.From, e.Confidence})
		}
	}
	best, mine := map[string]float64{}, setOf(targets)
	for t := range mine {
		best[t] = 1
	}
	front := targets
	for d := 0; d < depth && len(front) > 0; d++ {
		next := map[string]bool{}
		for _, t := range front {
			for _, l := range back[t] {
				if v := float64(best[t] * l.confidence); v >= least && v > best[l.from] {
					best[l.from] = v
					next[l.from] = true
				}
			}
		}
		front = sortedKeys(next)
	}
	var all []Reached
	for path, c := range best {
		if !mine[path] {
			all = append(all, Reached{path, c})
		}
	}
	slices.SortFunc(all, func(a, b Reached) int {
		return cmp.Or(cmp.Compare(b.Confidence, a.Confidence), wire.Compare(a.Path, b.Path))
	})
	out := &Impact{[]Reached{}, []Reached{}, []Reached{}, []Reached{}}
	for _, x := range all {
		x.Confidence = roundTo(x.Confidence, 1e4)
		to := &out.Other
		switch facts.Data.Files[x.Path].Role {
		case "source":
			to = &out.Sources
		case "test":
			to = &out.Tests
		case "doc", "decision":
			to = &out.Docs
		}
		*to = append(*to, x)
	}
	return out
}

func someOf(l []string) Scopes {
	if len(l) == 0 {
		return nil
	}
	return l
}

var testDirectory = jsre.Compile(`(?:^|/)tests?/`, "")

func isMigration(path string) bool {
	return strings.HasPrefix(path, "migrations/") || strings.Contains(path, "/migrations/")
}

func filesOf(targets []string) []string {
	files := make([]string, len(targets))
	for i, t := range targets {
		files[i] = fileOf(t)
	}
	return files
}

// Decompose gives the work items of one workflow. A scope that evidence does not give stays nil, so no writer can take it.
func Decompose(kind string, targets, tests, docs []string, prefix string) ([]WorkItem, error) {
	w, err := workflow(kind)
	if err != nil {
		return nil, err
	}
	if prefix == "" {
		prefix = kind
	}
	files, items := sortedUnique(filesOf(targets)), make([]WorkItem, 0, len(w.Steps))
	for _, s := range w.Steps {
		x := WorkItem{ID: prefix + "." + s.ID, Title: s.Title, Work: s.Work, Deps: []string{}, Risk: w.Risk, Hours: &s.Hours}
		for _, a := range s.After {
			x.Deps = append(x.Deps, prefix+"."+a)
		}
		switch {
		case s.Writes == "none":
			x.Write = Scopes{}
		case s.Writes == "tests":
			x.Write = someOf(tests)
		case s.Writes == "docs":
			x.Write = someOf(docs)
		case kind == "d1_migration":
			x.Write = someOf(filter(files, func(f string) bool { return isMigration(f) == (s.ID == "expand") }))
		default:
			x.Write = someOf(files)
		}
		items = append(items, x)
	}
	return items, nil
}
