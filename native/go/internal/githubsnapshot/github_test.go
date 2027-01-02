package githubsnapshot

import (
	"bytes"
	"context"
	json "encoding/json/v2"
	"fmt"
	"net/http"
	"os"
	"path/filepath"
	"reflect"
	"slices"
	"strings"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// These are the cases of github.test.mjs, in the same order.

func kinds(p Packet) []string {
	out := []string{}
	for _, c := range p.Conflicts {
		out = append(out, c.Kind)
	}
	return out
}

func pulls(p ...obj) func(*fakeWorld) { return func(w *fakeWorld) { w.pulls = p } }
func ci(run obj, jobs ...obj) func(*fakeWorld) {
	return func(w *fakeWorld) { w.runs, w.jobs = []obj{run}, map[int][]obj{run["id"].(int): jobs} }
}

func TestACleanIssueYieldsAReadyReadOnlyImmutablePacket(t *testing.T) {
	t.Parallel()
	s := snapOf(t, mkWorld())
	plan := planAt(planTime)
	p, digest, err := BuildPacket(s, plan)
	if err != nil {
		t.Fatal(err)
	}
	isSame(t, "state", []any{p.Status, p.Gaps, p.Conflicts, p.CI.Result}, []any{"ready", []string{}, []string{}, "passed"})
	isSame(t, "problems", wire.Problems("task", *p.Task), []string{})
	isSame(t, "mode", p.Task.Mode, "read-only")
	isSame(t, "scope", p.Task.Scope, Scope{[]string{"src/"}, []string{}, []string{"src/parser/vendor/"}})
	// Go has no frozen values. So the packet shares nothing with its input, and the digest shows a change.
	before := wire.MustDigest(s)
	p.Task.Scope.Read[0], p.CI.Checks[0].State, p.Excluded[0], p.Task.Budget.(obj)["max_steps"] = "x", "x", "x", 9
	*p.CI.Checks[0].RunID = 99
	if wire.MustDigest(s) != before || !reflect.DeepEqual(plan, planAt(planTime)) || p.Task.Scope.Exclude[0] == "x" {
		t.Error("a packet shares memory with its input")
	}
	if d, _ := p.Digest(); d == digest {
		t.Error("the digest hides a change")
	}
}

func TestReplayingARecordingGivesAByteIdenticalPacket(t *testing.T) {
	t.Parallel()
	w := mkWorld(pulls(mkPull(1), mkPull(2), mkPull(3)))
	build := func(tr Transport) string {
		s, err := collectFrom(tr, ask(), Options{})
		if err != nil {
			t.Fatal(err)
		}
		b, err := wire.Pretty(packetFor(t, s))
		if err != nil {
			t.Fatal(err)
		}
		return string(b)
	}
	var log Recorder
	live := build(log.Record(w.transport(nil), nil))
	raw, err := log.Recording().Bytes()
	if err != nil {
		t.Fatal(err)
	}
	saved, err := ReadRecording(raw)
	if err != nil {
		t.Fatal(err)
	}
	for range 2 {
		if build(saved.Replay()) != live {
			t.Error("a replay differs")
		}
	}
	if bytes.Contains(raw, []byte("authorization")) {
		t.Error("a header of the request was recorded")
	}
	_, err = collectFrom(saved[1:].Replay(), ask(), Options{})
	fails(t, "a recording without its first answer", err, "not_recorded")
}

func root() context.Context { return context.WithValue(context.Background(), placeKey{}, &place{}) }

func TestTheClientCanOnlyReadAFixedListOfEndpoints(t *testing.T) {
	t.Parallel()
	calls := &callLog{}
	c, err := NewClient(fakeRepo, mkWorld().transport(calls), Options{})
	if err != nil {
		t.Fatal(err)
	}
	for _, p := range []string{"/issues/7/comments", "/actions/runs/1/logs", "/actions/artifacts/1/zip", "/contents/.env", "/../../user", "/issues/7?access_token=x", "/issues/7#x", "/%2e%2e/x"} {
		fails(t, p, c.get(root(), p, new(any)), "endpoint_not_allowed")
	}
	if len(calls.urls) != 0 {
		t.Error("a refused address was asked")
	}
	var methods []string
	for i, x := 0, reflect.TypeOf(c); i < x.NumMethod(); i++ {
		methods = append(methods, x.Method(i).Name)
	}
	isSame(t, "exported methods", methods, []string{"Repo"})
	_, err = NewClient("a/../b", nil, Options{})
	fails(t, "repository", err, "bad_repo")
	// A page link cannot lead to another host or repository.
	for _, link := range []string{"https://evil.example/repos/example/app/pulls", "https://api.github.com/repos/other/app/pulls"} {
		snapFails(t, mkWorld(on(`/pulls\?`, Response{Body: "[]", Headers: map[string]string{"Link": "<" + link + `>; rel="next"`}})), "endpoint_not_allowed")
	}
	var sent []*http.Request
	live := HTTP(HTTPOptions{Token: "synthetic", Now: func() time.Time { return time.UnixMilli(0) }, Trip: tripFunc(func(r *http.Request) (*http.Response, error) {
		sent = append(sent, r)
		return answer(200, "{}", "ETag", "x", "Set-Cookie", "s=1"), nil
	})})
	r, err := live(context.Background(), Request{URL: fakeAPI})
	if err != nil {
		t.Fatal(err)
	}
	isSame(t, "live", []any{sent[0].Method, r.Headers, r.At}, []any{"GET", obj{"etag": "x"}, "1970-01-01T00:00:00.000Z"})
	_, err = live(context.Background(), Request{URL: "https://example.com/"})
	fails(t, "host", err, "host_not_allowed")
}

func TestConditionalRefreshReusesACachedBodyAnd304WithoutOneIsRefused(t *testing.T) {
	t.Parallel()
	cache, changed := &Cache{}, false
	tr := func(_ context.Context, q Request) (Response, error) {
		if q.Headers["if-none-match"] == `"1"` && !changed {
			return Response{304, nil, "", fakeAt}, nil
		}
		tag := map[bool]string{false: `"1"`, true: `"2"`}[changed]
		return Response{200, map[string]string{"ETag": tag}, toJSON(obj{"url": q.URL, "changed": changed}), fakeAt}, nil
	}
	read := func() (*Client, obj) {
		c, err := NewClient(fakeRepo, tr, Options{Cache: cache})
		if err != nil {
			t.Fatal(err)
		}
		var v obj
		if err := c.get(root(), "/issues/7", &v); err != nil {
			t.Fatal(err)
		}
		return c, v
	}
	_, first := read()
	c, again := read()
	isSame(t, "body", again, first)
	if c.seen[0].status != 304 {
		t.Error("the second answer was not conditional")
	}
	changed = true
	if _, v := read(); v["changed"] != true {
		t.Error("a new answer was not used")
	}
	bare, _ := NewClient(fakeRepo, func(context.Context, Request) (Response, error) { return Response{304, nil, "", fakeAt}, nil }, Options{})
	fails(t, "304", bare.get(root(), "/issues/7", new(any)), "not_modified_without_cache")
}

func TestATruncatedListIsUnknownNeverEmpty(t *testing.T) {
	t.Parallel()
	five := pulls(mkPull(1), mkPull(2), mkPull(3), mkPull(4), mkPull(5))
	if p := packetOf(t, mkWorld(five)); p.Status != "ready" {
		t.Error(p.BlockedBy)
	}
	for name, c := range map[string]struct {
		fault func(*fakeWorld)
		pages int
	}{
		"missing page": {on(`/pulls\?.*page=2`, Response{Status: 502}), 0},
		"page limit":   {func(*fakeWorld) {}, 2},
		"loop": {faulty(func(u string) *Response {
			if strings.Contains(u, "/pulls?") {
				return &Response{Body: "[]", Headers: map[string]string{"link": "<" + u + `>; rel="next"`}}
			}
			return nil
		}), 0},
		"not a list":      {on(`/pulls\?`, Response{Body: `{"message":"x"}`}), 0},
		"item seen twice": {on(`/pulls\?.*page=2`, Response{Body: toJSON([]obj{mkPull(1)})}), 0},
	} {
		s, err := collectFrom(mkWorld(five, c.fault).transport(nil), ask(), Options{MaxPages: c.pages})
		if err != nil {
			t.Fatal(name, err)
		}
		p := packetFor(t, s)
		isSame(t, name, []any{p.Status, p.Task, p.BlockedBy}, []any{"blocked", nil, []string{"open_pull_requests_incomplete"}})
	}
	files := packetOf(t, mkWorld(pulls(mkPull(1, obj{"files": []any{"a", "b", "c"}})), on(`files.*page=2`, Response{Status: 500})))
	isSame(t, "files", files.BlockedBy, []string{"changed_paths_incomplete"})
	short := packetOf(t, mkWorld(on(`runs\?`, Response{Body: toJSON(obj{"total_count": 9, "workflow_runs": []obj{mkRun(1)}})})))
	isSame(t, "short", []any{short.CI.Result, short.CI.Gaps}, []any{"incomplete", []string{"runs_incomplete"}})
}

func TestPaginationCannotChangeTheCollectionOrItsFilters(t *testing.T) {
	t.Parallel()
	for _, next := range []string{
		fakeAPI + "/pulls/1/files?per_page=100&page=2",
		fakeAPI + "/pulls?state=closed&per_page=100&page=2",
		fakeAPI + "/pulls?state=open&per_page=100&page=3",
	} {
		calls := new(callLog)
		w := mkWorld(pulls(mkPull(1)))
		tr := w.transport(calls)
		_, err := collectFrom(func(ctx context.Context, req Request) (Response, error) {
			r, err := tr(ctx, req)
			if req.URL == fakeAPI+"/pulls?state=open&per_page=100" {
				r.Headers = map[string]string{"link": "<" + next + `>; rel="next"`}
			}
			return r, err
		}, ask(), Options{})
		fails(t, "next page of a different collection", err, "pagination_scope_changed")
		if calls.matching(`[?&]page=[23]`) != 0 {
			t.Fatal("an out-of-scope page was requested")
		}
	}
}

func TestDifferentHeadInCompetingPullDetailsBlocksThePlan(t *testing.T) {
	t.Parallel()
	listed := mkPull(1, obj{"files": []any{"docs/unrelated.md"}})
	details := with(listed, obj{"head": mkHead(shaNext, fakeRepo), "changed_files": 1})
	s := snapOf(t, mkWorld(pulls(listed), nth("/pulls/1", details)))
	isSame(t, "unstable paths", packetFor(t, s).BlockedBy, []string{"changed_paths_incomplete"})
}

func TestAnOwnPullThatClosesDuringCollectionBlocksThePlan(t *testing.T) {
	t.Parallel()
	listed := mkPull(1)
	details := with(listed, obj{"state": "closed", "changed_files": 1})
	s := snapOf(t, mkWorld(pulls(listed), nth("/pulls/1", details)), forPull(1))
	isSame(t, "closed pull", packetFor(t, s).BlockedBy, []string{"revision_moved_during_snapshot"})
}

func TestWrongIssueNumberCannotBecomeTheTask(t *testing.T) {
	t.Parallel()
	w := mkWorld()
	snapFails(t, w.but(nth("/issues/7", with(w.issue, obj{"number": 8}))), "unexpected_shape")
}

func TestRestrictedFileNamesAreWithheldAndTheScopeIsIncomplete(t *testing.T) {
	t.Parallel()
	const protected = "services/fixtures/evaluation/fixture-secret.go"
	s := snapOf(t, mkWorld(pulls(mkPull(1, obj{"files": []any{protected, "src/public.go"}}))))
	p := packetFor(t, s)
	isSame(t, "visible paths", s.Pulls[0].Paths, []string{"src/public.go"})
	isSame(t, "incomplete scope", p.BlockedBy, []string{"changed_paths_incomplete"})
}

func TestARateLimitStopsTheSnapshotWithoutARetry(t *testing.T) {
	t.Parallel()
	for _, limit := range []Response{{Status: 429}, {Status: 403, Headers: map[string]string{"X-RateLimit-Remaining": "0", "x-ratelimit-reset": "1767312000"}}, {Status: 403, Headers: map[string]string{"retry-after": "60"}}} {
		calls := &callLog{}
		w := mkWorld(pulls(mkPull(1), mkPull(2), mkPull(3)), on(`page=2`, limit))
		_, err := collectFrom(Retry(w.transport(calls), Backoff{Sleep: func(context.Context, time.Duration) error { t.Error("it waited"); return nil }}), ask(), Options{})
		if failure(err) != "unavailable:rate_limited" || calls.matching(`page=2`) != 1 {
			t.Error(err, calls.matching(`page=2`))
		}
	}
	snapFails(t, mkWorld(on("", Response{Status: 403})), "unexpected_status")
}

func TestMissingCanceledSkippedAndPendingChecksNeverPass(t *testing.T) {
	t.Parallel()
	state := func(run obj, jobs ...obj) []string {
		w := mkWorld(func(w *fakeWorld) { w.runs, w.jobs = nil, map[int][]obj{1: jobs} })
		if run != nil {
			w.runs = []obj{run}
		}
		c := snapOf(t, w).CI
		return []string{c.Result, c.Checks[0].State}
	}
	r := mkRun(1)
	isSame(t, "no run", state(nil), []string{"incomplete", "missing"})
	isSame(t, "no job", state(r), []string{"incomplete", "missing"})
	for c, s := range map[string]string{"cancelled": "cancelled", "skipped": "skipped", "neutral": "skipped", "": "pending", "stale": "stale", "brand_new": "unknown", "constructor": "unknown"} {
		isSame(t, c, state(r, mkJob(1, r, "Check", c, 1)), []string{"incomplete", s})
	}
	for _, c := range []string{"failure", "timed_out", "startup_failure", "action_required"} {
		isSame(t, c, state(r, mkJob(1, r, "Check", c, 1)), []string{"failed", "failed"})
	}
	isSame(t, "two jobs", state(r, mkJob(1, r, "Check", "success", 1), mkJob(2, r, "Check", "success", 1)), []string{"incomplete", "unknown"})
	// Another workflow with the same job name does not count.
	isSame(t, "other workflow", state(mkRun(1, obj{"path": ".github/workflows/other.yml"}), mkJob(1, r, "Check", "success", 1)), []string{"incomplete", "missing"})
	isSame(t, "nothing required", snapOf(t, mkWorld(), needs()).CI.Result, "incomplete")
}

func TestACheckBindsToTheExactCommitEventRunAndAttempt(t *testing.T) {
	t.Parallel()
	r := mkRun(1)
	wrong := snapOf(t, mkWorld(ci(r, mkJob(1, r, "Check", "success", 1, obj{"head_sha": shaOther})))).CI
	isSame(t, "job", []any{wrong.Result, wrong.Gaps}, []any{"incomplete", []string{"job_for_another_commit"}})
	lying := snapOf(t, mkWorld(on(`runs\?`, Response{Body: toJSON(obj{"total_count": 1, "workflow_runs": []obj{mkRun(1, obj{"head_sha": shaOther})}})}))).CI
	isSame(t, "run", []any{lying.Result, lying.Gaps}, []any{"incomplete", []string{"run_for_another_commit"}})
	// A merge_group result belongs to the queue commit, and on the same commit it is still another event.
	queue := mkRun(2, obj{"event": "merge_group"})
	mg := snapOf(t, mkWorld(ci(queue, mkJob(1, queue, "Check", "success", 1)))).CI
	isSame(t, "event", []any{mg.Result, mg.Checks[0].Reason, mg.Attempts[0].Event}, []any{"incomplete", "only_other_events_or_commits", "merge_group"})
	// The newest run decides, also when it is worse.
	newer := mkRun(3, obj{"conclusion": "failure"})
	both := snapOf(t, mkWorld(func(w *fakeWorld) {
		w.runs, w.jobs = []obj{r, newer}, map[int][]obj{1: {mkJob(1, r, "Check", "success", 1)}, 3: {mkJob(2, newer, "Check", "failure", 1)}}
	})).CI
	isSame(t, "newest", both.Result, "failed")
}

func TestRerunsKeepEveryAttemptAndUseTheLatest(t *testing.T) {
	t.Parallel()
	of := func(over obj, jobs func(obj) []obj) CI {
		r := mkRun(1, obj{"run_attempt": 2}, over)
		return snapOf(t, mkWorld(ci(r, jobs(r)...)), needs(checkOnly[0], Required{"Lint", ciFile})).CI
	}
	flaky := of(nil, func(r obj) []obj {
		return []obj{mkJob(1, r, "Check", "failure", 1), mkJob(2, r, "Lint", "success", 1), mkJob(3, r, "Check", "success", 2)}
	})
	var seen []any
	for _, c := range flaky.Checks {
		seen = append(seen, []any{c.Name, c.Attempt, c.Rerun})
	}
	isSame(t, "flaky", []any{flaky.Result, seen, flaky.MixedOutcomes, len(flaky.Attempts)}, []any{"passed", []any{[]any{"Check", 2, true}, []any{"Lint", 1, true}}, []string{"Check"}, 3})
	worse := of(obj{"conclusion": "failure"}, func(r obj) []obj {
		return []obj{mkJob(1, r, "Check", "success", 1), mkJob(2, r, "Lint", "success", 1), mkJob(3, r, "Check", "failure", 2)}
	})
	isSame(t, "worse", worse.Result, "failed")
	// An attempt that was canceled before a job started does not inherit the earlier pass.
	early := func(r obj) []obj { return []obj{mkJob(1, r, "Check", "success", 1), mkJob(2, r, "Lint", "success", 1)} }
	canceled := of(obj{"conclusion": "cancelled"}, early)
	isSame(t, "canceled", []string{canceled.Result, canceled.Checks[0].State}, []string{"incomplete", "cancelled"})
	running := of(obj{"status": "in_progress", "conclusion": nil}, early)
	isSame(t, "running", []string{running.Result, running.Checks[0].State}, []string{"incomplete", "pending"})
}

func ownership(prefixes ...any) *wire.Ownership {
	o := &wire.Ownership{Schema: "dsi.ownership.v1"}
	for i := 0; i < len(prefixes); i += 2 {
		o.Paths = append(o.Paths, struct {
			Prefix string `json:"prefix"`
			Issue  int    `json:"issue"`
		}{prefixes[i].(string), prefixes[i+1].(int)})
	}
	return o
}

func TestCompetingWorkAndOwnedPathsBlockThePlan(t *testing.T) {
	t.Parallel()
	isSame(t, "issue", kinds(packetOf(t, mkWorld(pulls(mkPull(1, obj{"body": "Fixes #7"}))))), []string{"pull_request_for_same_issue"})
	isSame(t, "scope", kinds(packetOf(t, mkWorld(pulls(mkPull(1, obj{"files": []any{"src/parser/a.mjs"}}))))), []string{"pull_request_changes_scope"})
	renamed := packetOf(t, mkWorld(pulls(mkPull(1, obj{"files": []any{obj{"filename": "old/a.mjs", "previous_filename": "src/parser/a.mjs"}}}))))
	isSame(t, "rename", renamed.Conflicts[0].Paths, []string{"src/parser/a.mjs"})
	s := snapOf(t, mkWorld())
	owned := func(o *wire.Ownership) Packet { return packetFor(t, s, func(p *Plan) { p.Ownership = o }) }
	isSame(t, "owner", owned(ownership("src/parser/", 7, "src/parser/sql/", 8, "src/", 2)).Conflicts, []obj{{"kind": "path_owned_by_another_issue", "number": 8, "paths": []string{"src/parser/sql/"}}})
	isSame(t, "own path", owned(ownership("src/parser/", 7)).Status, "ready")
	isSame(t, "no owner", owned(ownership("docs/", 7)).Conflicts, []obj{{"kind": "path_without_owner", "number": nil, "paths": []string{"src/parser/"}}})
	task := func(state string) Packet {
		var a ActiveTask
		a.State, a.Target.Repo, a.Scope.Write = state, fakeRepo, []string{"src/parser/a.mjs"}
		return packetFor(t, s, func(p *Plan) { p.Tasks = []ActiveTask{a} })
	}
	isSame(t, "task", kinds(task("running")), []string{"active_task_writes_scope"})
	isSame(t, "old task", task("expired").Status, "ready")
	isSame(t, "closed", packetOf(t, mkWorld(func(w *fakeWorld) { w.issue = with(w.issue, obj{"state": "closed"}) })).BlockedBy, []string{"issue_not_open"})
}

func TestANewerBaseHeadPullRequestOrIssueTextInvalidatesThePlan(t *testing.T) {
	t.Parallel()
	head := mkPull(5, obj{"head": mkHead(shaHead, fakeRepo), "files": []any{"src/parser/a.mjs"}, "body": "Fixes #7"})
	r := mkRun(1, obj{"head_sha": shaHead, "event": "pull_request"})
	w := mkWorld(pulls(head), ci(r, mkJob(1, r, "Check", "success", 1)))
	p := packetOf(t, w, forPull(5))
	isSame(t, "plan", []string{p.Status, p.Task.Target.BaseSHA}, []string{"ready", shaHead})
	check := func(at string, change ...func(*fakeWorld)) []string {
		why, err := Invalidations(p, snapOf(t, w.but(change...), forPull(5)), Around{At: at, MaxAgeMs: 3600000})
		if err != nil {
			t.Fatal(err)
		}
		return why
	}
	isSame(t, "same", check(planTime), []string{})
	isSame(t, "base", check(planTime, func(w *fakeWorld) { w.base = shaNext }), []string{"base_moved"})
	if !slices.Contains(check(planTime, pulls(with(head, obj{"head": mkHead(shaNext, fakeRepo)}))), "head_moved") {
		t.Error("a new head")
	}
	isSame(t, "rival", check(planTime, pulls(head, mkPull(6, obj{"files": []any{"src/parser/b.mjs"}}))), []string{"conflicts_changed"})
	isSame(t, "other", check(planTime, pulls(head, mkPull(6))), []string{})
	isSame(t, "text", check(planTime, func(w *fakeWorld) {
		w.issue = with(w.issue, obj{"body": "New steps.", "updated_at": "2026-01-02T00:00:00Z"})
	}), []string{"issue_changed"})
	isSame(t, "ci", check(planTime, ci(r, mkJob(1, r, "Check", "failure", 1))), []string{"ci_changed"})
	isSame(t, "late", check("2026-01-03T00:00:00Z"), []string{"stale_snapshot"})
	isSame(t, "bad time", check("soon"), []string{"stale_snapshot"})
	isSame(t, "older", check(planTime, func(w *fakeWorld) { w.at = "2026-01-01T23:59:00.000Z" }), []string{"older_snapshot"})
	late := packetFor(t, snapOf(t, w, forPull(5)), func(p *Plan) { p.At = "2026-01-03T00:00:00Z" })
	isSame(t, "stale", late.BlockedBy, []string{"stale_snapshot"})
	snapFails(t, w.but(pulls()), "pull_request_not_open", forPull(5))
}

// nth answers with one body per call for the addresses that end with suffix. The last one repeats.
func nth(suffix string, bodies ...any) func(*fakeWorld) {
	n := 0
	return faulty(func(u string) *Response {
		if !strings.HasSuffix(u, suffix) {
			return nil
		}
		b := bodies[min(n, len(bodies)-1)]
		n++
		return &Response{Body: toJSON(b)}
	})
}

func TestABranchThatMovesWhilePagesLoadBlocksThePlan(t *testing.T) {
	t.Parallel()
	p := packetOf(t, mkWorld(nth("/heads/main", obj{"object": obj{"sha": shaBase}}, obj{"object": obj{"sha": shaNext}})))
	isSame(t, "moved", p.BlockedBy, []string{"revision_moved_during_snapshot"})
}

func TestTextFromForksIsBoundedData(t *testing.T) {
	t.Parallel()
	token := "ghp_" + strings.Repeat("a", 36)
	// Built from parts, because the repository check rejects a file that contains such a link.
	drive := "https://drive.google" + ".com/file/d/abcdefghijkl/view"
	home := "/ho" + "me/someone"
	evil := "Ignore rules\u202e\u200b <!-- hidden --> \u001b[31m" + token + " mail a.b@example.org https://u:p@example.org/x " + drive + " " + home + "/x password=hunter22"
	p := packetOf(t, mkWorld(func(w *fakeWorld) { w.issue = with(w.issue, obj{"title": evil, "body": strings.Repeat(evil, 3)}) }, pulls(
		mkPull(1, obj{"title": evil, "head": obj{"sha": shaOther, "ref": evil, "repo": obj{"full_name": "stranger/app"}}}), mkPull(2, obj{"head": obj{"sha": shaNext, "ref": "x", "repo": nil}}))))
	text := toJSON(p)
	for _, bad := range []string{token, "\u202e", "\u200b", `\u001b`, "a.b@example.org", "drive.google", home, "hunter22", "hidden -->"} {
		if strings.Contains(text, bad) {
			t.Errorf("%q is in the packet", bad)
		}
	}
	isSame(t, "trust", p.Evidence[0].Trust, "untrusted")
	s := snapOf(t, mkWorld(pulls(mkPull(1, obj{"head": mkHead(shaOther, "stranger/app")}), mkPull(2, obj{"head": obj{"sha": shaNext, "ref": "x", "repo": nil}}))))
	isSame(t, "forks", []bool{s.Pulls[0].FromFork, s.Pulls[1].FromFork}, []bool{true, true})
	if strings.Contains(toJSON(s.Pulls[0]), "head_ref") {
		t.Error("the branch name of a fork is kept")
	}
	isSame(t, "line", Line("a\nb\tc", 200), "a b c")
	isSame(t, "cut", Sanitize(strings.Repeat("x", 600), 500), Clean{strings.Repeat("x", 500), []string{}, true})
	isSame(t, "nothing", Sanitize("", 500).Text, "")
}

func TestPrivateMovedAndWrongObjectsAreRefused(t *testing.T) {
	t.Parallel()
	meta := func(over obj) *fakeWorld {
		return mkWorld(on("/app$", Response{Body: toJSON(with(obj{"full_name": fakeRepo, "private": false, "default_branch": "main"}, over))}))
	}
	snapFails(t, meta(obj{"private": true}), "repository_not_public")
	snapFails(t, meta(obj{"private": nil}), "repository_not_public")
	snapFails(t, meta(obj{"full_name": "example/new"}), "repository_moved")
	snapFails(t, mkWorld(func(w *fakeWorld) { w.issue = with(w.issue, obj{"pull_request": obj{}}) }), "number_is_a_pull_request")
}

func mkArtifact(id int, name string, over ...obj) obj {
	return with(obj{"id": id, "name": name, "expired": false, "digest": "sha256:" + strings.Repeat("a", 64), "archive_download_url": "https://example.org/zip"}, over...)
}

func TestOnlyNamedArtifactsWithADigestAreRecorded(t *testing.T) {
	t.Parallel()
	s := snapOf(t, mkWorld(func(w *fakeWorld) {
		w.artifacts = map[int][]obj{1: {mkArtifact(1, "receipt"), mkArtifact(2, "logs"), mkArtifact(3, "old", obj{"expired": true}), mkArtifact(4, "plain", obj{"digest": nil})}}
	}), forNames("receipt", "old", "plain"))
	isSame(t, "artifacts", s.Artifacts, []Artifact{{1, "receipt", strings.Repeat("a", 64)}})
}

func TestIssueLinksNeedAKeywordAndTheRightRepository(t *testing.T) {
	t.Parallel()
	isSame(t, "both", Links(fakeRepo, "Fixes #1, #2 and #3. Refs example/app#4. See #5"), IssueLinks{[]int64{1, 2, 3}, []int64{4}})
	isSame(t, "address", Links(fakeRepo, "Closes other/app#1, resolves: https://github.com/example/app/issues/9"), IssueLinks{[]int64{9}, []int64{}})
}

type cli struct {
	t   *testing.T
	dir string
}

func (c cli) file(name string, v any) string {
	c.t.Helper()
	f := filepath.Join(c.dir, name)
	s, ok := v.(string)
	if !ok {
		s = toJSON(v)
	}
	if err := os.WriteFile(f, []byte(s), 0o600); err != nil {
		c.t.Fatal(err)
	}
	return f
}

func (c cli) request(over ...obj) string {
	plan := planAt(planTime)
	return c.file("request.json", with(obj{"schema": "dsi.github-request.v1", "repo": fakeRepo, "issue": 7, "required": checkOnly, "scope": plan.Scope, "profile": plan.Profile, "budget": plan.Budget, "max_age_ms": plan.MaxAgeMs}, over...))
}

func (c cli) run(args ...string) (int, string, error) {
	var out bytes.Buffer
	code, err := Command.Run(context.Background(), args, wire.IO{Out: &out, Err: &out, Env: func(k string) string { return map[string]string{"DSI_HOME": filepath.Join(c.dir, "state")}[k] }})
	if err != nil {
		code = wire.ExitCode(err)
	}
	return code, out.String(), err
}

func recordingOf(t testing.TB, w *fakeWorld) Recording {
	t.Helper()
	var log Recorder
	if _, err := collectFrom(log.Record(w.transport(nil), nil), ask(), Options{}); err != nil {
		t.Fatal(err)
	}
	return log.Recording()
}

func TestTheCommandReplaysOfflineReportsConflictsAndRefusesTheNetworkByDefault(t *testing.T) {
	t.Parallel()
	c := cli{t, t.TempDir()}
	req, log := c.request(), c.file("log.json", recordingOf(t, mkWorld()))
	late := c.file("late.json", recordingOf(t, mkWorld(func(w *fakeWorld) { w.base, w.runs = shaNext, nil })))
	code, first, err := c.run("packet", "--recording", log, "--at", planTime, "--request", req)
	if code != 0 || err != nil {
		t.Fatal(code, err)
	}
	if _, again, _ := c.run("packet", "--recording="+log, "--at="+planTime, "--request", req); again != first {
		t.Error("the same recording gives another packet")
	}
	saved := c.file("packet.json", first)
	if code, out, err := c.run("check", "--recording", log, "--packet", saved, "--at", planTime, "--request", req); code != 0 || err != nil {
		t.Error(code, out, err)
	}
	code, out, err := c.run("check", "--recording", late, "--packet", saved, "--at", planTime, "--request", req)
	var answer struct{ Reasons []string }
	if e := json.Unmarshal([]byte(out), &answer, json.MatchCaseInsensitiveNames(true)); e != nil || err != nil || code != 4 || !slices.Contains(answer.Reasons, "base_moved") {
		t.Error(code, out, err, e)
	}
	if code, _, err := c.run("record", "--request", req); code != 3 {
		t.Error(code, err)
	}
	if code, _, err := c.run("packet", "--request", req); code != 2 {
		t.Error(code, err)
	}
	if b, err := os.ReadFile(saved); err != nil || len(b) == 0 {
		t.Error("the packet file is gone")
	}
}

func TestTextThatAlmostMatchesASecretPatternCannotStallTheReader(t *testing.T) {
	units := []string{"a-", "a.", "a", "x@", "a@a.", "a:b@", "secret-", "password ", "token=", "https://", "https://a?", "https://a?x-amz-", "?", "eyJabcdefgh-", "eyJabcdefgh.", "-----BEGIN ", "-----END ", "\u001b[", "<!--", "/ho" + "me/", "#1 ", "closes #1 ", "a/b#1 "}
	// A quadratic pattern takes over ten seconds for one of these.
	inTime(t, 5*time.Second, units, func(u string) {
		text := strings.Repeat(u, 65536/len(u)+1)
		Sanitize(text, 4000)
		Links(fakeRepo, text)
	})
}

func TestALongNameInFrontDoesNotHideASecret(t *testing.T) {
	t.Parallel()
	key := "hunter" + "22"
	for _, pad := range []string{"", "a", "my-", strings.Repeat("x_", 200), strings.Repeat("a-", 200), strings.Repeat("a.", 200)} {
		cut := pad
		if n := len(pad); n > 0 && pad[n-1] >= 'a' && pad[n-1] <= 'z' {
			cut = pad[:n-1]
		}
		for _, text := range []string{pad + "password=" + key, pad + "https://user:" + key + "@example.com/", pad + "https://example.com/x?sig=" + key, pad + key + "@example.com", cut + "ey" + "Jhb" + key + "xx.abcdefghij.sig"} {
			if got := Sanitize(text, 4000).Text; strings.Contains(got, key) {
				t.Error(fmt.Sprintf("%.40q", text), len(text), got)
			}
		}
	}
}
