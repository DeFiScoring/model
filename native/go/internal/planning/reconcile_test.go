package planning

import (
	"context"
	"fmt"
	"slices"
	"strings"
	"testing"
	"unicode/utf16"

	"github.com/DeFiScoring/model/native/go/internal/planning/synthetic"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

func TestImplementedNeedsAMergeInTheRevisionAndEveryCriterionChecked(t *testing.T) {
	t.Parallel()
	readme := map[string]string{"a.md": "# A\n"}
	away, undone := addition(), addition()
	away.Elsewhere, undone.Reverted = true, true
	plain, elsewhere, reverted := repository(t, readme, addition()), repository(t, readme, away), repository(t, readme, undone)
	files := obj{"files": pageOfItems(obj{"filename": "src/new.mjs", "status": "added"})}
	for _, c := range []struct {
		r          *testRepository
		body, want string
		more       obj
	}{
		{plain, doneBody(1), "already_implemented:verified:closing_pull_request_is_in_this_revision", nil},
		{plain, issueBody(1), "partially_implemented:probable:unchecked_criteria_remain", nil},
		{plain, "Depends on none.", "already_implemented:probable:merged_without_checked_criteria", nil},
		{elsewhere, doneBody(1), "partially_implemented:probable:merge_is_not_in_this_revision", nil},
		{reverted, doneBody(1), "partially_implemented:verified:merge_was_reverted", nil},
		{plain, doneBody(1), "already_implemented:unknown:merge_commit_not_available", obj{"merge_commit_sha": strings.Repeat("c", 40)}},
	} {
		s := backlog(t, issues(withBody(1, c.body)), issues(mergedPull(c.r.shas[10], files, c.more)))
		same(t, c.want, implementation(&reconciled(t, s, c.r.read(t, c.r.head, nil)).Report), []string{c.want})
	}
}

func states(r *Report) []string {
	out := []string{}
	for _, x := range r.Requirements {
		out = append(out, x.State)
	}
	return out
}

func TestReopenedRegressionRequiresEstablishedOrdering(t *testing.T) {
	t.Parallel()
	for _, c := range []struct {
		name              string
		updated, mergedAt any
	}{
		{"missing issue time", nil, testDay},
		{"malformed merge time", testAt, "unknown"},
		{"indistinguishable times", testDay, testDay},
	} {
		t.Run(c.name, func(t *testing.T) {
			issue := anIssue(1, obj{"state_reason": "reopened", "updated_at": c.updated})
			pull := aPull(2, obj{"state": "closed", "merged_at": c.mergedAt, "body": "Fixes #1."})
			s := backlog(t, issues(issue), issues(pull))
			findings := kinds(&reconciled(t, s, nil).Report, "reopened_regression")
			same(t, "reopen ordering", texts(findings, statusAndReason), []string{"unknown:reopen_order_not_proven"})
		})
	}
}

func TestARenamedSymbolIsReportedMissingAndUnknownWithoutAnIndex(t *testing.T) {
	t.Parallel()
	r := repository(t, map[string]string{"src/a.mjs": "export function newName() {}\n"})
	f := r.read(t, r.head, nil)
	s := backlog(t, issues(withBody(1, "## Acceptance criteria\n\n- [ ] `oldName` rejects zero.\n- [ ] `newName` rejects one.")), nil)
	same(t, "without an index", states(&reconciled(t, s, f).Report), []string{unknown, unknown})
	index := indexFor(t, f, []obj{{"path": "src/a.mjs", "name": "newName", "kind": "function", "exported": true, "span": obj{"start": 0, "end": 5}}}, nil)
	report := &reconciled(t, s, r.read(t, r.head, index)).Report
	same(t, "with an index", states(report), []string{"no_named_part_exists", "named_parts_exist"})
	same(t, "finding", kinds(report, "partially_implemented")[0].Status, probable)
}

func TestAPlanThatCitesAnOldRevisionIsStaleAndARenameIsFollowed(t *testing.T) {
	t.Parallel()
	r := repository(t, map[string]string{"src/a.mjs": "export const one = 1;\n", "src/b.mjs": "export const two = 2;\n", "src/c.mjs": "export const three = 3;\n"})
	url := func(path, rev string) string { return "https://github.com/" + testRepo + "/blob/" + rev + "/" + path }
	next := r.commit(t, "Move", "R src/a.mjs src/moved.mjs", put("src/b.mjs", "export const two = 3;\n"))
	body := strings.Join([]string{url("src/a.mjs", r.head), url("src/b.mjs", r.head), url("src/c.mjs", r.head), url("src/never.mjs", r.head), url("src/c.mjs", strings.Repeat("9", 40))}, "\n")
	found := kinds(&reconciled(t, backlog(t, issues(withBody(1, body)), nil), r.read(t, next, nil)).Report, "stale_plan")
	same(t, "findings", texts(found, func(f Finding) string {
		return strings.Join([]string{f.Reason, f.Status, f.Subjects[1].Path, f.Detail.RenamedTo}, " ")
	}), []string{
		"cited_commit_not_available unknown src/c.mjs ", "cited_file_changed verified src/b.mjs ", "cited_file_was_renamed verified src/a.mjs src/moved.mjs", "cited_path_never_existed_there verified src/never.mjs ",
	})
}

func TestDocumentsThatContradictCodeOrUseOldMaterialAreFound(t *testing.T) {
	t.Parallel()
	r := repository(t, map[string]string{
		"src/a.mjs": "export const MAX_ROWS = 1_000;\n", "docs/a.md": "# A\n\n`MAX_ROWS` is 500. See `src/old.mjs` and [one](decisions/1-one.md).\n", "docs/b.md": "# B\n\n`MAX_ROWS` = 1000. See `src/a.mjs`.\n", "src/old.mjs": "export const moved = true;\n",
		"docs/decisions/1-one.md": "# One\n\nStatus: Accepted\n\nSuperseded by [two](2-two.md)\n", "docs/decisions/2-two.md": "# Two\n\nStatus: Accepted. It replaces [one](1-one.md).\n",
	})
	report := &reconciled(t, backlog(t, nil, nil), r.read(t, r.commit(t, "Move", "R src/old.mjs src/current.mjs"), nil)).Report
	same(t, "findings", texts(report.Findings, func(f Finding) string {
		var paths []string
		for _, s := range f.Subjects {
			paths = append(paths, s.Path)
		}
		return f.Kind + ":" + statusAndReason(f) + ":" + strings.Join(paths, ",")
	}), []string{
		"contradictory_documentation:verified:document_and_code_state_different_values:docs/a.md,src/a.mjs", "stale_document:verified:cited_file_was_renamed:docs/a.md,src/old.mjs",
		"superseded_decision:verified:document_cites_a_superseded_decision:docs/a.md,docs/decisions/1-one.md", "superseded_decision:verified:status_does_not_say_superseded:docs/decisions/1-one.md",
	})
}

func documentReport(t *testing.T, files map[string]string, kind string) []Finding {
	t.Helper()
	r := repository(t, files)
	return kinds(&reconciled(t, backlog(t, nil, nil), r.read(t, r.head, nil)).Report, kind)
}

func TestAMissingLinkIsProbableAndAMissingPathInCodeMarksIsUnknown(t *testing.T) {
	t.Parallel()
	found := documentReport(t, map[string]string{"docs/a.md": "# A\n\nSee [x](gone.md) and `docs/other-repository.md`.\n"}, "stale_document")
	same(t, "findings", texts(found, func(f Finding) string { return f.Status + " " + f.Subjects[1].Path }), []string{"probable docs/gone.md", "unknown docs/other-repository.md"})
}

func TestTwoDocumentsWithoutADefinitionInCodeAreOnlyAPlaceToLook(t *testing.T) {
	t.Parallel()
	found := documentReport(t, map[string]string{"docs/a.md": "# A\n\n`MAX_ROWS` is 5. | `loan_age` | 0.1 |\n", "docs/b.md": "# B\n\n`MAX_ROWS` is 6. | `loan_age` | 0.2 |\n"}, "contradictory_documentation")
	same(t, "findings", texts(found, func(f Finding) string { return f.Status + " " + f.Detail.Name }), []string{"unknown MAX_ROWS"})
}

func TestAVersionAUnitOrAnotherSpellingIsNotAContradiction(t *testing.T) {
	t.Parallel()
	found := documentReport(t, map[string]string{
		"src/a.mjs": "export const RULE_VERSION = '1.0.0';\nexport const MAX_WAIT = 300_000;\nexport const MAX_ROWS = 1000;\nexport const MIN_ROWS = 2;\n",
		"docs/a.md": "# A\n\n`RULE_VERSION` is 1.0.0. `MAX_WAIT` is 300 seconds, `MAX_ROWS` is 1,000, and `MIN_ROWS` = 3.\n",
	}, "contradictory_documentation")
	same(t, "findings", texts(found, func(f Finding) string { return f.Detail.Name }), []string{"MIN_ROWS"})
}

func TestARegisteredNestedAreaIsNoConflictAndAnotherOwnerIs(t *testing.T) {
	own := must[*Ownership](t)(ReadOwnership([]byte(`{"schema":"dsi.ownership.v1","shared_owner":2,"paths":[{"prefix":"src/x/","issue":1},{"prefix":"src/x/inner/","issue":2}]}`)))
	s := backlog(t, issues(withBody(1, "Owned paths · `src/x/`"), withBody(2, "Owned paths · `src/x/inner/`"), withBody(3, "Owned paths · `src/x/`, `src/none/`")), nil)
	report := &reconciled(t, s, nil, ReconcileOptions{Ownership: own}).Report
	pairs := texts(kinds(report, "multiple_writers"), func(f Finding) string {
		out := ""
		for _, x := range f.Subjects {
			if x.Type == "issue" {
				out += itoa(x.Number)
			}
		}
		return out
	})
	if slices.Contains(pairs, "12") || !slices.Contains(pairs, "13") {
		t.Errorf("pairs: %v", pairs)
	}
	same(t, "conflict", kinds(report, "conflicting_ownership")[0].Subjects[1].Number, 1)
	if !slices.ContainsFunc(kinds(report, "missing_ownership"), func(f Finding) bool { return f.Reason == "path_not_in_ownership_file" }) {
		t.Error("a path without an owner was not found")
	}
}

func TestTextCannotHideWork(t *testing.T) {
	cut := &reconciled(t, backlog(t, issues(withBody(1, strings.Repeat("x ", 30000))), nil), nil).Report
	same(t, "a cut body", kinds(cut, "missing_acceptance_criteria")[0].Status, unknown)
	s := backlog(t, issues(anIssue(1), withBody(2, "```\nDepends on #1\n```\n<!-- Duplicate of #1 -->\nThis does not depend on #1. It is not blocked by #1.")), nil)
	same(t, "code and comments", []any{s.Issues[1].Parsed.DependsOn, s.Issues[1].Parsed.Relations}, []any{[]int{}, []int{}})
}

func TestAnUnlinkedPullCitesTheActualOverlappingScope(t *testing.T) {
	body := "Owned paths · `src/first/`, `src/second/`\n\n" + issueBody(1)
	p := aPull(12, obj{"files": pageOfItems(obj{"filename": "src/second/worker.go", "status": "modified"})})
	s := backlog(t, issues(withBody(1, body)), issues(p))
	for _, f := range kinds(&reconciled(t, s, nil).Report, "existing_pull_request") {
		if f.Reason == "unlinked_pull_request_changes_owned_paths" {
			span := f.Evidence[1].GitHub
			same(t, "cited scope", unitSlice(s.issue(1).Body, span.Start, span.End), "src/second/")
			return
		}
	}
	t.Fatal("an overlapping pull request was missed")
}

func TestGraphsHandleSelfLoopsLongChainsAndSeparateCycles(t *testing.T) {
	same(t, "cycles", cycles([]node[int]{{1, []int{1}}, {2, []int{3}}, {3, []int{2}}, {4, []int{3}}}, byIssue), [][]int{{1}, {2, 3}})
	chain := make([]node[int], 20000)
	for i := range chain {
		if chain[i].id = i; i > 0 {
			chain[i].deps = []int{i - 1}
		}
	}
	same(t, "a chain", len(cycles(chain, byIssue)), 0)
	order, stuck := topological(chain, byIssue)
	same(t, "its order", []int{order[len(order)-1], len(stuck)}, []int{19999, 0})
	order, stuck = topological([]node[int]{{1, []int{2}}, {2, []int{1}}, {3, []int{1}}, {4, nil}}, byIssue)
	same(t, "stuck", [][]int{order, stuck}, [][]int{{4}, {1, 2, 3}})
}

func TestDefectClassesComeFromSubjectAndPaths(t *testing.T) {
	t.Parallel()
	same(t, "numeric", classifyDefect("Fix rounding of totals", []CommitFile{{Path: "src/a.mjs"}}), []string{"numeric"})
	same(t, "test", classifyDefect("Fix flaky case", []CommitFile{{Path: "test/a.test.mjs"}}), []string{"test_or_ci"})
	if classifyDefect("Add a page", []CommitFile{{Path: "src/a.mjs"}}) != nil {
		t.Error("an addition is no defect")
	}
	var commits []synthetic.Commit
	for n := 1; n <= 2; n++ {
		commits = append(commits, synthetic.Commit{Number: n, At: float64(addedAt + n*1000), Subject: "Fix crash", Path: "src/a.mjs", Content: fmt.Sprintf("export const n = %d;\n", n)})
	}
	r := repository(t, map[string]string{"src/a.mjs": "export {};\n"}, commits...)
	h := hotspots(r.read(t, r.head, nil), 2, 10)
	same(t, "hotspots", []any{len(h), h[0].Path, h[0].Repairs}, []any{1, "src/a.mjs", 2})
}

func TestACriterionThatNamesOnlyARenamedSymbolGoesToAPerson(t *testing.T) {
	t.Parallel()
	r := repository(t, map[string]string{"src/tax.mjs": "export function calculateDuty() {}\n"})
	facts := r.read(t, r.head, indexFor(t, r.read(t, r.head, nil), []obj{{"path": "src/tax.mjs", "name": "calculateDuty", "kind": "function", "span": obj{"start": 0, "end": 10, "start_line": 1, "end_line": 1}}}, nil))
	ask := func(name string) ([]Finding, []IssueChange) {
		s := backlog(t, issues(withBody(14, strings.Replace(issueBody(14), "Result 14 is tested.", "`"+name+"()` rounds down.", 1))), nil)
		built := reconciled(t, s, facts)
		return kinds(&built.Report, "missing_named_part"), proposed(t, s, built).Changes
	}
	found, changes := ask("computeDuty")
	same(t, "old name", []any{len(found), found[0].Status, found[0].Route, found[0].Detail.Names}, []any{1, unknown, "human_review", []string{"computeDuty"}})
	same(t, "it says nothing against the issue", changes, []int{})
	found, _ = ask("calculateDuty")
	same(t, "new name", found, []int{})
}

func TestEachMemberOfACycleAndOfACollisionIsMarkedForReview(t *testing.T) {
	changed := func(s *Snapshot) []int {
		out := []int{}
		for _, c := range proposed(t, s, reconciled(t, s, nil)).Changes {
			out = append(out, c.Issue)
		}
		return out
	}
	on := func(n, dep int) obj {
		return withBody(n, strings.Replace(issueBody(n), "Depends on none.", fmt.Sprintf("Depends on #%d.", dep), 1))
	}
	s := backlog(t, issues(on(5, 6), on(6, 7), on(7, 5)), nil)
	same(t, "one cycle", len(kinds(&reconciled(t, s, nil).Report, "circular_dependency")), 1)
	same(t, "its members", changed(s), []int{5, 6, 7})
	same(t, "a collision", changed(backlog(t, issues(anIssue(1), withBody(2, strings.Replace(issueBody(2), "src/area2/", "src/area1/", 1))), nil)), []int{1, 2})
}

func TestAReportNamesTheTimeThatItsAgeLimitsUsed(t *testing.T) {
	const later = "2026-08-01T00:00:00.000Z"
	s := backlog(t, issues(anIssue(1)), nil)
	b := reconciled(t, s, nil, ReconcileOptions{At: later})
	same(t, "times", []string{reconciled(t, s, nil).Report.Inputs.ReadAt, b.Report.Inputs.ReadAt}, []string{testAt, later})
	same(t, "digest", reconciled(t, s, nil, ReconcileOptions{At: later}).Digest, b.Digest)
}

func TestOtherWordsForADuplicateOrAReplacementAreFound(t *testing.T) {
	groups := []struct {
		want  []any
		lines []string
	}{
		{[]any{"superseded_by", 14}, []string{
			"Superseded by **#14**.", "Replaced by #14", "This issue was replaced by #14.", "Obsolete, see #14", "Obsoleted by #14", "Superseded by GH-14", "Superseded: #14", "Closed in favour of #14", "In favor of #14.", "#14 supersedes this issue.", "This is now obsolete, see #14", "Now obsolete see #14", "Has been replaced by #14", "Moved to #14", "Status: superseded by #14", "[#14](https://github.com/example/ledger/issues/14) replaces this.",
			"This issue is superseded by #14 and should be closed.", "Superseded by #14, so this can be closed.", "Update: superseded by #14.", "Superseded by #14 in May.", "In May we decided that this is superseded by #14.", "This should be closed, it was superseded by #14.", "When we split the work, this was superseded by #14.",
			"Superseded in favour of #14", "Superseded in favor of #14.", "This issue is superseded in favour of #14.", "Folded into #14", "This was merged into #14.", "Use #14 instead", "Please use #14 instead.", "Closing, use #14 instead.", "See #14 instead", "This issue was made obsolete by #14.", "Made obsolete by #14", "Rendered obsolete by #14", "Superseded in part by #14.", "This is partly superseded by #14.", "Consolidated into #14.", "This work moved to #14.", "Tracked in #14 instead.", "No longer needed because of #14.", "This issue is no longer needed because of #14.",
		}},
		{[]any{"duplicate_of", 14}, []string{"This can be closed as a duplicate of #14.", "Same UTF-8 crash, duplicate of #14.", "Duplicate of #14, this can be closed.", "Duplicate of #14 and should be closed.", "dup of #14", "Dupe: #14", "Same as #14"}},
		{nil, []string{
			"Moved to #14: only the discussion about colours.", "The old parser is slow. #14 replaces it.", "~~Superseded by #14~~", "If this is superseded by #14, close it.", "Is this superseded by #14?", "This may be superseded by #14.", "> Superseded by #14", "ADR-3 is superseded by #14.", "Not superseded by #14.", "The files moved to #14.", "#14 does not replace this.", "#14 replaces this parser.", "Superseded by GH-14x", "May be a duplicate of #14.", "It should be the same as #14.",
			"Use #14 as the model.", "The reader could use #14 instead.", "Do not use #14 instead.", "The parser was folded into #14.", "Folded into #14 are only the tests.", "If this is folded into #14, close it.", "Not superseded in favour of #14.", "Use #14 instead?", "Use #14 instead of the old parser.", "Tracked in #14.", "The cache is no longer needed because of #14.", "The work on colours moved to #14.", "Not superseded in part by #14.",
			"The old store was replaced by #14.", "It is not the same as #14.", "Same as #14, but for the queue.", "The format is the same as #14 uses.",
		}},
	}
	total := 0
	for _, g := range groups {
		for _, line := range g.lines {
			total++
			s, got := backlog(t, issues(anIssue(14), withBody(15, line+"\n\n"+issueBody(15))), nil), []any{}
			for _, r := range s.issue(15).Parsed.Relations {
				got = append(got, []any{r.Kind, r.Number})
			}
			want := []any{}
			if g.want != nil {
				want = append(want, g.want)
			}
			same(t, line, got, want)
		}
	}
	same(t, "phrases", total, 81)
}

// relationsIn gives the relations that issue 15 states, as the reconciler sees them.
func relationsIn(t *testing.T, line string) []string {
	t.Helper()
	got := []string{}
	for _, r := range backlog(t, issues(anIssue(13), anIssue(14), withBody(15, line+"\n\n"+issueBody(15))), nil).issue(15).Parsed.Relations {
		got = append(got, r.Kind+" "+itoa(r.Number))
	}
	return got
}

func TestAStatementCountsOnlyWhenTheAuthorSaysItAboutThisIssue(t *testing.T) {
	for group, lines := range map[string][]string{
		"denied": {
			"This was never superseded by #14.", "This isn't superseded by #14.", "This is no longer superseded by #14.", "This cannot be superseded by #14.", "Never merged into #14.",
			"Do not close this as superseded by #14.", "This is no longer tracked in #14 instead.", "Unlike #13, this is not folded into #14.",
		},
		"quoted": {
			"`Superseded by #14`", "```\nSuperseded by #14\n```", "<!-- Superseded by #14 -->", "> > Superseded by #14", "- > Superseded by #14", "1. > Superseded by #14", "\"Superseded by #14\" was the old comment.",
			"“Superseded by #14” is what the template says.", "The word \"superseded by #14\" is a test case.", "„Duplicate of #14“ stood here.", "«Use #14 instead»", "He wrote: \"This is a duplicate of #14\".",
			"They said \"#14 supersedes this issue\".",
		},
		"about something else": {
			"The cache is superseded by #14.", "The old plan was superseded by #14.", "This parser is superseded by #14.", "Section 2 is superseded by #14.", "Neither part is superseded by #14.", "Nothing here is superseded by #14.",
			"#13 is superseded by #14.", "Issue #13 was superseded by #14.", "The two readers are now superseded by #14.", "`src/store.mjs` was made obsolete by #14.", "Superseded by example/other#14.",
		},
	} {
		for _, line := range lines {
			same(t, group+": "+line, relationsIn(t, line), []string{})
		}
	}
	for _, line := range []string{
		"This task is superseded by #14.", "The whole issue is now superseded by #14.", "I think that it was superseded by #14.", "All of this work is superseded by #14.", "The \"fast\" path: superseded by #14.",
		"This request has been superseded by #14.", "Our proposal was superseded by #14.",
	} {
		same(t, line, relationsIn(t, line), []string{"superseded_by 14"})
	}
	same(t, "the defect of this issue", relationsIn(t, "The crash is a duplicate of #14."), []string{"duplicate_of 14"})
}

func TestAnIssueIsNeitherACopyOfItselfNorReplacedByItself(t *testing.T) {
	for _, line := range []string{"Superseded by #15.", "Duplicate of #15", "Folded into #15", "Use #15 instead", "#15 supersedes this issue.", "Regression of #15", "Supersedes #15"} {
		s := backlog(t, issues(anIssue(14), withBody(15, line+"\n\n"+issueBody(15))), nil)
		if len(s.issue(15).Parsed.Relations) != 1 {
			t.Errorf("%s: not read", line)
		}
		same(t, line, len(reconciled(t, s, nil).Report.Findings), len(reconciled(t, backlog(t, issues(anIssue(14), anIssue(15)), nil), nil).Report.Findings))
	}
}

// A citation counts UTF-16 code units, as GitHub and a browser do. One emoji is one letter, two units and four bytes.
func TestACitationOfAStatementCountsUTF16Units(t *testing.T) {
	for _, lead := range []string{"", "é ", "😀 ", "𝒜𝒜 — où?\n\n", "e\u0301 日本 "} {
		body := lead + "Superseded by #14\n\n" + issueBody(15)
		found := 0
		s := backlog(t, issues(anIssue(14), withBody(15, body)), nil)
		read := s.issue(15).Body // composed, so "e" and an accent are one letter here. The record says that it was altered.
		for _, f := range reconciled(t, s, nil).Report.Findings {
			if f.Reason != "author_says_it_is_superseded" {
				continue
			}
			found++
			at := f.Evidence[0].GitHub
			cited := string(utf16.Decode(utf16.Encode([]rune(read))[at.Start:at.End]))
			same(t, lead, []any{f.Status, cited, at.FieldSHA256, at.SpanSHA256}, []any{probable, "#14", wire.SHA256Hex([]byte(read)), wire.SHA256Hex([]byte("#14"))})
		}
		same(t, "findings after "+lead, found, 1)
	}
}

// The same input gives the same bytes on every run, whatever the order in which goroutines finish.
func TestResultsAreTheSameOnEveryRun(t *testing.T) {
	t.Parallel()
	g := must[*synthetic.Backlog](t)(synthetic.Generate(synthetic.Options{Seed: 3, Issues: 120, Pulls: 80}))
	dir := t.TempDir()
	b := must[synthetic.Built](t)(g.BuildRepository(t.Context(), dir))
	raw := must[[]byte](t)(g.Input(b.SHAs))
	var first string
	for i := range 4 {
		facts := must[*Facts](t)(ReadRepository(t.Context(), ReadOptions{Clone: dir, Repo: testRepo, Rev: b.Head}))
		s := must[*Snapshot](t)(Normalize(must[Input](t)(ReadInput(raw))))
		r := reconciled(t, s, facts)
		items, external := BacklogItems(s)
		got := wire.MustDigest([]any{facts.Data, s, r, proposed(t, s, r), scheduled(t, items, ScheduleOptions{External: external}), BuildCatalog(s, facts), r.Markdown()})
		if i == 0 {
			first = got
		}
		same(t, "run "+itoa(i), got, first)
	}
}

func TestACancelledReconciliationStops(t *testing.T) {
	t.Parallel()
	r := repository(t, map[string]string{"docs/a.md": "# A\n\nSee `src/gone.mjs`.\n"}, addition())
	f, s := r.read(t, r.head, nil), backlog(t, issues(withBody(1, doneBody(1))), issues(mergedPull(r.shas[10])))
	ctx, cancel := context.WithCancel(t.Context())
	cancel()
	if _, err := ReadRepository(ctx, ReadOptions{Clone: r.dir, Repo: testRepo, Rev: r.head}); wire.CodeOf(err) != "cancelled" {
		t.Errorf("reading: %v", err)
	}
	if _, err := Reconcile(ctx, s, f, ReconcileOptions{}); wire.CodeOf(err) != "cancelled" {
		t.Errorf("reconciling: %v", err)
	}
}
