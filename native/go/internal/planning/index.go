package planning

import (
	json "encoding/json/v2"
	"os"
	"regexp"
	"strings"

	codeindex "github.com/DeFiScoring/model/native/go/internal/index"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Index is the part of dsi.code-index.v1 that planning reads. Other members are ignored.
type Index struct {
	Schema string `json:"schema"`
	Repo   string `json:"repo"`
	Commit string `json:"commit"`
	Files  map[string]struct {
		Blob  string  `json:"blob"`
		Bytes int64   `json:"bytes"`
		Role  *string `json:"role"`
	} `json:"files"`
	Symbols   []Symbol                `json:"symbols"`
	Edges     []IndexEdge             `json:"edges"`
	Extractor codeindex.ExtractorInfo `json:"extractor"`
	Excluded  []codeindex.Excluded    `json:"excluded"`
}

// ByteSpan is a span of the code index. It counts bytes.
type ByteSpan struct {
	Start   int `json:"start"`
	End     int `json:"end"`
	Line    int `json:"line,omitzero"`
	EndLine int `json:"end_line,omitzero"`
}

// Symbol is a definition in a source file.
type Symbol struct {
	Path string   `json:"path"`
	Name string   `json:"name"`
	Kind string   `json:"kind"`
	Span ByteSpan `json:"span"`
}

// RouteName is a route of an API.
type RouteName struct {
	Method *string `json:"method"`
	Match  string  `json:"match,omitzero"`
	Path   string  `json:"path"`
}

// CodePlace is a file, and a symbol in it when it is known.
type CodePlace struct {
	Path   string  `json:"path"`
	Symbol *string `json:"symbol"`
}

// IndexNode is one end of an edge: a place in code, a route or a table.
type IndexNode struct {
	Path   string     `json:"path,omitzero"`
	Symbol *string    `json:"symbol,omitzero"`
	Route  *RouteName `json:"route,omitzero"`
	Table  string     `json:"table,omitzero"`
	Schema string     `json:"schema,omitzero"`
}

// IndexEdge joins two nodes. Source is the file that states the fact.
type IndexEdge struct {
	Type       string    `json:"type"`
	From       IndexNode `json:"from"`
	To         IndexNode `json:"to"`
	Confidence float64   `json:"confidence"`
	Source     string    `json:"source"`
	Span       ByteSpan  `json:"span"`
}

var digestLine = regexp.MustCompile(`^[0-9a-f]{64}$`)

// ReadIndex reads the file that the index command stores: a digest line, then the index and its build facts.
func ReadIndex(file string) (*Index, error) {
	b, err := os.ReadFile(file)
	if err != nil {
		return nil, wire.Fail(wire.Usage, "unreadable_input")
	}
	head, body, _ := strings.Cut(string(b), "\n")
	if !digestLine.MatchString(head) {
		return nil, wire.Fail(wire.Usage, "bad_index")
	}
	if wire.SHA256Hex([]byte(body)) != head {
		return nil, wire.Fail(wire.Drift, "index_digest_mismatch")
	}
	var doc struct {
		Index *Index `json:"index"`
	}
	if _, err := wire.Parse([]byte(body)); err != nil || json.Unmarshal([]byte(body), &doc) != nil || doc.Index == nil {
		return nil, wire.Fail(wire.Usage, "bad_index")
	}
	if doc.Index.Extractor != codeindex.Extractor {
		return nil, wire.Fail(wire.Drift, "index_not_reusable", "rebuild the index with the current extractor")
	}
	return doc.Index, nil
}
