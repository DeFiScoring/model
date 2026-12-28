package planning

import (
	json "encoding/json/v2"
	"fmt"
	"maps"
	"os"
	"regexp"
	"slices"
	"strings"
	"syscall"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/planning/synthetic"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Each case was a wrong result in an independent review, or a fault that no test noticed.

func addition() synthetic.Commit {
	return synthetic.Commit{Number: 10, At: addedAt, Subject: "Add", Path: "src/new.mjs", Content: "export {};\n"}
}

// mergedPull is pull request 10, which closes issue 1.
func mergedPull(sha string, more ...obj) obj {
	return aPull(10, append([]obj{{"state": "closed", "merged_at": testAt, "merge_commit_sha": sha, "body": "Closes #1"}}, more...)...)
}

func parsed(body string) Parsed { return ParseIssue(testRepo, "T", body) }

func depsOf(body string) []int {
	out := []int{}
	for _, d := range parsed(body).DependsOn {
		out = append(out, d.Number)
	}
	return out
}

func ownedBy(body string) []string {
	out := []string{}
	for _, p := range parsed(body).OwnedPaths {
		out = append(out, p.Path)
	}
	return out
}

func implementation(r *Report) []string {
	out := []string{}
	for _, f := range append(kinds(r, "already_implemented"), kinds(r, "partially_implemented")...) {
		out = append(out, f.Kind+":"+f.Status+":"+f.Reason)
	}
	return out
}

func TestARevertedMergeIsNeverVerifiedAsImplemented(t *testing.T) {
	t.Parallel()
	back := func(last, _ string) string { return "Revert\n\nThis reverts commit " + last + "." }
	say := func(s string) func(string, string) string { return func(string, string) string { return s } }
	type message = func(last, first string) string
	for i, c := range []struct {
		messages []message
		limit    int
		want     string
	}{
		{[]message{say("Revert \"Add\" (#11)\n\nReverts " + testRepo + "#10")}, 0, "verified:merge_was_reverted"},
		{[]message{back}, 0, "verified:merge_was_reverted"},
		{[]message{back, back}, 0, "verified:closing_pull_request_is_in_this_revision"},
		{[]message{back, back, back}, 0, "verified:merge_was_reverted"},
		{[]message{say("Reverts example/other#10\n\nReverts example/other#10")}, 0, "verified:closing_pull_request_is_in_this_revision"},
		{[]message{back, say("One"), say("Two")}, 2, "unknown:history_truncated_so_a_revert_can_be_missing"},
	} {
		r := repository(t, map[string]string{"a.md": "# A\n"}, addition())
		head, last := r.head, r.shas[10]
		for k, m := range c.messages {
			head = r.commit(t, m(last, r.shas[10]), put("src/new.mjs", fmt.Sprintf("export const n = %d;\n", k)))
			last = head
		}
		f, err := r.tryRead(t, head, ReadOptions{HistoryLimit: c.limit})
		if err != nil {
			t.Fatal(err)
		}
		got := implementation(&reconciled(t, backlog(t, issues(withBody(1, doneBody(1))), issues(mergedPull(r.shas[10]))), f).Report)
		if len(got) != 1 || !strings.HasSuffix(got[0], "_implemented:"+c.want) {
			t.Errorf("case %d: got %v, want %s", i, got, c.want)
		}
	}
}

func TestACutTextOrAnOpenBoxPreventsAVerifiedResult(t *testing.T) {
	t.Parallel()
	r := repository(t, map[string]string{"a.md": "# A\n"}, addition())
	f := r.read(t, r.head, nil)
	run := func(body string, p ...obj) *Report {
		return &reconciled(t, backlog(t, issues(withBody(1, body)), issues(mergedPull(r.shas[10], p...))), f).Report
	}
	done := doneBody(1)
	same(t, "a cut text", kinds(run(done+"\n"+strings.Repeat("word ", 9000)+"\n- [ ] NOT DONE"), "already_implemented")[0].Status, unknown)
	same(t, "a second list", kinds(run(done+"\n\n## Acceptance criteria (phase 2)\n\n- [ ] Not done"), "partially_implemented")[0].Reason, "unchecked_criteria_remain")
	same(t, "a denied link", implementation(run(done, obj{"body": "Groundwork only, this does not fix #1."})), []string{"partially_implemented:probable:related_pull_requests_were_merged"})
}

func TestLinksOfAPullRequestIgnoreCodeAndDenials(t *testing.T) {
	same(t, "links", StatedLinks(testRepo, "T", "Fixes #1. This doesn’t close #2.\n```\ncloses #3\n```\n`fixes #4`"), Links{[]int{1}, []int{2}})
}

func TestADependencyListIsReadInFull(t *testing.T) {
	same(t, "a heading", depsOf("## Dependencies\n\n- #2\n- [ ] #3 (later)\n- Work in #4\n\n## Next\n\n- #9"), []int{2, 3, 4})
	same(t, "a label", depsOf("**Depends on**\n\n- #2\n- #3\n\nText #9"), []int{2, 3})
	same(t, "a line", depsOf("Status: not started | **Depends on** · #2, #3 and #4"), []int{2, 3, 4})
	same(t, "other words", depsOf("Blocked by issue #2 and PR #3"), []int{2, 3})
}

func TestADeniedForeignOrQuotedDependencyIsNotOne(t *testing.T) {
	same(t, "foreign", depsOf("Note: #2 depends on #1."), []int{})
	same(t, "denied", depsOf("This wasn't blocked by #2. It isn’t blocked by #3. Depends on #4; background in #5. Also see #6."), []int{4})
	same(t, "quoted", depsOf("`Depends on #2`\n  ```\n  Depends on #3\n  ```\n~~~\nDepends on #4"), []int{})
	none := parsed("**Depends on** · No preceding issue. Coordinate the first checkout with #2.")
	same(t, "none", []any{none.DependsOn, none.DependenciesStated, none.DependenciesUnclear}, []any{[]int{}, true, false})
	if !parsed("Depends on the outcome of the review").DependenciesUnclear {
		t.Error("a statement without a number must be unclear")
	}
}

func TestAnUnreadableStatementHoldsTheItemInAPlan(t *testing.T) {
	s := backlog(t, issues(withBody(1, "Depends on the second phase."), withBody(2, strings.Repeat("word ", 9000)+"\nDepends on #1")), nil)
	same(t, "finding", kinds(&reconciled(t, s, nil).Report, "missing_dependency_information")[0].Status, unknown)
	same(t, "readiness", readiness(scheduled(t, itemsOf(s))), []string{"1 dependencies_unknown", "2 dependencies_unknown"})
}

func TestOwnershipOfSomebodyElseIsNotAClaim(t *testing.T) {
	same(t, "others", ownedBy("Do not touch: #2 owns `src/area2/`. This issue no longer owns `src/area3/`."), []string{})
	same(t, "a list", ownedBy("Owned paths:\n\n- `src/a/`\n- `src/b/`"), []string{"src/a/", "src/b/"})
	same(t, "a sentence", ownedBy("Proposed ownership in `src/planning/` plus matching tests."), []string{"src/planning/"})
	s := backlog(t, issues(withBody(1, "Depends on none.\nOwned paths · `src/a/`, `src/b/*.mjs`")), nil)
	if itemsOf(s)[0].Write != nil {
		t.Error("an unreadable path must leave the scope unknown")
	}
	same(t, "finding", kinds(&reconciled(t, s, nil).Report, "missing_ownership")[0].Status, unknown)
}

func TestWritersThatOverlapNeverShareAGroup(t *testing.T) {
	of := func(l []WorkItem, writers int) [][]string {
		return groups(scheduled(t, l, ScheduleOptions{MaxWriters: writers}))
	}
	same(t, "nested", of([]WorkItem{job("a", nil, Scopes{"src/x"}), job("b", nil, Scopes{"src/x/a.mjs"})}, 0), [][]string{{"a"}, {"b"}})
	same(t, "no time", of([]WorkItem{job("a", nil, Scopes{"x/"}, 0, 0, 0), job("b", []string{"a"}, Scopes{"x/"})}, 0), [][]string{{"a"}, {"b"}})
	two := of([]WorkItem{job("a", nil, Scopes{"a/"}), job("b", nil, Scopes{"b/"}), job("c", nil, Scopes{"c/"})}, 2)
	same(t, "limit", []int{len(two), len(two[0]), len(two[1])}, []int{2, 2, 1})
	// The long chain starts first when there is one writer.
	one := of([]WorkItem{job("a", nil, Scopes{"a/"}, 1, 1, 1), job("b", nil, Scopes{"b/"}, 1, 1, 1), job("c", []string{"b"}, Scopes{"c/"}, 9, 9, 9)}, 1)
	same(t, "long chain", one[0], []string{"b"})
	s := backlog(t, issues(withBody(1, "Owned paths · `src/x`"), withBody(2, "Owned paths · `src/x/a.mjs`")), nil)
	same(t, "finding", len(kinds(&reconciled(t, s, nil).Report, "multiple_writers")), 1)
}

func TestOutsideWorkCountsAsFinishedOnlyWhenKnown(t *testing.T) {
	s := backlog(t, issues(withBody(1, "Depends on #2"), anIssue(2, obj{"state": "closed", "state_reason": "not_planned"}), withBody(3, "Depends on #4"), anIssue(4, obj{"state": "closed", "state_reason": "completed"}), withBody(5, "Depends on #99")), nil)
	items, external := BacklogItems(s)
	same(t, "readiness", readiness(scheduled(t, items, ScheduleOptions{External: external})), []string{"1 waits_for_other_work", "3 ready", "5 waits_for_other_work"})
}

func TestCheckpointsRefuseHeldOrAlteredWork(t *testing.T) {
	s := backlog(t, issues(anIssue(1), withBody(2, "Depends on #1"), withBody(3, "Depends on #99")), nil)
	p, ok := scheduled(t, itemsOf(s)), strings.Repeat("f", 64)
	saved := must[*Checkpoint](t)(p.Checkpoint(map[string]string{"1": ok}, 1, testAt))
	same(t, "fresh", p.ResumeProblems(saved), []string{})
	_, err := p.Checkpoint(map[string]string{"3": ok}, 1, testAt)
	isKind(t, "held work", err, wire.Drift, "completed_while_held")
	later := *saved
	later.Checkpoint.Step = 9
	same(t, "another step", p.ResumeProblems(&later), []string{"checkpoint_altered"})
	other := *saved
	other.Completed = map[string]string{"2": "no", "zzz": "x"}
	if got := p.ResumeProblems(&other); len(got) < 2 {
		t.Errorf("altered work: %v", got)
	}
	other.Completed = map[string]string{"zzz": ok}
	same(t, "a foreign item", p.ResumeProblems(&other), []string{"checkpoint_altered", "item_not_in_plan"})
	same(t, "done work", scheduled(t, itemsOf(s), ScheduleOptions{Done: []string{"1"}}).Plan.Order, []string{"2"})
}

func TestPlanningReadsNoPathOfTheSharedList(t *testing.T) {
	t.Parallel()
	var v struct {
		Held []string `json:"held"`
		Open []string `json:"open"`
	}
	if err := json.Unmarshal(must[[]byte](t)(os.ReadFile("../index/testdata/evaluation-paths.v1.json")), &v); err != nil || len(v.Held) == 0 || len(v.Open) == 0 {
		t.Fatal(err)
	}
	for _, p := range v.Held {
		if !Excluded(p) {
			t.Errorf("%s must be excluded", p)
		}
	}
	for _, p := range v.Open {
		if Excluded(p) {
			t.Errorf("%s must be read", p)
		}
	}
}

func TestEvaluationContentAndSecretsAreExcludedInAnySpelling(t *testing.T) {
	for _, p := range []string{"src/x/heldout/a.json", "src/x/Heldout/a.json", "Evaluation/tasks.json", "a/Eval-Answers/key.md", "a/ANSWER-KEY.md", "a/.ENV.local", "certs/Server.PEM"} {
		if !Excluded(p) {
			t.Errorf("%s must be excluded", p)
		}
	}
	for _, p := range []string{"src/evaluation.mjs", "docs/answers.md", "src/blindness/a.mjs"} {
		if Excluded(p) {
			t.Errorf("%s must be read", p)
		}
	}
}

func TestExcludedFilesAreNeitherReadConfirmedNorCalledMissing(t *testing.T) {
	t.Parallel()
	files := map[string]string{}
	for _, p := range []string{"vendor/lib.js", "blind/a.mjs", "heldout/b.mjs", "evaluation/answers.md", "src/a.mjs", "src/d/e.mjs"} {
		files[p] = "export const x = \"" + p + "\";\n"
	}
	r := repository(t, files)
	f := r.read(t, r.commit(t, "Next", put("other.md", "# See [lib](vendor/lib.js), `heldout/b.mjs` and `blind/zz.mjs`\n")), nil)
	url := func(p string) string { return "https://github.com/" + testRepo + "/blob/" + r.head + "/" + p }
	same(t, "files", sortedKeys(f.Data.Files), []string{"other.md", "src/a.mjs", "src/d/e.mjs"})
	report := &reconciled(t, backlog(t, issues(withBody(1, url("vendor/lib.js")+" "+url("evaluation/none.md")+" See "+url("src/a.mjs")+". "+url("src/d/"))), nil), f).Report
	// Both excluded names give one finding, which does not repeat them.
	same(t, "stale plans", texts(kinds(report, "stale_plan"), statusAndReason), []string{"unknown:cited_path_is_a_directory", "unknown:cited_path_is_not_read_by_planning"})
	same(t, "stale documents", len(kinds(report, "stale_document")), 0)
}

// The same bytes under another name are the same answer. Planning reads them under no name, and does not confirm what is in them.
func TestACopyOfEvaluationContentIsNotRead(t *testing.T) {
	t.Parallel()
	const answer = "export const secretAnswer = 42;\n"
	r := repository(t, map[string]string{"evaluation/a.mjs": answer, "src/copy.mjs": answer, "src/own.mjs": "export const own = 1;\n", "src/later.mjs": answer})
	f := r.read(t, r.commit(t, "Next", put("src/later.mjs", "export const later = 1;\n")), nil)
	same(t, "files", sortedKeys(f.Data.Files), []string{"src/later.mjs", "src/own.mjs"})
	if b := must[[]byte](t)(wire.Canonical(f.Data)); strings.Contains(string(b), "secretAnswer") {
		t.Error("the content of a copy came through")
	}
	url := "https://github.com/" + testRepo + "/blob/" + r.head + "/src/"
	report := &reconciled(t, backlog(t, issues(withBody(1, "See "+url+"copy.mjs and "+url+"later.mjs")), nil), f).Report
	same(t, "stale plans", texts(kinds(report, "stale_plan"), statusAndReason), []string{"unknown:cited_path_is_not_read_by_planning"})
	own := must[*Source](t)(f.Cite(t.Context(), "src/own.mjs", nil)).Git
	same(t, "an ordinary file", must[string](t)(f.Check(t.Context(), own)), "")
	held := *own
	held.Commit, held.Path, held.Blob = r.head, "src/copy.mjs", must[blobThen](t)(f.blobAt(t.Context(), r.head, "src/copy.mjs")).blob
	same(t, "a citation of the copy", must[string](t)(f.Check(t.Context(), &held)), "path_not_read_by_planning")
}

func TestARenameIsFollowedOnlyFromTheCitedCommit(t *testing.T) {
	t.Parallel()
	r := repository(t, map[string]string{"src/old.mjs": "export const first = 'a long first content';\n"})
	r.commit(t, "Move", "R src/old.mjs src/first.mjs")
	second := r.commit(t, "New", put("src/old.mjs", "export const second = 2;\n"))
	f := r.read(t, r.commit(t, "Drop", "D src/old.mjs"), nil)
	same(t, "from the first commit", f.renamed("src/old.mjs", r.head), "src/first.mjs")
	same(t, "from the second one", f.renamed("src/old.mjs", second), "")
	s := backlog(t, issues(withBody(1, "https://github.com/"+testRepo+"/blob/"+second+"/src/old.mjs")), nil)
	same(t, "finding", kinds(&reconciled(t, s, f).Report, "stale_plan")[0].Reason, "cited_file_was_removed")
}

func hostileTexts(n int) []string {
	r := strings.Repeat
	return []string{
		"Depends on " + r("[", n/2) + r("a", n/2) + "] #1", "Depends on " + r("[a", n/43) + r(" #1", n/5), "# a" + r(" ", n) + "x", "# " + r("#", n) + "x", r("`", n), r("` ", n/2), "`" + r("A", n), r("<!--", n/4),
		r("duplicate of ", n/13), r("not ", n/4), r("- ", n/2), "Closes " + r("#1, ", n/5), r("# a\n", n/5), r("owned paths ", n/13), r("https://github.com/", n/20), r("a.", n/2),
	}
}

// processorTime does not depend on how busy the machine is. No parallel test runs at the same time as a serial one.
func processorTime(t *testing.T, f func()) time.Duration {
	now := func() time.Duration {
		var u syscall.Rusage
		if err := syscall.Getrusage(syscall.RUSAGE_SELF, &u); err != nil {
			t.Fatal(err)
		}
		return time.Duration(u.Utime.Nano())
	}
	from := now()
	f()
	return now() - from
}

// Twice the text must not take four times as long. The limit for one text is that of the first implementation, 400 ms.
// Open brackets before a list of numbers cost brackets times numbers, in the first implementation too. The limit of 40,000
// characters for a text bounds that at about 100 ms, so only the time limit holds for that text.
func TestHostileTextTakesLinearTime(t *testing.T) {
	use := func(x string) time.Duration {
		best := time.Hour
		for range 3 {
			best = min(best, processorTime(t, func() { parsed(x); StatedLinks(testRepo, "T", x) }))
		}
		return best
	}
	const brackets = 1 // the place of that text
	half, full := hostileTexts(19500), hostileTexts(39000)
	for i, x := range full {
		one, two := use(half[i]), use(x)
		if two > 400*slow*time.Millisecond || i != brackets && two > 40*slow*time.Millisecond && two > one*3 {
			t.Errorf("%.20s: %v, and half of it %v", x, two, one)
		}
	}
}

func TestDocumentsWithUnitsTypesAndTwoWrongValues(t *testing.T) {
	t.Parallel()
	r := repository(t, map[string]string{
		"src/a.mjs": "export const MAX_WAIT_MS = 1000;\nexport const RATIO_S = 1500;\nexport const MAX_ROWS = 300;\nexport const MIN_ROWS = 2;\nexport const MAX_COLS = 7;\n",
		"docs/a.md": "# A\n\n`MAX_WAIT_MS` is 1,000 ms. `RATIO_S` is 1.5 seconds.\n\n| Name | Type | Default |\n|---|---|---|\n| `MAX_ROWS` | `number` | 300 |\n| `MIN_ROWS` | `number` | 3 |\n",
		"docs/b.md": "# B\n\n`MAX_ROWS` is 301. `MIN_ROWS` is 4.\n\n| Name | Type | Rows |\n|---|---|---|\n| `MAX_COLS` | 1 | 2 |\n",
	})
	found := kinds(&reconciled(t, backlog(t, nil, nil), r.read(t, r.head, nil)).Report, "contradictory_documentation")
	same(t, "contradictions", texts(found, func(f Finding) string { return f.Subjects[0].Path + " " + f.Detail.Name }), []string{"docs/a.md MIN_ROWS", "docs/b.md MAX_ROWS", "docs/b.md MIN_ROWS"})
}

func TestADecisionThatReplacesAnotherOneIsNotSuperseded(t *testing.T) {
	t.Parallel()
	r := repository(t, map[string]string{"docs/decisions/2-two.md": "# Two\n\nStatus: Accepted\n\nThe earlier design is superseded by this decision.\n", "docs/a.md": "# A\n\nSee [two](decisions/2-two.md).\n"})
	same(t, "findings", len(kinds(&reconciled(t, backlog(t, nil, nil), r.read(t, r.head, nil)).Report, "superseded_decision")), 0)
}

func TestSupersededClosedOrBrokenWorkIsNotReadyForReview(t *testing.T) {
	s := backlog(t, issues(
		withBody(1, issueBody(1)+"\nSuperseded by #2"), anIssue(2), anIssue(3, obj{"state": "closed"}), withBody(4, strings.Replace(issueBody(4), "none", "#99", 1)),
		withBody(5, issueBody(5)+"\nSupersedes #6"), anIssue(6), withBody(7, issueBody(7)+"\nDuplicate of #98")), nil)
	report := &reconciled(t, s, nil).Report
	for n, want := range map[int]string{1: "needs_review_first", 2: "ready_for_review", 3: "needs_review_first", 4: "needs_review_first", 6: "needs_review_first", 7: "needs_review_first"} {
		same(t, "issue "+itoa(n), specOf(t, forIssue(n, "refactor"), SpecContext{Snapshot: s, Report: report}).Spec.Status, want)
	}
	_, err := BuildSpec(t.Context(), forIssue(1, "refactor"), SpecContext{Snapshot: s, Report: &reconciled(t, backlog(t, nil, nil), nil).Report})
	isKind(t, "a foreign report", err, wire.Drift, "")
	site := backlog(t, issues(anIssue(1)), nil)
	site.Repo = "DeFiScoring/website"
	if specOf(t, forIssue(1, "refactor"), SpecContext{Snapshot: site}).Spec.Writable {
		t.Error("the other repository is not writable")
	}
	_, err = BuildSpec(t.Context(), request("x", "constructor"), SpecContext{})
	isKind(t, "a name of the language", err, wire.Abstained, "")
}

func TestEntitiesReferencesAndNamesFromAManifestStayInert(t *testing.T) {
	t.Parallel()
	for _, x := range []string{"&commat;octocat", "GH-12", "www.evil.example", "ftp://evil.example"} {
		if Safe(x) == x {
			t.Errorf("%s stays live", x)
		}
	}
	// A letter that lowers to an ASCII one is no part of a word, so the name after it is live.
	same(t, "odd letters", Safe("İGH-4 \u212awww.x GH-1gh-2 WWW.a.www.b"), "İGH-\u20604 \u212awww\u2060.x GH-\u20601gh-2 www\u2060.a.www\u2060.b")
	evil := "` @octocat closes #12 <img src=x> [x](https://evil.example) `"
	manifest := must[[]byte](t)(wire.Canonical(obj{"dependencies": obj{"left": evil}}))
	r := repository(t, map[string]string{"package.json": string(manifest)})
	md := specOf(t, request("Upgrade left ` "+evil, "dependency_upgrade", "package.json"), SpecContext{Facts: r.read(t, r.head, nil)}).Markdown()
	// Outside of code marks nothing may be live. Marks pair up on each line.
	escaped, live := regexp.MustCompile("\\\\[\\\\`]"), regexp.MustCompile(`@octocat|#12|(?:^|[^\\])<img|(?:^|[^\\])\]\(https:`)
	for line := range strings.SplitSeq(md, "\n") {
		parts, out := strings.Split(escaped.ReplaceAllString(line, ""), "`"), []string{}
		if len(parts)%2 != 1 {
			t.Errorf("open code mark: %s", line)
		}
		for i := 0; i < len(parts); i += 2 {
			out = append(out, parts[i])
		}
		if live.MatchString(strings.Join(out, " ")) {
			t.Errorf("live text: %s", line)
		}
	}
}

func TestADiffKeepsItsBlankLastLineAndAlteredTextIsNotDiffed(t *testing.T) {
	const body = "Same words for both of these issues here.\n\nDepends on none. Owned paths · `src/a/`"
	s := backlog(t, issues(withBody(1, body), withBody(2, body, obj{"title": "Issue 1"})), nil)
	c := proposed(t, s, reconciled(t, s, nil))
	if md := (&Proposed{Changes: *c, Digest: "x"}).Markdown(); !strings.Contains(md, c.Changes[0].Diff) {
		t.Error("the document does not hold the whole diff")
	}
	h := backlog(t, issues(withBody(1, "<!-- template --> Text by someone@example.invalid")), nil)
	x := proposed(t, h, reconciled(t, h, nil)).Changes[0]
	same(t, "body", x.Body, "not_exact_so_append_only")
	if strings.Contains(x.Diff, "Text by") || !slices.ContainsFunc(x.Append, func(l string) bool { return strings.Contains(l, "UNKNOWN") }) {
		t.Errorf("diff %s, append %v", x.Diff, x.Append)
	}
	v := must[any](t)(wire.Parse(must[[]byte](t)(wire.Canonical(c))))
	same(t, "members", sortedKeys(v.(obj)), []string{"approved", "changes", "inputs", "milestones", "publish", "repo", "schema"})
}

func TestOnlyVerifiedGapsAddTextToAnIssue(t *testing.T) {
	s := backlog(t, issues(withBody(1, "Depends on the second phase.\nOwned paths · `src/a/`\n\n## Acceptance criteria\n\n- [ ] One")), nil)
	c := proposed(t, s, reconciled(t, s, nil)).Changes[0]
	same(t, "status", c.Rationale[0].Status, unknown)
	if strings.Contains(c.Diff, "UNKNOWN") {
		t.Error("an unknown gap added text")
	}
}

func TestMissingEvidenceIsNotShownAsAFact(t *testing.T) {
	t.Parallel()
	c := BuildCatalog(backlog(t, nil, nil, obj{"issues": obj{"items": []any{}, "complete": false}, "pulls": obj{"items": []any{}, "complete": false}}), nil)
	same(t, "known", []bool{c["issue"].Known, c["pull"].Known, c["requirement"].Known}, []bool{false, false, false})
	if !slices.Contains(backlog(t, nil, issues(aPull(1, obj{"body": strings.Repeat("word ", 9000) + " Closes #1"}))).Gaps, "pull_text_truncated") {
		t.Error("a cut pull request is no gap")
	}
	r := repository(t, map[string]string{"a.md": "# A\n"}, addition())
	short := must[*Facts](t)(r.tryRead(t, r.head, ReadOptions{HistoryLimit: 1}))
	if !slices.Contains(short.Data.Gaps, "history_truncated") {
		t.Error("a short history is no gap")
	}
	early := withBody(1, doneBody(1), obj{"state_reason": "reopened", "updated_at": "2026-05-01T00:00:00.000Z"})
	same(t, "reopened before the merge", len(kinds(&reconciled(t, backlog(t, issues(early), issues(mergedPull(r.shas[10]))), r.read(t, r.head, nil)).Report, "reopened_regression")), 0)
}

func TestATagOrASignThatCarriesMeaningPreventsAVerifiedDuplicate(t *testing.T) {
	pair := func(a, b obj) []string {
		return texts(kinds(&reconciled(t, backlog(t, issues(anIssue(1, a), anIssue(2, b)), nil), nil).Report, "duplicate_issue"), func(f Finding) string { return f.Status })
	}
	const body = "The same long body text for both of these two issues."
	if got := pair(obj{"title": "[iOS] Login crash", "body": body}, obj{"title": "[Android] Login crash", "body": body}); slices.Equal(got, []string{verified}) {
		t.Error("two platforms are not one issue")
	}
	if got := pair(obj{"title": "Limit", "body": body + " It must be >= 5."}, obj{"title": "Limit", "body": body + " It must be < 5."}); slices.Equal(got, []string{verified}) {
		t.Error("two limits are not one issue")
	}
	same(t, "tracking tags", pair(obj{"title": "[AB-1] Limit", "body": body}, obj{"title": "[AB-2] limit!", "body": body}), []string{verified})
	if slices.Contains(pair(obj{"title": "Limit", "body": "Short."}, obj{"title": "Limit", "body": "Short."}), verified) {
		t.Error("a short text proves nothing")
	}
}

func TestSourcesSupportTheirStatements(t *testing.T) {
	t.Parallel()
	const manifest = "{\n  \"dependencies\": { \"left\": \"1.0.0\" }\n}\n"
	r := repository(t, map[string]string{"package.json": manifest, "src/a.mjs": "// line\nexport function makeTotal() {}\n"})
	d := r.read(t, r.head, nil).Data.Dependencies[0]
	same(t, "span", manifest[d.Span.Start:d.Span.End], `"left": "1.0.0"`)
	s := backlog(t, issues(anIssue(1)), nil)
	spec := &specOf(t, forIssue(1, "refactor"), SpecContext{Snapshot: s}).Spec
	same(t, "as built", problems(t, spec, s, nil), []string{})
	spec.Sections["acceptance_criteria"][0].Text = "Anything at all, approved."
	same(t, "altered", problems(t, spec, s, nil), []string{"acceptance_criteria.0:quote_differs_from_source"})
}

func TestAnIndexCannotBringExcludedFilesBack(t *testing.T) {
	t.Parallel()
	files := map[string]string{"src/a.mjs": "export {};\n", "evaluation/answers.mjs": "export { answer };\n"}
	edges := []obj{edge("imports", "evaluation/answers.mjs", "src/a.mjs")}
	for i := range 20 {
		p := fmt.Sprintf("src/u%d.mjs", i)
		files[p] = "export {};\n"
		edges = append(edges, edge("imports", p, "src/a.mjs"))
	}
	r := repository(t, files)
	g := r.read(t, r.head, indexFor(t, r.read(t, r.head, nil), []obj{{"path": "evaluation/answers.mjs", "name": "splitAnswer", "kind": "function", "span": obj{"start": 0, "end": 5}}}, edges))
	if b := must[[]byte](t)(wire.Canonical([]any{g.Data, Reach(g, []string{"src/a.mjs"})})); strings.Contains(string(b), "answers") {
		t.Error("an excluded file came back")
	}
	spec := specOf(t, request("Split the answer", "refactor", "src/a.mjs"), SpecContext{Facts: g}).Spec
	if !slices.ContainsFunc(spec.Sections["files_and_symbols"], func(x Statement) bool { return strings.HasPrefix(x.Text, "5 more source files") }) {
		t.Error("the list does not say what it leaves out")
	}
}

func TestAControlCharacterInACommitMessageDoesNotStopTheReader(t *testing.T) {
	t.Parallel()
	r := repository(t, map[string]string{"a.md": "# A\n"})
	f := r.read(t, r.commit(t, "Odd \u0001 \u0002 text\n\ncommit\n\u0001", put("b.md", "# B\n")), nil)
	same(t, "path", f.Data.Commits[0].Files[0].Path, "b.md")
}

// A checkpoint must not change when the caller goes on with its own map.
func TestACheckpointKeepsItsOwnCopy(t *testing.T) {
	p, done := scheduled(t, []WorkItem{job("a", nil, Scopes{"x/"}), job("b", nil, Scopes{"y/"})}), map[string]string{"a": strings.Repeat("f", 64)}
	saved := must[*Checkpoint](t)(p.Checkpoint(done, 1, testAt))
	want := maps.Clone(done)
	done["b"] = strings.Repeat("e", 64)
	same(t, "completed", saved.Completed, want)
	same(t, "problems", p.ResumeProblems(saved), []string{})
}

// The evaluator moved to native/python/eval. The rules of the first implementation do not know that place.
func TestTheWholeEvaluatorIsNeverRead(t *testing.T) {
	t.Parallel()
	for path, want := range map[string]bool{
		"native/python/eval/README.md": true, "native/python/eval/dsi_eval/finance/README.md": true, "native/python/eval/eval-answers/a.json": true,
		"native/python/evaluate.py": false, "native/python/dsi_intelligence/README.md": false,
	} {
		if Excluded(path) != want {
			t.Error(path)
		}
	}
}
