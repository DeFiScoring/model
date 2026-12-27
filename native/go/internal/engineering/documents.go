package engineering

import (
	"path"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/jsre"
)

var (
	linkRE   = jsre.Compile(`\]\(([^)\s]+)\)`, "")
	placeRE  = jsre.Compile("`((?:[\\w.-]+/)+[\\w.-]+\\.[A-Za-z]{1,5})`", "")
	fenceRE  = jsre.Compile("^\\s*(?:```|~~~)", "")
	schemeRE = jsre.Compile(`^[a-z][a-z0-9+.-]*:`, "i")
)

// Reference is a place in a document that points to a file which does not exist.
type Reference struct {
	Path   string `json:"path,omitzero"`
	Line   int    `json:"line"`
	Target string `json:"target"`
}

// ReferenceProblems finds the broken references of one Markdown file. It reads nothing on the network.
func ReferenceProblems(files map[string]string, file string) []Reference {
	dirs := map[string]bool{}
	for p := range files {
		for d := path.Dir(p); d != "." && d != "/" && !dirs[d]; d = path.Dir(d) {
			dirs[d] = true
		}
	}
	exists := func(p string) bool {
		_, ok := files[p]
		return ok || dirs[strings.TrimSuffix(p, "/")]
	}
	out := []Reference{}
	fence := false
	for i, line := range strings.Split(files[file], "\n") {
		if fenceRE.Test(line) {
			fence = !fence
			continue
		}
		if fence {
			continue
		}
		for _, m := range linkRE.FindAll(line) {
			target, _, _ := strings.Cut(m.Groups[1].Text, "#")
			if target == "" || schemeRE.Test(target) {
				continue
			}
			full := path.Join(path.Dir(file), target)
			if strings.HasSuffix(target, "/") {
				full += "/"
			}
			if !exists(full) {
				out = append(out, Reference{Line: i + 1, Target: target})
			}
		}
		for _, m := range placeRE.FindAll(line) {
			if t := m.Groups[1].Text; !exists(t) {
				out = append(out, Reference{Line: i + 1, Target: t})
			}
		}
	}
	return out
}
