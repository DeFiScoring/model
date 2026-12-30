package githubsnapshot

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"io"
	"math/rand/v2"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"regexp"
	"runtime"
	"slices"
	"strings"
	"sync"
	"sync/atomic"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

type tripFunc func(*http.Request) (*http.Response, error)

func (f tripFunc) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }

func answer(status int, body string, headers ...string) *http.Response {
	h := http.Header{"Content-Type": {"application/json; charset=utf-8"}}
	for i := 0; i < len(headers); i += 2 {
		h.Set(headers[i], headers[i+1])
	}
	return &http.Response{StatusCode: status, Header: h, Body: io.NopCloser(strings.NewReader(body)), ContentLength: int64(len(body))}
}

// serve starts a local server and gives a round tripper that sends every request for api.github.com to it.
func serve(t testing.TB, h http.HandlerFunc) http.RoundTripper {
	t.Helper()
	s := httptest.NewServer(h)
	t.Cleanup(s.Close)
	to, err := url.Parse(s.URL)
	if err != nil {
		t.Fatal(err)
	}
	return tripFunc(func(r *http.Request) (*http.Response, error) {
		if r.URL.Scheme+"://"+r.URL.Host != host {
			t.Errorf("a request left for %s", r.URL.Host)
			return nil, errors.New("another host")
		}
		r = r.Clone(r.Context())
		r.URL.Scheme, r.URL.Host = to.Scheme, to.Host
		return s.Client().Transport.RoundTrip(r)
	})
}

func fixed() time.Time { return time.UnixMilli(1767312000000) }

func say(w http.ResponseWriter, status int, body string, headers ...string) {
	w.Header().Set("Content-Type", "application/json")
	for i := 0; i < len(headers); i += 2 {
		w.Header().Set(headers[i], headers[i+1])
	}
	w.WriteHeader(status)
	_, _ = io.WriteString(w, body)
}

// overHTTP serves a world like the real API.
func overHTTP(w *fakeWorld, look func(*http.Request)) http.HandlerFunc {
	inner := w.transport(nil)
	return func(rw http.ResponseWriter, r *http.Request) {
		look(r)
		a, _ := inner(r.Context(), Request{URL: host + r.URL.RequestURI()})
		tag := `"` + wire.SHA256Hex([]byte(a.Body))[:16] + `"`
		if r.Header.Get("If-None-Match") == tag {
			rw.WriteHeader(http.StatusNotModified)
			return
		}
		rw.Header().Set("Set-Cookie", "session=1")
		if l := a.Headers["link"]; l != "" {
			rw.Header().Set("Link", l)
		}
		say(rw, a.Status, a.Body, "ETag", tag)
	}
}

const secretToken = "synthetic-read-value"

func TestTheLiveTransportOnlyReadsAndKeepsTheTokenToItself(t *testing.T) {
	t.Parallel()
	var bad atomic.Int32
	w := mkWorld(pulls(mkPull(1), mkPull(2), mkPull(3)))
	trip := serve(t, overHTTP(w, func(r *http.Request) {
		if r.Method != http.MethodGet || r.ContentLength > 0 || r.Header.Get("Authorization") != "Bearer "+secretToken || r.Header.Get("User-Agent") != "dsi-reader" {
			bad.Add(1)
		}
	}))
	var log Recorder
	live := HTTP(HTTPOptions{Token: secretToken, Trip: trip, Now: fixed})
	s, err := collectFrom(log.Record(live, nil), ask(), Options{})
	if err != nil || bad.Load() != 0 {
		t.Fatal(err, bad.Load())
	}
	raw, err := log.Recording().Bytes()
	if err != nil {
		t.Fatal(err)
	}
	for _, secret := range []string{secretToken, "session=1"} {
		if bytes.Contains(raw, []byte(secret)) || strings.Contains(toJSON(s), secret) || strings.Contains(fmt.Sprintf("%+v %#v", live, live), secret) {
			t.Error("a secret was kept")
		}
	}
	isSame(t, "time", s.ObservedAt, "2026-01-02T00:00:00.000Z")
}

func TestNoErrorHoldsTheTokenOrTheTextOfTheNetwork(t *testing.T) {
	t.Parallel()
	for name, trip := range map[string]tripFunc{
		"network": func(r *http.Request) (*http.Response, error) { return nil, fmt.Errorf("dial %v %v", r.URL, r.Header) },
		"status":  func(r *http.Request) (*http.Response, error) { return answer(500, r.Header.Get("Authorization")), nil },
		"json":    func(r *http.Request) (*http.Response, error) { return answer(200, r.Header.Get("Authorization")), nil },
		"redirect": func(r *http.Request) (*http.Response, error) {
			return answer(302, "", "Location", "https://evil.example/"+r.Header.Get("Authorization")), nil
		},
		"limit": func(r *http.Request) (*http.Response, error) {
			return answer(429, "", "X-RateLimit-Reset", r.Header.Get("Authorization")), nil
		},
	} {
		_, err := collectFrom(HTTP(HTTPOptions{Token: secretToken, Trip: trip}), ask(), Options{})
		if err == nil || strings.Contains(err.Error(), secretToken) || strings.Contains(err.Error(), "evil") || wire.CodeOf(err) == "internal_error" {
			t.Error(name, err)
		}
	}
	// A line break in a token would add a header.
	_, err := collectFrom(HTTP(HTTPOptions{Token: "a\r\nX-Evil: 1", Trip: serve(t, func(http.ResponseWriter, *http.Request) { t.Error("it was sent") })}), ask(), Options{})
	fails(t, "line break", err, "network_error")
}

func TestARedirectIsNeverFollowed(t *testing.T) {
	t.Parallel()
	var elsewhere atomic.Int32
	other := httptest.NewServer(http.HandlerFunc(func(http.ResponseWriter, *http.Request) { elsewhere.Add(1) }))
	defer other.Close()
	for _, to := range []string{other.URL + "/repos/example/app", host + "/repositories/42"} {
		for _, status := range []int{301, 302, 303, 307, 308} {
			asked := 0
			trip := serve(t, func(w http.ResponseWriter, _ *http.Request) { asked++; say(w, status, "{}", "Location", to) })
			waits := &sleeper{}
			_, err := collectFrom(Retry(HTTP(HTTPOptions{Token: secretToken, Trip: trip}), Backoff{Sleep: waits.sleep}), ask(), Options{})
			if wire.CodeOf(err) != "network_error" || asked != 1 || elsewhere.Load() != 0 {
				t.Error(status, err, asked, elsewhere.Load())
			}
		}
	}
}

func TestBadAnswersAreFailures(t *testing.T) {
	t.Parallel()
	for name, c := range map[string]struct {
		code string
		h    http.HandlerFunc
	}{
		"web page":  {"unexpected_content_type", func(w http.ResponseWriter, _ *http.Request) { say(w, 200, "<html>", "Content-Type", "text/html") }},
		"no type":   {"unexpected_content_type", func(w http.ResponseWriter, _ *http.Request) { say(w, 200, "{}", "Content-Type", "") }},
		"too large": {"response_too_large", func(w http.ResponseWriter, _ *http.Request) { say(w, 200, `"`+strings.Repeat("x", 4096)+`"`) }},
		"cut":       {"network_error", func(w http.ResponseWriter, _ *http.Request) { say(w, 200, `{"id":`, "Content-Length", "500") }},
		"slow":      {"network_error", func(_ http.ResponseWriter, r *http.Request) { <-r.Context().Done() }},
		"slow body": {"network_error", func(w http.ResponseWriter, r *http.Request) {
			say(w, 200, `{`)
			w.(http.Flusher).Flush()
			<-r.Context().Done()
		}},
		"half an item": {"bad_json", func(w http.ResponseWriter, _ *http.Request) { say(w, 200, `{"id":`) }},
		"empty":        {"bad_json", func(w http.ResponseWriter, _ *http.Request) { say(w, 200, "") }},
		"two values":   {"bad_json", func(w http.ResponseWriter, _ *http.Request) { say(w, 200, "{} {}") }},
		"twice a name": {"bad_json", func(w http.ResponseWriter, _ *http.Request) { say(w, 200, `{"private":true,"private":false}`) }},
		"not a word":   {"bad_json", func(w http.ResponseWriter, _ *http.Request) { say(w, 200, `{"full_name":"\ud800"}`) }},
		"wrong kind":   {"unexpected_shape", func(w http.ResponseWriter, _ *http.Request) { say(w, 200, `{"full_name":5}`) }},
		"array":        {"unexpected_shape", func(w http.ResponseWriter, _ *http.Request) { say(w, 200, `[]`) }},
		"nothing":      {"repository_moved", func(w http.ResponseWriter, _ *http.Request) { say(w, 200, `null`) }},
		"no content":   {"unexpected_status", func(w http.ResponseWriter, _ *http.Request) { w.WriteHeader(204) }},
		"unavailable":  {"unexpected_status", func(w http.ResponseWriter, _ *http.Request) { say(w, 503, "{}") }},
		"forbidden":    {"unexpected_status", func(w http.ResponseWriter, _ *http.Request) { say(w, 403, "{}") }},
		"gone":         {"not_found", func(w http.ResponseWriter, _ *http.Request) { say(w, 410, "{}") }},
		"limit":        {"rate_limited", func(w http.ResponseWriter, _ *http.Request) { say(w, 429, "{}") }},
		"second limit": {"rate_limited", func(w http.ResponseWriter, _ *http.Request) { say(w, 403, "{}", "Retry-After", "60") }},
	} {
		t.Run(name, func(t *testing.T) {
			t.Parallel()
			_, err := collectFrom(HTTP(HTTPOptions{Trip: serve(t, c.h), Timeout: 300 * time.Millisecond, MaxBytes: 4096}), ask(), Options{})
			fails(t, name, err, c.code)
		})
	}
}

func TestAPageThatIsNotAListOfWholeRowsIsUnknown(t *testing.T) {
	t.Parallel()
	for _, rows := range []string{`[null]`, `[5]`, `["x"]`, `[{}]`, `[{"id":1}]`, `[{"id":1,"number":"x"}]`, `[{"id":1,"number":-1}]`, `[{"id":1,"number":1.5}]`, `[{"id":1,"number":9007199254740993}]`, `{}`, `null`, `[[]]`} {
		s := snapOf(t, mkWorld(on(`/pulls\?`, Response{Body: rows})))
		if s.PullsComplete || packetFor(t, s).Status != "blocked" {
			t.Error("pulls", rows)
		}
	}
	good := `"head_sha":"` + shaBase + `","event":"push","path":"` + ciFile + `","status":"completed","conclusion":"success"`
	for _, run := range []string{`null`, `{` + good + `}`, `{"id":"1","run_number":1,"run_attempt":1,` + good + `}`, `{"id":1,"run_number":1,` + good + `}`, `{"id":1,"run_number":1,"run_attempt":0,` + good + `}`} {
		c := snapOf(t, mkWorld(on(`/runs\?`, Response{Body: `{"total_count":1,"workflow_runs":[` + run + `]}`}))).CI
		if c.Result != "incomplete" || !slices.Contains(c.Gaps, "runs_incomplete") {
			t.Error("runs", run, c.Gaps)
		}
	}
	for _, job := range []string{`null`, `{"id":1,"run_id":1,"head_sha":"` + shaBase + `","name":"Check","status":"completed","conclusion":"success"}`, `{"id":1,"run_id":1,"run_attempt":1,"head_sha":"` + shaBase + `","name":"Check","status":true,"conclusion":"success"}`} {
		c := snapOf(t, mkWorld(on(`/jobs\?`, Response{Body: `{"total_count":1,"jobs":[` + job + `]}`}))).CI
		if c.Result != "incomplete" || !slices.Contains(c.Gaps, "jobs_incomplete") {
			t.Error("jobs", job, c.Gaps)
		}
	}
	// The same rule for a stated total that changes from page to page.
	r := mkRun(1)
	jobs := []obj{mkJob(1, r, "Check", "success", 1), mkJob(2, r, "a", "success", 1), mkJob(3, r, "b", "success", 1)}
	c := snapOf(t, mkWorld(ci(r, jobs...), on(`jobs.*page=2`, Response{Body: toJSON(obj{"total_count": 4, "jobs": jobs[2:]})}))).CI
	isSame(t, "total", []any{c.Result, c.Gaps}, []any{"incomplete", []string{"jobs_incomplete"}})
}

func TestPageLinksThatNameTheRepositoryByNumberAreRead(t *testing.T) {
	t.Parallel()
	five := pulls(mkPull(1), mkPull(2), mkPull(3), mkPull(4), mkPull(5))
	want := snapOf(t, mkWorld(five))
	calls := &callLog{}
	got, err := collectFrom(mkWorld(five, func(w *fakeWorld) { w.numbered = true }).transport(calls), ask(), Options{})
	if err != nil {
		t.Fatal(err)
	}
	isSame(t, "snapshot", got.Pulls, want.Pulls)
	if !got.PullsComplete || calls.matching(`/repositories/`) != 0 || calls.matching(`/repos/example/app/pulls\?page=2`) != 2 {
		t.Error("the request must use the name of the repository", calls.urls)
	}
	for _, link := range []string{"/repositories/43/pulls?page=2", "/repositories/42/pulls/../../../user", "/repositories/42/issues/7/comments", "/repositories/42", "/repositories/042/pulls"} {
		snapFails(t, mkWorld(on(`/pulls\?`, Response{Body: "[]", Headers: map[string]string{"link": "<" + host + link + `>; rel="next"`}})), "endpoint_not_allowed")
	}
	// The number is only for page links of GitHub, never for a path.
	c, _ := NewClient(fakeRepo, nil, Options{})
	c.id.Store(42)
	_, err = c.check("/repositories/42/pulls")
	fails(t, "path", err, "endpoint_not_allowed")
	_, err = c.check("https://api.github.com.evil.example/repos/example/app/pulls")
	fails(t, "host", err, "endpoint_not_allowed")
	_, err = c.check("https://api.github.com@evil.example/repos/example/app/pulls")
	fails(t, "user", err, "endpoint_not_allowed")
}

func TestTheSnapshotDoesNotDependOnTheOrderOfTheAnswers(t *testing.T) {
	t.Parallel()
	var list []obj
	for i := range 12 {
		list = append(list, mkPull(30-i, obj{"files": []any{"a", "b", fmt.Sprintf("c%d", i)}, "body": "Refs #7"}))
	}
	w := mkWorld(pulls(list...), func(w *fakeWorld) {
		w.runs, w.jobs, w.artifacts = nil, map[int][]obj{}, map[int][]obj{}
		for i := 1; i <= 9; i++ {
			r := mkRun(i)
			w.runs, w.jobs[i] = append(w.runs, r), []obj{mkJob(i, r, "Check", "success", 1), mkJob(100+i, r, "Lint", "success", 1), mkJob(200+i, r, "Third", "failure", 1)}
			w.artifacts[i] = []obj{mkArtifact(i, "receipt")}
		}
	})
	read := func(workers int, delay func() time.Duration) (string, string, int) {
		var now, most, tick atomic.Int32
		inner := w.transport(nil)
		slow := func(ctx context.Context, q Request) (Response, error) {
			n := now.Add(1)
			defer now.Add(-1)
			for m := most.Load(); n > m && !most.CompareAndSwap(m, n); m = most.Load() {
			}
			time.Sleep(delay())
			r, err := inner(ctx, q)
			// The time differs from answer to answer, but only the oldest time is in the snapshot.
			if tick.Add(1) > 1 {
				r.At = "2026-01-02T00:00:01.000Z"
			}
			if r.Status == 200 {
				h := map[string]string{"etag": wire.SHA256Hex([]byte(r.Body))}
				if l := r.Headers["link"]; l != "" {
					h["link"] = l
				}
				r.Headers = h
			}
			return r, err
		}
		var log Recorder
		s, err := collectFrom(log.Record(slow, nil), ask(forNames("receipt")), Options{Workers: workers})
		if err != nil {
			t.Error(err)
		}
		raw, err := log.Recording().Bytes()
		if err != nil {
			t.Error(err)
		}
		return toJSON(s), string(raw), int(most.Load())
	}
	none := func() time.Duration { return 0 }
	snapshot, log, most := read(1, none)
	if most != 1 {
		t.Error("one worker sends one request at a time", most)
	}
	for range 12 {
		s, l, most := read(6, func() time.Duration { return time.Duration(rand.IntN(1500)) * time.Microsecond })
		if s != snapshot || l != log {
			t.Fatal("the bytes depend on the order of the answers")
		}
		if most < 2 || most > 6 {
			t.Error("requests at the same time:", most)
		}
	}
}

func TestTwoRowsWithOneNumberAreAskedOneAfterTheOther(t *testing.T) {
	t.Parallel()
	w := mkWorld(pulls(mkPull(1), mkPull(2)), on(`/pulls\?`, Response{Body: toJSON([]obj{{"id": 1, "number": 1}, {"id": 2, "number": 1}, {"id": 3, "number": 2}})}))
	var now, most atomic.Int32
	inner := w.transport(nil)
	_, err := collectFrom(func(ctx context.Context, q Request) (Response, error) {
		most.Store(max(most.Load(), now.Add(1)))
		defer now.Add(-1)
		time.Sleep(time.Millisecond)
		return inner(ctx, q)
	}, ask(), Options{})
	if err != nil || most.Load() != 1 {
		t.Error(err, most.Load())
	}
}

func TestTheFirstFailureInOrderIsReportedAndStopsWhatFollows(t *testing.T) {
	t.Parallel()
	ctx := root()
	for range 50 {
		var done [40]atomic.Bool
		err := each(ctx, 8, 40, func(ctx context.Context, i int) error {
			time.Sleep(time.Duration(rand.IntN(200)) * time.Microsecond)
			done[i].Store(true)
			if i%10 == 7 {
				return fmt.Errorf("failure %d", i)
			}
			if i > 7 && i < 15 {
				<-ctx.Done() // only the failure before it can end it
				return ctx.Err()
			}
			return nil
		})
		if err == nil || err.Error() != "failure 7" {
			t.Fatal(err)
		}
		for i := range 7 {
			if !done[i].Load() {
				t.Fatal("something before the failure did not run", i)
			}
		}
		if done[39].Load() {
			t.Fatal("the rest was not stopped")
		}
	}
}

func TestNothingIsAskedAfterARateLimit(t *testing.T) {
	t.Parallel()
	calls, asked, limited := &callLog{}, make(chan struct{}), make(chan struct{})
	inner := mkWorld(pulls(mkPull(1), mkPull(2), mkPull(3), mkPull(4)), func(w *fakeWorld) { w.pageSize = 100 }).transport(calls)
	_, err := collectFrom(func(ctx context.Context, q Request) (Response, error) {
		switch strings.TrimPrefix(q.URL, fakeAPI) {
		case "/pulls/1": // still on its way when the limit comes. Its list of files must not be asked
			close(asked)
			<-limited
			time.Sleep(20 * time.Millisecond)
		case "/pulls/2":
			<-asked // the limit comes while the other request is out, never before it
			defer close(limited)
			return Response{429, nil, "", fakeAt}, nil
		}
		return inner(ctx, q)
	}, ask(), Options{Workers: 2})
	fails(t, "limit", err, "rate_limited")
	if n := calls.matching(`/pulls/\d+`); n != 1 {
		t.Error("requests after the limit", calls.urls)
	}
}

type sleeper struct {
	mu    sync.Mutex
	slept []time.Duration
	then  func()
}

func (s *sleeper) sleep(ctx context.Context, d time.Duration) error {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.slept = append(s.slept, d)
	if s.then != nil {
		s.then()
	}
	return ctx.Err()
}

func TestAPassingFailureIsRepeatedWithLongerWaits(t *testing.T) {
	t.Parallel()
	try := func(b Backoff, answers ...any) (int, *sleeper, error) {
		s, n := &sleeper{}, 0
		b.Sleep = s.sleep
		c, _ := NewClient(fakeRepo, Retry(func(context.Context, Request) (Response, error) {
			a := answers[min(n, len(answers)-1)]
			n++
			if err, bad := a.(error); bad {
				return Response{}, err
			}
			return a.(Response), nil
		}, b), Options{})
		return n, s, func() error { err := c.get(root(), "/issues/7", new(any)); return err }()
	}
	good, bad := Response{200, nil, "{}", fakeAt}, Response{502, nil, "", fakeAt}
	count := func(what string, answers []any, b Backoff, waits int, code string) []time.Duration {
		_, s, err := try(b, answers...)
		if len(s.slept) != waits || (err == nil) != (code == "") || err != nil && wire.CodeOf(err) != code {
			t.Errorf("%s: %v %v", what, s.slept, err)
		}
		return s.slept
	}
	d := count("twice", []any{bad, errNetwork, good}, Backoff{Base: time.Second}, 2, "")
	if len(d) == 2 && (d[0] < time.Second/2 || d[0] > time.Second || d[1] < time.Second || d[1] > 2*time.Second) {
		t.Error("waits", d)
	}
	count("always", []any{bad}, Backoff{Attempts: 5}, 4, "unexpected_status")
	long := count("bounded", []any{bad}, Backoff{Attempts: 20, Base: time.Second, Max: 4 * time.Second}, 19, "unexpected_status")
	if slices.Max(long) > 4*time.Second {
		t.Error("longest wait", slices.Max(long))
	}
	count("asked to wait", []any{Response{503, map[string]string{"Retry-After": "20"}, "", fakeAt}, good}, Backoff{}, 1, "")
	count("asked to wait too long", []any{Response{503, map[string]string{"Retry-After": "3600"}, "", fakeAt}, good}, Backoff{}, 0, "unexpected_status")
	for _, status := range []int{400, 401, 403, 404, 410, 422, 501} {
		_, s, err := try(Backoff{}, Response{status, nil, "", fakeAt}, good)
		if len(s.slept) != 0 || err == nil {
			t.Error(status, s.slept, err)
		}
	}
	count("limit", []any{Response{429, map[string]string{"retry-after": "1"}, "", fakeAt}, good}, Backoff{}, 0, "rate_limited")
	count("other failure", []any{wire.Fail(wire.Unavailable, "not_recorded"), good}, Backoff{}, 0, "not_recorded")
}

func TestARecordingHoldsOnlyTheAnswerThatCounted(t *testing.T) {
	t.Parallel()
	var n atomic.Int32
	w := mkWorld()
	inner := w.transport(nil)
	var log Recorder
	s, err := collectFrom(log.Record(Retry(func(ctx context.Context, q Request) (Response, error) {
		if n.Add(1)%2 == 1 {
			return Response{502, nil, "", fakeAt}, nil
		}
		return inner(ctx, q)
	}, Backoff{Sleep: (&sleeper{}).sleep}), nil), ask(), Options{Workers: 1})
	if err != nil {
		t.Fatal(err)
	}
	isSame(t, "snapshot", s, snapOf(t, w))
	if slices.ContainsFunc(log.Recording(), func(e Exchange) bool { return e.Status != 200 }) {
		t.Error("a failed attempt was recorded")
	}
}

func TestCancellationEndsEveryPartAndLeavesNothingRunning(t *testing.T) {
	before := runtime.NumGoroutine()
	var list []obj
	for i := range 30 {
		list = append(list, mkPull(i+1))
	}
	inner := mkWorld(pulls(list...)).transport(nil)
	ctx, cancel := context.WithCancel(context.Background())
	var waiting atomic.Int32
	c, _ := NewClient(fakeRepo, func(ctx context.Context, q Request) (Response, error) {
		if resource.MatchString(strings.TrimPrefix(q.URL, fakeAPI)) && strings.Contains(q.URL, "/pulls/") {
			if waiting.Add(1) == 4 {
				cancel()
			}
			<-ctx.Done()
			return Response{}, errNetwork
		}
		return inner(ctx, q)
	}, Options{Workers: 4})
	_, err := Collect(ctx, c, ask())
	fails(t, "cancelled", err, "cancelled")
	// The same while a retry waits, and for a second page, which must not become a list with a gap.
	for _, pattern := range []string{`/app$`, `/pulls\?.*page=2`} {
		ctx, cancel := context.WithCancel(context.Background())
		s := &sleeper{then: cancel}
		c, _ := NewClient(fakeRepo, Retry(mkWorld(pulls(list...), on(pattern, Response{Status: 502})).transport(nil), Backoff{Sleep: s.sleep}), Options{})
		_, err := Collect(ctx, c, ask())
		fails(t, pattern, err, "cancelled")
		cancel()
	}
	for range 100 {
		if runtime.NumGoroutine() <= before {
			return
		}
		time.Sleep(5 * time.Millisecond)
	}
	t.Error("goroutines stay:", before, runtime.NumGoroutine())
}

func TestSleepEndsWithItsContext(t *testing.T) {
	t.Parallel()
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	if Sleep(ctx, time.Hour) == nil || Sleep(context.Background(), time.Nanosecond) != nil {
		t.Error("sleep")
	}
}

func TestRecordStoresAPrivateFileThatReplaysAlone(t *testing.T) {
	t.Parallel()
	c := cli{t, t.TempDir()}
	req := c.request()
	w := mkWorld(pulls(mkPull(1), mkPull(2), mkPull(3)))
	trip := serve(t, overHTTP(w, func(*http.Request) {}))
	record := func(args ...string) (string, obj) {
		var out bytes.Buffer
		cmd := command{io: wire.IO{Out: &out, Env: func(k string) string {
			return map[string]string{"DSI_HOME": filepath.Join(c.dir, "state"), "DSI_GITHUB_READ_TOKEN": secretToken}[k]
		}}, trip: trip, now: fixed}
		if code, err := cmd.run(context.Background(), append([]string{"record", "--allow-network", "--request", req}, args...)); err != nil || code != 0 {
			t.Fatal(code, err)
		}
		v, err := wire.Parse(out.Bytes())
		if err != nil {
			t.Fatal(err)
		}
		return v.(obj)["recording"].(string), v.(obj)
	}
	first, one := record()
	info, err := os.Stat(first)
	if err != nil || info.Mode().Perm() != 0o600 {
		t.Fatal(err, info.Mode())
	}
	b, err := os.ReadFile(first)
	if err != nil {
		t.Fatal(err)
	}
	rec, err := ReadRecording(b)
	if err != nil || bytes.Contains(b, []byte(secretToken)) {
		t.Fatal(err)
	}
	isSame(t, "name", filepath.Base(first), wire.MustDigest(rec)+".json")
	second, two := record("--previous", first)
	if two["not_modified"] != two["responses"] || one["responses"] != two["responses"] {
		t.Error(one, two)
	}
	for _, f := range []string{first, second} {
		code, out, err := c.run("packet", "--request", req, "--recording", f, "--at", "2026-01-02T00:30:00Z")
		if code != 0 || err != nil || !strings.Contains(out, `"status": "ready"`) {
			t.Error(code, err)
		}
	}
	files, err := os.ReadDir(filepath.Dir(first))
	if err != nil || len(files) != 2 {
		t.Error("temporary files stay", files, err)
	}
}

func TestRecordDoesNotStoreARestrictedFileResponse(t *testing.T) {
	t.Parallel()
	const held = "services/fixtures/evaluation/fixture-secret.go"
	for name, file := range map[string]obj{
		"changed": {"filename": held, "patch": "synthetic evaluation fixture"},
		"renamed": {"filename": "src/public.go", "previous_filename": held, "patch": "synthetic evaluation fixture"},
	} {
		t.Run(name, func(t *testing.T) {
			c := cli{t, t.TempDir()}
			state := filepath.Join(c.dir, "state")
			var out bytes.Buffer
			w := mkWorld(pulls(mkPull(1, obj{"files": []any{file}})))
			trip := serve(t, overHTTP(w, func(*http.Request) {}))
			cmd := command{io: wire.IO{Out: &out, Env: func(k string) string {
				if k == "DSI_HOME" {
					return state
				}
				return ""
			}}, trip: trip, now: fixed}
			args := []string{"record", "--allow-network", "--request", c.request()}
			_, err := cmd.run(context.Background(), args)
			fails(t, "restricted response", err, "evaluation_files_in_recording")
			var old Recorder
			if _, err := collectFrom(old.Record(HTTP(HTTPOptions{Trip: trip, Now: fixed}), nil), ask(), Options{}); err != nil {
				t.Fatal(err)
			}
			_, err = cmd.run(context.Background(), append(args, "--previous", c.file("prior.json", old.Recording())))
			fails(t, "previous restricted response revalidated", err, "evaluation_files_in_recording")
			if _, err := os.Stat(filepath.Join(state, "github")); !os.IsNotExist(err) || out.Len() != 0 {
				t.Fatal("restricted response created recording output")
			}
		})
	}
}

func TestTheCommandRefusesBadInput(t *testing.T) {
	t.Parallel()
	c := cli{t, t.TempDir()}
	log := c.file("log.json", recordingOf(t, mkWorld()))
	good := c.request()
	for name, x := range map[string]struct {
		args []string
		code string
	}{
		"no action":        {[]string{"--request", good}, "unknown_action"},
		"write":            {[]string{"comment", "--request", good}, "unknown_action"},
		"option":           {[]string{"packet", "--token", "x"}, "bad_arguments"},
		"no value":         {[]string{"packet", "--request"}, "bad_arguments"},
		"no request":       {[]string{"packet"}, "request_required"},
		"no file":          {[]string{"packet", "--request", c.dir + "/none"}, "unreadable_input"},
		"no recording":     {[]string{"packet", "--request", good}, "recording_required"},
		"no packet":        {[]string{"check", "--request", good, "--recording", log, "--at", planTime}, "packet_required"},
		"not a packet":     {[]string{"check", "--request", good, "--recording", log, "--at", planTime, "--packet", c.file("p.json", obj{"x": 1})}, "bad_packet"},
		"not a recording":  {[]string{"packet", "--request", good, "--recording", c.file("r.json", obj{})}, "unreadable_input"},
		"before the read":  {[]string{"packet", "--request", good, "--recording", log, "--at", "2020-01-01T00:00:00Z"}, "snapshot_from_the_future"},
		"bad time":         {[]string{"packet", "--request", good, "--recording", log, "--at", "now"}, "snapshot_from_the_future"},
		"no permission":    {[]string{"record", "--request", good}, "network_not_allowed"},
		"network on value": {[]string{"record", "--request", good, "--allow-network=no"}, "bad_arguments"},
	} {
		if _, _, err := c.run(x.args...); wire.CodeOf(err) != x.code {
			t.Errorf("%s: %v, want %s", name, err, x.code)
		}
	}
	for i, over := range []obj{{"schema": "x"}, {"issue": 1.5}, {"issue": nil}, {"max_age_ms": 0}, {"scope": obj{"read": []string{}, "write": []string{}}}, {"scope": nil}, {"token": "x"}, {"required": "x"}} {
		if _, _, err := c.run("packet", "--request", (cli{t, t.TempDir()}).request(over), "--recording", log); wire.CodeOf(err) != "bad_request" {
			t.Error(i, err)
		}
	}
	for i, over := range []obj{{"required": []obj{{"name": "Check"}}}, {"required": []obj{{"name": "Check", "workflow": "ci.yml"}}}, {"required": []obj{{"workflow": ciFile}}}} {
		if _, _, err := c.run("packet", "--request", (cli{t, t.TempDir()}).request(over), "--recording", log); wire.CodeOf(err) != "bad_required_check" {
			t.Error(i, err)
		}
	}
	bad := c.file("own.json", obj{"schema": "x", "paths": []any{}})
	if _, _, err := c.run("packet", "--request", (cli{t, t.TempDir()}).request(obj{"ownership": bad}), "--recording", log, "--at", planTime); wire.CodeOf(err) != "bad_ownership" {
		t.Error(err)
	}
	code, out, err := c.run("packet", "--recording", log, "--at", "2026-01-05T00:00:00Z", "--request", good)
	if code != 3 || err != nil || !strings.Contains(out, "stale_snapshot") {
		t.Error("a blocked packet is printed with the exit code of a refusal", code, err)
	}
}

func TestAStoredSnapshotIsReadBackAsItIs(t *testing.T) {
	t.Parallel()
	s := snapOf(t, mkWorld(pulls(mkPull(1), mkPull(2))))
	b, err := wire.Canonical(s)
	if err != nil {
		t.Fatal(err)
	}
	one, err := DecodeSnapshot(b)
	if err != nil {
		t.Fatal(err)
	}
	isSame(t, "one", one, s)
	many, err := DecodeSnapshots(fmt.Appendf(nil, "[%s,%s]", b, b))
	if err != nil || len(many) != 2 {
		t.Fatal(err)
	}
	for _, bad := range []string{"", "{}", "[]", "null", strings.Replace(string(b), "snapshot.v1", "snapshot.v2", 1), strings.Replace(string(b), `"moved"`, `"other"`, 1)} {
		_, err := DecodeSnapshot([]byte(bad))
		fails(t, bad, err, "bad_snapshot")
	}
	for _, bad := range []string{"null", "{}", "[{}]"} {
		_, err := DecodeSnapshots([]byte(bad))
		fails(t, bad, err, "bad_snapshot")
	}
}

// The type system does not stop a later change from adding a request that writes. This does.
func TestThePackageHasNoRequestThatWrites(t *testing.T) {
	t.Parallel()
	files, err := filepath.Glob("*.go")
	if err != nil {
		t.Fatal(err)
	}
	form := regexp.MustCompile(`http\.Method\w+|http\.(?:Post|PostForm|Get|Head|DefaultClient)\b|\.(?:Post|PostForm|Head)\(|http\.NewRequest\w*|"(?:POST|PUT|PATCH|DELETE)"`)
	var found []string
	for _, f := range files {
		if strings.HasSuffix(f, "_test.go") {
			continue
		}
		b, err := os.ReadFile(f)
		if err != nil {
			t.Fatal(err)
		}
		found = append(found, form.FindAllString(string(b), -1)...)
	}
	isSame(t, "requests", found, []string{"http.NewRequestWithContext", "http.MethodGet"})
}

// replayBenchmark replays a recording and builds its packet, as measure.mjs did.
func replayBenchmark(b *testing.B, size int) {
	var list []obj
	for i := range size {
		list = append(list, mkPull(i+100))
	}
	log := recordingOf(b, mkWorld(pulls(list...), func(w *fakeWorld) { w.pageSize = 20 }))
	raw, err := log.Bytes()
	if err != nil {
		b.Fatal(err)
	}
	if log, err = ReadRecording(raw); err != nil {
		b.Fatal(err)
	}
	want := ""
	for b.Loop() {
		s, err := collectFrom(log.Replay(), ask(), Options{})
		if err != nil {
			b.Fatal(err)
		}
		p, digest, err := BuildPacket(s, planAt(fakeAt))
		if err != nil || p.Status != "ready" || len(p.Gaps) != 0 || want != "" && digest != want {
			b.Fatal(err, p.BlockedBy, p.Gaps)
		}
		want = digest
	}
}

func BenchmarkReplay200(b *testing.B) { replayBenchmark(b, 200) }
func BenchmarkReplay400(b *testing.B) { replayBenchmark(b, 400) }

// liveBenchmark has 20 ms between a question and its answer, so it shows what parallel requests save.
func liveBenchmark(b *testing.B, size, workers int) {
	var list []obj
	for i := range size {
		list = append(list, mkPull(i+100))
	}
	inner := mkWorld(pulls(list...), func(w *fakeWorld) { w.pageSize = 100 }).transport(nil)
	for b.Loop() {
		if _, err := collectFrom(func(ctx context.Context, q Request) (Response, error) {
			if err := Sleep(ctx, 20*time.Millisecond); err != nil {
				return Response{}, err
			}
			return inner(ctx, q)
		}, ask(), Options{Workers: workers}); err != nil {
			b.Fatal(err)
		}
	}
}

func BenchmarkLive50OneWorker(b *testing.B)     { liveBenchmark(b, 50, 1) }
func BenchmarkLive50EightWorkers(b *testing.B)  { liveBenchmark(b, 50, 8) }
func BenchmarkLive100EightWorkers(b *testing.B) { liveBenchmark(b, 100, 8) }
