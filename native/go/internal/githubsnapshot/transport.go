package githubsnapshot

import (
	"cmp"
	"context"
	"encoding/json/jsontext"
	json "encoding/json/v2"
	"errors"
	"hash/fnv"
	"io"
	"maps"
	"mime"
	"net/http"
	"slices"
	"strconv"
	"strings"
	"sync"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// HTTPOptions configure the live transport. A zero field takes its default.
type HTTPOptions struct {
	Token    string            // empty reads anonymously
	Trip     http.RoundTripper // http.DefaultTransport
	Now      func() time.Time  // time.Now
	Timeout  time.Duration     // for one whole answer, 20 seconds
	MaxBytes int64             // for one answer, 64 MiB
}

var kept = []string{"etag", "link", "date", "retry-after", "x-ratelimit-remaining", "x-ratelimit-reset"}

var errNetwork = wire.Fail(wire.Unavailable, "network_error")

// HTTP is the live transport. It sends GET to one host and follows no redirect, so a token cannot leave the host.
// No failure repeats what the network layer said, because that text can hold an address or a header.
func HTTP(o HTTPOptions) Transport {
	if o.Trip == nil {
		o.Trip = http.DefaultTransport
	}
	if o.Now == nil {
		o.Now = time.Now
	}
	o.Timeout, o.MaxBytes = cmp.Or(o.Timeout, 20*time.Second), cmp.Or(o.MaxBytes, 64<<20)
	client := &http.Client{Transport: o.Trip, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	return func(ctx context.Context, q Request) (Response, error) {
		if !strings.HasPrefix(q.URL, host+"/") {
			return Response{}, wire.Fail(wire.Refused, "host_not_allowed")
		}
		ctx, cancel := context.WithTimeout(ctx, o.Timeout)
		defer cancel()
		req, err := http.NewRequestWithContext(ctx, http.MethodGet, q.URL, nil)
		if err != nil {
			return Response{}, errNetwork
		}
		for k, v := range q.Headers {
			req.Header.Set(k, v)
		}
		req.Header.Set("User-Agent", "dsi-reader")
		if o.Token != "" {
			req.Header.Set("Authorization", "Bearer "+o.Token)
		}
		res, err := client.Do(req)
		if err != nil {
			return Response{}, errNetwork
		}
		defer func() { _ = res.Body.Close() }()
		if res.StatusCode >= 300 && res.StatusCode < 400 && res.StatusCode != http.StatusNotModified {
			return Response{}, wire.Fail(wire.Unavailable, "network_error", "a redirect is not followed")
		}
		if res.StatusCode == http.StatusOK && !isJSON(res.Header.Get("Content-Type")) {
			return Response{}, wire.Fail(wire.Unavailable, "unexpected_content_type")
		}
		body, err := io.ReadAll(io.LimitReader(res.Body, o.MaxBytes+1))
		if err != nil {
			return Response{}, errNetwork // also an answer that ends before its stated length
		}
		if int64(len(body)) > o.MaxBytes {
			return Response{}, wire.Fail(wire.Unavailable, "response_too_large")
		}
		h := map[string]string{}
		for _, k := range kept {
			if v := res.Header.Values(k); len(v) > 0 {
				h[k] = strings.ToValidUTF8(strings.Join(v, ", "), "\ufffd")
			}
		}
		return Response{res.StatusCode, h, strings.ToValidUTF8(string(body), "\ufffd"), wire.FormatUTC(o.Now().UnixMilli())}, nil
	}
}

func isJSON(contentType string) bool {
	t, _, err := mime.ParseMediaType(contentType)
	return err == nil && (t == "application/json" || strings.HasPrefix(t, "application/") && strings.HasSuffix(t, "+json"))
}

// Backoff repeats a request after a passing failure. A rate limit is not one: it stops the snapshot.
type Backoff struct {
	Attempts  int                                        // in all, 3
	Base, Max time.Duration                              // the first wait, 500 ms, and the longest, 30 s
	Sleep     func(context.Context, time.Duration) error // a timer that ends with the context
}

// Sleep waits, or returns early when the context ends.
func Sleep(ctx context.Context, d time.Duration) error {
	t := time.NewTimer(d)
	defer t.Stop()
	select {
	case <-t.C:
		return nil
	case <-ctx.Done():
		return ctx.Err()
	}
}

// Retry asks again after a network error or an answer 500, 502, 503 or 504. Put it below Recording.Record, so that a
// recording holds only the answer that counted. Every request is a GET, so a repetition changes nothing at GitHub.
func Retry(inner Transport, b Backoff) Transport {
	b.Attempts, b.Base, b.Max = cmp.Or(max(b.Attempts, 0), 3), cmp.Or(b.Base, 500*time.Millisecond), cmp.Or(b.Max, 30*time.Second)
	if b.Sleep == nil {
		b.Sleep = Sleep
	}
	return func(ctx context.Context, q Request) (Response, error) {
		wait := b.Base
		for attempt := 1; ; attempt++ {
			r, err := inner(ctx, q)
			passing := err == nil && slices.Contains([]int{500, 502, 503, 504}, r.Status) || errors.Is(err, errNetwork) && err.Error() == errNetwork.Error()
			if !passing || attempt >= b.Attempts || ctx.Err() != nil {
				return r, err
			}
			d := min(wait, b.Max)
			d -= time.Duration(spread(q.URL, attempt) * float64(d) / 2)
			// GitHub can say how long. More than the longest wait means: not now.
			if s, e := strconv.ParseUint(lower(r.Headers)["retry-after"], 10, 32); e == nil {
				if asked := time.Duration(s) * time.Second; asked > b.Max {
					return r, err
				} else if asked > d {
					d = asked
				}
			}
			if b.Sleep(ctx, d) != nil {
				return Response{}, errCancelled
			}
			wait = min(wait*2, b.Max)
		}
	}
}

// spread is a number from 0 to 1 that depends only on the request, so parallel requests do not return at the same moment.
func spread(url string, attempt int) float64 {
	h := fnv.New32a()
	_, _ = io.WriteString(h, url+strconv.Itoa(attempt))
	return float64(h.Sum32()>>8) / (1 << 24)
}

// Exchange is one recorded answer. It holds no request header, so no credential can reach the file.
type Exchange struct {
	URL         string            `json:"url"`
	Conditional bool              `json:"conditional"`
	Revalidated bool              `json:"revalidated,omitzero"` // GitHub said "not modified", and this is the body it meant
	Status      int               `json:"status"`
	Headers     map[string]string `json:"headers"`
	Body        text              `json:"body"`
	At          string            `json:"at"`
}

// text also reads a body that was recorded as JSON and not as a string.
type text string

func (t *text) UnmarshalJSON(b []byte) error {
	if jsontext.Value(b).Kind() == '"' {
		var s string
		err := json.Unmarshal(b, &s)
		*t = text(s)
		return err
	}
	v := jsontext.Value(slices.Clone(b))
	if err := v.Compact(); err != nil {
		return err
	}
	*t = text(v)
	return nil
}

// Recording is every answer of one read, in the order of a reader that asks one thing at a time.
type Recording []Exchange

// ReadRecording reads a stored recording.
func ReadRecording(data []byte) (Recording, error) {
	var r Recording
	if err := json.Unmarshal(data, &r, json.RejectUnknownMembers(true)); err != nil || r == nil {
		return nil, wire.Fail(wire.Usage, "unreadable_input")
	}
	return r, nil
}

// Bytes is the stored form. It is not the canonical form: the members keep the order of the format.
func (r Recording) Bytes() ([]byte, error) {
	return json.Marshal([]Exchange(r), json.Deterministic(true))
}

// Cache gives the answers of a recording for conditional requests.
func (r Recording) Cache() *Cache {
	c := &Cache{}
	for _, e := range r {
		if tag := e.Headers["etag"]; e.Status == 200 && tag != "" {
			c.set(e.URL, cached{tag, string(e.Body), e.Headers["link"]})
		}
	}
	return c
}

// Replay answers from a recording, in order for each address. The last answer repeats. It never uses the network.
func (r Recording) Replay() Transport {
	queues := map[string][]Exchange{}
	for _, e := range r {
		queues[e.URL] = append(queues[e.URL], e)
	}
	var mu sync.Mutex
	return func(_ context.Context, q Request) (Response, error) {
		mu.Lock()
		defer mu.Unlock()
		l := queues[q.URL]
		if len(l) == 0 {
			return Response{}, wire.Fail(wire.Unavailable, "not_recorded")
		}
		if len(l) > 1 {
			queues[q.URL] = l[1:]
		}
		return Response{l[0].Status, l[0].Headers, string(l[0].Body), l[0].At}, nil
	}
}

type ordered struct {
	order []int
	e     Exchange
}

// Recorder collects the answers that a transport gives.
type Recorder struct {
	mu  sync.Mutex
	log []ordered
}

// Record passes requests on and keeps the answers. An answer "not modified" is kept with the body from the cache that
// it stands for, so that the new recording can be replayed alone.
func (l *Recorder) Record(inner Transport, cache *Cache) Transport {
	return func(ctx context.Context, q Request) (Response, error) {
		old, known := cache.get(q.URL)
		r, err := inner(ctx, q)
		if err != nil {
			return r, err
		}
		_, conditional := q.Headers["if-none-match"]
		e := Exchange{URL: q.URL, Conditional: conditional, Status: r.Status, Headers: maps.Clone(r.Headers), Body: text(r.Body), At: r.At}
		if r.Status == http.StatusNotModified && known {
			e.Conditional, e.Revalidated, e.Status, e.Headers, e.Body = true, true, 200, map[string]string{"etag": old.etag}, text(old.body)
			if old.link != "" {
				e.Headers["link"] = old.link
			}
		}
		l.mu.Lock()
		l.log = append(l.log, ordered{q.order, e})
		l.mu.Unlock()
		return r, nil
	}
}

// Recording is what was collected so far.
func (l *Recorder) Recording() Recording {
	l.mu.Lock()
	defer l.mu.Unlock()
	log := slices.Clone(l.log)
	slices.SortStableFunc(log, func(a, b ordered) int { return slices.Compare(a.order, b.order) })
	out := make(Recording, len(log))
	for i, o := range log {
		out[i] = o.e
	}
	return out
}
