package planning

import (
	json "encoding/json/v2"
	"regexp"
	"slices"
	"strconv"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/githubsnapshot"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// SnapshotSchema names the normalized backlog.
const SnapshotSchema = "dsi.backlog-snapshot.v1"
const maxText = 40000

var shaForm = regexp.MustCompile(`^[0-9a-f]{40}$`)
var repoForm = regexp.MustCompile(`^[A-Za-z0-9-]{1,39}/[\w.-]{1,100}$`)
var oddPathForm = regexp.MustCompile(`[\x00-\x1f\x7f\\]|^/|(?:^|/)\.{1,2}(?:/|$)`)

// Page is a list that somebody read. Complete is false when pages are missing: then an absent item is unknown, not absent.
type Page[T any] struct {
	Items    []T  `json:"items"`
	Complete bool `json:"complete"`
}

// Input is a recorded backlog. Items have the field names of the GitHub REST API. Nothing here uses the network.
type Input struct {
	Repo       string
	ObservedAt string
	Issues     Page[Item]
	Pulls      Page[Item]
	Checks     []Item
}

// Item is one JSON object as it was recorded. Its fields are checked where they are used.
type Item map[string]any

func (x Item) str(key string) (string, bool) { s, ok := x[key].(string); return s, ok }
func (x Item) text(key string) string        { s, _ := x.str(key); return s }
func (x Item) isTrue(key string) bool        { b, _ := x[key].(bool); return b }
func (x Item) object(key string) Item        { o, _ := x[key].(map[string]any); return o }

// raw is the text of a field whatever its type is, for a digest of the source.
func (x Item) raw(key string) string {
	if s, ok := x.str(key); ok || x[key] == nil {
		return s
	}
	b, _ := wire.Canonical(x[key])
	return string(b)
}

func (x Item) integer(key string) (int, bool) {
	f, ok := x[key].(float64)
	return int(f), ok && f == float64(int(f)) && f <= 1<<53-1 && f >= -(1<<53-1)
}

func (x Item) time(key string) *string {
	if s, ok := x.str(key); ok {
		if _, ok := wire.UTCMillis(s); ok {
			return &s
		}
	}
	return nil
}

func (x Item) sha(key string) *string {
	if s := x.text(key); shaForm.MatchString(s) {
		return &s
	}
	return nil
}

func (x Item) oneOf(key string, allowed ...string) *string {
	if s := x.text(key); slices.Contains(allowed, s) {
		return &s
	}
	return nil
}

func (x Item) line(key string, limit int) *string {
	s := x.text(key)
	if s == "" {
		return nil
	}
	s = githubsnapshot.Line(s, limit)
	return &s
}

func badInput(what string) error { return wire.Fail(wire.Usage, "bad_input", what) }

func pageOf(v any, what string) (Page[Item], error) {
	o, _ := v.(map[string]any)
	list, ok := o["items"].([]any)
	complete, stated := o["complete"].(bool)
	if !ok || !stated {
		return Page[Item]{}, badInput(what)
	}
	p := Page[Item]{Items: make([]Item, 0, len(list)), Complete: complete}
	for _, e := range list {
		x, ok := e.(map[string]any)
		if !ok && what != "files" {
			return Page[Item]{}, wire.Fail(wire.Usage, "bad_item_number")
		}
		p.Items = append(p.Items, x)
	}
	return p, nil
}

// ReadInput reads a backlog file: one object with repo, observed_at, issues, pulls and checks, or a list of snapshots of the
// GitHub connector.
func ReadInput(data []byte) (Input, error) {
	v, err := wire.Parse(data)
	if err != nil {
		return Input{}, wire.Fail(wire.Usage, "unreadable_input")
	}
	if _, ok := v.([]any); ok {
		var list []ConnectorSnapshot
		if json.Unmarshal(data, &list) != nil {
			return Input{}, badInput("github snapshots")
		}
		return FromConnector(list)
	}
	o, _ := v.(map[string]any)
	in := Input{Repo: Item(o).text("repo"), ObservedAt: Item(o).text("observed_at")}
	if err := in.check(); err != nil {
		return Input{}, err
	}
	if in.Issues, err = pageOf(o["issues"], "issues"); err != nil {
		return Input{}, err
	}
	if in.Pulls, err = pageOf(o["pulls"], "pulls"); err != nil {
		return Input{}, err
	}
	if o["checks"] != nil {
		list, ok := o["checks"].([]any)
		if !ok {
			return Input{}, badInput("checks")
		}
		for _, e := range list {
			x, ok := e.(map[string]any)
			if !ok {
				return Input{}, wire.Fail(wire.Usage, "bad_check")
			}
			in.Checks = append(in.Checks, x)
		}
	}
	return in, nil
}

func (in Input) check() error {
	if !repoForm.MatchString(in.Repo) {
		return wire.Fail(wire.Usage, "bad_repo")
	}
	if _, ok := wire.UTCMillis(in.ObservedAt); !ok {
		return wire.Fail(wire.Usage, "bad_time")
	}
	return nil
}

// Issue is one normalized issue. Altered means that the text here is not the text on GitHub.
type Issue struct {
	Number       int      `json:"number"`
	Title        string   `json:"title"`
	Body         string   `json:"body"`
	BodySHA256   string   `json:"body_sha256"`
	SourceSHA256 string   `json:"source_sha256"`
	Altered      bool     `json:"altered"`
	Truncated    bool     `json:"truncated"`
	Redactions   []string `json:"redactions"`
	State        string   `json:"state"`
	StateReason  *string  `json:"state_reason"`
	Assigned     *bool    `json:"assigned"`
	Labels       []string `json:"labels"`
	Milestone    *string  `json:"milestone"`
	CreatedAt    *string  `json:"created_at"`
	UpdatedAt    *string  `json:"updated_at"`
	ClosedAt     *string  `json:"closed_at"`
	Parsed       Parsed   `json:"parsed"`
}

// PullPath is one changed file. Previous is its name before a rename.
type PullPath struct {
	Path     string  `json:"path"`
	Previous *string `json:"previous"`
	Status   *string `json:"status"`
}

// Pull is one normalized pull request. Head tells where its branch is: same_repository, fork, deleted or unknown.
type Pull struct {
	Number         int        `json:"number"`
	Title          string     `json:"title"`
	Body           string     `json:"body"`
	BodySHA256     string     `json:"body_sha256"`
	Truncated      bool       `json:"truncated"`
	State          string     `json:"state"`
	Draft          bool       `json:"draft"`
	CreatedAt      *string    `json:"created_at"`
	UpdatedAt      *string    `json:"updated_at"`
	ClosedAt       *string    `json:"closed_at"`
	MergedAt       *string    `json:"merged_at"`
	HeadSHA        *string    `json:"head_sha"`
	BaseSHA        *string    `json:"base_sha"`
	BaseRef        *string    `json:"base_ref"`
	HeadRef        *string    `json:"head_ref"`
	MergeCommitSHA *string    `json:"merge_commit_sha"`
	Head           string     `json:"head"`
	Links          Links      `json:"links"`
	Paths          []PullPath `json:"paths"`
	PathsComplete  bool       `json:"paths_complete"`
}

// Check is one CI result: passed, failed or not_proven.
type Check struct {
	SHA        string  `json:"sha"`
	Name       string  `json:"name"`
	Conclusion string  `json:"conclusion"`
	ObservedAt *string `json:"observed_at"`
}

// Complete tells which lists were read to the end.
type Complete struct {
	Issues bool `json:"issues"`
	Pulls  bool `json:"pulls"`
}

// Snapshot is a normalized backlog, sorted by number.
type Snapshot struct {
	Schema     string   `json:"schema"`
	Repo       string   `json:"repo"`
	ObservedAt string   `json:"observed_at"`
	Complete   Complete `json:"complete"`
	Issues     []Issue  `json:"issues"`
	Pulls      []Pull   `json:"pulls"`
	Checks     []Check  `json:"checks"`
	Gaps       []string `json:"gaps"`
}

func (s *Snapshot) issue(number int) *Issue {
	if i, ok := slices.BinarySearchFunc(s.Issues, number, func(x Issue, n int) int { return x.Number - n }); ok {
		return &s.Issues[i]
	}
	return nil
}

func (s *Snapshot) pull(number int) *Pull {
	if i, ok := slices.BinarySearchFunc(s.Pulls, number, func(x Pull, n int) int { return x.Number - n }); ok {
		return &s.Pulls[i]
	}
	return nil
}

type gapSet map[string]bool

func (g gapSet) add(when bool, gap string) {
	if when {
		g[gap] = true
	}
}

func (g gapSet) list() []string { return sortedKeys(g) }

func sortedKeys[V any](m map[string]V) []string {
	out := make([]string, 0, len(m))
	for k := range m {
		out = append(out, k)
	}
	slices.SortFunc(out, wire.Compare)
	return out
}

func sortedUnique(list []string) []string {
	out := slices.Clone(list)
	if out == nil {
		out = []string{}
	}
	slices.SortFunc(out, wire.Compare)
	return slices.Compact(out)
}

// byNumber sorts items and removes repeats. One item twice with the same content is harmless. With different content, the
// list changed while it was read.
func byNumber(items []Item, gaps gapSet, gap string) ([]Item, error) {
	at, out := map[int]int{}, []Item{}
	for _, x := range items {
		n, ok := x.integer("number")
		if !ok || n < 1 {
			return nil, wire.Fail(wire.Usage, "bad_item_number")
		}
		i, seen := at[n]
		if !seen {
			at[n] = len(out)
			out = append(out, x)
			continue
		}
		old, err := wire.Canonical(map[string]any(out[i]))
		if err != nil {
			return nil, badInput("item")
		}
		now, err := wire.Canonical(map[string]any(x))
		if err != nil {
			return nil, badInput("item")
		}
		gaps.add(string(old) != string(now), gap)
		if c := wire.Compare(x.raw("updated_at"), out[i].raw("updated_at")); c > 0 || c == 0 && wire.Compare(string(now), string(old)) > 0 {
			out[i] = x
		}
	}
	number := func(x Item) int { n, _ := x.integer("number"); return n }
	slices.SortFunc(out, func(a, b Item) int { return number(a) - number(b) })
	return out, nil
}

func clean(x Item, key string, limit int) githubsnapshot.Clean {
	return githubsnapshot.Sanitize(x.text(key), limit)
}

// issueRecord normalizes one issue. "cut" and "cleaned" come from an earlier reader, which has already changed the text.
// Reading the rest again cannot show that.
func issueRecord(repo string, x Item) (Issue, error) {
	title, body, source := clean(x, "title", 300), clean(x, "body", maxText), x.raw("body")
	state := x.oneOf("state", "open", "closed")
	if state == nil {
		return Issue{}, wire.Fail(wire.Usage, "bad_issue_state")
	}
	number, _ := x.integer("number")
	out := Issue{
		Number: number, Title: squeeze(title.Text), Body: body.Text, BodySHA256: wire.SHA256Hex([]byte(body.Text)), SourceSHA256: wire.SHA256Hex([]byte(source)),
		Altered: x.isTrue("cleaned") || source != body.Text, Truncated: x.isTrue("cut") || body.Truncated || title.Truncated,
		State: *state, StateReason: x.oneOf("state_reason", "completed", "not_planned", "reopened", "duplicate"),
		CreatedAt: x.time("created_at"), UpdatedAt: x.time("updated_at"), ClosedAt: x.time("closed_at"),
		Milestone: x.object("milestone").line("title", 200),
		Parsed:    ParseIssue(repo, title.Text, body.Text),
	}
	redactions := slices.Concat(title.Redactions, body.Redactions)
	earlier, _ := x["redactions"].([]any)
	for _, r := range earlier {
		s, _ := r.(string)
		redactions = append(redactions, githubsnapshot.Line(s, 60))
	}
	out.Redactions = sortedUnique(redactions)
	if l, ok := x["assignees"].([]any); ok {
		some := len(l) > 0
		out.Assigned = &some
	}
	labels := []string{}
	list, _ := x["labels"].([]any)
	for _, l := range list {
		s, _ := l.(string)
		if o, ok := l.(map[string]any); ok {
			s = Item(o).text("name")
		}
		if s = githubsnapshot.Line(s, 100); s != "" {
			labels = append(labels, s)
		}
	}
	out.Labels = sortedUnique(labels)
	return out, nil
}

// sameRepo compares names of repositories. GitHub ignores their case.
func sameRepo(a, b string) bool {
	a, b = strings.ToLower(a), strings.ToLower(b)
	return a == b
}

func oddPath(p string) bool { return p == "" || unitLen(p) > 1024 || oddPathForm.MatchString(p) }

func ints(v any) []int {
	out := []int{}
	list, _ := v.([]any)
	for _, e := range list {
		if f, ok := e.(float64); ok {
			out = append(out, int(f))
		}
	}
	return out
}

func pullRecord(repo string, x Item) (Pull, error) {
	title, body := clean(x, "title", 300), clean(x, "body", maxText)
	number, _ := x.integer("number")
	head, base := x.object("head"), x.object("base")
	merged := x["merged_at"] != nil && x["merged_at"] != "" && x["merged_at"] != false
	out := Pull{
		Number: number, Title: squeeze(title.Text), Body: body.Text, BodySHA256: wire.SHA256Hex([]byte(body.Text)), Truncated: x.isTrue("cut") || body.Truncated,
		State: "closed", Draft: x.isTrue("draft"), CreatedAt: x.time("created_at"), UpdatedAt: x.time("updated_at"), ClosedAt: x.time("closed_at"), MergedAt: x.time("merged_at"),
		HeadSHA: head.sha("sha"), BaseSHA: base.sha("sha"), BaseRef: base.line("ref", 200), HeadRef: head.line("ref", 200), Head: "fork", Paths: []PullPath{},
	}
	if merged {
		out.State, out.MergeCommitSHA = "merged", x.sha("merge_commit_sha")
	} else if x.text("state") == "open" {
		out.State = "open"
	}
	// The API gives no repository for a head whose fork or branch was deleted.
	if r, stated := head["repo"]; !stated {
		out.Head = "unknown"
	} else if r == nil {
		out.Head = "deleted"
	} else if sameRepo(head.object("repo").text("full_name"), repo) {
		out.Head = "same_repository"
	}
	if l := x.object("links"); l != nil {
		out.Links = Links{ints(l["closes"]), ints(l["refs"])}
	} else {
		out.Links = StatedLinks(repo, title.Text, body.Text)
	}
	files, stated := x["files"]
	if !stated {
		return out, nil
	}
	page, err := pageOf(files, "files")
	if err != nil {
		return Pull{}, badInput("files")
	}
	odd := false
	for _, f := range page.Items {
		p := PullPath{Path: f.text("filename"), Status: f.oneOf("status", "added", "modified", "removed", "renamed", "copied", "changed")}
		if old, stated := f["previous_filename"]; stated {
			s, _ := old.(string)
			p.Previous = &s
		}
		if oddPath(p.Path) || p.Previous != nil && oddPath(*p.Previous) {
			odd = true
			continue
		}
		out.Paths = append(out.Paths, p)
	}
	out.Paths = unique(out.Paths, func(p PullPath) string { return p.Path })
	slices.SortFunc(out.Paths, func(a, b PullPath) int { return wire.Compare(a.Path, b.Path) })
	n, counted := x.integer("changed_files")
	out.PathsComplete = page.Complete && !odd && (!counted || n == len(page.Items))
	return out, nil
}

// Normalize turns a recorded backlog into records with sources. The texts are read in parallel, and the result does not
// depend on that.
func Normalize(in Input) (*Snapshot, error) {
	if err := in.check(); err != nil {
		return nil, err
	}
	gaps := gapSet{}
	issues, err := byNumber(slices.DeleteFunc(slices.Clone(in.Issues.Items), func(x Item) bool {
		p := x["pull_request"]
		return p != nil && p != false && p != "" && p != 0.0
	}), gaps, "issues_changed_between_pages")
	if err != nil {
		return nil, err
	}
	pulls, err := byNumber(in.Pulls.Items, gaps, "pulls_changed_between_pages")
	if err != nil {
		return nil, err
	}
	s := &Snapshot{Schema: SnapshotSchema, Repo: in.Repo, ObservedAt: in.ObservedAt, Issues: make([]Issue, len(issues)), Pulls: make([]Pull, len(pulls)), Checks: []Check{}}
	if err := each(len(issues), func(i int) (err error) { s.Issues[i], err = issueRecord(in.Repo, issues[i]); return }); err != nil {
		return nil, err
	}
	if err := each(len(pulls), func(i int) (err error) { s.Pulls[i], err = pullRecord(in.Repo, pulls[i]); return }); err != nil {
		return nil, err
	}
	gaps.add(!in.Issues.Complete, "issues_incomplete")
	gaps.add(!in.Pulls.Complete, "pulls_incomplete")
	for _, p := range s.Pulls {
		gaps.add(p.State == "open" && !p.PathsComplete, "pull_files_incomplete")
		gaps.add(p.Truncated, "pull_text_truncated")
	}
	for _, x := range s.Issues {
		gaps.add(x.Truncated, "issue_text_truncated")
	}
	keys := map[Check]string{}
	for _, c := range in.Checks {
		sha := c.sha("sha")
		if sha == nil {
			return nil, wire.Fail(wire.Usage, "bad_check")
		}
		x := Check{SHA: *sha, Name: githubsnapshot.Line(c.text("name"), 200), Conclusion: "not_proven", ObservedAt: c.time("observed_at")}
		switch c.text("conclusion") {
		case "success":
			x.Conclusion = "passed"
		case "failure", "timed_out", "startup_failure":
			x.Conclusion = "failed"
		}
		s.Checks = append(s.Checks, x)
		b, err := wire.Canonical(x)
		if err != nil {
			return nil, wire.Fail(wire.Usage, "bad_check")
		}
		keys[x] = string(b)
	}
	slices.SortStableFunc(s.Checks, func(a, b Check) int { return wire.Compare(keys[a], keys[b]) })
	s.Complete = Complete{Issues: in.Issues.Complete && !gaps["issues_changed_between_pages"], Pulls: in.Pulls.Complete && !gaps["pulls_changed_between_pages"]}
	s.Gaps = gaps.list()
	return s, nil
}

// ConnectorSnapshot is the part of dsi.github-snapshot.v1 that planning reads.
type ConnectorSnapshot struct {
	Schema     string `json:"schema"`
	Repo       string `json:"repo"`
	ObservedAt string `json:"observed_at"`
	Issue      *struct {
		Number     float64  `json:"number"`
		State      string   `json:"state"`
		Title      string   `json:"title"`
		Body       string   `json:"body"`
		UpdatedAt  string   `json:"updated_at"`
		Redactions []string `json:"redactions"`
		Truncated  *bool    `json:"truncated"`
		Exact      bool     `json:"exact"`
	} `json:"issue"`
	Pulls []struct {
		Number        float64  `json:"number"`
		Title         string   `json:"title"`
		Draft         bool     `json:"draft"`
		HeadSHA       string   `json:"head_sha"`
		BaseSHA       string   `json:"base_sha"`
		BaseRef       string   `json:"base_ref"`
		Links         Links    `json:"links"`
		TextComplete  bool     `json:"text_complete"`
		Paths         []string `json:"paths"`
		PathsComplete *bool    `json:"paths_complete"`
	} `json:"pulls"`
}

// FromConnector turns snapshots of the GitHub connector (#15) into input for Normalize. Each covers one issue and the open
// pull requests, so both lists stay incomplete, and closed items are unknown.
func FromConnector(snapshots []ConnectorSnapshot) (Input, error) {
	if len(snapshots) == 0 {
		return Input{}, badInput("github snapshots")
	}
	latest := 0
	in := Input{Repo: snapshots[0].Repo, Issues: Page[Item]{Items: []Item{}}, Pulls: Page[Item]{Items: []Item{}}}
	for i, s := range snapshots {
		if s.Schema != "dsi.github-snapshot.v1" || s.Repo != in.Repo {
			return Input{}, badInput("github snapshots")
		}
		if _, ok := wire.UTCMillis(s.ObservedAt); !ok {
			return Input{}, wire.Fail(wire.Usage, "bad_time")
		}
		if wire.Compare(s.ObservedAt, snapshots[latest].ObservedAt) >= 0 {
			latest = i
		}
		if x := s.Issue; x != nil {
			redactions := make([]any, len(x.Redactions))
			for i, r := range x.Redactions {
				redactions[i] = r
			}
			// A snapshot that does not say whether its text is whole counts as cut.
			in.Issues.Items = append(in.Issues.Items, Item{"number": x.Number, "state": x.State, "title": x.Title, "body": x.Body, "updated_at": x.UpdatedAt, "redactions": redactions, "cut": x.Truncated == nil || *x.Truncated, "cleaned": !x.Exact})
		}
	}
	in.ObservedAt = snapshots[latest].ObservedAt
	floats := func(l []int) []any {
		out := make([]any, len(l))
		for i, n := range l {
			out[i] = float64(n)
		}
		return out
	}
	for _, p := range snapshots[latest].Pulls {
		if p.PathsComplete == nil || slices.ContainsFunc(slices.Concat(p.Links.Closes, p.Links.Refs), func(n int) bool { return n < 1 }) {
			return Input{}, badInput("github snapshots")
		}
		files := make([]any, len(p.Paths))
		for i, f := range p.Paths {
			files[i] = map[string]any{"filename": f}
		}
		in.Pulls.Items = append(in.Pulls.Items, Item{
			"number": p.Number, "title": p.Title, "state": "open", "draft": p.Draft, "cut": !p.TextComplete,
			"links": map[string]any{"closes": floats(p.Links.Closes), "refs": floats(p.Links.Refs)},
			"head":  map[string]any{"sha": p.HeadSHA}, "base": map[string]any{"sha": p.BaseSHA, "ref": p.BaseRef},
			"files": map[string]any{"complete": *p.PathsComplete, "items": files},
		})
	}
	return in, nil
}

// Digest names the exact snapshot.
func (s *Snapshot) Digest() string { return wire.MustDigest(s) }

// ContentDigest covers what a decision depends on. The time of reading is left out, so an unchanged backlog gives an equal digest.
func (s *Snapshot) ContentDigest() string {
	return wire.MustDigest(struct {
		Schema   string   `json:"schema"`
		Repo     string   `json:"repo"`
		Complete Complete `json:"complete"`
		Issues   []Issue  `json:"issues"`
		Pulls    []Pull   `json:"pulls"`
		Checks   []Check  `json:"checks"`
		Gaps     []string `json:"gaps"`
	}{s.Schema, s.Repo, s.Complete, s.Issues, s.Pulls, s.Checks, s.Gaps})
}

// Locator cites a span of an issue or pull request. The Citation contract has no form for GitHub text.
type Locator struct {
	Kind        string  `json:"kind"`
	Repo        string  `json:"repo"`
	Type        string  `json:"type"`
	Number      int     `json:"number"`
	UpdatedAt   *string `json:"updated_at"`
	Field       string  `json:"field"`
	FieldSHA256 string  `json:"field_sha256"`
	Start       int     `json:"start"`
	End         int     `json:"end"`
	SpanSHA256  string  `json:"span_sha256"`
}

// Citation is dsi.citation.v1 for a span of a file.
type Citation struct {
	Schema     string `json:"schema"`
	Kind       string `json:"kind"`
	Repo       string `json:"repo"`
	Commit     string `json:"commit"`
	Path       string `json:"path"`
	Blob       string `json:"blob"`
	StartLine  int    `json:"start_line"`
	EndLine    int    `json:"end_line"`
	StartByte  int    `json:"start_byte"`
	EndByte    int    `json:"end_byte"`
	SpanSHA256 string `json:"span_sha256"`
}

// Source is where a statement comes from: GitHub text or a file. Exactly one field is set.
type Source struct {
	GitHub *Locator
	Git    *Citation
}

// MarshalJSON writes the source that is set.
func (s Source) MarshalJSON() ([]byte, error) {
	if s.GitHub != nil {
		return json.Marshal(s.GitHub)
	}
	return json.Marshal(s.Git)
}

// UnmarshalJSON reads a source by its kind.
func (s *Source) UnmarshalJSON(b []byte) error {
	var k struct {
		Kind string `json:"kind"`
	}
	if err := json.Unmarshal(b, &k); err != nil {
		return err
	}
	*s = Source{}
	if k.Kind == "github" {
		return json.Unmarshal(b, &s.GitHub, json.RejectUnknownMembers(true))
	}
	return json.Unmarshal(b, &s.Git, json.RejectUnknownMembers(true))
}

func locate(repo, kind string, number int, updated *string, field, text, digest string, span Span) *Source {
	return &Source{GitHub: &Locator{Kind: "github", Repo: repo, Type: kind, Number: number, UpdatedAt: updated, Field: field, FieldSHA256: digest, Start: span.Start, End: span.End, SpanSHA256: wire.SHA256Hex([]byte(unitSlice(text, span.Start, span.End)))}}
}

// LocateIssue cites a span of the body of an issue.
func (s *Snapshot) LocateIssue(x *Issue, span Span) *Source {
	return locate(s.Repo, "issue", x.Number, x.UpdatedAt, "body", x.Body, x.BodySHA256, span)
}

// LocateTitle cites the whole title of an issue.
func (s *Snapshot) LocateTitle(x *Issue) *Source {
	return locate(s.Repo, "issue", x.Number, x.UpdatedAt, "title", x.Title, wire.SHA256Hex([]byte(x.Title)), Span{0, unitLen(x.Title)})
}

// locatePull cites the whole body of a pull request, or its title when there is no body or the title is wanted.
func (s *Snapshot) locatePull(p *Pull, body bool) *Source {
	if body && p.Body != "" {
		return locate(s.Repo, "pull", p.Number, p.UpdatedAt, "body", p.Body, p.BodySHA256, Span{0, unitLen(p.Body)})
	}
	return locate(s.Repo, "pull", p.Number, p.UpdatedAt, "title", p.Title, wire.SHA256Hex([]byte(p.Title)), Span{0, unitLen(p.Title)})
}

// field is the text that a locator names, and whether the item and the field exist.
func (s *Snapshot) field(l *Locator) (text string, found, known bool) {
	title, body := "", ""
	switch l.Type {
	case "issue":
		x := s.issue(l.Number)
		if x == nil {
			return "", false, false
		}
		title, body = x.Title, x.Body
	case "pull":
		p := s.pull(l.Number)
		if p == nil {
			return "", false, false
		}
		title, body = p.Title, p.Body
	default:
		return "", false, false
	}
	switch l.Field {
	case "title":
		return title, true, true
	case "body":
		return body, true, true
	}
	return "", true, false
}

// LocatorProblem is "" when the source still says the same, otherwise a reason.
func (s *Snapshot) LocatorProblem(l *Locator) string {
	if l == nil || l.Kind != "github" {
		return "unknown_source_kind"
	}
	if l.Repo != s.Repo {
		return "other_repository"
	}
	text, found, known := s.field(l)
	if !found {
		return "item_not_in_snapshot"
	}
	if !known || wire.SHA256Hex([]byte(text)) != l.FieldSHA256 {
		return "text_changed"
	}
	if wire.SHA256Hex([]byte(unitSlice(text, l.Start, l.End))) != l.SpanSHA256 {
		return "span_mismatch"
	}
	return ""
}

func itoa(n int) string { return strconv.Itoa(n) }
