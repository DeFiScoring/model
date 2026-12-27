package githubsnapshot

import (
	"context"
	"encoding/base64"
	"fmt"
	"net/url"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"testing"
	"time"
)

// These are the cases of evidence.test.mjs, in the same order.

var tokenA = "ghp_" + strings.Repeat("a", 36)

func mine(over ...obj) obj {
	return mkPull(5, append([]obj{{"head": mkHead(shaHead, fakeRepo), "files": []any{"src/parser/a.mjs"}}}, over...)...)
}

// ownWorld has the plan's own pull request with one passed run.
func ownWorld(change ...func(*fakeWorld)) *fakeWorld {
	r := mkRun(1, obj{"head_sha": shaHead, "event": "pull_request"})
	return mkWorld(pulls(mine()), ci(r, mkJob(1, r, "Check", "success", 1))).but(change...)
}

func moreRuns(run obj, jobs ...obj) func(*fakeWorld) {
	return func(w *fakeWorld) {
		w.runs = append(slices.Clone(w.runs), run)
		w.jobs = map[int][]obj{1: w.jobs[1], run["id"].(int): jobs}
	}
}

func evidencePlan(p *Plan) { p.At, p.Scope.Exclude = "2026-01-02T00:30:00.000Z", nil }

func evidencePacket(t testing.TB, w *fakeWorld, change ...func(*Query)) Packet {
	t.Helper()
	return packetFor(t, snapOf(t, w, change...), evidencePlan)
}

func invalid(t testing.TB, p Packet, s Snapshot) []string {
	t.Helper()
	why, err := Invalidations(p, s, planAt("2026-01-02T00:30:00.000Z").Around)
	if err != nil {
		t.Fatal(err)
	}
	return why
}

func starting(list []string, prefix string) []string {
	out := []string{}
	for _, x := range list {
		if strings.HasPrefix(x, prefix) {
			out = append(out, x)
		}
	}
	return out
}

func TestANewerAttemptThatStartedDuringTheReadMakesTheCheckUnknown(t *testing.T) {
	t.Parallel()
	r := mkRun(1)
	c := snapOf(t, mkWorld(ci(r, mkJob(1, r, "Check", "success", 1), mkJob(2, r, "Check", "", 2)))).CI
	isSame(t, "ci", []any{c.Result, c.Checks[0].State, c.Checks[0].Reason, c.Gaps}, []any{"incomplete", "unknown", "newer_attempt_started", []string{"newer_attempt_started"}})
}

func TestTwoEarlierJobsWithOneNameDoNotCarryAPassIntoARerun(t *testing.T) {
	t.Parallel()
	r := mkRun(1, obj{"run_attempt": 2})
	first, twin, last := mkJob(1, r, "Check", "success", 1), mkJob(2, r, "Check", "failure", 1), mkJob(3, r, "Lint", "success", 2)
	isSame(t, "one", snapOf(t, mkWorld(ci(r, first, last))).CI.Checks[0].State, "passed")
	two := snapOf(t, mkWorld(ci(r, first, twin, last))).CI.Checks[0]
	isSame(t, "two", []string{two.State, two.Reason}, []string{"unknown", "ambiguous_name"})
}

func TestACutJobListNeverPasses(t *testing.T) {
	t.Parallel()
	r := mkRun(1)
	c := snapOf(t, mkWorld(ci(r, mkJob(1, r, "Check", "success", 1), mkJob(2, r, "a", "success", 1), mkJob(3, r, "b", "success", 1)), on(`jobs.*page=2`, Response{Status: 502}))).CI
	if c.Result != "incomplete" || !slices.Contains(c.Gaps, "jobs_incomplete") {
		t.Error(c.Result, c.Gaps)
	}
}

func TestTheVerdictNamesTheRefTheCommitAndTheCalledWorkflowsOfEachRun(t *testing.T) {
	t.Parallel()
	r := mkRun(1, obj{"path": ciFile + "@refs/heads/main", "referenced_workflows": []obj{{"path": "example/ci/.github/workflows/z.yml@v1", "sha": shaOther}, {"path": "example/ci/.github/workflows/a.yml@main", "sha": "main"}}})
	c := snapOf(t, mkWorld(ci(r, mkJob(1, r, "Check", "success", 1)))).CI
	isSame(t, "result", c.Result, "passed")
	isSame(t, "workflows", c.Workflows, []obj{{"run_id": 1, "workflow": ciFile, "ref": "refs/heads/main", "commit": shaBase, "called": []obj{{"path": "example/ci/.github/workflows/a.yml@main", "sha": nil}, {"path": "example/ci/.github/workflows/z.yml@v1", "sha": shaOther}}}})
}

func isPath(t testing.TB, given, path string, altered bool) {
	t.Helper()
	if p, a := CleanPath(given); p != path || a != altered {
		t.Errorf("%q: %q %v", given, p, a)
	}
}

func TestJobNamesTitlesAndPathsLoseSecretsAndHiddenCharacters(t *testing.T) {
	t.Parallel()
	r := mkRun(1)
	text := toJSON(snapOf(t, mkWorld(func(w *fakeWorld) { w.issue = with(w.issue, obj{"title": "Repair " + tokenA + "\u202e"}) },
		pulls(mkPull(1, obj{"title": "x " + tokenA, "files": []any{"docs/" + tokenA + ".md"}})), ci(r, mkJob(1, r, "Check", "success", 1), mkJob(2, r, "other "+tokenA+"\u200b", "success", 1)))))
	for _, bad := range []string{tokenA, "\u202e", "\u200b"} {
		if strings.Contains(text, bad) {
			t.Errorf("%q is in the snapshot", bad)
		}
	}
	isPath(t, "src/a.mjs", "src/a.mjs", false)
	isPath(t, "src/"+tokenA+"/a\u200b.mjs", "src/[token]/a.mjs", true)
}

func TestAPathThatCannotBeComparedMakesTheListOfFilesIncomplete(t *testing.T) {
	t.Parallel()
	incomplete := []string{"changed_paths_incomplete"}
	for _, f := range []string{"", "/etc/x", "src/../x", `a\b`, "src/a\x00", "src/a\u200b.mjs"} {
		isSame(t, strconv.Quote(f), evidencePacket(t, mkWorld(pulls(mkPull(1, obj{"files": []any{f}})))).BlockedBy, incomplete)
	}
	short := evidencePacket(t, mkWorld(pulls(mkPull(1, obj{"files": []any{"a", "b"}})), on(`/pulls/1$`, Response{Body: toJSON(with(mkPull(1), obj{"changed_files": 3}))})))
	isSame(t, "GitHub says that there are more files", short.BlockedBy, incomplete)
	// A name that is there but is no text was dropped without a word before.
	for _, f := range []obj{{"filename": nil}, {"filename": 5}, {"filename": "a", "previous_filename": nil}} {
		isSame(t, toJSON(f), evidencePacket(t, mkWorld(pulls(mkPull(1, obj{"files": []any{f}})))).BlockedBy, incomplete)
	}
	isSame(t, "no name", evidencePacket(t, mkWorld(pulls(mkPull(1, obj{"files": []any{obj{"sha": "x"}}})))).BlockedBy, incomplete)
}

func TestGitHubsOtherWaysToNameAnIssueAreLinksAndSimilarTextIsNot(t *testing.T) {
	t.Parallel()
	for text, want := range map[string]IssueLinks{
		"Fixes GH-42": {Closes: []int64{42}}, "Closes issue #42": {Closes: []int64{42}}, "Fixes [#42](https://github.com/example/app/issues/42)": {Closes: []int64{42}}, "Fixes issues #1 & #2, GH-3": {Closes: []int64{1, 2, 3}},
		"Implements #4. Addresses #5": {Refs: []int64{4, 5}}, "Fixes other/app#4": {}, "prefixes #4": {}, "Fixes XGH-4": {}, "See #4": {}, "Fixes [the bug](https://example.org/#4)": {},
	} {
		isSame(t, text, Links(fakeRepo, text), want)
	}
}

func TestALongBodyIsReadToItsEndAndALongerOneIsCutAndSaysSo(t *testing.T) {
	t.Parallel()
	late := strings.Repeat("x ", 30000) + "\nFixes #7"
	isSame(t, "late", kinds(evidencePacket(t, mkWorld(pulls(mkPull(1, obj{"body": late}))))), []string{"pull_request_for_same_issue"})
	cut := evidencePacket(t, mkWorld(pulls(mkPull(1, obj{"body": strings.Repeat("x ", 33000) + "\nFixes #7"}))))
	isSame(t, "cut", []any{cut.Status, cut.BlockedBy}, []any{"blocked", []string{"pull_request_text_incomplete"}})
	issue := evidencePacket(t, mkWorld(func(w *fakeWorld) { w.issue = with(w.issue, obj{"body": strings.Repeat("x ", 33000)}) }))
	if !slices.Contains(issue.Gaps, "issue_text_truncated") {
		t.Error(issue.Gaps)
	}
}

func TestThePlansOwnHeadThatMovesDuringTheReadBlocksThePlan(t *testing.T) {
	t.Parallel()
	head := func(sha string) obj { return with(mine(), obj{"changed_files": 1, "head": mkHead(sha, fakeRepo)}) }
	p := evidencePacket(t, ownWorld(nth("/pulls/5", head(shaHead), head(shaNext))), forPull(5))
	isSame(t, "moved", p.BlockedBy, []string{"revision_moved_during_snapshot"})
}

func TestAPullRequestThatChangesItsOwnRequiredWorkflowSaysSo(t *testing.T) {
	t.Parallel()
	const gap = "required_workflow_changed_by_this_pull_request"
	if slices.Contains(evidencePacket(t, ownWorld(), forPull(5)).Gaps, gap) || !slices.Contains(evidencePacket(t, ownWorld(pulls(mine(obj{"files": []any{"src/parser/a.mjs", ciFile}}))), forPull(5)).Gaps, gap) {
		t.Error(gap)
	}
}

func TestAMergeQueueResultIsASecondVerdict(t *testing.T) {
	t.Parallel()
	q := func(conclusion string, over ...obj) *fakeWorld {
		r := mkRun(2, append([]obj{{"event": "merge_group", "head_sha": shaQueue, "head_branch": "gh-readonly-queue/main/pr-5-" + shaBase, "conclusion": conclusion}}, over...)...)
		return ownWorld(moreRuns(r, mkJob(9, r, "Check", conclusion, 1)))
	}
	look := func(w *fakeWorld) Packet { return evidencePacket(t, w, forPull(5), forQueue(shaQueue)) }
	good := look(q("success"))
	isSame(t, "good", []any{good.CI.Result, good.QueueCI.Result, good.QueueCI.SHA, good.QueueCI.Event, starting(good.Gaps, "queue_")}, []any{"passed", "passed", shaQueue, "merge_group", []string{}})
	other := look(q("success", obj{"head_branch": "gh-readonly-queue/main/pr-6-" + shaBase}))
	if other.QueueCI.Result != "incomplete" || !slices.Contains(other.Gaps, "queue_commit_not_bound_to_pull_request") {
		t.Error(other.Gaps)
	}
	failed := look(q("failure"))
	if failed.CI.Result != "passed" || failed.QueueCI.Result != "failed" || !slices.Contains(failed.Gaps, "queue_ci_failed") {
		t.Error(failed.Gaps)
	}
	isSame(t, "push", look(q("success", obj{"event": "push"})).QueueCI.Result, "incomplete")
	isSame(t, "later failure", invalid(t, good, snapOf(t, q("failure"), forPull(5), forQueue(shaQueue))), []string{"queue_ci_changed"})
	// The queue tested an older head, or squashed: its branch still names the pull request.
	from := func(parents ...string) Packet {
		return look(q("success").but(func(w *fakeWorld) { w.parents = parents }))
	}
	moved := from(shaNext, shaHead)
	if moved.QueueCI.Result != "incomplete" || !slices.Contains(moved.Gaps, "queue_commit_has_another_base") {
		t.Error(moved.Gaps)
	}
	for _, parents := range [][]string{{shaBase, shaOther}, {shaBase}, {}} {
		late := from(parents...)
		gaps := slices.DeleteFunc(starting(late.Gaps, "queue_"), func(g string) bool { return strings.HasSuffix(g, "another_base") })
		isSame(t, "older head", []any{late.QueueCI.Result, gaps}, []any{"incomplete", []string{"queue_ci_not_proven", "queue_commit_not_bound_to_head"}})
	}
	again := snapOf(t, q("success", obj{"head_sha": shaNext}), forPull(5), forQueue(shaNext))
	isSame(t, "another commit", invalid(t, good, again), []string{"queue_commit_changed"})
	isSame(t, "no queue", invalid(t, good, snapOf(t, q("success"), forPull(5))), []string{"queue_commit_changed"})
	snapFails(t, mkWorld(), "queue_needs_a_pull_request", forQueue(shaQueue))
	snapFails(t, ownWorld(), "bad_queue_commit", forPull(5), forQueue("main"))
}

func TestANamedArtifactThatIsMissingChangedOrPerhapsOnAnotherPageIsReported(t *testing.T) {
	t.Parallel()
	at := func(list ...obj) *fakeWorld {
		return mkWorld(func(w *fakeWorld) { w.artifacts = map[int][]obj{1: list} })
	}
	receipt := forNames("receipt")
	good := evidencePacket(t, at(mkArtifact(1, "receipt")), receipt)
	isSame(t, "good", []any{len(good.Artifacts), good.ArtifactsMissing, starting(good.Gaps, "artifact")}, []any{1, []string{}, []string{}})
	none := evidencePacket(t, at(mkArtifact(1, "logs")), receipt)
	isSame(t, "none", []any{none.ArtifactsMissing, slices.Contains(none.Gaps, "artifact_missing")}, []any{[]string{"receipt"}, true})
	cut := evidencePacket(t, at(mkArtifact(1, "x"), mkArtifact(2, "y"), mkArtifact(3, "receipt")).but(on(`artifacts.*page=2`, Response{Status: 502})), receipt)
	if !slices.Contains(cut.Gaps, "artifacts_incomplete") {
		t.Error(cut.Gaps)
	}
	changed := snapOf(t, at(mkArtifact(1, "receipt", obj{"digest": "sha256:" + strings.Repeat("b", 64)})), receipt)
	isSame(t, "changed", invalid(t, good, changed), []string{"artifacts_changed"})
}

func TestABlockedPacketStaysInvalid(t *testing.T) {
	t.Parallel()
	w := mkWorld(func(w *fakeWorld) { w.issue = with(w.issue, obj{"state": "closed"}) })
	p := evidencePacket(t, w)
	if p.Status != "blocked" || !slices.Contains(invalid(t, p, snapOf(t, w)), "packet_is_blocked") {
		t.Error(p.Status)
	}
}

func TestARecordingMadeWithConditionalRequestsReplaysAlone(t *testing.T) {
	t.Parallel()
	plain := mkWorld(pulls(mkPull(1), mkPull(2), mkPull(3))).transport(nil)
	tagged := func(ctx context.Context, q Request) (Response, error) {
		if q.Headers["if-none-match"] == `"1"` {
			return Response{304, nil, "", fakeAt}, nil
		}
		r, err := plain(ctx, q)
		h := map[string]string{"etag": `"1"`}
		if l := r.Headers["link"]; l != "" {
			h["link"] = l
		}
		r.Headers = h
		return r, err
	}
	record := func(cache *Cache) (Recording, Snapshot) {
		var log Recorder
		s, err := collectFrom(log.Record(tagged, cache), ask(), Options{Cache: cache})
		if err != nil {
			t.Fatal(err)
		}
		b, err := log.Recording().Bytes()
		if err != nil {
			t.Fatal(err)
		}
		r, err := ReadRecording(b)
		if err != nil {
			t.Fatal(err)
		}
		return r, s
	}
	one, _ := record(&Cache{})
	two, live := record(one.Cache())
	same := 0
	for _, e := range two {
		if e.Revalidated {
			same++
		}
		if e.Status != 200 || e.Body == "" {
			t.Error("an answer has no body", e.URL)
		}
	}
	if len(two) != len(one) || same < len(one)-1 {
		t.Error(len(one), len(two), same)
	}
	replayed, err := collectFrom(two.Replay(), ask(), Options{})
	if err != nil {
		t.Fatal(err)
	}
	isSame(t, "replay", replayed, live)
}

func TestTheCommandNamesWhatTheCallerDidNotSayAndRefusesATaskListThatIsNotOne(t *testing.T) {
	t.Parallel()
	c := cli{t, t.TempDir()}
	req, log := c.request(), c.file("log.json", recordingOf(t, mkWorld()))
	run := func(args ...string) (int, []string) {
		code, out, _ := c.run(append([]string{"packet", "--request", req, "--recording", log, "--at", "2026-01-02T00:30:00.000Z"}, args...)...)
		return code, regexp.MustCompile(`\w+_unknown`).FindAllString(out, -1)
	}
	_, both := run()
	isSame(t, "both", slices.Compact(slices.Sorted(slices.Values(both))), []string{"active_tasks_unknown", "ownership_unknown"})
	_, one := run("--tasks", c.file("tasks.json", []any{}))
	isSame(t, "one", slices.Compact(one), []string{"ownership_unknown"})
	for i, bad := range []any{obj{}, []any{obj{"state": "running"}}} {
		if code, _ := run("--tasks", c.file(fmt.Sprintf("bad%d.json", i), bad)); code != 2 {
			t.Error(code)
		}
	}
}

func TestACommentCannotHideASecretBySplittingIt(t *testing.T) {
	bad := regexp.MustCompile(`hunter22|a{36}`)
	for _, s := range []string{"pass<!-- -->word=hunter22", "pass<!<!-- -->-- -->word=hunter22", tokenA[:2] + "<!--x-->" + tokenA[2:]} {
		if got := Sanitize(s, 500).Text; bad.MatchString(got) {
			t.Error(s, got)
		}
	}
	isSame(t, "note", Sanitize("before <!-- note --> after", 500).Text, "before  after")
	isSame(t, "joined", Sanitize("a <!<!-- -->-- b", 500).Truncated, true)
	start := time.Now()
	Sanitize(strings.Repeat("<!", 20000)+"-- x -->", 65536)
	if d := time.Since(start); d > 2*time.Second*slow {
		t.Error(d)
	}
}

func TestAListThatShiftsWhileItsPagesLoadIsIncomplete(t *testing.T) {
	t.Parallel()
	address := fakeAPI + "/pulls?per_page=2"
	read := func(closes bool) rows[pullRow] {
		all, first := []obj{{"number": 1}, {"number": 2}, {"number": 3}, {"number": 4}, {"number": 5}}, 0
		c, err := NewClient(fakeRepo, func(_ context.Context, q Request) (Response, error) {
			u, _ := url.Parse(q.URL)
			page := 1
			if p := u.Query().Get("page"); p != "" {
				page, _ = strconv.Atoi(p)
			}
			if page == 1 {
				first++
			}
			now := all
			if closes && (page > 1 || first > 1) {
				now = all[1:]
			}
			h := map[string]string{}
			if page*2 < len(now) {
				h["link"] = fmt.Sprintf(`<%s&page=%d>; rel="next"`, address, page+1)
			}
			return Response{200, h, toJSON(now[(page-1)*2 : min(page*2, len(now))]), fakeAt}, nil
		}, Options{})
		if err != nil {
			t.Fatal(err)
		}
		l, err := list[pullRow](root(), c, "/pulls?per_page=2", "")
		if err != nil {
			t.Fatal(err)
		}
		return l
	}
	if steady := read(false); !steady.complete || len(steady.items) != 5 {
		t.Error(steady)
	}
	if shifted := read(true); shifted.complete || shifted.reason != "list_changed_between_pages" {
		t.Error(shifted)
	}
}

func TestARunWithoutAWorkflowPathNeverMatchesAndDoesNotCrash(t *testing.T) {
	t.Parallel()
	w := ownWorld(func(w *fakeWorld) { w.runs = []obj{with(w.runs[0], obj{"path": nil})} })
	if snapOf(t, w, forPull(5)).CI.Result == "passed" {
		t.Error("it passed")
	}
}

const mixedKey = "A1b2C3d4E5f6G7h8"

func isKept(t testing.TB, texts ...string) {
	t.Helper()
	for _, k := range texts {
		isSame(t, k, Sanitize(k, 500).Text, k)
	}
}

func isCut(t testing.TB, want bool, texts ...string) {
	t.Helper()
	for _, k := range texts {
		if Sanitize(k, 500).Truncated != want {
			t.Errorf("%q: truncated is not %v", k, want)
		}
	}
}

func isHidden(t testing.TB, part string, texts ...string) {
	t.Helper()
	for _, k := range texts {
		if got := Sanitize("use "+k+" now", 500).Text; strings.Contains(got, part) {
			t.Errorf("%q -> %q", k, got)
		}
	}
}

func TestMoreKindsOfSecretsAndCharactersThatSplitThemAreRemoved(t *testing.T) {
	x := mixedKey
	for _, k := range []string{"glpat-" + x + "zz", "npm_" + x + x + x, "sk_live_" + x, "xapp-1-" + x, "ya29." + x + x, "Bearer " + x + x, "https://hooks.slack.com/services/T0/B0/" + x} {
		for _, split := range []string{"", "\u034f", "\u3164", "\ufe0f", "\u200b"} {
			isHidden(t, x[:12], k[:len(k)-4]+split+k[len(k)-4:])
		}
	}
	isKept(t, "the bearer of this letter is here")
	isCut(t, true, "Use `<!--` here. Fixes #7", "Use `<!--` and `-->`. Fixes #7", "a <!-- b\nFixes #7")
	isCut(t, false, "a <!-- b --> c", "`code` <!-- b -->\n`x`", "plain")
	inTime(t, 5*time.Second, []string{"`", "`<!--", "bearer ", "npm_", "glpat-", "sk-", "xapp-", "pypi-", "SG.", "\u200d", "\u200c", "<!--", "<a", "<a <!--", "`\n<!--", "\n ", "sk-a-1-", "pypi-a_", "](", "](a ", "](a \"", "](a (", "](a \\\"", "]:\n", "<a=\"", "<a =", "12345678:", "Basic ", "Mabc.", "password is "}, func(part string) {
		Sanitize(strings.Repeat(part, 20000), 65536)
	})
}

func TestAPacketIsCheckedAgainstTheSamePullRequestAndAnUnusualFileNameOfARivalBlocksThePlan(t *testing.T) {
	t.Parallel()
	w := ownWorld()
	good := evidencePacket(t, w, forPull(5))
	if !slices.Contains(invalid(t, good, snapOf(t, w)), "another_pull_request") {
		t.Error("another pull request")
	}
	isSame(t, "same", invalid(t, good, snapOf(t, w, forPull(5))), []string{})
	rival := evidencePacket(t, mkWorld(pulls(mkPull(9, obj{"files": []any{`src/parser\x.mjs`}}))))
	if !slices.Contains(rival.Gaps, "changed_paths_incomplete") || rival.Status == "ready" {
		t.Error(rival.Gaps)
	}
	heart := evidencePacket(t, mkWorld(pulls(mkPull(9, obj{"files": []any{"docs/\u2764\ufe0f.md"}}))))
	isSame(t, "heart", []any{heart.Conflicts, slices.Contains(heart.Gaps, "changed_paths_incomplete")}, []any{[]any{}, false})
}

func TestASecondListOfSecretsIsRemovedOrdinaryWordsStayAndACommentSignInAnyCodeFormIsNoSilentCut(t *testing.T) {
	t.Parallel()
	x := mixedKey
	isHidden(t, x, "SG."+x+"."+x, "hf_"+x+x, "pypi-"+x+x, "dop_v1_"+x+x, "whsec_"+x+x, "shpat_"+x+x, "GOCSPX-"+x, "glrt-"+x, "aws_secret_access_key = "+x+x, "AccountKey="+x+x+"==", "passphrase: "+x, "pwd="+x, "-----BEGIN PGP "+"PRIVATE KEY BLOCK-----\n"+x+"\n")
	isKept(t, "The bearer responsibilities are listed", "See https://hooks.slack.com/docs now")
	isCut(t, true, "```\n<!--\n```\nFixes #7\n<!-- b -->", "    <!--\nFixes #7 <!-- b -->", "``<!--`` Fixes #7 <!-- b -->", `\<!-- Fixes #7 <!-- b -->`)
}

func TestACommentSignInALinkOrAnAttributeIsShownTextAndWordsAroundALinkAreNot(t *testing.T) {
	t.Parallel()
	// GitHub shows "Fixes #7" in each of these, because the sign belongs to the link or the tag.
	isCut(t, true, `[a](https://x.example "<!--") Fixes #7 -->`, "[a](<x y> 'b <!--') Fixes #7 -->", "[a](x (<!--)) Fixes #7 -->", "[a]: https://x.example \"<!--\"\nFixes #7 -->", "[a]:\n  /x\n  \"b <!--\"\nFixes #7 -->", "[a](x<!--y) Fixes #7 -->", "[a]: x<!--y\nFixes #7 -->", `[a](x "b \" <!--") Fixes #7 -->`, `<a title="b > <!--">c</a> Fixes #7 -->`)
	isCut(t, false, `[a](x "b") <!-- c --> d`, "[a](x) <!-- c --> d", "[a](x)<!-- c -->", "[a]: x \"b\"\n<!-- c -->", "- [ ]: <!-- fill in -->", `<a title="b">c</a> <!-- d -->`, "[a] (b <!-- c -->)")
}

func TestKeysOfChatServicesBasicCredentialsAndAPasswordInASentenceAreRemoved(t *testing.T) {
	t.Parallel()
	x := mixedKey
	for _, k := range []string{"123456789" + ":" + "AA" + x + x + "x", "M" + x + x[:7] + "." + "Gh1jK2" + "." + x + x, "Basic " + base64.StdEncoding.EncodeToString([]byte("user:"+x)), "the password is " + x, "The API key is: " + x, `passphrase was "` + x + `"`} {
		isHidden(t, k[len(k)-12:len(k)-1], k)
	}
	isKept(t, "Basic authentication is required", "Basic configuration2026 works", "The password is required here", "The token is expired now", "at 12345678:30 it ended", "The secret is never written to a log", "Module.config.something")
}

func TestAQueueBelongsToTheTargetBranchAndAFailureThatNobodyListedIsSaid(t *testing.T) {
	t.Parallel()
	q := func(branch, parent string) Packet {
		r := mkRun(2, obj{"event": "merge_group", "head_sha": shaQueue, "head_branch": "gh-readonly-queue/" + branch + "/pr-5-" + shaBase})
		return evidencePacket(t, ownWorld(pulls(mine(obj{"base": obj{"sha": shaNext, "ref": "release"}})), moreRuns(r, mkJob(9, r, "Check", "success", 1)), func(w *fakeWorld) {
			w.parents, w.branches = []string{parent, shaHead}, map[string]string{"release": shaNext}
		}), forPull(5), forQueue(shaQueue))
	}
	isSame(t, "queue", []string{q("release", shaNext).QueueCI.Result, q("main", shaBase).QueueCI.Result}, []string{"passed", "incomplete"})
	r, z := mkRun(1), mkRun(2, obj{"path": ".github/workflows/security.yml", "conclusion": "failure"})
	two := evidencePacket(t, mkWorld(ci(r, mkJob(1, r, "Check", "success", 1)), moreRuns(z, mkJob(2, z, "Security", "failure", 1))))
	isSame(t, "unlisted", []any{two.CI.Result, slices.Contains(two.Gaps, "check_failed_that_is_not_listed_as_required")}, []any{"passed", true})
}

func TestOrdinaryFileNamesAndSettingsAreNoSecrets(t *testing.T) {
	t.Parallel()
	for _, p := range []string{"docs/pypi-trusted-publishing-setup-guide.md", "fixtures/" + strings.Repeat("a1", 32) + ".json", "docs/sk-learn-contrib-notebook.md"} {
		isPath(t, p, p, false)
	}
	isKept(t, "pwd=/tm"+"p/build", "access_key: string", "passphrase: required")
	isCut(t, true, "````\n```\n<!--\n````\nFixes #7 <!-- b -->")
}

func TestNamesInOtherScriptsEmojiAndOrdinaryWordsStayAndTheSameCharactersElsewhereDoNot(t *testing.T) {
	t.Parallel()
	for _, p := range []string{"docs/pypi-setup-guide-2026-edition.md", "docs/sk-learn-1-5-migration-notes.md", "docs/xapp-listing-v2.md", "test/SG.NetworkInterfaceGroups.json", "docs/glpat-rotation-runbook-draft.md", "docs/xapp-directory-listing.md", "docs/\U0001f468\u200d\U0001f469\u200d\U0001f467.md", "docs/\U0001f3f3\ufe0f\u200d\U0001f308.md", "docs/1\ufe0f\u20e3.md", "docs/\u0645\u06cc\u200c\u062e\u0648\u0627\u0647\u0645.md"} {
		isPath(t, p, p, false)
	}
	for _, p := range []string{"docs/a\u200db.md", "docs/a\u200cb.md", "docs/a\ufe0f.md", "docs/1\ufe0f.md"} {
		if _, altered := CleanPath(p); !altered {
			t.Errorf("%q is kept", p)
		}
	}
	// Some keys have no digit.
	for _, k := range []string{"sk-" + "1234-5678-9012-3456-7890", "glpat-" + strings.Repeat("a1b2", 5), "sk-learn-" + strings.Repeat("9", 16), "xapp-1-a012-345-abcdef", "SG." + strings.Repeat("aB3", 7) + "." + strings.Repeat("xY7", 14), "glpat-" + strings.Repeat("aBcd", 5), "xapp-1-A012-345-abcdef", "sk-" + strings.Repeat("aBcD", 6)} {
		isHidden(t, k, k)
	}
}

func TestACommentSignThatGitHubMayShowMarksTheTextAsCutAndAnOrdinaryTemplateCommentDoesNot(t *testing.T) {
	t.Parallel()
	isCut(t, true, "`a\n<!--` Fixes #7 <!-- b -->", `<a title="<!--">x</a> Fixes #7 <!-- b -->`, "<https://x.example/<!--> Fixes #7 <!-- b -->")
	// An arrow later in the text is enough to end what looks like a comment.
	isCut(t, true, "<img alt=\"<!--\"> Fixes #7\n\nflow a --> b", "`a\n<!--` Fixes #7\n\nflow a --> b", "<https://x.example/<!--> Fixes #7, a --> b")
	isCut(t, false, "A stray ` here\n\n<!-- b -->\n`x`", "a ` b\n<!-- c --> d", "a < b <!-- c --> d", "<b>x</b> <!-- c --> d")
	isSame(t, "template", Sanitize("<!-- Say Fixes #1 -->\nFixes #7\n<!-- end -->", 500), Clean{"Fixes #7", []string{"html_comment"}, false})
}

func TestACheckThatAsksForOtherRequiredChecksDoesNotConfirmThePlan(t *testing.T) {
	t.Parallel()
	r := mkRun(1)
	w := mkWorld(ci(r, mkJob(1, r, "Check", "success", 1), mkJob(2, r, "Lint", "success", 1)))
	good := evidencePacket(t, w)
	isSame(t, "same", invalid(t, good, snapOf(t, w)), []string{})
	other := snapOf(t, w, needs(Required{"Lint", ciFile}))
	isSame(t, "other", []any{other.CI.Result, invalid(t, good, other)}, []any{"passed", []string{"required_checks_changed"}})
}
