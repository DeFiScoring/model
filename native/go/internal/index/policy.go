package index

import (
	_ "embed"
	"encoding/json/jsontext"
	json "encoding/json/v2"
	"regexp"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/evalpath"
	"github.com/DeFiScoring/model/native/go/internal/gitread"
	"github.com/DeFiScoring/model/native/go/internal/jsre"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

//go:embed policy.v1.json
var policyFile []byte

// The reasons for files that must reach nobody.
const (
	heldOut    = "restricted-heldout"
	secretFile = "secret-file"
)

// Rule gives one reason to leave files out. The patterns ignore case.
type Rule struct {
	Patterns []string `json:"patterns"`
	Reason   string   `json:"reason"`
}

// LanguageRule names the files of one language.
type LanguageRule struct{ Name, Pattern string }

// LanguageRules are tried in order. In JSON they are one object.
type LanguageRules []LanguageRule

// Policy is dsi.index-policy.v1. It chooses the entries of a commit that may be indexed, from the metadata of the tree only.
type Policy struct {
	Comment    string        `json:"comment,omitzero"`
	Evaluation string        `json:"evaluation,omitzero"` // the digest of the evaluation rules, which Compile sets
	Exclude    []Rule        `json:"exclude"`
	Languages  LanguageRules `json:"languages"`
	MaxBytes   int64         `json:"max_bytes"`
	Schema     string        `json:"schema"`
}

// MarshalJSONTo writes one object.
func (l LanguageRules) MarshalJSONTo(e *jsontext.Encoder) error {
	m := make(map[string]string, len(l))
	for _, r := range l {
		m[r.Name] = r.Pattern
	}
	return marshalMap(e, m)
}

// UnmarshalJSONFrom keeps the order of the file.
func (l *LanguageRules) UnmarshalJSONFrom(d *jsontext.Decoder) error {
	*l = LanguageRules{}
	if t, err := d.ReadToken(); err != nil || t.Kind() != '{' {
		return wire.Fail(wire.Usage, "bad_index_policy")
	}
	for d.PeekKind() == '"' {
		var r LanguageRule
		if err := json.UnmarshalDecode(d, &r.Name); err != nil {
			return err
		}
		if err := json.UnmarshalDecode(d, &r.Pattern); err != nil {
			return err
		}
		*l = append(*l, r)
	}
	_, err := d.ReadToken()
	return err
}

// ParsePolicy reads a policy file.
func ParsePolicy(data []byte) (*Policy, error) {
	p := &Policy{}
	if err := wire.Decode(data, p); err != nil || p.Schema != "dsi.index-policy.v1" {
		return nil, wire.Fail(wire.Usage, "bad_index_policy")
	}
	return p, nil
}

// DefaultPolicy returns a new copy of the built-in policy.
func DefaultPolicy() *Policy {
	p, err := ParsePolicy(policyFile)
	if err != nil {
		panic(err)
	}
	return p
}

// Secrets returns the rules for files that hold secrets. Whatever shows files to an agent must leave these out, as well as the files of evalpath.
func (p *Policy) Secrets() []*jsre.RE {
	var out []*jsre.RE
	for _, r := range p.Exclude {
		if r.Reason == secretFile {
			for _, x := range r.Patterns {
				out = append(out, jsre.Compile(x, "i"))
			}
		}
	}
	if len(out) == 0 {
		panic("index: the policy names no " + secretFile)
	}
	return out
}

// pattern has two engines. They agree on ASCII text, where the standard one is faster.
type pattern struct {
	fast *regexp.Regexp
	full *jsre.RE
}

func (p pattern) match(s string, ascii bool) bool {
	if ascii && p.fast != nil {
		return p.fast.MatchString(s)
	}
	return p.full.Test(s)
}

// plainParts are an escaped sign and a class.
var plainParts = regexp.MustCompile(`\\.|\[[^\]]*\]`)

// newPattern refuses an expression that no engine reads.
func newPattern(text, flags string) (p pattern, err error) {
	defer func() {
		if recover() != nil {
			err = wire.Fail(wire.Usage, "bad_index_policy")
		}
	}()
	p.full = jsre.Compile(text, flags)
	// "\s", "\S" and "." outside of a class differ between the engines also for ASCII.
	if !strings.Contains(text, `\s`) && !strings.Contains(text, `\S`) && !strings.Contains(plainParts.ReplaceAllString(text, ""), ".") {
		if flags == "i" {
			text = "(?i)" + text
		}
		if fast, err := regexp.Compile(text); err == nil {
			p.fast = fast
		}
	}
	return p, nil
}

// Rules is a policy that is ready to use. It is safe for concurrent use.
type Rules struct {
	digest    string
	maxBytes  int64
	exclude   []compiledRule
	languages []compiledRule
}

type compiledRule struct {
	name     string
	patterns []pattern
}

// Compile checks a policy. nil means the built-in one.
func (p *Policy) Compile() (*Rules, error) {
	if p == nil {
		p = DefaultPolicy()
	}
	if p.Schema != "dsi.index-policy.v1" {
		return nil, wire.Fail(wire.Usage, "bad_index_policy")
	}
	// The digest covers the evaluation rules as well, so an index that was made under other ones is not used again.
	bound := *p
	bound.Evaluation = evalpath.Digest()
	d, err := digestOf(&bound)
	if err != nil {
		return nil, wire.Fail(wire.Usage, "bad_index_policy")
	}
	r := &Rules{digest: d, maxBytes: p.MaxBytes}
	for _, x := range p.Exclude {
		c := compiledRule{name: x.Reason}
		for _, text := range x.Patterns {
			one, err := newPattern(text, "i")
			if err != nil {
				return nil, err
			}
			c.patterns = append(c.patterns, one)
		}
		r.exclude = append(r.exclude, c)
	}
	for _, x := range p.Languages {
		one, err := newPattern(x.Pattern, "")
		if err != nil {
			return nil, err
		}
		r.languages = append(r.languages, compiledRule{x.Name, []pattern{one}})
	}
	return r, nil
}

// Digest names the policy.
func (r *Rules) Digest() string { return r.digest }

func first(rules []compiledRule, path string) string {
	ascii := isASCII(path)
	for _, r := range rules {
		for _, p := range r.patterns {
			if p.match(path, ascii) {
				return r.name
			}
		}
	}
	return ""
}

// Language is the parser for a path, or "" for a file without one.
func (r *Rules) Language(path string) string { return first(r.languages, path) }

// ExcludedPath is the reason to leave out a path because of its name alone, or "".
func (r *Rules) ExcludedPath(path string) string {
	if !safePath(path) {
		return "unsafe-path"
	}
	if evalpath.Held(path) {
		return heldOut
	}
	return first(r.exclude, path)
}

// Excluded is the reason to leave out an entry, or "". It looks at the metadata only.
func (r *Rules) Excluded(e gitread.Entry) string {
	switch {
	case !e.ValidPath:
		return "path-not-utf8"
	case e.Mode == "120000":
		return "symlink"
	case e.Type != "blob":
		return "submodule"
	}
	if why := r.ExcludedPath(e.Path); why != "" {
		return why
	}
	if e.Bytes > r.maxBytes {
		return "oversize"
	}
	return ""
}

func safePath(p string) bool {
	for part := range strings.SplitSeq(p, "/") {
		if part == "." || part == ".." {
			return false
		}
	}
	// The first implementation could not hold "__proto__". The name stays out, so that both give the same index.
	return p != "__proto__" && !strings.ContainsFunc(p, func(r rune) bool { return r < 0x20 || r == 0x7f || r == '\\' })
}

var (
	inFixtures  = regexp.MustCompile(`(?:^|/)(?:fixtures|__fixtures__)/`)
	inSupport   = regexp.MustCompile(`(?:^|/)(?:test|tests|__tests__)/(?:lib|support|helpers)/`)
	inTests     = regexp.MustCompile(`(?:^|/)(?:test|tests|__tests__)/|\.(?:test|spec)\.[cm]?[jt]sx?$|(?:^|/)(?:test_[^/]*|[^/]*_test|conftest)\.py$|_test\.go$`)
	isMigration = regexp.MustCompile(`(?:^|/)migrations/[^/]+\.sql$`)
	inDecisions = regexp.MustCompile(`(?:^|/)(?:adr|adrs|decisions)/`)
)

// RoleOf is the role of a file from its path: "fixture", "test-support", "test", "migration", "decision", "doc" or "source".
// Fixtures are data for tests, so they neither define nor cover product behaviour.
func RoleOf(path string) string {
	switch {
	case inFixtures.MatchString(path):
		return "fixture"
	case inSupport.MatchString(path):
		return "test-support"
	case inTests.MatchString(path):
		return "test"
	case isMigration.MatchString(path):
		return "migration"
	case !strings.HasSuffix(path, ".md"):
		return "source"
	case inDecisions.MatchString(path):
		return "decision"
	}
	return "doc"
}
