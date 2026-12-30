package githubsnapshot

import (
	"cmp"
	"context"
	"encoding/json/jsontext"
	json "encoding/json/v2"
	"fmt"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"sync/atomic"

	"github.com/DeFiScoring/model/native/go/internal/evalpath"
	"github.com/DeFiScoring/model/native/go/internal/jsre"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// GitHub accepts 65,536 characters in a body. A longer text is cut and says so.
const maxBody = 65536

// linker finds issue numbers for one repository.
type linker struct {
	repo                 string
	target, closes, refs *jsre.RE
}

func newLinker(repo string) *linker {
	esc := regexp.QuoteMeta(repo)
	target := func(open string) string {
		return `(?:https://github\.com/` + esc + `/issues/|` + esc + `#|(?<![\w/-])(?:#|GH-))` + open + `\d{1,9})\b`
	}
	// [#7](address) and "issue #7" name the same thing as #7.
	one := `(?:issues?\s+)?\[?(?:` + target("(?:") + `)(?:\]\([^\s)]{0,300}\))?`
	words := func(w string) *jsre.RE {
		return jsre.Compile(`\b(?:`+w+`)\b:?\s+`+one+`(?:\s*(?:,|and|&)\s*`+one+`)*`, "i")
	}
	return &linker{repo, jsre.Compile(target("("), "i"), words(`close[sd]?|fix(?:e[sd])?|resolve[sd]?`), words(`refs?|references|part of|implement(?:s|ed)?|address(?:es|ed)?`)}
}

// The engine folds these to ASCII letters. ECMAScript does not, and for these rules any other sign is the same.
var foldsToASCII = strings.NewReplacer("\u0130", "\ufffd", "\u212a", "\ufffd")

func (l *linker) find(text string, words *jsre.RE) []int64 {
	out := []int64{}
	for _, m := range words.FindAll(text) {
		for _, t := range l.target.FindAll(m.Text) {
			n, _ := strconv.ParseInt(t.Groups[1].Text, 10, 64) // at most nine digits
			out = append(out, n)
		}
	}
	slices.Sort(out)
	return slices.Compact(out)
}

func (l *linker) links(text string) IssueLinks {
	text = foldsToASCII.Replace(text)
	closes := l.find(text, l.closes)
	return IssueLinks{closes, slices.DeleteFunc(l.find(text, l.refs), func(n int64) bool { return slices.Contains(closes, n) })}
}

var lastLinker atomic.Pointer[linker]

// Links finds the issues of a repository that a text names with a keyword, such as "Fixes #7".
func Links(repo, text string) IssueLinks {
	l := lastLinker.Load()
	if l == nil || l.repo != repo {
		l = newLinker(repo)
		lastLinker.Store(l)
	}
	return l.links(text)
}

type commitRef struct {
	Object struct {
		SHA string `json:"sha"`
	} `json:"object"`
}

type rawIssue struct {
	Number      int64          `json:"number"`
	State       string         `json:"state"`
	Title       *string        `json:"title"`
	Body        string         `json:"body"`
	UpdatedAt   string         `json:"updated_at"`
	PullRequest jsontext.Value `json:"pull_request"`
}

type rawPull struct {
	Number  int64  `json:"number"`
	Title   string `json:"title"`
	Body    string `json:"body"`
	State   string `json:"state"`
	Draft   bool   `json:"draft"`
	Changed *int   `json:"changed_files"`
	Head    struct {
		SHA  string `json:"sha"`
		Repo *struct {
			FullName string `json:"full_name"`
		} `json:"repo"`
	} `json:"head"`
	Base struct {
		SHA string `json:"sha"`
		Ref string `json:"ref"`
	} `json:"base"`
}

// safe is true for positive numbers that every reader of the stored format keeps exactly.
func safe(numbers ...int64) bool {
	return !slices.ContainsFunc(numbers, func(n int64) bool { return n < 1 || n >= 1<<53 })
}

type pullRow struct {
	ID     key   `json:"id"`
	Number int64 `json:"number"`
	Head   struct {
		SHA string `json:"sha"`
	} `json:"head"`
	Base struct {
		SHA string `json:"sha"`
		Ref string `json:"ref"`
	} `json:"base"`
}

func (r pullRow) rowID() string { return cmp.Or(string(r.ID), strconv.FormatInt(r.Number, 10)) }
func (r pullRow) ok() bool      { return safe(r.Number) }

// fileRow keeps the raw names, because a name that is there but is no text is a gap.
type fileRow struct {
	Filename jsontext.Value `json:"filename"`
	Previous jsontext.Value `json:"previous_filename"`
}

func (r fileRow) rowID() string { return string(r.Filename) }
func (r fileRow) ok() bool      { return r.Filename != nil }

func (r Run) rowID() string { return strconv.FormatInt(r.ID, 10) }
func (r Run) ok() bool      { return safe(r.ID, r.Number, r.Attempt) }

func (j Job) rowID() string { return string(j.ID) }
func (j Job) ok() bool      { return j.ID != "" && safe(j.RunID, j.Attempt) }

type artifactRow struct {
	ID      key    `json:"id"`
	Name    string `json:"name"`
	Expired *bool  `json:"expired"`
	Digest  string `json:"digest"`
}

func (r artifactRow) rowID() string { return string(r.ID) }
func (r artifactRow) ok() bool      { return r.ID != "" }

var (
	branchForm   = regexp.MustCompile(`^[\w./-]{1,200}$`)
	oddPath      = regexp.MustCompile(`[\x00-\x1f\x7f\\]|^/|(?:^|/)\.{1,2}(?:/|$)`)
	digestForm   = regexp.MustCompile(`^sha256:[0-9a-f]{64}$`)
	queueForm    = regexp.MustCompile(`^gh-readonly-queue/(.+)/pr-(\d+)-[0-9a-f]{40}$`)
	errNoCommit  = wire.Fail(wire.Unavailable, "bad_commit_in_response")
	errBadBranch = wire.Fail(wire.Unavailable, "bad_branch_name")
)

// pathsOf lists the changed paths, both sides of a rename. A path that breaks the contract form is a gap, not a silent drop.
func pathsOf(l rows[fileRow], stated *int) (paths []string, complete bool) {
	found, odd := set{}, false
	for _, f := range l.items {
		for _, raw := range []jsontext.Value{f.Filename, f.Previous} {
			if raw == nil {
				continue
			}
			var p string
			if raw.Kind() != '"' || json.Unmarshal(raw, &p) != nil || p == "" || oddPath.MatchString(p) || evalpath.Held(p) {
				odd = true
				continue
			}
			clean, altered := CleanPath(p)
			odd = odd || altered
			found[clean] = true
		}
	}
	return found.sorted(), l.complete && stated != nil && len(l.items) == *stated && !odd
}

// Query says what one snapshot is about.
type Query struct {
	Issue     int64
	Pull      *int64     // the plan's own pull request. CI then binds to its head and to pull_request runs
	Required  []Required // the checks that must pass
	Artifacts []string   // artifact names whose digest may be recorded
	Queue     *string    // the commit of a merge queue
}

// Collect reads the metadata for one issue. Field lists are explicit: nothing else is kept.
// Parts that do not depend on each other load at the same time. The result does not depend on which answer came first.
func Collect(ctx context.Context, c *Client, q Query) (Snapshot, error) {
	ctx = context.WithValue(ctx, placeKey{}, &place{})
	s, err := c.collect(ctx, q)
	if err != nil {
		return Snapshot{}, err
	}
	return s, nil
}

func (c *Client) commit(ctx context.Context, name string) (string, error) {
	var r commitRef
	if err := c.get(ctx, "/git/ref/heads/"+name, &r); err != nil {
		return "", err
	}
	return sha(r.Object.SHA)
}

func sha(v string) (string, error) {
	if !shaForm.MatchString(v) {
		return "", errNoCommit
	}
	return v, nil
}

func (c *Client) collect(ctx context.Context, q Query) (Snapshot, error) {
	var none Snapshot
	var meta struct {
		ID       int64  `json:"id"`
		FullName string `json:"full_name"`
		Private  *bool  `json:"private"`
		Branch   string `json:"default_branch"`
	}
	if err := c.get(ctx, "", &meta); err != nil {
		return none, err
	}
	if !sameName(meta.FullName, c.repo) {
		return none, wire.Fail(wire.Refused, "repository_moved")
	}
	if meta.Private == nil || *meta.Private {
		return none, wire.Fail(wire.Refused, "repository_not_public")
	}
	if !branchForm.MatchString(meta.Branch) {
		return none, errBadBranch
	}
	c.id.Store(meta.ID)
	base, err := c.commit(ctx, meta.Branch)
	if err != nil {
		return none, err
	}
	issue, err := c.issue(ctx, q.Issue)
	if err != nil {
		return none, err
	}
	pulls, complete, err := c.pulls(ctx)
	if err != nil {
		return none, err
	}
	s := Snapshot{Schema: SnapshotSchema, Repo: c.repo, Branch: Branch{meta.Branch, base}, Issue: issue, Pull: q.Pull, Pulls: pulls, PullsComplete: complete}

	var own *Pull
	subject, event := base, "push"
	if q.Pull != nil {
		i := slices.IndexFunc(pulls, func(p Pull) bool { return p.Number == *q.Pull })
		if i < 0 {
			return none, wire.Fail(wire.Unavailable, "pull_request_not_open")
		}
		own = &pulls[i]
		subject, event = own.HeadSHA, "pull_request"
	}
	runs, all, err := c.runs(ctx, subject)
	if err != nil {
		return none, err
	}
	s.CI = Verdict(VerdictInput{subject, event, q.Required, runs, all})
	if q.Queue != nil {
		if s.QueueCI, err = c.queue(ctx, q, own, s.Branch); err != nil {
			return none, err
		}
	}
	if s.Artifacts, s.ArtifactsComplete, err = c.artifacts(ctx, q.Artifacts, runs); err != nil {
		return none, err
	}
	missing := set{}
	for _, n := range q.Artifacts {
		if !slices.ContainsFunc(s.Artifacts, func(a Artifact) bool { return a.Name == n }) {
			missing[n] = true
		}
	}
	s.ArtifactsMissing = missing.sorted()

	// The repository can change while pages load. Read the moving references again.
	again, err := c.commit(ctx, meta.Branch)
	if err != nil {
		return none, err
	}
	s.Moved = again != base
	if own != nil {
		var p rawPull
		if err := c.get(ctx, fmt.Sprintf("/pulls/%d", own.Number), &p); err != nil {
			return none, err
		}
		head, err := sha(p.Head.SHA)
		if err != nil {
			return none, err
		}
		s.Moved = s.Moved || p.Number != own.Number || head != own.HeadSHA || p.Base.SHA != own.BaseSHA || p.Base.Ref != own.BaseRef ||
			own.State != "open" || p.State != "open"
	}
	s.Sources, s.ObservedAt = c.sources()
	return s, nil
}

func (c *Client) issue(ctx context.Context, n int64) (Issue, error) {
	var raw rawIssue
	if err := c.get(ctx, fmt.Sprintf("/issues/%d", n), &raw); err != nil {
		return Issue{}, err
	}
	if raw.PullRequest != nil && raw.PullRequest.Kind() != 'n' {
		return Issue{}, wire.Fail(wire.Usage, "number_is_a_pull_request")
	}
	if !safe(raw.Number) || raw.Number != n || raw.State == "" || raw.UpdatedAt == "" {
		return Issue{}, errShape
	}
	given := ""
	if raw.Title != nil {
		given = *raw.Title
	}
	title, body := Sanitize(given, 200), Sanitize(raw.Body, maxBody)
	kinds := set{}
	for _, k := range append(title.Redactions, body.Redactions...) {
		kinds[k] = true
	}
	return Issue{raw.Number, raw.State, title.Text, body.Text, raw.UpdatedAt, kinds.sorted(), title.Truncated || body.Truncated, raw.Title != nil && given == title.Text && raw.Body == body.Text}, nil
}

// pulls reads every open pull request with its changed paths.
func (c *Client) pulls(ctx context.Context) ([]Pull, bool, error) {
	open, err := list[pullRow](ctx, c, "/pulls?state=open&per_page=100", "")
	if err != nil {
		return nil, false, err
	}
	// Two rows with one number would ask for the same address at the same time, and then the order would decide.
	workers, numbers := c.workers, map[int64]bool{}
	for _, r := range open.items {
		numbers[r.Number] = true
	}
	if len(numbers) < len(open.items) {
		workers = 1
	}
	out := make([]Pull, len(open.items))
	find := newLinker(c.repo)
	err = each(ctx, workers, len(out), func(ctx context.Context, i int) (err error) {
		listed := open.items[i]
		p, err := c.pull(ctx, listed.Number, find)
		if err != nil {
			return err
		}
		if (listed.Head.SHA != "" && listed.Head.SHA != p.HeadSHA) || (listed.Base.SHA != "" && listed.Base.SHA != p.BaseSHA) ||
			(listed.Base.Ref != "" && listed.Base.Ref != p.BaseRef) || p.State != "open" {
			p.PathsComplete = false
		}
		out[i] = p
		return nil
	})
	if err != nil {
		return nil, false, err
	}
	slices.SortStableFunc(out, func(a, b Pull) int { return cmp.Compare(a.Number, b.Number) })
	return out, open.complete, nil
}

func (c *Client) pull(ctx context.Context, n int64, find *linker) (Pull, error) {
	var p rawPull
	if err := c.get(ctx, fmt.Sprintf("/pulls/%d", n), &p); err != nil {
		return Pull{}, err
	}
	if p.Number != n {
		return Pull{}, errShape
	}
	files, err := list[fileRow](ctx, c, fmt.Sprintf("/pulls/%d/files?per_page=100", n), "")
	if err != nil {
		return Pull{}, err
	}
	head, err := sha(p.Head.SHA)
	if err != nil {
		return Pull{}, err
	}
	base, err := sha(p.Base.SHA)
	if err != nil {
		return Pull{}, err
	}
	if p.State == "" {
		return Pull{}, errShape
	}
	text := Sanitize(p.Body, maxBody)
	paths, complete := pathsOf(files, p.Changed)
	return Pull{
		Number: n, Title: Line(p.Title, 200), Draft: p.Draft, State: p.State, HeadSHA: head, BaseSHA: base, BaseRef: Line(p.Base.Ref, 200),
		// A fork can put anything in its branch name, files and checks. A deleted fork has no repository.
		FromFork: p.Head.Repo == nil || !sameName(p.Head.Repo.FullName, c.repo),
		Links:    find.links(p.Title + "\n" + text.Text), TextComplete: !text.Truncated, Paths: paths, PathsComplete: complete,
	}, nil
}

// runs reads the workflow runs of a commit with their jobs.
func (c *Client) runs(ctx context.Context, commit string) ([]RunJobs, bool, error) {
	l, err := list[Run](ctx, c, "/actions/runs?head_sha="+commit+"&per_page=100", "workflow_runs")
	if err != nil {
		return nil, false, err
	}
	out := make([]RunJobs, len(l.items))
	err = each(ctx, c.workers, len(out), func(ctx context.Context, i int) error {
		jobs, err := list[Job](ctx, c, fmt.Sprintf("/actions/runs/%d/jobs?filter=all&per_page=100", l.items[i].ID), "jobs")
		out[i] = RunJobs{l.items[i], jobs.items, jobs.complete}
		return err
	})
	return out, l.complete, err
}

// queue gives the verdict for the commit of a merge queue. The queue tests another commit, so this never replaces the first verdict.
func (c *Client) queue(ctx context.Context, q Query, own *Pull, main Branch) (*CI, error) {
	if own == nil {
		return nil, wire.Fail(wire.Usage, "queue_needs_a_pull_request")
	}
	commit := *q.Queue
	if !shaForm.MatchString(commit) {
		return nil, wire.Fail(wire.Usage, "bad_queue_commit")
	}
	runs, all, err := c.runs(ctx, commit)
	if err != nil {
		return nil, err
	}
	ci := Verdict(VerdictInput{commit, "merge_group", q.Required, runs, all})
	if !branchForm.MatchString(own.BaseRef) {
		return nil, errBadBranch
	}
	target := main.SHA
	if own.BaseRef != main.Name {
		if target, err = c.commit(ctx, own.BaseRef); err != nil {
			return nil, err
		}
	}
	var made struct {
		Parents []struct {
			SHA string `json:"sha"`
		} `json:"parents"`
	}
	if err := c.get(ctx, "/git/commits/"+commit, &made); err != nil {
		return nil, err
	}
	from := func(want string) bool {
		return slices.ContainsFunc(made.Parents, func(p struct {
			SHA string `json:"sha"`
		}) bool {
			return p.SHA == want
		})
	}
	// The branch names only the pull request, and an older head of it has the same name. A merge commit names the head itself.
	// A queue that squashes or rebases leaves no such trace, so its result stays unproven.
	bound, others := 0, 0
	for _, r := range runs {
		if r.Run.Event != "merge_group" || r.Run.HeadSHA != commit {
			continue
		}
		if m := queueForm.FindStringSubmatch(r.Run.HeadBranch); m != nil && m[1] == own.BaseRef && strings.TrimLeft(m[2], "0") == strconv.FormatInt(own.Number, 10) {
			bound++
		} else {
			others++
		}
	}
	loose := set{}
	if bound == 0 || others > 0 {
		loose["queue_commit_not_bound_to_pull_request"] = true
	}
	if !from(own.HeadSHA) {
		loose["queue_commit_not_bound_to_head"] = true
	}
	// Without the current base as the other parent, the queue tested this head together with something else.
	if commit == own.HeadSHA || !from(target) {
		loose["queue_commit_has_another_base"] = true
	}
	if len(loose) > 0 {
		for _, g := range ci.Gaps {
			loose[g] = true
		}
		ci.Gaps = loose.sorted()
		if ci.Result == ResultPassed {
			ci.Result = ResultIncomplete
		}
	}
	return &ci, nil
}

// artifacts records the named artifacts that have a digest. Their content and download link are not requested.
func (c *Client) artifacts(ctx context.Context, names []string, runs []RunJobs) ([]Artifact, bool, error) {
	if len(names) == 0 {
		return []Artifact{}, true, nil
	}
	pages := make([]rows[artifactRow], len(runs))
	err := each(ctx, c.workers, len(runs), func(ctx context.Context, i int) (err error) {
		pages[i], err = list[artifactRow](ctx, c, fmt.Sprintf("/actions/runs/%d/artifacts?per_page=100", runs[i].Run.ID), "artifacts")
		return err
	})
	if err != nil {
		return nil, false, err
	}
	found, complete := []Artifact{}, true
	for i, p := range pages {
		complete = complete && p.complete
		for _, a := range p.items {
			if slices.Contains(names, a.Name) && a.Expired != nil && !*a.Expired && digestForm.MatchString(a.Digest) {
				found = append(found, Artifact{runs[i].Run.ID, a.Name, a.Digest[len("sha256:"):]})
			}
		}
	}
	slices.SortStableFunc(found, func(a, b Artifact) int {
		return cmp.Or(cmp.Compare(a.RunID, b.RunID), wire.Compare(a.Name, b.Name))
	})
	return found, complete, nil
}
