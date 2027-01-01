package planning

import (
	"context"
	json "encoding/json/v2"
	"errors"
	"fmt"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/planning/synthetic"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// One synthetic request for each workflow. None names a kind, so the rules must find it.
var examples = map[string][2]string{
	"worker_api": {"Add a cursor to the list endpoint", "worker/handlers/list.js"}, "d1_migration": {"Add a column for the source", "migrations/0002_source.sql"}, "financial_calculation": {"Correct rounding in the health formula", "src/health-factor.mjs"},
	"data_provider": {"Add a second provider for one chain", "src/providers/second.mjs"}, "frontend": {"Improve the empty state of the table", "assets/table.css"}, "dependency_upgrade": {"Upgrade left to 2.0.0", "package.json"},
	"refactor": {"Split and rename the helper module", "src/helper.mjs"}, "regression_test": {"Add the missing regression test for empty input", "tests/empty.test.mjs"}, "model_validation": {"Improve validation of the model on a frozen cohort", "src/validation/cohort.mjs"},
	"incident": {"Remediation after the synthetic outage", "docs/incidents/one.md"}, "documentation": {"Correct the outdated readme", "README.md"}, "infrastructure": {"Propose a cron binding", "wrangler.jsonc"},
}

func exampleFacts(t *testing.T) *Facts {
	t.Helper()
	files := map[string]string{}
	for _, e := range examples {
		files[e[1]] = "# " + e[1] + "\n"
	}
	files["package.json"] = "{\"dependencies\":{\"left\":\"1.0.0\"}}\n"
	r := repository(t, files)
	return r.read(t, r.head, nil)
}

func TestEachOfTheTwelveWorkflowsGivesACompleteSpecification(t *testing.T) {
	t.Parallel()
	facts := exampleFacts(t)
	same(t, "kinds", sortedKeys(examples), sortedKeys(Workflows))
	same(t, "number of kinds", len(Workflows), 12)
	for kind, e := range examples {
		a, b := specOf(t, request(e[0], "", e[1]), SpecContext{Facts: facts}), specOf(t, request(e[0], "", e[1]), SpecContext{Facts: facts})
		same(t, kind, []any{a.Spec.Kind, a.Digest, problems(t, &a.Spec, nil, facts), len(a.Spec.Plan.Cycles)}, []any{kind, b.Digest, []string{}, 0})
		md := a.Markdown()
		for _, s := range Sections {
			if !strings.Contains(md, "## "+strings.ToUpper(s[:1])+strings.ReplaceAll(s[1:], "_", " ")+"\n") {
				t.Errorf("%s has no part %s", kind, s)
			}
		}
		steps := must[[]WorkItem](t)(Decompose(kind, nil, nil, nil, ""))
		if !slices.ContainsFunc(steps, func(x WorkItem) bool { return x.Work == "code-review" || x.Work == "data-integrity-analysis" }) {
			t.Errorf("%s has no review", kind)
		}
	}
}

func TestARequestThatFitsSeveralWorkflowsOrNoneIsNotGuessed(t *testing.T) {
	for _, q := range []Request{request("Something", ""), request("Add a test", ""), request("Migration of a table behind an api endpoint", ""), request("x", "invented")} {
		_, err := BuildSpec(t.Context(), q, SpecContext{})
		isKind(t, *q.Title, err, wire.Abstained, "")
	}
	_, err := BuildSpec(t.Context(), request("x", "refactor", "../secret.mjs"), SpecContext{})
	isKind(t, "a path outside", err, wire.Usage, "")
	same(t, "a manifest", Classify([]string{"a/package.json"}, "Upgrade")[0].Kind, "dependency_upgrade")
}

func TestTheValidatorRejectsAnUnsourcedAlteredOrEmptyStatement(t *testing.T) {
	t.Parallel()
	facts := exampleFacts(t)
	b := must[[]byte](t)(wire.Canonical(specOf(t, request("Correct the readme", "", "README.md"), SpecContext{Facts: facts}).Spec))
	edit := func(f func(s map[string][]Statement)) []string {
		var s Spec
		if err := json.Unmarshal(b, &s); err != nil {
			t.Fatal(err)
		}
		f(s.Sections)
		return problems(t, &s, nil, facts)
	}
	same(t, "unchanged", edit(func(map[string][]Statement) {}), []string{})
	same(t, "empty", edit(func(s map[string][]Statement) { s["effort"] = nil }), []string{"effort:empty"})
	same(t, "unsourced", edit(func(s map[string][]Statement) { s["effort"][0].Basis = "cited" }), []string{"effort.0:no_source"})
	same(t, "altered", edit(func(s map[string][]Statement) {
		s["files_and_symbols"][0].Sources[0].Git.Blob = strings.Repeat("0", 40)
	}), []string{"files_and_symbols.0:blob_mismatch"})
	var s Spec
	if err := json.Unmarshal(b, &s); err != nil {
		t.Fatal(err)
	}
	if len(problems(t, &s, nil, nil)) == 0 {
		t.Error("without the repository no citation can be checked")
	}
}

func TestNativeIssueMentionsProposeCitedComponentsWithoutAddingWriteScope(t *testing.T) {
	r := repository(t, map[string]string{"worker.go": "package queue\nfunc OpenGate() {}\n"})
	f := r.read(t, r.head, nil)
	f = r.read(t, r.head, indexFor(t, f, []obj{{"path": "worker.go", "name": "OpenGate", "kind": "function", "span": obj{"start": 14, "end": 32}}}, nil))
	s := backlog(t, issues(withBody(1, "Review `OpenGate` in `worker.go`.\n\n"+issueBody(1))), nil)
	b := specOf(t, forIssue(1, "refactor"), SpecContext{Snapshot: s, Facts: f})
	if !slices.ContainsFunc(b.Spec.Sections["files_and_symbols"], func(v Statement) bool {
		return strings.Contains(v.Text, "`OpenGate`") && strings.Contains(v.Text, "worker.go")
	}) {
		t.Fatal("the issue's native component was not mapped")
	}
	if len(b.Spec.Request.Targets) != 0 {
		t.Fatal("issue text granted write scope")
	}
}

func TestAnAmbiguousNativeSymbolIsNotAWriteTarget(t *testing.T) {
	r := repository(t, map[string]string{"worker.go": "package queue\nfunc (A) Run() {}\nfunc (B) Run() {}\n"})
	symbols := []obj{
		{"path": "worker.go", "name": "A.Run", "kind": "method", "span": obj{"start": 14, "end": 31}},
		{"path": "worker.go", "name": "B.Run", "kind": "method", "span": obj{"start": 32, "end": 49}},
	}
	f := r.read(t, r.head, indexFor(t, r.read(t, r.head, nil), symbols, nil))
	b := specOf(t, request("Change the run method", "refactor", "worker.go#Run"), SpecContext{Facts: f})
	if !slices.ContainsFunc(b.Spec.Sections["files_and_symbols"], func(v Statement) bool {
		return v.Basis == unknown && strings.Contains(v.Text, "multiple indexed definitions")
	}) {
		t.Fatal("the plan chose an arbitrary receiver")
	}
	if slices.ContainsFunc(b.Spec.Plan.Items, func(item PlanItem) bool { return slices.Contains(item.Write, "worker.go") }) {
		t.Fatal("the unresolved receiver became a write scope")
	}
}

func TestAnIndexAddsCallersTestsAndRoutes(t *testing.T) {
	t.Parallel()
	files := map[string]string{}
	for _, p := range []string{"src/a.mjs", "src/b.mjs", "test/a.test.mjs", "worker/index.js"} {
		files[p] = "export {};\n"
	}
	r := repository(t, files)
	f := r.read(t, r.head, nil)
	g := r.read(t, r.head, indexFor(t, f, nil, []obj{
		with(edge("imports", "src/b.mjs", "src/a.mjs"), obj{"confidence": 0.9}), edge("tested-by", "src/a.mjs", "test/a.test.mjs"), edge("imports", "worker/index.js", "src/b.mjs"),
		{"type": "implements-route", "from": obj{"path": "src/b.mjs"}, "to": obj{"route": obj{"method": "GET", "path": "/v1/a"}}},
	}))
	if Reach(f, []string{"src/a.mjs"}) != nil {
		t.Error("without an index the reach is unknown")
	}
	same(t, "sources", Reach(g, []string{"src/a.mjs"}).Sources, []Reached{{"src/b.mjs", 0.9}, {"worker/index.js", 0.9}})
	spec := &specOf(t, request("Split a", "refactor", "src/a.mjs"), SpecContext{Facts: g}).Spec
	says := func(section, text string) bool {
		return slices.ContainsFunc(spec.Sections[section], func(x Statement) bool { return x.Basis == "cited" && strings.Contains(x.Text, text) })
	}
	if !says("api_impact", "/v1/a") || !says("tests", "test/a.test.mjs") {
		t.Error("a route or a test is missing")
	}
	same(t, "problems", problems(t, spec, nil, g), []string{})
}

func TestASpecificationForBlockedWorkAsksForAReviewFirst(t *testing.T) {
	s := backlog(t, issues(anIssue(1), withBody(2, strings.Replace(issueBody(2), "none", "#1", 1))), nil)
	c := SpecContext{Snapshot: s, Report: &reconciled(t, s, nil).Report}
	spec := specOf(t, forIssue(2, "refactor"), c).Spec
	same(t, "blocked", []string{spec.Status, spec.Blockers[0].Kind}, []string{"needs_review_first", "blocked_issue"})
	same(t, "free", specOf(t, forIssue(1, "refactor"), c).Spec.Status, "ready_for_review")
}

func TestATaskIsProposedOnlyAndAReadOnlyRepositoryNeverGetsAWriteTask(t *testing.T) {
	o := TaskOptions{
		Repo: testRepo, BaseSHA: strings.Repeat("a", 40), Read: []string{"src/"}, Budget: Budget{MaxSteps: 5, MaxWallMS: 1000, MaxTokens: 100, MaxFiles: 3, MaxChangedLines: 50},
		ProfileFor: func(string, string) (string, error) { return "typescript-cloudflare-engineer", nil }, At: testAt,
	}
	steps := must[[]WorkItem](t)(Decompose("refactor", []string{"src/a.mjs"}, nil, nil, ""))
	step := steps[slices.IndexFunc(steps, func(x WorkItem) bool { return strings.HasSuffix(x.ID, "move") })]
	task := must[*ProposedTask](t)(ProposeTask(step, o)) // this checks the contract too
	same(t, "a write task", []any{task.State, task.Mode, task.Scope.Write, task.Lease}, []any{"proposed", "write", []string{"src/a.mjs"}, nil})
	other := o
	other.Repo = "DeFiScoring/website"
	task = must[*ProposedTask](t)(ProposeTask(step, other))
	same(t, "a read-only repository", []any{task.Mode, task.Scope.Write, task.MissingEvidence}, []any{"read-only", []string{}, []string{"repository_is_read_only"}})
	step.Write = nil
	same(t, "an unknown scope", must[*ProposedTask](t)(ProposeTask(step, o)).MissingEvidence, []string{"write_scope_unknown"})
	o.ProfileFor = func(string, string) (string, error) { return "", wire.Fail(wire.Refused, "no_profile") }
	_, err := ProposeTask(step, o)
	isKind(t, "no profile", err, wire.Refused, "no_profile")
}

func byName(p *Planned) map[string]PlanItem {
	out := map[string]PlanItem{}
	for _, x := range p.Plan.Items {
		out[x.ID] = x
	}
	return out
}

func TestScheduleOrderCriticalPathSlackConflictsAndTheWriterLimit(t *testing.T) {
	p := scheduled(t, []WorkItem{job("a", nil, Scopes{"src/a/"}, 1, 2, 3), job("b", []string{"a"}, Scopes{"src/b/"}, 2, 6, 9), job("c", []string{"a"}, Scopes{"src/c/"}, 1, 1, 1), job("d", []string{"b", "c"}, Scopes{}), job("e", nil, Scopes{"src/a/x.mjs"}, 1, 1, 1)}, ScheduleOptions{MaxWriters: 2})
	by, h := byName(p), p.Plan.Hours
	same(t, "critical path", p.Plan.CriticalPath, []string{"a", "b", "d"})
	same(t, "hours", []float64{h.PathLow, h.PathLikely, h.PathHigh}, []float64{4, 10, 16})
	same(t, "slack", by["c"].SlackLikely, 5)
	same(t, "delay", []string{by["e"].DelayedBy.Reason, *by["e"].DelayedBy.With}, []string{"same_files", "a"})
	conflicts := []any{}
	for _, c := range p.Plan.Conflicts {
		conflicts = append(conflicts, []any{c.A, c.B, c.Paths})
	}
	same(t, "conflicts", conflicts, []any{[]any{"a", "e", []string{"src/a/", "src/a/x.mjs"}}})
	same(t, "a reader has no work tree", by["d"].Worktree, nil)
	for _, g := range p.Plan.Groups {
		for i, x := range g.Items {
			for _, y := range g.Items[i+1:] {
				if clash(by[x].Write, by[y].Write) != nil {
					t.Errorf("%s and %s share a group", x, y)
				}
			}
		}
	}
}

func TestScheduleHoldsCyclesAndOpenOutsideWork(t *testing.T) {
	p := scheduled(t, []WorkItem{job("a", []string{"b"}, Scopes{}), job("b", []string{"a"}, Scopes{}), job("c", []string{"a"}, Scopes{}), job("d", []string{"99"}, Scopes{}), job("e", []string{"98"}, Scopes{"x/"}), job("f", nil, nil)}, ScheduleOptions{External: map[string]string{"99": "open", "98": "closed"}})
	by := byName(p)
	same(t, "readiness", readiness(p)[:5], []string{"a in_a_cycle", "b in_a_cycle", "c behind_held_work", "d waits_for_other_work", "e ready"})
	same(t, "unknown scope", []string{clash(by["e"].Write, by["f"].Write).Reason, by["f"].Worktree.Rule}, []string{"write_scope_unknown", "no_lease_until_scope_is_known"})
	_, err := Schedule([]WorkItem{job("a", nil, Scopes{}), job("a", nil, Scopes{})}, ScheduleOptions{})
	isKind(t, "one name twice", err, wire.Usage, "")
	_, err = Schedule([]WorkItem{job("a", nil, Scopes{}, 3, 2, 1)}, ScheduleOptions{})
	isKind(t, "falling hours", err, wire.Usage, "")
}

func TestHighRiskWorkNeedsVerificationSecurityAndAPerson(t *testing.T) {
	p := scheduled(t, []WorkItem{{ID: "a", Title: "a", Write: Scopes{"x/"}, Risk: "high"}})
	got := []string{}
	for _, r := range p.Plan.Items[0].Reviews {
		got = append(got, r.Kind)
	}
	same(t, "reviews", got, []string{"verification", "security", "human"})
	same(t, "without estimate", p.Plan.Hours.WithoutEstimate, 1)
}

func TestACheckpointResumesTheSamePlanOnly(t *testing.T) {
	items, ok := []WorkItem{job("a", nil, Scopes{"x/"}), job("b", []string{"a"}, Scopes{"y/"})}, strings.Repeat("f", 64)
	at := func(rev string) *Planned {
		return scheduled(t, items, ScheduleOptions{Context: map[string]string{"revision": rev}})
	}
	p := at("1")
	saved := must[*Checkpoint](t)(p.Checkpoint(map[string]string{"a": ok}, 1, testAt))
	same(t, "same plan", p.ResumeProblems(saved), []string{})
	same(t, "another plan", at("2").ResumeProblems(saved), []string{"plan_changed", "revision_changed"})
	more := *saved
	more.Completed = map[string]string{"a": ok, "b": ok}
	same(t, "more work", p.ResumeProblems(&more), []string{"checkpoint_altered"})
	_, err := p.Checkpoint(map[string]string{"b": ok}, 1, testAt)
	isKind(t, "work before its dependency", err, wire.Drift, "")
	_, err = p.Checkpoint(map[string]string{"a": "done"}, 1, testAt)
	isKind(t, "no receipt", err, wire.Usage, "")
}

func TestProposedChangesNeverCloseAssignOrPublish(t *testing.T) {
	const body = "Same text for both of these issues, word for word."
	s := backlog(t, issues(withBody(1, body), withBody(2, body, obj{"title": "Issue 1"})), nil)
	c := proposed(t, s, reconciled(t, s, nil))
	same(t, "flags", []any{c.Publish, c.Approved, len(c.Changes)}, []any{false, false, 2})
	for _, x := range c.Changes {
		if x.State.Before != x.State.After || x.Assigned != "unchanged" || !strings.Contains(x.Diff, "+- [ ] UNKNOWN") || slices.ContainsFunc(x.Rationale, func(r Rationale) bool { return len(r.Evidence) == 0 }) {
			t.Errorf("change of issue %d: %+v", x.Issue, x)
		}
	}
}

func applyDiff(t *testing.T, a []string, diff string) []string {
	hunk, at, out := regexp.MustCompile(`^@@ -(\d+)`), 0, []string{}
	for _, l := range strings.Split(strings.TrimRight(diff, "\n"), "\n")[2:] {
		if m := hunk.FindStringSubmatch(l); m != nil {
			n, _ := strconv.Atoi(m[1])
			out = append(out, a[at:max(at, n-1)]...)
			at = max(at, n-1)
			continue
		}
		if l[0] != '+' {
			same(t, "old line", a[at], l[1:])
			at++
		}
		if l[0] != '-' {
			out = append(out, l[1:])
		}
	}
	return append(out, a[at:]...)
}

func TestTheDiffApplies(t *testing.T) {
	var a []string
	for i := range 30 {
		l := ""
		if i%5 != 0 {
			l = fmt.Sprintf("line %d", i)
		}
		a = append(a, l)
	}
	b := slices.Concat(a[:2], []string{"new"}, a[3:28], []string{"x", "", "y"})
	same(t, "applied", applyDiff(t, a, unified("f", a, b)), b)
	same(t, "no change", unified("f", a, a), "")
}

func TestHostileIssueTextStaysInertInEveryDocument(t *testing.T) {
	const evil = "@octocat closes #1 <img src=x> [x](https://evil.example) ` ```\n```\n# Heading"
	s := backlog(t, issues(anIssue(1, obj{"title": evil, "body": "## Objective\n\n" + evil + "\n\n## Acceptance criteria\n\n- [ ] " + evil}), anIssue(2)), issues(aPull(3, obj{"title": evil, "body": "Refs #1"})))
	r := reconciled(t, s, nil)
	live := regexp.MustCompile(`(?m)@octocat|#1\b|(?:^|[^\\])<img|https://evil|^# Heading`)
	for i, d := range []string{specOf(t, forIssue(1, "refactor"), SpecContext{Snapshot: s, Report: &r.Report}).Markdown(), r.Markdown(), scheduled(t, itemsOf(s)).Markdown()} {
		if m := live.FindString(d); m != "" {
			t.Errorf("document %d has %q", i, m)
		}
	}
	// The diff holds the text as it is, so its fence must be longer than any fence inside.
	c := (&Proposed{Changes: *proposed(t, s, r), Digest: "x"}).Markdown()
	m := regexp.MustCompile("(?m)^(`{3,})diff$").FindStringSubmatch(c)
	if m == nil || len(m[1]) <= 3 {
		t.Fatalf("fence: %v", m)
	}
	for l := range strings.SplitSeq(c, "\n") {
		if l != "" && strings.ContainsRune(" +-", rune(l[0])) && strings.Contains(l, m[1]) {
			t.Errorf("the text can end the fence: %s", l)
		}
	}
}

func TestASpecificationSaysWhoOwnsTheChangeAndWhatCannotBeUndone(t *testing.T) {
	s := backlog(t, issues(anIssue(3)), nil)
	spec := &specOf(t, forIssue(3, "d1_migration", "migrations/1.sql"), SpecContext{Snapshot: s, Report: &reconciled(t, s, nil).Report}).Spec
	same(t, "problems", problems(t, spec, s, nil), []string{})
	same(t, "owner", spec.Sections["ownership"][0].Basis, "cited")
	if !slices.ContainsFunc(spec.Sections["rollout"], func(x Statement) bool { return x.Basis == unknown }) || !strings.Contains(spec.Sections["reversibility"][0].Text, "does not undo a migration") {
		t.Error("the rollout or the way back is not stated")
	}
}

// The first implementation left this part empty, and its command then failed with specification_not_valid.
func TestASpecificationWithoutAFileSaysThatNothingWasCompared(t *testing.T) {
	t.Parallel()
	r := repository(t, map[string]string{"a.mjs": "export {};\n"})
	f := r.read(t, r.head, nil)
	f = r.read(t, r.head, indexFor(t, f, nil, nil))
	spec := &specOf(t, request("Tidy up", "refactor"), SpecContext{Facts: f}).Spec
	same(t, "problems", problems(t, spec, nil, f), []string{})
	same(t, "statement", spec.Sections["evidence_and_limits"][0].Text, noFiles)
}

func placed(n int, title, body string, more ...obj) obj {
	return anIssue(n, append([]obj{{"title": title, "body": body}}, more...)...)
}

func reasons(r *Related) []string {
	out := []string{}
	for _, c := range r.Candidates {
		out = append(out, itoa(c.Number)+" "+c.Reason)
	}
	slices.Sort(out)
	return out
}

func relatedOf(t *testing.T, s *Snapshot, n int, f *Facts, limit int) *Related {
	t.Helper()
	return must[*Related](t)(RelatedIssues(s, n, f, limit))
}

func TestAnotherWordingForOnePlaceRanksBeforeTheSameWordsAboutAnother(t *testing.T) {
	s := backlog(t, issues(
		placed(1, "Ledger client gives up on the first error", "One failed call ends the job. Owned paths · `src/ledger/client.mjs`"), placed(2, "Needs repeated attempts", "Add a growing delay.\n\nOwned paths · `src/ledger/client.mjs`"),
		placed(3, "The ledger client is impatient", "It should wait."), placed(4, "Mailer router gives up on the first error", "One failed call ends the job. Owned paths · `src/mailer/router.mjs`")), nil)
	r := relatedOf(t, s, 1, nil, 0)
	same(t, "reasons", reasons(r), []string{"2 names_the_same_code", "3 title_describes_the_same_code", "4 similar_words"})
	same(t, "last", r.Candidates[2].Number, 4)
	same(t, "status", []any{r.Status, r.Route, r.Gaps}, []any{unknown, "human_review", []string{"connected_code_not_supplied"}})
	same(t, "not shown", relatedOf(t, s, 1, nil, 1).NotShown, 2)
}

func TestCodeThatImportsTheNamedFileIsConnectedOnlyWithAnIndex(t *testing.T) {
	t.Parallel()
	r := repository(t, map[string]string{"src/a.mjs": "export {};\n", "src/b.mjs": "import './a.mjs';\n"})
	plain := r.read(t, r.head, nil)
	s := backlog(t, issues(placed(1, "One", "Owned paths · `src/a.mjs`"), placed(2, "Two", "Owned paths · `src/b.mjs`")), nil)
	same(t, "with an index", reasons(relatedOf(t, s, 1, r.read(t, r.head, indexFor(t, plain, nil, []obj{edge("imports", "src/b.mjs", "src/a.mjs")})), 0)), []string{"2 names_connected_code"})
	same(t, "without one", reasons(relatedOf(t, s, 1, plain, 0)), reasons(relatedOf(t, s, 1, nil, 0)))
}

func TestClosedWorkAndDependenciesAreShownAsSuch(t *testing.T) {
	s := backlog(t, issues(placed(1, "One", "Depends on #2\n\nOwned paths · `src/a.mjs`"), placed(2, "Two", "Owned paths · `src/a.mjs`", obj{"state": "closed", "state_reason": "completed", "closed_at": testDay})), nil)
	c := relatedOf(t, s, 1, nil, 0).Candidates[0]
	same(t, "candidate", []any{c.State, c.Dependency}, []any{"closed", true})
	s.Complete.Issues = false
	if !slices.Contains(relatedOf(t, s, 1, nil, 0).Gaps, "issues_incomplete") {
		t.Error("missing pages are no gap")
	}
}

func TestAWrongIssueNumberOrLimitIsRefused(t *testing.T) {
	s := backlog(t, issues(anIssue(1)), nil)
	_, err := RelatedIssues(s, 9, nil, 0)
	isKind(t, "number", err, wire.Usage, "unknown_issue")
	_, err = NewRelatives(s, nil).To(1, 0)
	isKind(t, "limit", err, wire.Usage, "bad_limit")
}

func TestOnDevelopmentDataTheFirstFiveHoldNearlyEveryRewordedOriginal(t *testing.T) {
	t.Parallel()
	g := must[*synthetic.Backlog](t)(synthetic.Generate(synthetic.Options{Seed: 104, Issues: 600, Pulls: 10, Split: "development"}))
	r := must[map[string]RelatedScore](t)(relatedScores(must[*Snapshot](t)(syntheticSnapshot(g, nil)), &g.Truth))
	if r["reworded"].Duplicates <= 10 || *r["reworded"].First5 < 0.9 || *r["copy"].First5 != 1 {
		t.Errorf("%+v", r)
	}
}

type fakeMemory struct {
	answer MemoryAnswer
	err    error
	asked  *MemoryQuery
}

func (m fakeMemory) Lookup(_ context.Context, q MemoryQuery) (*MemoryAnswer, error) {
	if m.asked != nil {
		*m.asked = q
	}
	return &m.answer, m.err
}

func hit(id string, change ...func(*MemoryEntry)) MemoryEntry {
	x := MemoryEntry{ID: id, Kind: "repair", Status: "current", Trust: "reviewed", Authenticated: true, Scope: []string{"src/a.mjs"}, Counterevidence: []string{"Not for b."}, Cause: "cause.a", DecisionDigest: ptr("d")}
	for _, f := range change {
		f(&x)
	}
	return x
}

var question = MemoryQuery{Repo: testRepo, AsOf: "2026-02-01T00:00:00Z"}

func remembered(t *testing.T, m Memory) *Experience {
	t.Helper()
	return must[*Experience](t)(PriorExperience(t.Context(), m, question, []string{"src/a.mjs"}))
}

func TestOnlyAuthenticatedCurrentExperienceAboutTheSameFilesReachesAPlan(t *testing.T) {
	var asked MemoryQuery
	r := remembered(t, fakeMemory{asked: &asked, answer: MemoryAnswer{RevocationSequence: 3, History: 1, Withheld: 2, Hits: []MemoryEntry{
		hit("exp.a"), hit("exp.b", func(x *MemoryEntry) { x.Authenticated = false }), hit("exp.c", func(x *MemoryEntry) { x.Scope = []string{"src/z.mjs"} }), hit("exp.d", func(x *MemoryEntry) { x.Status = "reverted" }),
	}}})
	same(t, "entries", []any{len(r.Entries), r.Entries[0].ID, r.LeftOut, *r.Ambiguous}, []any{1, "exp.a", LeftOut{2, 1, 1, 2}, false})
	if asked != question {
		t.Errorf("asked %+v", asked)
	}
	two := remembered(t, fakeMemory{answer: MemoryAnswer{Hits: []MemoryEntry{hit("exp.a"), hit("exp.b", func(x *MemoryEntry) { x.Cause = "cause.b" })}}})
	same(t, "two causes", *two.Ambiguous, true)
}

func TestNoMemoryIsUnknown(t *testing.T) {
	r := remembered(t, nil)
	same(t, "nobody looked", []any{r.Known, r.Reason}, []any{false, "memory_not_supplied"})
}

// The store is a stand-in here. It answers what the real one answers without entries and without revocation state.
func TestMissingRevocationStateStopsTheAdapter(t *testing.T) {
	r := remembered(t, fakeMemory{answer: MemoryAnswer{RevocationSequence: 1}})
	same(t, "an empty store", []any{r.Known, r.Entries}, []any{true, []string{}})
	_, err := PriorExperience(t.Context(), fakeMemory{err: wire.Fail(wire.Refused, "revocation_state_missing")}, question, nil)
	isKind(t, "no revocation state", err, wire.Refused, "revocation_state_missing")
	if errors.Is(err, context.Canceled) {
		t.Error("a refusal is no cancellation")
	}
}
