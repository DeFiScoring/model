package engineering

import (
	"context"
	"os"
	"path"
	"path/filepath"
	"regexp"
	"slices"
	"strings"

	json "encoding/json/v2"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/planning"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// The approved sources of a dossier: released research (#8), reviewed engineering memory (#27) and the code of the base commit (#9).
// Python looks them up. This file asks, and guards every answer.

// SourcesSchema names the configuration and EvidenceSchema the result.
const (
	SourcesSchema  = "dsi.engineering-sources.v1"
	EvidenceSchema = "dsi.engineering-evidence.v1"
)

// SourcesConfig names the private stores of the operator. Keyring and Exclusions are files. Exclusions holds the opaque IDs of
// evaluation material. Go checks that everything is there, and only the service reads the stores.
type SourcesConfig struct {
	Schema     string        `json:"schema"`
	Release    ReleaseStore  `json:"release"`
	Exclusions string        `json:"exclusions"`
	Memory     *MemoryStores `json:"memory"`
}

// ReleaseStore names a release channel and what it is used for.
type ReleaseStore struct {
	Dir       string `json:"dir"`
	Watermark string `json:"watermark"`
	Keyring   string `json:"keyring"`
	Channel   string `json:"channel"`
	Purpose   string `json:"purpose"`
	Audience  string `json:"audience"`
}

// MemoryStores are the directories of the engineering memory.
type MemoryStores struct {
	Attempts   string `json:"attempts"`
	Verified   string `json:"verified"`
	Watermarks string `json:"watermarks"`
}

func readable(file string, into any) error {
	b, err := os.ReadFile(file)
	if err != nil || json.Unmarshal(b, into) != nil {
		return wire.Fail(wire.Unavailable, "sources_not_readable")
	}
	return nil
}

func exactly(v any, keys ...string) bool {
	o, ok := v.(object)
	if !ok || len(o) != len(keys) {
		return false
	}
	for _, k := range keys {
		if _, has := o[k]; !has {
			return false
		}
	}
	return true
}

// ReadSources checks a configuration. A store that is missing is an error, because a typing error would otherwise look like an empty one.
func ReadSources(data []byte) (*SourcesConfig, error) {
	bad := func(what string) error { return wire.Fail(wire.Usage, "sources_not_valid", what) }
	v, err := wire.Parse(data)
	if err != nil || !exactly(v, "schema", "release", "exclusions", "memory") {
		return nil, bad("fields")
	}
	o := v.(object)
	if o["schema"] != SourcesSchema {
		return nil, bad("schema")
	}
	if !exactly(o["release"], "dir", "watermark", "keyring", "channel", "purpose", "audience") {
		return nil, bad("release")
	}
	if o["memory"] != nil && !exactly(o["memory"], "attempts", "verified", "watermarks") {
		return nil, bad("memory")
	}
	c := &SourcesConfig{}
	if json.Unmarshal(data, c) != nil {
		return nil, bad("fields")
	}
	var list any
	if err := readable(c.Exclusions, &list); err != nil {
		return nil, err
	}
	if !exactly(list, "version", "ids", "digests", "families") {
		return nil, bad("exclusions")
	}
	for k, x := range list.(object) {
		l, isList := x.([]any)
		_, isText := x.(string)
		if k == "version" && !isText || k != "version" && (!isList || len(stringsOf(x)) != len(l)) {
			return nil, bad("exclusions")
		}
	}
	dirs := [][2]string{{"release", c.Release.Dir}}
	if m := c.Memory; m != nil {
		dirs = append(dirs, [2]string{"attempts", m.Attempts}, [2]string{"verified", m.Verified}, [2]string{"watermarks", m.Watermarks})
	}
	for _, d := range dirs {
		if s, err := os.Stat(d[1]); err != nil || !s.IsDir() || !filepath.IsAbs(d[1]) {
			return nil, wire.Fail(wire.Unavailable, "source_not_found", d[0])
		}
	}
	return c, readable(c.Release.Keyring, new(any))
}

// Sources asks the Python services about the stores of one configuration.
type Sources struct {
	config *SourcesConfig
	asker
}

// OpenSources connects a configuration to the services. now is the time in milliseconds.
func OpenSources(c *SourcesConfig, caller bridge.Caller, now func() int64) *Sources {
	return &Sources{config: c, asker: asker{caller: caller, now: now}}
}

// Memory is the engineering memory for the planner, or nil when the configuration has none.
func (s *Sources) Memory() planning.Memory {
	if s == nil || s.config != nil && s.config.Memory == nil {
		return nil
	}
	return memory{s}
}

type memory struct{ s *Sources }

// Lookup passes on what the service found. An answer about something else, or without the state of the withdrawals, is refused.
func (m memory) Lookup(ctx context.Context, q planning.MemoryQuery) (*planning.MemoryAnswer, error) {
	var a MemoryAnswer
	if err := m.s.ask(ctx, MethodMemory, MemoryQuestion{q.Repo, q.AsOf, m.s.config}, &a); err != nil {
		return nil, err
	}
	if a.Repo != q.Repo || a.AsOf != q.AsOf {
		return nil, wire.Fail(wire.Drift, "memory_of_something_else")
	}
	if err := m.s.fresh(a.Revocations); err != nil {
		return nil, err
	}
	out := &planning.MemoryAnswer{History: a.History, Withheld: a.Withheld, RevocationSequence: int(a.Revocations.Sequence)}
	for _, h := range a.Hits {
		if h.ID == "" || h.Kind == "repair" && h.Cause == nil {
			return nil, wire.Fail(wire.Refused, "memory_not_valid")
		}
		e := planning.MemoryEntry{ID: h.ID, Kind: h.Kind, Scope: h.Scope, Counterevidence: h.Counterevidence, EnvironmentMatches: h.EnvironmentMatches, ReceiptDigests: h.ReceiptDigests, DecisionDigest: h.DecisionDigest, Authenticated: h.Authenticated, Trust: h.Trust, Status: h.Status}
		if h.Cause != nil {
			e.Cause = *h.Cause
		}
		out.Hits = append(out.Hits, e)
	}
	return out, nil
}

// CitedPassage names a passage without its text, because a dossier is kept longer than an approval.
type CitedPassage struct {
	ID               string `json:"id"`
	Kind             string `json:"kind"`
	Source           any    `json:"source"`
	Digest           string `json:"digest"`
	State            string `json:"state"`
	Trust            string `json:"trust"`
	Supported        bool   `json:"supported"`
	Disputed         bool   `json:"disputed"`
	InjectionSuspect bool   `json:"injection_suspect"`
}

// Evidence names the passages that were found for one commit and one time. Known false is an abstention with its reason.
type Evidence struct {
	Schema          string         `json:"schema"`
	Revision        string         `json:"revision"`
	AsOf            string         `json:"as_of"`
	Known           bool           `json:"known"`
	Reason          *string        `json:"reason"`
	Release         *Release       `json:"release"`
	QuestionsDigest *string        `json:"questions_digest"`
	Passages        []CitedPassage `json:"passages"`
	Excluded        int            `json:"excluded"`
}

// MarshalJSON writes a short form when nobody asked at all, as the first implementation did.
func (e Evidence) MarshalJSON() ([]byte, error) {
	if e.Schema == "" {
		return wire.Canonical(object{"known": false, "reason": e.Reason, "passages": []any{}})
	}
	type whole Evidence
	return wire.Canonical(whole(e))
}

func noSources() *Evidence {
	why := "sources_not_supplied"
	return &Evidence{Reason: &why, Passages: []CitedPassage{}}
}

var notWordRE = regexp.MustCompile(`[^\p{L}\p{N}_ -]+`)

// QuestionsOf is one question from the title of the issue and one for each name of a target. They hold only words, so that the text of
// an issue cannot carry a filter or a command.
func QuestionsOf(title string, targets []string) []string {
	list := []string{title}
	for _, t := range targets {
		p, symbol, named := strings.Cut(t, "#")
		if !named {
			symbol = path.Base(p)
			symbol = strings.TrimSuffix(symbol, path.Ext(symbol))
		}
		list = append(list, symbol)
	}
	for i, s := range list {
		list[i] = cut(trim(oneLine(notWordRE.ReplaceAllString(s, " "))), 500)
	}
	return some(slices.DeleteFunc(unique(list), func(s string) bool { return s == "" }), 6)
}

// About says what evidence is wanted for.
type About struct {
	Name, Clone, Commit string
	Title               string
	Targets             []string
	AsOf                string
	K                   int // passages for each question. 0 is 6
}

const maxPassages = 50

func citation(source any, commit string) bool {
	o, _ := source.(object)
	return len(wire.Problems("citation", source)) == 0 && (o["kind"] != "git" || o["commit"] == commit)
}

// Collect asks for the passages about a piece of work. A nil s means that no source was supplied.
func (s *Sources) Collect(ctx context.Context, q About) (*Evidence, error) {
	e := &Evidence{Schema: EvidenceSchema, Revision: q.Commit, AsOf: q.AsOf, Passages: []CitedPassage{}}
	none := func(reason string) *Evidence {
		return &Evidence{Schema: EvidenceSchema, Revision: q.Commit, AsOf: q.AsOf, Reason: &reason, QuestionsDigest: e.QuestionsDigest, Passages: []CitedPassage{}}
	}
	if s == nil {
		return none("sources_not_supplied"), nil
	}
	if q.K == 0 {
		q.K = 6
	}
	questions := QuestionsOf(q.Title, q.Targets)
	digest := wire.MustDigest(questions)
	e.QuestionsDigest = &digest
	var refusals []string
	answered := false
	at := map[string]int{}
	invalid := wire.Fail(wire.Refused, "evidence_not_valid")
	for _, query := range questions {
		var a SearchAnswer
		if err := s.ask(ctx, MethodSearch, SearchQuestion{q.Name, q.Clone, q.Commit, q.AsOf, query, q.K, s.config}, &a); err != nil {
			return nil, err
		}
		if a.Status != "ok" {
			code := "retrieval_not_valid"
			if a.Code != nil && wire.IsReason(*a.Code) {
				code = *a.Code
			}
			refusals = append(refusals, code)
			continue
		}
		if a.Revision == nil || *a.Revision != q.Commit {
			return nil, wire.Fail(wire.Drift, "evidence_of_another_revision")
		}
		if answered && !sameRelease(e.Release, a.Release) {
			return nil, wire.Fail(wire.Drift, "release_changed_between_questions")
		}
		if err := s.release(a.Release, a.Revocations); err != nil {
			return nil, err
		}
		if len(a.Passages) > maxPassages || a.Excluded < 0 {
			return nil, invalid
		}
		answered, e.Release, e.Excluded = true, a.Release, max(e.Excluded, a.Excluded)
		for _, p := range a.Passages {
			if p.ID == "" || wire.SHA256Hex([]byte(p.Text)) != p.Digest || !citation(p.Source, q.Commit) || a.Release == nil && p.Kind != "code" {
				return nil, invalid
			}
			row := CitedPassage{p.ID, p.Kind, p.Source, p.Digest, p.State, p.Trust, p.Supported, p.Disputed, p.InjectionSuspect}
			i, known := at[p.ID]
			if !known {
				at[p.ID] = len(e.Passages)
				e.Passages = append(e.Passages, row)
				continue
			}
			// A dispute or a warning in one answer stays, whatever another answer says.
			old := e.Passages[i]
			row.Supported, row.Disputed, row.InjectionSuspect = old.Supported || row.Supported, old.Disputed || row.Disputed, old.InjectionSuspect || row.InjectionSuspect
			e.Passages[i] = row
		}
	}
	// A record can be withdrawn between two questions, so each one is looked up again at the end.
	now, err := s.current(ctx, q, e.Release, e.Passages)
	if err != nil {
		return nil, err
	}
	var kept []CitedPassage
	for i, p := range e.Passages {
		if now[i] == nil {
			e.Excluded++
		} else {
			kept = append(kept, p)
		}
	}
	switch {
	case len(kept) > 0:
	case len(e.Passages) > 0:
		return none("evidence_was_withdrawn"), nil
	case len(refusals) > 0:
		return none(refusals[0]), nil
	default:
		return none("no_question"), nil
	}
	slices.SortFunc(kept, func(a, b CitedPassage) int { return wire.Compare(a.ID, b.ID) })
	e.Known, e.Passages = true, kept
	return e, nil
}

func sameRelease(a, b *Release) bool { return a == b || a != nil && b != nil && *a == *b }

func (s *Sources) release(r *Release, state *Revocations) error {
	if r == nil {
		return nil
	}
	if r.Generation < 0 || !digestRE.MatchString(r.ManifestSHA256) {
		return wire.Fail(wire.Refused, "evidence_not_valid")
	}
	return s.fresh(state)
}

// current is the text of each passage at this moment, or nil for one that no longer holds.
func (s *Sources) current(ctx context.Context, q About, from *Release, list []CitedPassage) ([]*string, error) {
	if len(list) == 0 {
		return nil, nil
	}
	cited := make([]any, len(list))
	for i, p := range list {
		cited[i] = p.Source
	}
	var a CurrentAnswer
	if err := s.ask(ctx, MethodCurrent, CurrentQuestion{q.Name, q.Clone, q.Commit, q.AsOf, cited, s.config}, &a); err != nil {
		return nil, err
	}
	if len(a.Items) != len(list) {
		return nil, wire.Fail(wire.Unavailable, "service_answer_malformed")
	}
	if from != nil {
		if a.Release == nil {
			return nil, wire.Fail(wire.Drift, "release_changed_between_questions")
		}
		if err := s.release(a.Release, a.Revocations); err != nil {
			return nil, err
		}
	}
	out := make([]*string, len(list))
	for i, x := range a.Items {
		if x.OK && x.Digest != nil && x.Text != nil && *x.Digest == list[i].Digest && wire.SHA256Hex([]byte(*x.Text)) == list[i].Digest {
			out[i] = x.Text
		}
	}
	return out, nil
}

// problem says why evidence cannot be part of a dossier for this commit and time, or "".
func (e *Evidence) problem(commit, asOf string) string {
	switch {
	case e.Schema != EvidenceSchema || e.Passages == nil:
		return "evidence_not_valid"
	case e.Revision != commit:
		return "evidence_of_another_revision"
	case e.AsOf != asOf:
		return "evidence_of_another_time"
	case slices.ContainsFunc(e.Passages, func(p CitedPassage) bool { return !digestRE.MatchString(p.Digest) || !citation(p.Source, commit) }):
		return "evidence_not_valid"
	}
	return ""
}

// Passage is the current text of a source.
type Passage struct {
	ID   string `json:"id"`
	Kind string `json:"kind"`
	Text string `json:"text"`
}

// Current gives the text of the passages again, right before somebody uses it, and the IDs of those that were withdrawn since.
// Rejected, superseded, proposed, disputed and suspicious passages are for a person only.
func (s *Sources) Current(ctx context.Context, d *Dossier, clone string) (usable []Passage, gone []string, err error) {
	var list []CitedPassage
	for _, p := range d.Evidence.Passages {
		if p.Supported && !p.Disputed && !p.InjectionSuspect && p.Kind != "proposal" && (p.State == "current" || p.State == "verified") {
			list = append(list, p)
		}
	}
	now, err := s.current(ctx, About{Name: d.Repo, Clone: clone, Commit: d.BaseSHA, AsOf: d.Evidence.AsOf}, d.Evidence.Release, list)
	if err != nil {
		return nil, nil, err
	}
	for i, p := range list {
		if now[i] == nil {
			gone = append(gone, p.ID)
		} else {
			usable = append(usable, Passage{p.ID, p.Kind, *now[i]})
		}
	}
	return usable, gone, nil
}
