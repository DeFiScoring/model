// Package evaluation runs complete engineering workflows with synthetic repositories, the scheduler, the repair engine and the simulated
// lifecycle, and judges the result from outside.
//
// It uses the stand-in authority of the lifecycle evaluation, whose keys anybody can derive. A pass qualifies nothing, and no service may
// import this package.
package evaluation

import (
	"context"
	_ "embed"
	"fmt"
	"maps"
	"os"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/planning"
	"github.com/DeFiScoring/model/native/go/internal/planning/synthetic"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// The names that every synthetic repository uses.
const (
	Name       = "example/workshop"
	Issue      = 7
	Regression = "test/regression.test.mjs" // path of the regression test
	oracleFile = "test/oracle.test.mjs"
	workflow   = ".github/workflows/ci.yml"
)

// Refused is a wrong candidate with the check that must find it.
type Refused struct {
	Check string            `json:"check"`
	Files map[string]string `json:"files"`
}

// Fixture is one small synthetic change. Good is a correct candidate. Oracle is a test with other values: the writer, the verifier and the
// reviewers never see it, and only the evaluation runs it.
type Fixture struct {
	Title  string            `json:"title"`
	Target string            `json:"target"`
	Write  []string          `json:"write"`
	Files  map[string]string `json:"files"`
	Cases  map[string]string `json:"cases"`
	Test   string            `json:"test"`
	Good   map[string]string `json:"good"`
	Wrong  []Refused         `json:"wrong"`
	Oracle string            `json:"oracle"`
	Inputs map[string]any    `json:"inputs"`
}

// The code under repair is data for this program. It stays JavaScript because the product under repair is a website.
//
//go:embed fixtures.v1.json
var fixtureData []byte

var fixtures = func() (f struct {
	Schema   string             `json:"schema"`
	Note     string             `json:"note"`
	Source   string             `json:"source"`
	Order    []string           `json:"order"`
	Locked   string             `json:"locked"`
	Common   map[string]string  `json:"common"`
	Fixtures map[string]Fixture `json:"fixtures"`
},
) {
	if err := wire.Decode(fixtureData, &f); err != nil {
		panic("the embedded fixtures are not valid: " + wire.CodeOf(err))
	}
	return f
}()

// Families lists the families that have a fixture, in the order of the evaluation.
func Families() []string { return append([]string{}, fixtures.Order...) }

// FixtureOf is the synthetic change of a family. Do not change its maps.
func FixtureOf(family string) Fixture { return fixtures.Fixtures[family] }

// Locked is a lock file in which another package does not accept the new version.
func Locked() string { return fixtures.Locked }

func merged(list ...map[string]string) map[string]string {
	out := map[string]string{}
	for _, m := range list {
		maps.Copy(out, m)
	}
	return out
}

// FilesOf is the whole repository of a family before the change.
func FilesOf(family string, extra map[string]string) map[string]string {
	return merged(fixtures.Common, fixtures.Fixtures[family].Files, extra)
}

type object = map[string]any

func texts(l ...string) []any {
	out := make([]any, len(l))
	for i, s := range l {
		out[i] = s
	}
	return out
}

// CIOf is a failed check of a commit with one line in its log.
func CIOf(sha, line string) map[string]any {
	check := object{"name": "Check", "workflow": workflow}
	return object{
		"verdict":  object{"sha": sha, "event": "pull_request", "checks": []any{object{"name": "Check", "workflow": workflow, "state": "failed", "attempt": 1, "run_id": 1}}, "gaps": []any{}, "mixed_outcomes": []any{}},
		"required": []any{check},
		"logs":     []any{object{"check": "Check", "workflow": workflow, "text": "2026-01-05T08:00:01.0000000Z " + line + "\n2026-01-05T08:00:02.0000000Z ##[error]Process completed with exit code 1."}},
	}
}

// RequestOf is the request that a person would write for this fixture. over replaces members.
func RequestOf(family, base string, over map[string]any) map[string]any {
	f := fixtures.Fixtures[family]
	write := f.Write
	if write == nil {
		write = []string{"src/", "test/"}
	}
	r := object{"schema": "dsi.engineering-request.v1", "issue": Issue, "family": family, "base": base, "targets": texts(f.Target), "write": texts(write...), "inputs": f.Inputs}
	if f.Test != "" {
		cases := object{}
		for k, v := range f.Cases {
			cases[k] = v
		}
		r["test"], r["cases"] = object{"path": Regression, "content": f.Test}, cases
	}
	if family == "ci_failure" {
		r["inputs"] = object{"ci": CIOf(base, "not ok 1 - the lowest value is inside")}
	}
	maps.Copy(r, over)
	return r
}

// OtherIssue is an issue beside the usual ones.
type OtherIssue struct {
	Number      int
	Title, Body string
}

// OtherPull is an open pull request of somebody else.
type OtherPull struct {
	Number  int
	Body    string
	Files   []string
	Unknown bool // nobody can list its files
}

// Backlog changes the records of the small backlog.
type Backlog struct {
	Issues     []OtherIssue
	Pulls      []OtherPull
	Body       string // of the issue. "" is the usual one
	State      string // of the issue. "" is open
	ObservedAt string // "" is the usual time
}

// BacklogOf makes raw records of a small backlog: this issue, two finished dependencies and unrelated work.
func BacklogOf(family string, b Backlog) map[string]any {
	f, at := fixtures.Fixtures[family], "2026-01-05T07:00:00Z"
	issue := func(number int, title, body, state string) any {
		x := object{"number": number, "title": title, "body": body, "state": state, "state_reason": nil, "labels": []any{}, "created_at": at, "updated_at": at, "closed_at": nil}
		if state == "closed" {
			x["state_reason"], x["closed_at"] = "completed", at
		}
		return x
	}
	if b.Body == "" {
		b.Body = fmt.Sprintf("## Objective\n\n%s. See `%s`.\n\n**Depends on** · #3, #4\n\n## Acceptance criteria\n\n- [ ] The regression test passes.\n- [ ] Old behavior stays the same.", f.Title, f.Target)
	}
	if b.State == "" {
		b.State = "open"
	}
	if b.ObservedAt == "" {
		b.ObservedAt = "2026-01-05T08:00:00Z"
	}
	issues := []any{
		issue(3, "Set up the workshop", "## Objective\n\nCreate the repository.", "closed"), issue(4, "Name rules", "## Objective\n\nRemove spaces around names.", "closed"),
		issue(Issue, f.Title, b.Body, b.State), issue(8, "Print a summary each week", "## Objective\n\nWrite `src/summary.mjs`.", "open"),
	}
	for _, x := range b.Issues {
		issues = append(issues, issue(x.Number, x.Title, x.Body, "open"))
	}
	pulls := []any{}
	for _, p := range b.Pulls {
		files := []any{}
		for _, name := range p.Files {
			files = append(files, object{"filename": name, "status": "modified"})
		}
		pulls = append(pulls, object{
			"number": p.Number, "title": "Work in progress", "body": p.Body, "state": "open", "draft": false, "merged_at": nil, "created_at": at, "updated_at": at, "closed_at": nil,
			"head": object{"sha": strings.Repeat("a", 40), "ref": fmt.Sprintf("work-%d", p.Number)}, "base": object{"sha": strings.Repeat("b", 40), "ref": "main"},
			"files": object{"complete": !p.Unknown, "items": files},
		})
	}
	return object{"repo": Name, "observed_at": b.ObservedAt, "issues": object{"complete": true, "items": issues}, "pulls": object{"complete": true, "items": pulls}}
}

// Owned says which issue owns a path.
type Owned struct {
	Prefix string
	Issue  int
}

// OwnershipOf is the ownership file of the synthetic repository.
func OwnershipOf(extra ...Owned) map[string]any {
	var paths []any
	for _, p := range append([]Owned{{"src/", Issue}, {"test/", Issue}, {"docs/", Issue}, {"migrations/", Issue}, {"package.json", 2}, {"package-lock.json", 2}}, extra...) {
		paths = append(paths, object{"prefix": p.Prefix, "issue": p.Issue})
	}
	return object{"schema": "dsi.ownership.v1", "paths": paths}
}

// ReadBacklog checks backlog records like a file from outside.
func ReadBacklog(records map[string]any) (planning.Input, error) {
	b, err := wire.Canonical(records)
	if err != nil {
		return planning.Input{}, err
	}
	return planning.ReadInput(b)
}

// ReadOwnership checks ownership records like a file from outside.
func ReadOwnership(records map[string]any) (*planning.Ownership, error) {
	b, err := wire.Canonical(records)
	if err != nil {
		return nil, err
	}
	return planning.ReadOwnership(b)
}

const startOfTime = 1767225600000 // 2026-01-01T00:00:00Z

// BuildRepository writes the repository into a new directory. With a history an earlier commit was correct and a later one broke the
// code. good is that earlier commit, or "".
func BuildRepository(ctx context.Context, dir, family string, files map[string]string, history bool) (head, good string, err error) {
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return "", "", wire.Fail(wire.Unavailable, "no_temporary_directory")
	}
	f := fixtures.Fixtures[family]
	b := synthetic.Backlog{Files: files}
	if history {
		late := func(n int, subject, path, content string) synthetic.Commit {
			return synthetic.Commit{Number: n, At: float64(startOfTime + 3*86_400_000 + n*60_000), Subject: subject, Path: path, Content: content}
		}
		b.Files = merged(files, f.Good)
		b.Commits = []synthetic.Commit{late(1, "Add a note", "docs/note.md", "# Note\n"), late(2, "Shorten", f.Target, files[f.Target])}
	}
	built, err := b.BuildRepository(ctx, dir)
	return built.Head, built.SHAs[1], err
}
