package planning

import (
	"context"
	"math"
	"os"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"syscall"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/planning/synthetic"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Command is "plan". It reads files and Git objects, and prints. It has no way to publish.
var Command = wire.Command{
	Name:    "plan",
	Summary: "Offline planning: plan records|report|spec|schedule|changes|impact|history|related|bench [--backlog FILE] [--repo DIR --name OWNER/REPO --rev REV [--index FILE]] [--ownership FILE] [--reference OWNER/REPO=DIR@REV] [--issue N] [--limit N] [--kind K] [--at UTC] [--writers N] [--markdown] [TARGET...]",
	Run: func(ctx context.Context, args []string, io wire.IO) (int, error) {
		a, err := parseArgs(args)
		if err != nil {
			return 0, err
		}
		out, err := a.run(ctx)
		if err != nil {
			return 0, err
		}
		if _, err := io.Out.Write(out); err != nil {
			return 0, wire.Fail(wire.Unavailable, "output_not_written")
		}
		return 0, nil
	},
}

var actions = []string{"records", "report", "spec", "schedule", "changes", "impact", "history", "related", "bench"}
var valued = []string{"backlog", "repo", "name", "rev", "index", "ownership", "issue", "kind", "at", "writers", "seed", "records", "limit", "title"}

type arguments struct {
	action     string
	targets    []string
	v          map[string]string
	references []string
	markdown   bool
}

func parseArgs(args []string) (*arguments, error) {
	a, words, bad := &arguments{v: map[string]string{}}, []string{}, wire.Fail(wire.Usage, "bad_arguments")
	for i := 0; i < len(args); i++ {
		if args[i] == "--" {
			words = append(words, args[i+1:]...)
			break
		}
		name, long := strings.CutPrefix(args[i], "--")
		if !long {
			if len(args[i]) > 1 && args[i][0] == '-' {
				return nil, bad
			}
			words = append(words, args[i])
			continue
		}
		name, value, joined := strings.Cut(name, "=")
		if name == "markdown" && !joined {
			a.markdown = true
			continue
		}
		if name != "reference" && !slices.Contains(valued, name) || name == "markdown" {
			return nil, bad
		}
		if !joined {
			if i++; i >= len(args) || len(args[i]) > 1 && args[i][0] == '-' {
				return nil, bad
			}
			value = args[i]
		}
		if name == "reference" {
			a.references = append(a.references, value)
		} else {
			a.v[name] = value
		}
	}
	if len(words) == 0 || !slices.Contains(actions, words[0]) {
		return nil, wire.Fail(wire.Usage, "unknown_action", strings.Join(actions, ", "))
	}
	a.action, a.targets = words[0], words[1:]
	return a, nil
}

var wholeForm = regexp.MustCompile(`^\d{1,9}$`)

// whole reads an option that must be a whole number. Without the option it is the default.
func (a *arguments) whole(name, code string, missing int) (int, error) {
	s, ok := a.v[name]
	if !ok || s == "" && missing >= 0 {
		return missing, nil
	}
	if !wholeForm.MatchString(s) {
		return 0, wire.Fail(wire.Usage, code)
	}
	return strconv.Atoi(s)
}

func readFile(path string) ([]byte, error) {
	b, err := os.ReadFile(path) //nolint:gosec // the caller names its own files
	if err != nil {
		return nil, wire.Fail(wire.Usage, "unreadable_input")
	}
	return b, nil
}

type document interface{ Markdown() string }

func (a *arguments) show(v any) ([]byte, error) {
	if d, ok := v.(document); ok && a.markdown {
		return []byte(d.Markdown()), nil
	}
	b, err := wire.Pretty(v)
	if err != nil {
		return nil, wire.Fail(wire.Internal, "result_not_canonical")
	}
	return b, nil
}

func (a *arguments) run(ctx context.Context) ([]byte, error) {
	if a.action == "bench" {
		return a.bench(ctx)
	}
	v := a.v
	if v["repo"] != "" && (v["name"] == "" || v["rev"] == "") {
		return nil, wire.Fail(wire.Usage, "name_and_rev_required")
	}
	s, err := a.snapshot()
	if err != nil {
		return nil, err
	}
	var index *Index
	if v["index"] != "" {
		if index, err = ReadIndex(v["index"]); err != nil {
			return nil, err
		}
	}
	var facts *Facts
	if v["repo"] != "" {
		if facts, err = ReadRepository(ctx, ReadOptions{Clone: v["repo"], Repo: v["name"], Rev: v["rev"], Index: index}); err != nil {
			return nil, err
		}
	}
	switch {
	case a.action == "impact" || a.action == "history":
		if facts == nil {
			return nil, wire.Fail(wire.Usage, "repo_required")
		}
		if a.action == "history" {
			return a.history(facts)
		}
		return a.impact(facts)
	case a.action == "spec" && s == nil && v["title"] == "":
		return nil, wire.Fail(wire.Usage, "backlog_or_title_required")
	case a.action != "spec" && s == nil:
		return nil, wire.Fail(wire.Usage, "backlog_required")
	case a.action == "related":
		return a.related(s, facts)
	}
	r, err := a.reconcile(ctx, s, facts)
	if err != nil {
		return nil, err
	}
	switch a.action {
	case "records":
		return a.records(s, facts)
	case "report":
		return a.show(r)
	case "changes":
		c, err := ProposeChanges(s, &r.Report)
		if err != nil {
			return nil, err
		}
		return a.show(c)
	case "schedule":
		return a.schedule(s, facts, r)
	}
	return a.spec(ctx, s, facts, r)
}

func (a *arguments) snapshot() (*Snapshot, error) {
	if a.v["backlog"] == "" {
		return nil, nil
	}
	b, err := readFile(a.v["backlog"])
	if err != nil {
		return nil, err
	}
	in, err := ReadInput(b)
	if err != nil {
		return nil, err
	}
	return Normalize(in)
}

func (a *arguments) history(f *Facts) ([]byte, error) {
	classes := map[string]int{}
	for _, d := range f.Data.Defects {
		for _, c := range d.Classes {
			classes[c]++
		}
	}
	return a.show(struct {
		Commit   string         `json:"commit"`
		Commits  int            `json:"commits"`
		Gaps     []string       `json:"gaps"`
		Classes  map[string]int `json:"classes"`
		Hotspots []Hotspot      `json:"hotspots"`
	}{f.Data.Commit, len(f.Data.Commits), f.Data.Gaps, classes, hotspots(f, 2, 20)})
}

func (a *arguments) impact(f *Facts) ([]byte, error) {
	if len(a.targets) == 0 {
		return nil, wire.Fail(wire.Usage, "target_required")
	}
	var files []string
	for _, t := range a.targets {
		files = append(files, f.Under(t)...)
	}
	impact := Reach(f, files)
	if impact == nil {
		return nil, wire.Fail(wire.Abstained, "code_index_not_supplied")
	}
	return a.show(struct {
		Commit string  `json:"commit"`
		Impact *Impact `json:"impact"`
	}{f.Data.Commit, impact})
}

func (a *arguments) related(s *Snapshot, f *Facts) ([]byte, error) {
	issue, err := a.whole("issue", "issue_required", -1)
	if err != nil {
		return nil, err
	}
	if issue < 0 {
		return nil, wire.Fail(wire.Usage, "issue_required")
	}
	limit, err := a.whole("limit", "bad_limit", 5)
	if err != nil {
		return nil, err
	}
	r, err := NewRelatives(s, f).To(issue, limit)
	if err != nil {
		return nil, err
	}
	return a.show(r)
}

var referenceForm = regexp.MustCompile(`^([\w.-]+/[\w.-]+)=(.+)@([^@]+)$`)

func (a *arguments) reconcile(ctx context.Context, s *Snapshot, facts *Facts) (*Reconciled, error) {
	o := ReconcileOptions{At: a.v["at"]}
	for _, x := range a.references {
		m := referenceForm.FindStringSubmatch(x)
		if m == nil {
			return nil, wire.Fail(wire.Usage, "bad_reference")
		}
		f, err := ReadRepository(ctx, ReadOptions{Clone: m[2], Repo: m[1], Rev: m[3]})
		if err != nil {
			return nil, err
		}
		o.References = append(o.References, f)
	}
	if s == nil {
		return nil, nil
	}
	if a.v["ownership"] != "" {
		b, err := readFile(a.v["ownership"])
		if err != nil {
			return nil, err
		}
		if o.Ownership, err = ReadOwnership(b); err != nil {
			return nil, err
		}
	}
	return Reconcile(ctx, s, facts, o)
}

func (a *arguments) records(s *Snapshot, facts *Facts) ([]byte, error) {
	type row struct {
		Known   bool             `json:"known"`
		Reason  *string          `json:"reason"`
		Count   *int             `json:"count"`
		Records *[]CatalogRecord `json:"records,omitzero"`
	}
	out := map[string]row{}
	for k, c := range BuildCatalog(s, facts) {
		r := row{Known: c.Known, Reason: c.Reason}
		if c.Known {
			r.Count = ptr(len(c.Records))
		}
		if slices.Contains(a.targets, k) {
			r.Records = &c.Records
		}
		out[k] = r
	}
	return a.show(out)
}

func (a *arguments) schedule(s *Snapshot, facts *Facts, r *Reconciled) ([]byte, error) {
	writers, err := a.whole("writers", "bad_writers", 3)
	if err != nil {
		return nil, err
	}
	if writers == 0 {
		return nil, wire.Fail(wire.Usage, "bad_max_writers")
	}
	revision := "none"
	if facts != nil {
		revision = facts.Data.Commit
	}
	items, external := BacklogItems(s)
	p, err := Schedule(items, ScheduleOptions{MaxWriters: writers, External: external, Context: map[string]string{"backlog": r.Report.Inputs.Backlog, "revision": revision}})
	if err != nil {
		return nil, err
	}
	return a.show(p)
}

func (a *arguments) spec(ctx context.Context, s *Snapshot, facts *Facts, r *Reconciled) ([]byte, error) {
	request, c := Request{Targets: a.targets}, SpecContext{Snapshot: s, Facts: facts}
	if t := a.v["title"]; t != "" {
		request.Title = &t
	}
	if k := a.v["kind"]; k != "" {
		request.Kind = &k
	}
	if a.v["issue"] != "" {
		n, err := a.whole("issue", "bad_issue", -1)
		if err != nil {
			return nil, err
		}
		request.Issue = &n
	}
	if r != nil {
		c.Report = &r.Report
	}
	built, err := BuildSpec(ctx, request, c)
	if err != nil {
		return nil, err
	}
	problems, err := SpecProblems(ctx, &built.Spec, s, facts, nil)
	if err != nil {
		return nil, err
	}
	if len(problems) > 0 {
		return nil, wire.Fail(wire.Internal, "specification_not_valid", strings.Join(first(problems, 5), ", "))
	}
	return a.show(built)
}

// bench runs in a temporary directory with synthetic records. Times depend on the machine. The other values do not.
func (a *arguments) bench(ctx context.Context) ([]byte, error) {
	seed, err := a.whole("seed", "bad_seed", 1)
	if err != nil {
		return nil, err
	}
	total, err := a.whole("records", "bad_records", 1640)
	if err != nil {
		return nil, err
	}
	if total < 100 || total > 20000 {
		return nil, wire.Fail(wire.Usage, "bad_records", "100 to 20000")
	}
	m, err := Measure(ctx, seed, total)
	if err != nil {
		return nil, err
	}
	return a.show(m)
}

// Measurement is an evaluation with the time of each step.
type Measurement struct {
	Seed int `json:"seed"`
	Evaluation
	Milliseconds  map[string]int64 `json:"milliseconds"`
	PeakMemoryMiB int64            `json:"peak_memory_mib"`
}

// Measure builds a synthetic backlog with a number of issues and pull requests, plans it and times each step.
func Measure(ctx context.Context, seed, records int) (*Measurement, error) {
	pulls := int(math.Floor(float64(float64(records)*0.39) + 0.5))
	g, err := synthetic.Generate(synthetic.Options{Seed: seed, Issues: records - pulls, Pulls: pulls})
	if err != nil {
		return nil, err
	}
	dir, err := os.MkdirTemp("", "dsi-plan-")
	if err != nil {
		return nil, wire.Fail(wire.Unavailable, "temporary_directory")
	}
	defer func() { _ = os.RemoveAll(dir) }()
	built, err := g.BuildRepository(ctx, dir)
	if err != nil {
		return nil, err
	}
	b, err := g.Input(built.SHAs)
	if err != nil {
		return nil, err
	}
	in, err := ReadInput(b)
	if err != nil {
		return nil, err
	}
	m := &Measurement{Seed: seed, Milliseconds: map[string]int64{}}
	timed := func(name string, f func() error) {
		if err != nil {
			return
		}
		t := time.Now()
		err = f()
		m.Milliseconds[name] = time.Since(t).Milliseconds()
	}
	var facts *Facts
	var s *Snapshot
	timed("read_repository", func() (err error) {
		facts, err = ReadRepository(ctx, ReadOptions{Clone: dir, Repo: synthetic.Repo, Rev: built.Head, HistoryLimit: 20000})
		return err
	})
	timed("normalize", func() (err error) { s, err = Normalize(in); return err })
	timed("reconcile", func() error { _, err := Reconcile(ctx, s, facts, ReconcileOptions{}); return err })
	timed("schedule", func() error {
		items, external := BacklogItems(s)
		_, err := Schedule(items, ScheduleOptions{External: external})
		return err
	})
	if err != nil {
		return nil, err
	}
	var usage syscall.Rusage
	if syscall.Getrusage(syscall.RUSAGE_SELF, &usage) == nil {
		m.PeakMemoryMiB = usage.Maxrss / 1024
	}
	e, err := Evaluate(ctx, &g.Truth, in, facts)
	if err != nil {
		return nil, err
	}
	m.Evaluation = *e
	return m, nil
}
