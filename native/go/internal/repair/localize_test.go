package repair

import (
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/index"
)

func TestReachAndWordsEqualTheOldOnes(t *testing.T) {
	t.Parallel()
	var v struct {
		Reach []struct {
			Edges [][]any
			Out   map[string]float64
		}
		Words [][]any
	}
	load(t, "localize", &v)
	many(t, len(v.Reach), len(v.Words))
	for _, r := range v.Reach {
		var edges []index.Edge
		for _, e := range r.Edges {
			node := func(i int) index.Node {
				n := index.Node{Path: e[i].(string)}
				if s, ok := e[i+1].(string); ok {
					n.Symbol = &s
				}
				return n
			}
			edges = append(edges, index.Edge{Type: e[0].(string), Confidence: e[1].(float64), From: node(2), To: node(4)})
		}
		same(t, "reach", Reach(edges, "test/t.test.mjs"), r.Out)
	}
	for _, w := range v.Words {
		message, _ := w[0].(string)
		got := []any{}
		for _, x := range DifferenceWords(message) {
			got = append(got, x)
		}
		same(t, "words of "+message, any(got), w[1])
	}
}

func TestSecurityFindingsEqualTheOldOnes(t *testing.T) {
	t.Parallel()
	var v struct {
		Old  map[string]string
		Rows [][3]any
	}
	load(t, "security", &v)
	many(t, len(v.Rows))
	for _, r := range v.Rows {
		path := r[0].(string)
		found := map[string]bool{}
		for _, x := range fileRisks(PatchFile{Path: path, After: r[1].(string)}, v.Old[path]) {
			found[x] = true
		}
		got := []any{}
		for _, x := range sortedKeys(found) {
			got = append(got, x)
		}
		same(t, path+"\n"+r[1].(string), any(got), r[2])
	}
}
