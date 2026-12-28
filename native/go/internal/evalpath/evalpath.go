// Package evalpath knows which files of a tree hold evaluation cases or answers. Every Go reader asks it, and the Python readers and the
// Rust runner embed the same rules. So a file that one of them holds back is held back by all of them.
package evalpath

import (
	_ "embed"
	"regexp"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

//go:embed rules.v1.json
var file []byte

type exception struct {
	Prefix  string `json:"prefix"`
	Suffix  string `json:"suffix"`
	Purpose string `json:"purpose"`
	Owner   int64  `json:"owner"`
}

type rules struct {
	Schema     string      `json:"schema"`
	Version    int64       `json:"version"`
	Comment    string      `json:"comment"`
	Held       []string    `json:"held"`
	Exceptions []exception `json:"exceptions"`
}

var (
	digest     = wire.SHA256Hex(file)
	known, all = compile(file)
)

// compile stops the program when the rules are damaged. Without them nothing could be shown safely.
func compile(data []byte) (rules, *regexp.Regexp) {
	var r rules
	if err := wire.Decode(data, &r); err != nil || r.Schema != "dsi.evaluation-rules.v1" || r.Version < 1 || len(r.Held) == 0 {
		panic("evalpath: the rules are damaged")
	}
	for _, p := range r.Held {
		if p == "" {
			panic("evalpath: the rules are damaged")
		}
	}
	for _, e := range r.Exceptions {
		if e.Prefix == "" || e.Suffix == "" || e.Purpose == "" || e.Owner < 1 {
			panic("evalpath: an exception needs a place, a purpose and an owner")
		}
	}
	return r, regexp.MustCompile("(?:" + strings.Join(r.Held, ")|(?:") + ")")
}

// Digest names the rules. Whatever stores a decision about a path stores it too, so that other rules make the decision again.
func Digest() string { return digest }

// Held tells whether a path is evaluation material because of its name.
func Held(path string) bool {
	for _, e := range known.Exceptions {
		if strings.HasPrefix(path, e.Prefix) && strings.HasSuffix(path, e.Suffix) {
			path = path[len(e.Prefix):]
			break
		}
	}
	return all.MatchString(plain(path))
}

// plain changes ASCII letters only. Another letter that looks the same is another name.
func plain(s string) string {
	b := []byte(s)
	for i, c := range b {
		switch {
		case 'A' <= c && c <= 'Z':
			b[i] = c + 'a' - 'A'
		case c == '\\':
			b[i] = '/'
		}
	}
	return string(b)
}

// Blobs are the contents that lie at a held path of a tree. The same bytes are held under every other name. An empty file says nothing.
func Blobs(tree []gitread.Entry) map[string]bool {
	out := map[string]bool{}
	for _, e := range tree {
		if e.Type == "blob" && e.Bytes > 0 && Held(e.Path) {
			out[e.OID] = true
		}
	}
	return out
}

// Paths are the paths of a tree that are held because of their name or their bytes. files has the content of each path.
func Paths(files map[string]string) map[string]bool {
	contents, out := map[string]bool{}, map[string]bool{}
	for p, text := range files {
		if Held(p) {
			out[p] = true
			contents[text] = text != ""
		}
	}
	for p, text := range files {
		if contents[text] {
			out[p] = true
		}
	}
	return out
}
