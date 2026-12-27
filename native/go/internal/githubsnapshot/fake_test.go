package githubsnapshot

import (
	"context"
	json "encoding/json/v2"
	"fmt"
	"maps"
	"net/url"
	"regexp"
	"runtime"
	"slices"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"syscall"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// A synthetic GitHub: it answers the endpoints that the client may use, from plain state. No recorded real data.

type obj = map[string]any

const (
	fakeRepo = "example/app"
	fakeAPI  = host + "/repos/" + fakeRepo
	fakeAt   = "2026-01-02T00:00:00.000Z"
	ciFile   = ".github/workflows/ci.yml"
)

var (
	shaBase, shaHead, shaOther = strings.Repeat("1", 40), strings.Repeat("2", 40), strings.Repeat("3", 40)
	shaQueue, shaNext          = strings.Repeat("4", 40), strings.Repeat("5", 40)
	checkOnly                  = []Required{{"Check", ciFile}}
)

func with(o obj, over ...obj) obj {
	o = maps.Clone(o)
	for _, x := range over {
		maps.Copy(o, x)
	}
	return o
}

func mkRun(id int, over ...obj) obj {
	return with(obj{"id": id, "run_number": id, "run_attempt": 1, "head_sha": shaBase, "event": "push", "path": ciFile, "status": "completed", "conclusion": "success"}, over...)
}

// mkJob is a finished job, or one in progress without a conclusion.
func mkJob(id int, run obj, name, conclusion string, attempt int, over ...obj) obj {
	j := obj{"id": id, "run_id": run["id"], "run_attempt": attempt, "head_sha": run["head_sha"], "name": name, "status": "completed", "conclusion": conclusion}
	if conclusion == "" {
		j["status"], j["conclusion"] = "in_progress", nil
	}
	return with(j, over...)
}

func mkPull(n int, over ...obj) obj {
	return with(obj{
		"id": n, "number": n, "title": fmt.Sprintf("Change %d", n), "body": "", "state": "open", "draft": false, "files": []any{fmt.Sprintf("docs/%d.md", n)},
		"head": mkHead(shaOther, fakeRepo), "base": obj{"sha": shaBase, "ref": "main"},
	}, over...)
}

func mkHead(sha, repo string) obj {
	return obj{"sha": sha, "ref": "topic", "repo": obj{"full_name": repo}}
}

type fakeWorld struct {
	base      string
	repoID    int
	numbered  bool // page links name the repository by number, as GitHub does
	issue     obj
	pulls     []obj
	runs      []obj
	jobs      map[int][]obj
	artifacts map[int][]obj
	branches  map[string]string
	parents   []string
	at        string
	pageSize  int
	fault     func(url string) *Response // an answer to use instead
}

func mkWorld(change ...func(*fakeWorld)) *fakeWorld {
	r := mkRun(1)
	w := &fakeWorld{
		base: shaBase, repoID: 42, issue: obj{"id": 7, "number": 7, "state": "open", "title": "Repair the parser", "body": "Steps.", "updated_at": "2026-01-01T00:00:00Z"},
		runs: []obj{r}, jobs: map[int][]obj{1: {mkJob(11, r, "Check", "success", 1)}}, parents: []string{shaBase, shaHead}, at: fakeAt, pageSize: 2,
	}
	return w.but(change...)
}

func (w *fakeWorld) but(change ...func(*fakeWorld)) *fakeWorld {
	x := *w
	for _, f := range change {
		f(&x)
	}
	return &x
}

func faulty(f func(string) *Response) func(*fakeWorld) { return func(w *fakeWorld) { w.fault = f } }

// on answers with r when the address matches.
func on(pattern string, r Response) func(*fakeWorld) {
	re := regexp.MustCompile(pattern)
	return faulty(func(u string) *Response {
		if re.MatchString(u) {
			return &r
		}
		return nil
	})
}

func toJSON(v any) string {
	b, err := json.Marshal(v, json.Deterministic(true))
	if err != nil {
		panic(err)
	}
	return string(b)
}

type callLog struct {
	mu   sync.Mutex
	urls []string
}

func (l *callLog) matching(pattern string) int {
	l.mu.Lock()
	defer l.mu.Unlock()
	re, n := regexp.MustCompile(pattern), 0
	for _, u := range l.urls {
		if re.MatchString(u) {
			n++
		}
	}
	return n
}

var resource = regexp.MustCompile(`^/(issues|pulls|actions/runs)/(\d+)(/\w+)?$`)

func (w *fakeWorld) transport(calls *callLog) Transport {
	if calls == nil {
		calls = &callLog{}
	}
	return func(_ context.Context, q Request) (Response, error) {
		calls.mu.Lock()
		defer calls.mu.Unlock()
		calls.urls = append(calls.urls, q.URL)
		if w.fault != nil {
			if r := w.fault(q.URL); r != nil {
				x := *r
				if x.Status == 0 {
					x.Status = 200
				}
				if x.Body == "" {
					x.Body = "{}"
				}
				if x.At == "" {
					x.At = w.at
				}
				return x, nil
			}
		}
		body, headers := w.answer(q.URL)
		if body == nil {
			return Response{404, nil, "{}", w.at}, nil
		}
		return Response{200, headers, toJSON(body), w.at}, nil
	}
}

func (w *fakeWorld) answer(address string) (any, map[string]string) {
	u, err := url.Parse(address)
	if err != nil || !strings.HasPrefix(address, fakeAPI) {
		return nil, nil
	}
	path := strings.TrimPrefix(u.Path, "/repos/"+fakeRepo)
	page := func(rows []obj, member string) (any, map[string]string) {
		n, _ := strconv.Atoi(u.Query().Get("page"))
		n = max(n, 1)
		part := rows[min((n-1)*w.pageSize, len(rows)):min(n*w.pageSize, len(rows))]
		headers := map[string]string{}
		if n*w.pageSize < len(rows) {
			next := *u
			if w.numbered {
				next.Path = fmt.Sprintf("/repositories/%d%s", w.repoID, path)
			}
			v := next.Query()
			v.Set("page", strconv.Itoa(n+1))
			next.RawQuery = v.Encode()
			headers["link"] = fmt.Sprintf(`<%s>; rel="next", <%s>; rel="last"`, next.String(), address)
		}
		if member != "" {
			return obj{"total_count": len(rows), member: part}, headers
		}
		return part, headers
	}
	find := func(n int) obj {
		i := slices.IndexFunc(w.pulls, func(p obj) bool { return p["number"] == n })
		if i < 0 {
			return nil
		}
		return w.pulls[i]
	}
	public := func(p obj) obj { p = maps.Clone(p); delete(p, "files"); return p }
	if m := resource.FindStringSubmatch(path); m != nil {
		n, _ := strconv.Atoi(m[2])
		switch m[1] + m[3] {
		case "issues":
			if w.issue["number"] == n {
				return w.issue, nil
			}
		case "pulls":
			if p := find(n); p != nil {
				return with(obj{"changed_files": len(p["files"].([]any))}, public(p)), nil
			}
		case "pulls/files":
			var rows []obj
			for _, f := range find(n)["files"].([]any) {
				if name, ok := f.(string); ok {
					f = obj{"filename": name}
				}
				rows = append(rows, f.(obj))
			}
			return page(rows, "")
		case "actions/runs/jobs":
			return page(w.jobs[n], "jobs")
		case "actions/runs/artifacts":
			return page(w.artifacts[n], "artifacts")
		}
		return nil, nil
	}
	switch {
	case path == "":
		return obj{"id": w.repoID, "full_name": fakeRepo, "private": false, "default_branch": "main"}, nil
	case path == "/git/ref/heads/main":
		return obj{"object": obj{"sha": w.base}}, nil
	case w.branches[strings.TrimPrefix(path, "/git/ref/heads/")] != "":
		return obj{"object": obj{"sha": w.branches[strings.TrimPrefix(path, "/git/ref/heads/")]}}, nil
	case strings.HasPrefix(path, "/git/commits/"):
		parents := []obj{}
		for _, p := range w.parents {
			parents = append(parents, obj{"sha": p})
		}
		return obj{"sha": path[len("/git/commits/"):], "parents": parents}, nil
	case path == "/pulls":
		var rows []obj
		for _, p := range w.pulls {
			rows = append(rows, public(p))
		}
		return page(rows, "")
	case path == "/actions/runs":
		var rows []obj
		for _, r := range w.runs {
			if r["head_sha"] == u.Query().Get("head_sha") {
				rows = append(rows, r)
			}
		}
		return page(rows, "workflow_runs")
	}
	return nil, nil
}

// ask is the usual question, with changes.
func ask(change ...func(*Query)) Query {
	q := Query{Issue: 7, Required: checkOnly}
	for _, f := range change {
		f(&q)
	}
	return q
}

func forPull(n int64) func(*Query)      { return func(q *Query) { q.Pull = &n } }
func forQueue(c string) func(*Query)    { return func(q *Query) { q.Queue = &c } }
func forNames(n ...string) func(*Query) { return func(q *Query) { q.Artifacts = n } }
func needs(r ...Required) func(*Query)  { return func(q *Query) { q.Required = r } }
func collectFrom(t Transport, q Query, o Options) (Snapshot, error) {
	c, err := NewClient(fakeRepo, t, o)
	if err != nil {
		return Snapshot{}, err
	}
	return Collect(context.Background(), c, q)
}

func snapOf(t testing.TB, w *fakeWorld, change ...func(*Query)) Snapshot {
	t.Helper()
	s, err := collectFrom(w.transport(nil), ask(change...), Options{})
	if err != nil {
		t.Fatal(err)
	}
	return s
}

func snapFails(t testing.TB, w *fakeWorld, code string, change ...func(*Query)) {
	t.Helper()
	if _, err := collectFrom(w.transport(nil), ask(change...), Options{}); wire.CodeOf(err) != code {
		t.Errorf("got %v, want %s", err, code)
	}
}

func planAt(at string, change ...func(*Plan)) Plan {
	p := Plan{
		Around: Around{At: at, MaxAgeMs: 3600000}, Scope: Scope{[]string{"src/"}, []string{"src/parser/"}, []string{"src/parser/vendor/"}}, Profile: "repository-analyst",
		Budget: obj{"max_steps": 5, "max_wall_ms": 1000, "max_tokens": 0, "max_files": 0, "max_changed_lines": 0},
	}
	for _, f := range change {
		f(&p)
	}
	return p
}

const planTime = "2026-01-02T00:10:00Z"

func packetFor(t testing.TB, s Snapshot, change ...func(*Plan)) Packet {
	t.Helper()
	p, d, err := BuildPacket(s, planAt(planTime, change...))
	if err != nil {
		t.Fatal(err)
	}
	if again, err := p.Digest(); err != nil || d != again {
		t.Error("the digest belongs to the packet")
	}
	return p
}

func packetOf(t testing.TB, w *fakeWorld, change ...func(*Query)) Packet {
	t.Helper()
	return packetFor(t, snapOf(t, w, change...))
}

func isSame(t testing.TB, what string, got, want any) {
	t.Helper()
	g, e1 := wire.Canonical(got)
	w, e2 := wire.Canonical(want)
	if e1 != nil || e2 != nil || string(g) != string(w) {
		t.Errorf("%s\n got %s\nwant %s", what, g, w)
	}
}

func fails(t testing.TB, what string, err error, code string) {
	t.Helper()
	if err == nil || wire.CodeOf(err) != code {
		t.Errorf("%s: got %v, want %s", what, err, code)
	}
}

// inTime runs fn for every text on all processors and fails when the whole takes longer than the limit.
func inTime(t *testing.T, limit time.Duration, texts []string, fn func(string)) {
	t.Helper()
	next, workers := make(chan string), runtime.NumCPU()
	var wg sync.WaitGroup
	var total atomic.Int64
	for range workers {
		wg.Go(func() {
			runtime.LockOSThread()
			defer runtime.UnlockOSThread()
			for s := range next {
				from := threadTime()
				fn(s)
				d := threadTime() - from
				total.Add(int64(d))
				if d > limit*slow {
					t.Errorf("%q took %v", s, d)
				}
			}
		})
	}
	for _, s := range texts {
		next <- s
	}
	close(next)
	wg.Wait()
	d := time.Duration(total.Load()) / time.Duration(workers)
	t.Logf("%d texts took %v on each of %d processors", len(texts), d, workers)
	if d > limit*slow {
		t.Error("the whole took", d)
	}
}

// threadTime is the processor time of this thread. Other programs on the machine do not change it, as they would change a clock.
func threadTime() time.Duration {
	const thisThread = 1 // RUSAGE_THREAD of Linux
	var u syscall.Rusage
	if err := syscall.Getrusage(thisThread, &u); err != nil {
		panic(err)
	}
	return time.Duration(u.Utime.Nano() + u.Stime.Nano())
}
