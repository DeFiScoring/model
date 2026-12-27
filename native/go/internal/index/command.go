package index

import (
	"context"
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
	Summary: "Code index: index build|update|find|impact|cite|measure --repo DIR --name OWNER/REPO --rev REV [--from REV] [--confidence N] [TARGET...]",
	Run:     run,
}

var (
	actions    = []string{"build", "update", "find", "impact", "cite", "measure"}
	flags      = []string{"repo", "name", "rev", "from", "confidence"}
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
		return 0, wire.Fail(wire.Usage, "unknown_action", "build, update, find, impact, cite or measure")
	}
	action, targets := targets[0], targets[1:]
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
		o := DefaultImpact
		if text, ok := v["confidence"]; ok {
			n, err := strconv.ParseFloat(text, 64)
			if err != nil || math.IsNaN(n) || n < 0 || n > 1 {
				return 0, wire.Fail(wire.Usage, "bad_confidence")
			}
			o.MinConfidence = n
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
