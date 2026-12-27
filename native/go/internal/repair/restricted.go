package repair

import "github.com/DeFiScoring/model/native/go/internal/index"

// What a writer never sees and never changes: evaluation content and files that hold secrets. The rules are those of the code index (#9).
// The verifier still runs the tests with every file, so it can fail where the writer could not know why.
var restrictedRules = index.DefaultPolicy().Restricted()

// Restricted tells whether a writer may not see a file.
func Restricted(path string) bool { return anyMatch(restrictedRules, path) }

func unrestricted(m map[string]string) map[string]string {
	out := make(map[string]string, len(m))
	for p, v := range m {
		if !Restricted(p) {
			out[p] = v
		}
	}
	return out
}

// WriterView is the same tree without the restricted files. Their names are left out as well.
func WriterView(t Tree) Tree {
	return Tree{t.Commit, unrestricted(t.Files), unrestricted(t.Blobs), unrestricted(t.Modes)}
}
