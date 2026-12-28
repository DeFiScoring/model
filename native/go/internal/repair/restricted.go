package repair

import (
	"github.com/DeFiScoring/model/native/go/internal/evalpath"
	"github.com/DeFiScoring/model/native/go/internal/index"
)

// What a writer never sees and never changes: evaluation content and files that hold secrets. The rules are those of the code index (#9).
// The verifier still runs the tests with every file, so it can fail where the writer could not know why.
var secretRules = index.DefaultPolicy().Secrets()

// Restricted tells whether a writer may not see a file because of its name.
func Restricted(path string) bool { return evalpath.Held(path) || anyMatch(secretRules, path) }

// WriterView is the same tree without the restricted files. Their names are left out as well. A copy of evaluation content under another name
// is restricted too, so t has to have every file of the revision.
func WriterView(t Tree) Tree {
	held := evalpath.Paths(t.Files)
	return Tree{t.Commit, unrestricted(t.Files, held), unrestricted(t.Blobs, held), unrestricted(t.Modes, held)}
}

func unrestricted(m map[string]string, held map[string]bool) map[string]string {
	out := make(map[string]string, len(m))
	for p, v := range m {
		if !held[p] && !Restricted(p) {
			out[p] = v
		}
	}
	return out
}
