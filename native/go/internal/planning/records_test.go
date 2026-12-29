package planning

import (
	"context"
	json "encoding/json/v2"
	"fmt"
	"maps"
	"net/url"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/githubsnapshot"
	"github.com/DeFiScoring/model/native/go/internal/index"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

func TestMalformedInputIsRefused(t *testing.T) {
	ok := inputOf(nil, nil)
	if _, err := normalized(ok); err != nil {
		t.Fatal(err)
	}
	for i, bad := range []any{
		nil, with(ok, obj{"repo": "x"}), with(ok, obj{"observed_at": "yesterday"}), with(ok, obj{"issues": obj{"items": []any{}}}),
		inputOf(issues(anIssue(0)), nil), inputOf(issues(anIssue(1, obj{"state": "odd"})), nil),
	} {
		_, err := normalized(bad)
		isKind(t, fmt.Sprint("case ", i), err, wire.Usage, "")
	}
	for _, text := range []string{"", "{", `{"repo":"a/b","repo":"a/c"}`, "[]", "[null]", "[{}]"} {
		_, err := ReadInput([]byte(text))
		isKind(t, text, err, wire.Usage, "")
	}
}

func TestOrderAndTimeOfReadingDoNotChangeTheContentDigest(t *testing.T) {
	a := backlog(t, issues(anIssue(1), anIssue(2)), nil)
	b := backlog(t, issues(anIssue(2), anIssue(1)), nil, obj{"observed_at": "2026-06-02T00:00:00.000Z"})
	same(t, "content", a.ContentDigest(), b.ContentDigest())
	if a.ContentDigest() == backlog(t, issues(anIssue(1), anIssue(2, obj{"title": "Other"})), nil).ContentDigest() {
		t.Error("an edit must change the digest")
	}
}

func TestAPullRequestWithMissingOrUnusualFileNamesIsIncomplete(t *testing.T) {
	complete := func(name string, more ...obj) bool {
		return backlog(t, nil, issues(aPull(5, append([]obj{{"files": pageOfItems(obj{"filename": name})}}, more...)...))).Pulls[0].PathsComplete
	}
	same(t, "complete", []bool{complete("a.mjs", obj{"changed_files": 2}), complete("../a.mjs"), complete("a.mjs", obj{"changed_files": 1})}, []bool{false, false, true})
}

func TestALocatorFailsAfterTheTextChangedOrTheItemIsGone(t *testing.T) {
	s := backlog(t, issues(anIssue(1)), nil)
	c := s.Issues[0].Parsed.Criteria[0]
	ref := *s.LocateIssue(&s.Issues[0], Span{c.Start, c.End}).GitHub
	short, other := ref, ref
	short.End--
	other.Repo = "example/other"
	for what, x := range map[string]struct {
		s    *Snapshot
		l    Locator
		want string
	}{
		"unchanged": {s, ref, ""}, "new text": {backlog(t, issues(withBody(1, "New")), nil), ref, "text_changed"}, "gone": {backlog(t, issues(anIssue(2)), nil), ref, "item_not_in_snapshot"},
		"short": {s, short, "span_mismatch"}, "other repository": {s, other, "other_repository"},
	} {
		same(t, what, x.s.LocatorProblem(&x.l), x.want)
	}
}

func connectorSnapshot() obj {
	return obj{
		"schema": "dsi.github-snapshot.v1", "repo": testRepo, "observed_at": testAt,
		"issue": obj{"number": 1, "state": "open", "title": "One", "body": "Text", "updated_at": testAt, "redactions": []any{}, "truncated": false, "exact": true},
		"pulls": []any{obj{"number": 9, "title": "P", "draft": false, "state": "open", "head_sha": strings.Repeat("a", 40), "base_sha": strings.Repeat("b", 40), "base_ref": "main", "links": obj{"closes": []any{1}, "refs": []any{}}, "paths": []any{"a.mjs"}, "paths_complete": true, "text_complete": true}},
	}
}

func TestConnectorSnapshotsBecomeAnIncompleteBacklog(t *testing.T) {
	snap := connectorSnapshot()
	s := must[*Snapshot](t)(normalized([]any{snap}))
	same(t, "gaps", s.Gaps, []string{"issues_incomplete", "pulls_incomplete"})
	same(t, "links", s.Pulls[0].Links.Closes, []int{1})
	// A snapshot that does not say whether its text is whole counts as cut.
	old := maps.Clone(snap["issue"].(obj))
	delete(old, "truncated")
	if !slices.Contains(must[*Snapshot](t)(normalized([]any{with(snap, obj{"issue": old})})).Gaps, "issue_text_truncated") {
		t.Error("text of unknown length must count as cut")
	}
	_, err := normalized([]any{snap, with(snap, obj{"repo": "example/two"})})
	isKind(t, "two repositories", err, wire.Usage, "bad_input")
}

// The first implementation passed a missing link number on. Here every number is checked.
func TestAConnectorSnapshotWithoutATimeOrACompletePathListIsRefused(t *testing.T) {
	snap := connectorSnapshot()
	_, err := normalized([]any{snap, with(snap, obj{"observed_at": nil})})
	isKind(t, "no time", err, wire.Usage, "bad_time")
	p := maps.Clone(snap["pulls"].([]any)[0].(obj))
	delete(p, "paths_complete")
	_, err = normalized([]any{with(snap, obj{"pulls": []any{p}})})
	isKind(t, "no statement about paths", err, wire.Usage, "bad_input")
	_, err = normalized([]any{with(snap, obj{"pulls": []any{with(p, obj{"paths_complete": true, "links": obj{"closes": []any{nil}, "refs": []any{}}})}})})
	isKind(t, "no link number", err, wire.Usage, "bad_input")
}

func TestRepositoryFactsResolveAndPrivatePathsAreNeverRead(t *testing.T) {
	t.Parallel()
	r := repository(t, map[string]string{"src/a.mjs": "export const LIMIT_A = 5;\n// TODO: later\n", "evaluation/answers.md": "# Secret\n", ".env": "K=1\n", "docs/u.md": "# Größe\n\n`LIMIT_A` is 5 é\n", "package.json": "{\"dependencies\":{\"left\":\"1.2.3\"}}\n"})
	f := r.read(t, r.head, nil)
	same(t, "files", sortedKeys(f.Data.Files), []string{"docs/u.md", "package.json", "src/a.mjs"})
	same(t, "range", f.Data.Dependencies[0].Range, "1.2.3")
	same(t, "debt", len(f.Data.Debt), 1)
	c := must[*Source](t)(f.Cite(t.Context(), "docs/u.md", &f.Data.Documents[0].Values[0].Span)).Git
	same(t, "line", c.StartLine, 3)
	other, lost := *c, *c
	other.SpanSHA256, lost.Commit = strings.Repeat("0", 64), strings.Repeat("1", 40)
	for want, x := range map[string]*Citation{"": c, "span_mismatch": &other, "commit_not_available": &lost} {
		same(t, "citation", must[string](t)(f.Check(t.Context(), x)), want)
	}
	same(t, "digest", f.Digest, r.read(t, r.head, nil).Digest)
}

func TestAnIndexOfAnotherRevisionIsRefused(t *testing.T) {
	t.Parallel()
	r := repository(t, map[string]string{"a.mjs": "export {};\n"})
	index := indexFor(t, r.read(t, r.head, nil), nil, nil)
	r.read(t, r.head, index)
	_, err := r.tryRead(t, r.commit(t, "Next", put("b.mjs", "export {};\n")), ReadOptions{Index: index})
	isKind(t, "another revision", err, wire.Drift, "")
}

func TestAnIndexCannotSubstituteTheBlobAtAPinnedPath(t *testing.T) {
	r := repository(t, map[string]string{"worker.go": "package worker\nfunc Start() {}\n"})
	x := indexFor(t, r.read(t, r.head, nil), nil, nil)
	f := x.Files["worker.go"]
	f.Blob = strings.Repeat("1", 40)
	x.Files["worker.go"] = f
	_, err := r.tryRead(t, r.head, ReadOptions{Index: x})
	isKind(t, "substituted blob", err, wire.Drift, "index_blob_mismatch")
}

func TestPlanningRefusesAStoredIndexFromAnOldExtractor(t *testing.T) {
	old := index.Extractor
	old.Version = "0"
	data := must[[]byte](t)(wire.Canonical(obj{"index": obj{"extractor": old}}))
	p := filepath.Join(t.TempDir(), "index.json")
	if err := os.WriteFile(p, append([]byte(wire.SHA256Hex(data)+"\n"), data...), 0o600); err != nil {
		t.Fatal(err)
	}
	_, err := ReadIndex(p)
	isKind(t, "old extractor", err, wire.Drift, "index_not_reusable")
}

func TestTheCatalogSeparatesUnknownFromEmpty(t *testing.T) {
	t.Parallel()
	r := repository(t, map[string]string{"a.mjs": "export {};\n"})
	f, s := r.read(t, r.head, nil), backlog(t, issues(anIssue(1)), nil)
	none, some, all := BuildCatalog(s, nil), BuildCatalog(s, f), BuildCatalog(s, r.read(t, r.head, indexFor(t, f, nil, nil)))
	want := slices.Clone(Kinds)
	slices.SortFunc(want, wire.Compare)
	same(t, "kinds", sortedKeys(none), want)
	same(t, "without a repository", []any{none["file"].Known, len(none["requirement"].Records)}, []any{false, 1})
	same(t, "without an index", []any{some["symbol"].Known, some["symbol"].Reason, some["debt"].Known}, []any{false, "code_index_not_supplied", true})
	same(t, "with an index", []any{all["symbol"].Known, len(all["symbol"].Records)}, []any{true, 0})
	same(t, "checks", all["ci"].Reason, "no_checks_supplied")
}

// The cases in frozen.v1.json were written from the specification by an author who had not seen the implementation. Do not
// edit them to get a pass.
func TestFrozenCases(t *testing.T) {
	// The repository check refuses anything that looks like a token, so the file has a placeholder. The digest is of the author's bytes.
	fake := "ghp_" + strings.Repeat("A", 36)
	raw := strings.ReplaceAll(string(must[[]byte](t)(os.ReadFile("testdata/frozen.v1.json"))), "{{FAKE_TOKEN}}", fake)
	same(t, "the reviewed bytes", wire.SHA256Hex([]byte(raw)), "963498e330d6290ac88fec65abbb588730c8a7cfdc25d7d7161ad79198f9378b")
	type claim struct {
		Kind   string `json:"kind"`
		Status string `json:"status"`
		Issues []int  `json:"issues"`
		Pulls  []int  `json:"pulls"`
	}
	var doc struct {
		Cases []struct {
			ID     string `json:"id"`
			Input  any    `json:"input"`
			At     string `json:"at"`
			Expect struct {
				Present   []claim       `json:"present"`
				Absent    []claim       `json:"absent"`
				DependsOn map[int][]int `json:"depends_on"`
				Gaps      []string      `json:"gaps"`
			} `json:"expect"`
		} `json:"cases"`
	}
	if err := json.Unmarshal([]byte(raw), &doc); err != nil {
		t.Fatal(err)
	}
	same(t, "cases", len(doc.Cases), 32)
	for _, c := range doc.Cases {
		t.Run(c.ID, func(t *testing.T) {
			s := must[*Snapshot](t)(normalized(c.Input))
			report := &reconciled(t, s, nil, ReconcileOptions{At: c.At}).Report
			found := func(w claim) bool {
				return slices.ContainsFunc(report.Findings, func(f Finding) bool {
					of := func(kind string) []int {
						out := []int{}
						for _, x := range f.Subjects {
							if x.Type == kind {
								out = append(out, x.Number)
							}
						}
						slices.Sort(out)
						return out
					}
					return f.Kind == w.Kind && (w.Status == "" || f.Status == w.Status) && slices.Equal(of("issue"), w.Issues) && slices.Equal(of("pull"), w.Pulls)
				})
			}
			for _, w := range c.Expect.Present {
				if !found(w) {
					t.Errorf("missing: %+v", w)
				}
			}
			for _, w := range c.Expect.Absent {
				if found(w) {
					t.Errorf("unexpected: %+v", w)
				}
			}
			for n, want := range c.Expect.DependsOn {
				got := []int{}
				for _, d := range s.issue(n).Parsed.DependsOn {
					got = append(got, d.Number)
				}
				slices.Sort(got)
				same(t, "dependencies of "+itoa(n), got, want)
			}
			for _, g := range c.Expect.Gaps {
				if !slices.Contains(s.Gaps, g) {
					t.Errorf("missing gap %s", g)
				}
			}
			for _, f := range report.Findings {
				for _, src := range f.Evidence {
					same(t, "source", s.LocatorProblem(src.GitHub), "")
				}
			}
			if b := must[[]byte](t)(wire.Canonical([]any{s, report})); strings.Contains(string(b), fake) {
				t.Error("a token was not removed")
			}
		})
	}
}

// fakeGitHub answers what the connector asks about one issue and the open pull requests, from plain state.
func fakeGitHub(body string, pulls []obj) githubsnapshot.Transport {
	const root = "/repos/example/app"
	base := strings.Repeat("1", 40)
	return func(_ context.Context, q githubsnapshot.Request) (githubsnapshot.Response, error) {
		answer := func(v any) (githubsnapshot.Response, error) {
			b, err := wire.Canonical(v)
			return githubsnapshot.Response{Status: 200, Body: string(b), At: "2026-01-02T00:00:00.000Z"}, err
		}
		u, err := url.Parse(q.URL)
		if err != nil {
			return githubsnapshot.Response{}, err
		}
		path := strings.TrimPrefix(u.Path, root)
		number, files := strings.CutSuffix(strings.TrimPrefix(path, "/pulls/"), "/files")
		switch n, _ := strconv.Atoi(number); {
		case path == "":
			return answer(obj{"id": 42, "full_name": "example/app", "private": false, "default_branch": "main"})
		case path == "/git/ref/heads/main":
			return answer(obj{"object": obj{"sha": base}})
		case path == "/issues/7":
			return answer(obj{"id": 7, "number": 7, "state": "open", "title": "Repair the parser", "body": body, "updated_at": "2026-01-01T00:00:00Z"})
		case path == "/actions/runs":
			return answer(obj{"total_count": 0, "workflow_runs": []any{}})
		case path == "/pulls":
			return answer(pulls)
		case files:
			return answer([]obj{{"filename": fmt.Sprintf("docs/%d.md", n)}})
		}
		for _, p := range pulls {
			if itoa(p["number"].(int)) == number {
				return answer(with(p, obj{"changed_files": 1}))
			}
		}
		return githubsnapshot.Response{Status: 404, Body: "{}", At: "2026-01-02T00:00:00.000Z"}, nil
	}
}

type throughConnector struct {
	s       *Snapshot
	missing []string
	changes *Changes
}

// through sends an issue through the real connector, from synthetic GitHub answers to findings and proposed changes.
func through(t *testing.T, body string, pulls ...obj) throughConnector {
	t.Helper()
	c := must[*githubsnapshot.Client](t)(githubsnapshot.NewClient("example/app", fakeGitHub(body, append([]obj{}, pulls...)), githubsnapshot.Options{}))
	one := must[githubsnapshot.Snapshot](t)(githubsnapshot.Collect(t.Context(), c, githubsnapshot.Query{Issue: 7}))
	s := must[*Snapshot](t)(normalized([]any{one}))
	r := reconciled(t, s, nil)
	out := throughConnector{s, []string{}, proposed(t, s, r)}
	for _, f := range r.Report.Findings {
		if strings.HasPrefix(f.Kind, "missing_") {
			out.missing = append(out.missing, f.Status)
		}
	}
	return out
}

const bodyEnd = "\n\nDepends on none.\nOwned paths · `src/area/`\n\n## Acceptance criteria\n\n- [ ] The parser is tested."

func TestTextThatTheConnectorCutIsNeverCalledMissing(t *testing.T) {
	whole := through(t, "Steps."+bodyEnd)
	same(t, "whole", []any{whole.missing, slices.Contains(whole.s.Gaps, "issue_text_truncated")}, []any{[]string{}, false})
	same(t, "35,000 characters are read to the end", through(t, strings.Repeat("word ", 7000)+bodyEnd).missing, []string{})
	cut := through(t, strings.Repeat("word ", 14000)+bodyEnd)
	if len(cut.missing) < 3 || slices.ContainsFunc(cut.missing, func(s string) bool { return s != unknown }) || !slices.Contains(cut.s.Gaps, "issue_text_truncated") {
		t.Errorf("a cut text: %v %v", cut.missing, cut.s.Gaps)
	}
	for _, c := range cut.changes.Changes {
		if c.Body == "in_diff" || len(c.Append) > 0 {
			t.Errorf("a cut text got a change: %+v", c)
		}
	}
}

func TestTextThatTheConnectorCleanedGetsNoExactDiff(t *testing.T) {
	same(t, "plain", through(t, "Steps only.").changes.Changes[0].Body, "in_diff")
	for _, body := range []string{"Steps only. password=" + "hunter" + "22", "Steps only.\r\nMore.", "Steps <!-- note --> only."} {
		r := through(t, body)
		if !r.s.Issues[0].Altered {
			t.Errorf("%q is not marked as altered", body)
		}
		same(t, body, r.changes.Changes[0].Body, "not_exact_so_append_only")
	}
}

func TestACutPullRequestIsAGapInTheBacklog(t *testing.T) {
	p := obj{"id": 1, "number": 1, "title": "Change 1", "body": strings.Repeat("x ", 33000), "state": "open", "draft": false, "head": obj{"sha": strings.Repeat("3", 40), "ref": "topic", "repo": obj{"full_name": "example/app"}}, "base": obj{"sha": strings.Repeat("1", 40), "ref": "main"}}
	if r := through(t, "Steps."+bodyEnd, p); !slices.Contains(r.s.Gaps, "pull_text_truncated") {
		t.Errorf("gaps: %v", r.s.Gaps)
	}
}
