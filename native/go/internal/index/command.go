package index

import (
	"context"
	json "encoding/json/v2"
	"math"
	"os"
	"regexp"
	"slices"
	"strconv"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Command is "index".
var Command = wire.Command{
	Name:    "index",
	Summary: "Code index: index build|update|find|impact|cite|measure|map|history|report --repo DIR --name OWNER/REPO --rev REV [--from REV] [--confidence N] [--impact-depth N] [--by directory|owner] [--depth N] [--format json|mermaid] [--commits N] [--since UTC] [--limit N] [TARGET...]",
	Run:     run,
}

var (
	actions    = []string{"build", "update", "find", "impact", "cite", "measure", "map", "history", "report"}
	flags      = []string{"repo", "name", "rev", "from", "confidence", "impact-depth", "by", "depth", "format", "commits", "since", "limit"}
	citeTarget = regexp.MustCompile(`^(.+):(\d+)-(\d+)$`)
)

// parseArgs accepts "--flag value" and "--flag=value" between the targets, and only targets after "--".
func parseArgs(args []string) (values map[string]string, targets []string, err error) {
	bad := wire.Fail(wire.Usage, "bad_arguments")
	values = map[string]string{}
	for i := 0; i < len(args); i++ {
		a := args[i]
		if a == "--" {
			return values, append(targets, args[i+1:]...), nil
		}
		if len(a) < 2 || a[0] != '-' {
			targets = append(targets, a)
			continue
		}
		name, value, inline := strings.Cut(strings.TrimPrefix(a, "--"), "=")
		if !strings.HasPrefix(a, "--") || !slices.Contains(flags, name) {
			return nil, nil, bad
		}
		if !inline {
			if i++; i == len(args) || len(args[i]) > 1 && args[i][0] == '-' {
				return nil, nil, bad
			}
			value = args[i]
		}
		values[name] = value
	}
	return values, targets, nil
}

func run(ctx context.Context, args []string, io wire.IO) (int, error) {
	v, targets, err := parseArgs(args)
	if err != nil {
		return 0, err
	}
	if len(targets) == 0 || !slices.Contains(actions, targets[0]) {
		return 0, wire.Fail(wire.Usage, "unknown_action", strings.Join(actions, ", "))
	}
	action, targets := targets[0], targets[1:]
	if _, bounded := v["impact-depth"]; bounded && action != "impact" && action != "report" {
		return 0, wire.Fail(wire.Usage, "bad_arguments")
	}
	for _, k := range []string{"repo", "name", "rev"} {
		if v[k] == "" {
			return 0, wire.Fail(wire.Usage, k+"_required")
		}
	}
	dir, err := wire.StoreDir("code-index", io.Env)
	if err != nil {
		return 0, err
	}
	repo := gitread.Repo{Dir: v["repo"]}
	commit, err := repo.ResolveCommit(ctx, v["rev"])
	if err != nil {
		return 0, err
	}
	answer := func(value any, exit int) (int, error) {
		b, err := wire.Pretty(value)
		if err != nil {
			return 0, err
		}
		_, err = io.Out.Write(b)
		return exit, err
	}
	if action == "build" || action == "update" {
		s, err := buildAction(ctx, repo, dir, action, commit, v)
		if err != nil {
			return 0, err
		}
		return answer(s, 0)
	}
	built, err := Load(dir, v["name"], commit)
	if err != nil {
		return 0, err
	}
	x := built.Index
	switch action {
	case "map":
		return mapAction(ctx, repo, x, v, targets, io, answer)
	case "history":
		return historyAction(ctx, repo, x, v, targets, answer)
	case "report":
		return reportAction(ctx, repo, x, v, targets, answer)
	}
	if len(targets) == 0 && action != "measure" {
		return 0, wire.Fail(wire.Usage, "target_required")
	}
	switch action {
	case "find":
		hits := []foundSymbol{}
		for _, t := range targets {
			for _, s := range FindSymbols(x, t) {
				c, err := Cite(ctx, repo, x, s.Path, s.Span.Start, s.Span.End)
				if err != nil {
					return 0, err
				}
				hits = append(hits, foundSymbol{s, c})
			}
		}
		exit := 0
		if len(hits) == 0 {
			exit = wire.Exit[wire.Abstained]
		}
		return answer(struct {
			Commit  string        `json:"commit"`
			Symbols []foundSymbol `json:"symbols"`
		}{commit, hits}, exit)
	case "impact":
		o, err := impactOptions(v)
		if err != nil {
			return 0, err
		}
		r, err := Impact(x, targets, o)
		if err != nil {
			return 0, err
		}
		return answer(r, 0)
	case "cite":
		out := []*Citation{}
		for _, t := range targets {
			m := citeTarget.FindStringSubmatch(t)
			if m == nil {
				return 0, wire.Fail(wire.Usage, "bad_target", "use PATH:START-END in bytes")
			}
			start, err1 := strconv.Atoi(m[2])
			end, err2 := strconv.Atoi(m[3])
			if err1 != nil || err2 != nil {
				return 0, wire.Fail(wire.Usage, "bad_range")
			}
			c, err := Cite(ctx, repo, x, m[1], start, end)
			if err != nil {
				return 0, err
			}
			out = append(out, c)
		}
		return answer(out, 0)
	}
	if len(targets) != 1 {
		return 0, wire.Fail(wire.Usage, "slices_file_required")
	}
	data, err := os.ReadFile(targets[0])
	if err != nil {
		return 0, wire.Fail(wire.Usage, "slices_file_unreadable")
	}
	var s Slices
	if err := wire.Decode(data, &s); err != nil {
		return 0, wire.Fail(wire.Usage, "bad_slices")
	}
	m, err := Measure(x, &s)
	if err != nil {
		return 0, err
	}
	return answer(m, 0)
}

type foundSymbol struct {
	SymbolAt
	Citation *Citation `json:"citation"`
}

type buildSummary struct {
	Commit string `json:"commit"`
	Digest string `json:"digest"`
	Stats
	Symbols    int            `json:"symbols"`
	Edges      int            `json:"edges"`
	Unresolved map[string]int `json:"unresolved"`
	Delta      *Delta         `json:"delta,omitzero"`
}

func buildAction(ctx context.Context, repo gitread.Repo, dir, action, commit string, v map[string]string) (*buildSummary, error) {
	o := Options{Name: v["name"], Rev: commit}
	var b *Built
	var err error
	if action == "build" {
		b, err = Build(ctx, repo, o)
	} else {
		if v["from"] == "" {
			return nil, wire.Fail(wire.Usage, "from_required")
		}
		var from string
		if from, err = repo.ResolveCommit(ctx, v["from"]); err != nil {
			return nil, err
		}
		var previous *Built
		if previous, err = Load(dir, v["name"], from); err != nil {
			return nil, err
		}
		b, err = Update(ctx, previous, repo, o)
	}
	if err != nil {
		return nil, err
	}
	if _, err := Save(dir, b); err != nil {
		return nil, err
	}
	s := &buildSummary{Commit: commit, Digest: b.Digest, Stats: b.Stats, Symbols: len(b.Index.Symbols), Edges: len(b.Index.Edges), Unresolved: map[string]int{}, Delta: b.Delta}
	for _, g := range b.Index.Unresolved {
		s.Unresolved[g.Type+":"+g.Reason]++
	}
	return s, nil
}

func impactOptions(v map[string]string) (ImpactOptions, error) {
	o := DefaultImpact
	if text, ok := v["confidence"]; ok {
		n, err := strconv.ParseFloat(text, 64)
		if err != nil || math.IsNaN(n) || n < 0 || n > 1 {
			return o, wire.Fail(wire.Usage, "bad_confidence")
		}
		o.MinConfidence = n
	}
	if err := number(v, "impact-depth", &o.MaxDepth); err != nil {
		return o, wire.Fail(wire.Usage, "bad_impact_depth")
	}
	return o, nil
}

func number(v map[string]string, name string, into *int) error {
	if text, ok := v[name]; ok {
		n, err := strconv.Atoi(text)
		if err != nil || n < 1 {
			return wire.Fail(wire.Usage, "bad_"+name)
		}
		*into = n
	}
	return nil
}

const ownershipFile = "contracts/ownership.v1.json"

// mapOptions reads the ownership file at the commit of the index, when there is one. A damaged file is refused and not ignored.
func mapOptions(ctx context.Context, repo gitread.Repo, x *Index, v map[string]string) (MapOptions, error) {
	o := DefaultMap
	switch v["by"] {
	case "", "directory":
	case "owner":
		o.ByOwner = true
	default:
		return o, wire.Fail(wire.Usage, "bad_by")
	}
	if err := number(v, "depth", &o.Depth); err != nil {
		return o, err
	}
	if f, ok := x.Files[ownershipFile]; ok {
		data, err := readBlob(ctx, repo, f.Blob)
		if err != nil {
			return o, err
		}
		o.Owners = &wire.Ownership{}
		if json.Unmarshal(data, o.Owners) != nil {
			return o, wire.Fail(wire.Usage, "bad_ownership")
		}
		if err := o.Owners.Check(); err != nil {
			return o, err
		}
	}
	return o, nil
}

func mapAction(ctx context.Context, repo gitread.Repo, x *Index, v map[string]string, targets []string, io wire.IO, answer func(any, int) (int, error)) (int, error) {
	if len(targets) > 0 {
		return 0, wire.Fail(wire.Usage, "unexpected_target")
	}
	format, limit := v["format"], DefaultMermaid
	if format != "" && format != "json" && format != "mermaid" {
		return 0, wire.Fail(wire.Usage, "bad_format")
	}
	if err := number(v, "limit", &limit); err != nil {
		return 0, err
	}
	o, err := mapOptions(ctx, repo, x, v)
	if err != nil {
		return 0, err
	}
	m, err := Map(x, o)
	if err != nil {
		return 0, err
	}
	if format != "mermaid" {
		return answer(m, 0)
	}
	text, err := m.Mermaid(limit)
	if err != nil {
		return 0, err
	}
	_, err = io.Out.Write([]byte(text))
	return 0, err
}

func readHistory(ctx context.Context, repo gitread.Repo, x *Index, v map[string]string) (*History, error) {
	l := DefaultHistory
	if err := number(v, "commits", &l.Commits); err != nil {
		return nil, err
	}
	if err := number(v, "limit", &l.List); err != nil {
		return nil, err
	}
	if text, ok := v["since"]; ok {
		if l.Since, ok = wire.UTCMillis(text); !ok || l.Since <= 0 {
			return nil, wire.Fail(wire.Usage, "bad_since")
		}
	}
	return ReadHistory(ctx, repo, x, l)
}

// historyAction exits like "find" when no commit was found for any target. The gaps then say whether that means anything.
func historyAction(ctx context.Context, repo gitread.Repo, x *Index, v map[string]string, targets []string, answer func(any, int) (int, error)) (int, error) {
	for _, t := range targets {
		if _, _, err := place(x, t); err != nil {
			return 0, err
		}
	}
	h, err := readHistory(ctx, repo, x, v)
	if err != nil {
		return 0, err
	}
	if len(targets) == 0 {
		o, err := h.Overview()
		if err != nil {
			return 0, err
		}
		return answer(o, 0)
	}
	f, err := h.Files(targets)
	if err != nil {
		return 0, err
	}
	exit := wire.Exit[wire.Abstained]
	if slices.ContainsFunc(f.Files, func(f FileHistory) bool { return f.Total > 0 }) {
		exit = 0
	}
	return answer(f, exit)
}

func reportAction(ctx context.Context, repo gitread.Repo, x *Index, v map[string]string, targets []string, answer func(any, int) (int, error)) (int, error) {
	if len(targets) == 0 {
		return 0, wire.Fail(wire.Usage, "target_required")
	}
	impact, err := impactOptions(v)
	if err != nil {
		return 0, err
	}
	areas, err := mapOptions(ctx, repo, x, v)
	if err != nil {
		return 0, err
	}
	h, err := readHistory(ctx, repo, x, v)
	if err != nil {
		return 0, err
	}
	r, err := Report(x, h, targets, impact, areas)
	if err != nil {
		return 0, err
	}
	return answer(r, 0)
}
