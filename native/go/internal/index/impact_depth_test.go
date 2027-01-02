package index

import (
	"fmt"
	"math/rand/v2"
	"testing"
)

func TestBoundedImpactKeepsTheShorterRouteToTestsAndDecisions(t *testing.T) {
	t.Parallel()
	start, relay, shared := file("src/contract.ts"), file("src/bridge.py"), file("src/client.ts")
	test, decision := file("tests/client_test.go"), file("docs/adr/transport.md")
	x := &Index{
		Files: Files{
			start.Path: {Role: "source"}, relay.Path: {Role: "source"}, shared.Path: {Role: "source"},
			test.Path: {Role: "test"}, decision.Path: {Role: "decision"},
		},
		Edges: []Edge{
			{Type: "imports", From: relay, To: start, Confidence: 0.9},
			{Type: "imports", From: shared, To: start, Confidence: 0.5},
			{Type: "imports", From: shared, To: relay, Confidence: 0.9},
			{Type: "mentions", From: decision, To: shared, Confidence: 0.8},
			{Type: "tested-by", From: shared, To: test, Confidence: 0.9},
		},
	}
	bounded := impactOf(t, x, ImpactOptions{MinConfidence: 0.3, MaxDepth: 2}, start.Path)
	same2(t, "tests", bounded.Tests, []Affected{{0.45, test.Path}})
	same2(t, "decisions", bounded.Docs, []Affected{{0.4, decision.Path}})
	same2(t, "cut", bounded.Cut, 0)
	same2(t, "reported high-confidence route", bounded.Reached[1].Confidence, 0.81)
	full := impactOf(t, x, DefaultImpact, start.Path)
	same2(t, "unbounded test", full.Tests, []Affected{{0.729, test.Path}})
	same2(t, "unbounded decision", full.Docs, []Affected{{0.648, decision.Path}})
}

// Enumerate every admissible walk. Integer arithmetic independently checks the
// confidence threshold and four-decimal rounding used by impact reports.
func TestBoundedImpactMatchesExhaustiveWalks(t *testing.T) {
	t.Parallel()
	rng := rand.New(rand.NewPCG(15, 121))
	type arc struct{ to, weight int }
	type answer struct{ confidence, depth int }
	for graph := range 48 {
		var arcs [6][]arc
		x := &Index{Files: Files{}}
		label := func(n int) string { return fmt.Sprintf("src/%d.go", n) }
		for from := range arcs {
			x.Files[label(from)] = File{Role: "source"}
			for to := range arcs {
				if from == to || rng.IntN(3) == 0 {
					continue
				}
				weight := 40 + rng.IntN(61)
				arcs[from] = append(arcs[from], arc{to, weight})
				x.Edges = append(x.Edges, Edge{
					Type: "imports", From: file(label(to)), To: file(label(from)), Confidence: float64(weight) / 100,
				})
			}
		}

		const minScore = 3000
		for limit := 1; limit <= 4; limit++ {
			want := map[string]answer{}
			var walk func(node, confidence, depth int)
			walk = func(node, confidence, depth int) {
				if depth > limit || confidence < minScore {
					return
				}
				path := label(node)
				if previous := want[path]; confidence > previous.confidence || confidence == previous.confidence && depth < previous.depth {
					want[path] = answer{confidence, depth}
				}
				for _, edge := range arcs[node] {
					walk(edge.to, (confidence*edge.weight+50)/100, depth+1)
				}
			}
			walk(0, 10000, 0)
			walk(1, 10000, 0)
			delete(want, label(0))
			delete(want, label(1))
			result := impactOf(t, x, ImpactOptions{MinConfidence: float64(minScore) / 10000, MaxDepth: limit}, label(0), label(1))
			got := map[string]answer{}
			for _, reached := range result.Reached {
				got[reached.Node.Path] = answer{int(reached.Confidence*10000 + 0.5), reached.Depth}
			}
			same2(t, fmt.Sprintf("graph %d, depth %d", graph, limit), got, want)
		}
	}
}

// This fixture has independently listed expectations for a thin client's type,
// the test which calls it, and the decision that names the client file.
func TestTypeScriptContractImpactAtTwoPinnedRevisions(t *testing.T) {
	t.Parallel()
	const contract = "native/typescript/src/wire.ts"
	const client = "native/typescript/src/client.ts"
	const testPath = "native/typescript/test/client.test.ts"
	const adr = "docs/adr/transport.md"
	const first = "type Payload = { scope: string };"
	const second = "type Payload = { scope: string; revision: string };"
	repo := newRepo(t)
	before := repo.build(repo.commit(tree{
		contract: "export " + first + "\n",
		client:   "import type { Payload } from './wire.js';\nexport function submit(payload: Payload) { return payload.scope; }\n",
		testPath: "import { submit } from '../src/client.js';\nsubmit({scope: 'public'});\n",
		adr:      "The contract is sent by `native/typescript/src/client.ts`.\n",
	}))
	next := repo.commit(tree{contract: "export " + second + "\n"})
	after := repo.update(before, next)
	same2(t, "full rebuild digest", after.Digest, repo.build(next).Digest)

	for _, revision := range []struct {
		index *Index
		text  string
	}{{before.Index, first}, {after.Index, second}} {
		x := revision.index
		hits := FindSymbols(x, "Payload")
		if len(hits) != 1 || hits[0].Path != contract {
			t.Fatalf("unexpected type definitions at %s: %v", x.Commit, hits)
		}
		citation, err := Cite(t.Context(), repo.repo, x, contract, hits[0].Span.Start, hits[0].Span.End)
		if err != nil {
			t.Fatal(err)
		}
		resolved, err := ResolveCitation(t.Context(), repo.repo, x.Repo, citation)
		if err != nil || !resolved.OK || resolved.Text != "export "+revision.text || citation.Commit != x.Commit {
			t.Fatalf("citation at %s resolved to %+v, %v", x.Commit, resolved, err)
		}
		r := impactOf(t, x, ImpactOptions{MinConfidence: 0.3, MaxDepth: 2}, contract+"#Payload")
		same2(t, "test impact", pathsOf(r.Tests), []string{testPath})
		same2(t, "decision impact", pathsOf(r.Docs), []string{adr})
		same2(t, "pinned impact revision", r.Commit, x.Commit)
		t.Logf("%s citation %s", x.Commit, citation.SpanSHA256)
	}
}
