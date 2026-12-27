package repair

import (
	"context"
	"regexp"
	"slices"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/index"
	"github.com/DeFiScoring/model/native/go/internal/jsre"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Suspect is a product symbol that can explain a failure, with its reasons.
type Suspect struct {
	Path     string             `json:"path"`
	Symbol   string             `json:"symbol"`
	Score    float64            `json:"score"`
	Reasons  map[string]float64 `json:"reasons"`
	Line     int                `json:"line"`
	EndLine  int                `json:"end_line"`
	Citation *index.Citation    `json:"citation"`
}

func wordByte(c byte) bool {
	return c >= '0' && c <= '9' || c >= 'A' && c <= 'Z' || c >= 'a' && c <= 'z' || c == '_' || c == '$'
}

// named finds a name in a text that is no part of a longer name.
func namedIn(word, text string) bool {
	for at := 0; word != ""; {
		i := strings.Index(text[at:], word)
		if i < 0 {
			return false
		}
		i += at
		if end := i + len(word); (i == 0 || !wordByte(text[i-1])) && (end == len(text) || !wordByte(text[end])) {
			return true
		}
		at = i + 1
	}
	return true
}

// EdgesWith returns the edges of the base, with the test file read from text because no commit may hold it yet.
// The body of the failing test is the best start, so symbols that only other tests name count less.
func EdgesWith(built *index.Built, path, text, title string) ([]index.Edge, error) {
	own := index.ExtractFacts(path, "javascript", []byte(text))
	edges := built.Index.Edges
	if _, known := built.Index.Files[path]; !known {
		facts := index.FactsByPath{path: own}
		for p, f := range built.Facts {
			if f.Unreadable == "" {
				facts[p] = f
			}
		}
		g, err := index.Link(facts, nil)
		if err != nil {
			return nil, err
		}
		edges = g.Edges
	}
	var body *string
	for _, t := range own.Tests {
		if t.Title != title {
			continue
		}
		if body != nil {
			return edges, nil // two tests with the same name
		}
		body = new(text[t.Span.Start:t.Span.End])
	}
	if body == nil {
		return edges, nil
	}
	edges = slices.Clone(edges)
	for i := range edges {
		if e := &edges[i]; e.From.Path == path && (deref(e.To.Symbol) == "" || !namedIn(*e.To.Symbol, *body)) {
			e.Confidence *= 0.4
		}
	}
	return edges, nil
}

const minReach = 0.2

func symbolKey(path string, symbol *string) string {
	if deref(symbol) == "" {
		return path
	}
	return path + "#" + *symbol
}

// Reach says what a test can reach through imports and calls: "path#symbol" or a path, with a confidence.
func Reach(edges []index.Edge, start string) map[string]float64 {
	out := map[string][]*index.Edge{}
	for i := range edges {
		if e := &edges[i]; e.Type == "calls" || e.Type == "imports" {
			out[e.From.Path] = append(out[e.From.Path], e)
		}
	}
	type step struct {
		path, symbol string
		confidence   float64
	}
	best := map[string]float64{start: 1}
	for queue := []step{{start, "", 1}}; len(queue) > 0; queue = queue[1:] {
		at := queue[0]
		for _, e := range out[at.path] {
			// From a symbol, follow what it calls, and what the module needs to load at all.
			from := deref(e.From.Symbol)
			if at.symbol != "" && from != "" && from != at.symbol {
				continue
			}
			next := at.confidence * e.Confidence
			if at.symbol != "" && from == "" {
				next *= 0.5
			}
			k := symbolKey(e.To.Path, e.To.Symbol)
			if next < minReach || best[k] >= next {
				continue
			}
			best[k] = next
			queue = append(queue, step{e.To.Path, deref(e.To.Symbol), next})
		}
	}
	delete(best, start)
	return best
}

var (
	diffLine = jsre.Compile(`^\s*[+-]\s`, "")
	diffHead = regexp.MustCompile(`actual|expected`)
	diffWord = regexp.MustCompile(`[A-Za-z_$][\w$]{2,}`)
)

// DifferenceWords lists the words on the lines that differ in an assertion message, such as names of properties.
func DifferenceWords(message string) []string {
	var differ []string
	for l := range strings.SplitSeq(message, "\n") {
		if diffLine.Test(l) && !diffHead.MatchString(l) {
			differ = append(differ, l)
		}
	}
	if len(differ) > 0 {
		message = strings.Join(differ, " ")
	}
	out, seen := []string{}, map[string]bool{}
	for _, w := range diffWord.FindAllString(message, -1) {
		if !seen[w] {
			seen[w] = true
			out = append(out, w)
		}
	}
	return out
}

// Question is the input of Localize.
type Question struct {
	Repo    gitread.Repo
	Index   *index.Index
	Edges   []index.Edge
	Files   map[string]string
	Failure Signature
	Error   TestError
	Changed map[string][]Hunk // base lines that differ from the last good commit
	Limit   int
}

// Localize ranks the product symbols that can explain a failure. Each suspect has its reasons and a citation.
func Localize(ctx context.Context, q Question) ([]Suspect, error) {
	reached := Reach(q.Edges, q.Failure.File)
	stack, words := Frames(deref(q.Error.Stack)), DifferenceWords(deref(q.Error.Message))
	type name struct{ path, symbol string }
	count := map[name]int{}
	for _, s := range q.Index.Symbols {
		count[name{s.Path, s.Name}]++
	}
	type ranked struct {
		Suspect
		span index.Span
	}
	var list []ranked
	for _, s := range q.Index.Symbols {
		if q.Index.Files[s.Path].Role != "source" || strings.Contains(s.Name, ".") && count[name{s.Path, s.Name}] > 1 {
			continue
		}
		depth := slices.IndexFunc(stack, func(f Frame) bool {
			return f.Path == s.Path && f.Line >= s.Span.Line && f.Line <= s.Span.EndLine
		})
		r := max(reached[s.Path+"#"+s.Name], reached[s.Path]*0.3)
		// A symbol that the test cannot reach and that is not in the stack cannot explain the failure.
		if r == 0 && depth < 0 {
			continue
		}
		x := ranked{Suspect{Path: s.Path, Symbol: s.Name, Reasons: map[string]float64{}, Line: s.Span.Line, EndLine: s.Span.EndLine}, s.Span}
		score := 0.0
		// The order of the sum is a part of the result, because of rounding.
		why := func(reason string, weight, value float64) {
			score += weight * value
			x.Reasons[reason] = round4(value)
		}
		if depth >= 0 {
			why("in_stack", 0.35, 1/float64(depth+1))
		}
		if r > 0 {
			why("reached_from_test", 0.2, r)
		}
		if slices.ContainsFunc(q.Changed[s.Path], func(h Hunk) bool { return h.From < s.Span.EndLine && max(h.To, h.From+1) > s.Span.Line-1 }) {
			why("changed_since_good", 0.3, 1)
		}
		if text := q.Files[s.Path]; r > 0 && s.Span.End <= len(text) {
			hit := 0
			for _, w := range words {
				if namedIn(w, text[s.Span.Start:s.Span.End]) {
					hit++
				}
			}
			if hit > 0 {
				why("names_the_difference", 0.15, float64(hit)/float64(len(words)))
			}
		}
		x.Score = round4(score)
		list = append(list, x)
	}
	slices.SortStableFunc(list, func(a, b ranked) int {
		switch {
		case a.Score > b.Score:
			return -1
		case a.Score < b.Score:
			return 1
		}
		if c := wire.Compare(a.Path, b.Path); c != 0 {
			return c
		}
		return wire.Compare(a.Symbol, b.Symbol)
	})
	list = list[:min(q.Limit, len(list))]
	type cited struct {
		c   *index.Citation
		err error
	}
	out := make([]Suspect, 0, len(list))
	var failed error
	inOrder(ctx, len(list), 4, func(ctx context.Context, i int) cited {
		c, err := index.Cite(ctx, q.Repo, q.Index, list[i].Path, list[i].span.Start, list[i].span.End)
		return cited{c, err}
	}, func(i int, a cited) bool {
		failed = a.err
		list[i].Citation = a.c
		out = append(out, list[i].Suspect)
		return failed == nil
	})
	if failed != nil {
		return nil, failed
	}
	return out, nil
}
