// Package githubsnapshot reads public GitHub metadata and turns it into an immutable, read-only plan for one issue.
//
// Nothing here can write. A Transport carries no method, the live one sends only GET, and every address is checked
// against a fixed list of metadata endpoints. Logs, contents, comments and downloads are not on the list.
package githubsnapshot

import (
	"cmp"
	"context"
	"encoding/json/jsontext"
	json "encoding/json/v2"
	"errors"
	"net/url"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

const host = "https://api.github.com"

var (
	repoForm  = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_][A-Za-z0-9._-]{0,99}$`)
	endpoints = regexp.MustCompile(`^(?:|/git/ref/heads/[\w./-]+|/git/commits/[0-9a-f]{40}|/issues/\d+|/pulls|/pulls/\d+|/pulls/\d+/files|/commits/[0-9a-f]{40}/check-runs|/actions/runs|/actions/runs/\d+/jobs|/actions/runs/\d+/artifacts)$`)
	queryForm = regexp.MustCompile(`^[\w.~:%+=&-]*$`)
	params    = []string{"state", "per_page", "page", "filter", "head_sha", "after", "before"}
	numbered  = regexp.MustCompile(`^/repositories/(\d{1,15})(/.*)$`)
)

// Request asks for one address. It has no method, because there is only one.
type Request struct {
	URL     string
	Headers map[string]string
	order   []int // the place of this request in the order of a reader that asks one thing at a time
}

// Response is an answer. At is the time when GitHub gave it.
type Response struct {
	Status  int
	Headers map[string]string
	Body    string
	At      string
}

// Transport answers a request. It must be safe for concurrent use.
type Transport func(context.Context, Request) (Response, error)

type cached struct{ etag, body, link string }

// Cache holds earlier answers for conditional requests. The zero value is ready.
type Cache struct {
	mu sync.Mutex
	m  map[string]cached
}

func (c *Cache) get(url string) (cached, bool) {
	if c == nil {
		return cached{}, false
	}
	c.mu.Lock()
	defer c.mu.Unlock()
	e, ok := c.m[url]
	return e, ok
}

func (c *Cache) set(url string, e cached) {
	c.mu.Lock()
	defer c.mu.Unlock()
	if c.m == nil {
		c.m = map[string]cached{}
	}
	c.m[url] = e
}

// Options tune a client. A zero field takes its default.
type Options struct {
	Cache    *Cache
	MaxPages int // pages of one list, 30
	Workers  int // requests at the same time, 8
}

type seen struct {
	url, sum, at string
	status       int
}

// Client reads one public repository. Use it for one snapshot.
type Client struct {
	repo, root string
	send       Transport
	cache      *Cache
	maxPages   int
	workers    int
	slots      chan struct{}
	limited    atomic.Pointer[wire.Error] // set by the first rate limit. No request follows it
	id         atomic.Int64               // the number of the repository, which GitHub uses in page links

	mu   sync.Mutex
	seen []seen
}

// NewClient makes a client for "owner/name".
func NewClient(repo string, t Transport, o Options) (*Client, error) {
	_, name, _ := strings.Cut(repo, "/")
	if !repoForm.MatchString(repo) || strings.Trim(name, ".") == "" {
		return nil, wire.Fail(wire.Usage, "bad_repo")
	}
	if o.Cache == nil {
		o.Cache = &Cache{}
	}
	o.MaxPages, o.Workers = cmp.Or(max(o.MaxPages, 0), 30), cmp.Or(max(o.Workers, 0), 8)
	return &Client{repo: repo, root: "/repos/" + repo, send: t, cache: o.Cache, maxPages: o.MaxPages, workers: o.Workers, slots: make(chan struct{}, o.Workers)}, nil
}

// Repo is the repository of this client.
func (c *Client) Repo() string { return c.repo }

var errEndpoint = wire.Fail(wire.Refused, "endpoint_not_allowed")

// check turns a path of this repository or a full address into the address to ask. It normalizes nothing: what is not
// already in the plain form is refused, so what was checked is what is sent.
func (c *Client) check(value string) (string, error) {
	path, full := strings.CutPrefix(value, host)
	if !strings.HasPrefix(path, "/") {
		return "", errEndpoint
	}
	path, query, asks := strings.Cut(path, "?")
	if m := numbered.FindStringSubmatch(path); full && m != nil {
		// GitHub can name the repository by its number in page links. The request still uses its name.
		if id := c.id.Load(); id == 0 || m[1] != strconv.FormatInt(id, 10) {
			return "", errEndpoint
		}
		path = c.root + m[2]
	}
	if len(path) < len(c.root) || !sameName(path[:len(c.root)], c.root) || strings.Contains(path, "..") || !endpoints.MatchString(path[len(c.root):]) || !queryForm.MatchString(query) {
		return "", errEndpoint
	}
	values, err := url.ParseQuery(query)
	if err != nil {
		return "", errEndpoint
	}
	for k := range values {
		if !slices.Contains(params, k) {
			return "", errEndpoint
		}
	}
	if asks {
		path += "?" + query
	}
	return host + path, nil
}

// sameName compares repository names. GitHub ignores the letter case in them.
func sameName(a, b string) bool { return strings.ToLower(a) == strings.ToLower(b) } //nolint:staticcheck // EqualFold also takes other letters for s and k

// place is a position in the order of a reader that asks one thing at a time. Each parallel branch has its own.
// Recordings are sorted by it, so they do not depend on which answer came first.
type place struct {
	at []int
	n  int
}

type placeKey struct{}

func branch(ctx context.Context, i int) context.Context {
	p, _ := ctx.Value(placeKey{}).(*place)
	return context.WithValue(ctx, placeKey{}, &place{at: append(slices.Clip(p.at), p.n, i)})
}

func next(ctx context.Context) []int {
	p, _ := ctx.Value(placeKey{}).(*place)
	p.n++
	return append(slices.Clip(p.at), p.n-1)
}

// step ends a group of parallel branches, so that what follows sorts behind them.
func step(ctx context.Context) {
	p, _ := ctx.Value(placeKey{}).(*place)
	p.n++
}

// each runs fn for 0 to n-1 with at most workers at a time and returns the failure with the lowest index, which is the
// one that a loop would have met. A failure stops everything behind it.
func each(ctx context.Context, workers, n int, fn func(context.Context, int) error) error {
	defer step(ctx)
	var (
		mu      sync.Mutex
		wg      sync.WaitGroup
		started int
		first   = n
		err     error
		stop    = make([]context.CancelFunc, n)
	)
	for range min(workers, n) {
		wg.Go(func() {
			for {
				mu.Lock()
				i := started
				if i >= first {
					mu.Unlock()
					return
				}
				started++
				one, cancel := context.WithCancel(branch(ctx, i))
				stop[i] = cancel
				mu.Unlock()
				e := fn(one, i)
				cancel()
				mu.Lock()
				if e != nil && i < first {
					first, err = i, e
					for _, s := range stop[i+1:] {
						if s != nil {
							s()
						}
					}
				}
				mu.Unlock()
			}
		})
	}
	wg.Wait()
	return err
}

func lower(h map[string]string) map[string]string {
	out := make(map[string]string, len(h))
	for k, v := range h {
		out[strings.ToLower(k)] = v
	}
	return out
}

var number = regexp.MustCompile(`^[0-9]{1,15}$`)

var errCancelled = wire.Fail(wire.Unavailable, "cancelled")

// exchange sends one request within the limit of requests at the same time.
func (c *Client) exchange(ctx context.Context, req Request) (Response, error) {
	select {
	case c.slots <- struct{}{}:
	case <-ctx.Done():
		return Response{}, errCancelled
	}
	defer func() { <-c.slots }()
	if ctx.Err() != nil {
		return Response{}, errCancelled
	}
	if e := c.limited.Load(); e != nil {
		return Response{}, e
	}
	r, err := c.send(ctx, req)
	if ctx.Err() != nil {
		return Response{}, errCancelled
	}
	if err != nil {
		return Response{}, err
	}
	if _, ok := wire.UTCMillis(r.At); !ok {
		return Response{}, wire.Fail(wire.Usage, "response_without_time")
	}
	// A limit is a refusal to answer. It is never an empty answer, and nobody waits and retries here.
	h := lower(r.Headers)
	_, wait := h["retry-after"]
	if r.Status == 429 || r.Status == 403 && (wait || h["x-ratelimit-remaining"] == "0") {
		detail := ""
		if number.MatchString(h["x-ratelimit-reset"]) {
			detail = "resets at " + h["x-ratelimit-reset"]
		}
		e := wire.Fail(wire.Unavailable, "rate_limited", detail)
		c.limited.CompareAndSwap(nil, e)
		return Response{}, e
	}
	r.Headers = h
	return r, nil
}

func isLimit(err error) bool { return wire.CodeOf(err) == "rate_limited" }

// isStop is true for a failure that ends the whole snapshot and not only one list.
func isStop(ctx context.Context, err error) bool { return isLimit(err) || ctx.Err() != nil }

var errShape = wire.Fail(wire.Unavailable, "unexpected_shape")

// decode reads an answer. Members that we do not know are normal in an answer of GitHub.
func decode(body []byte, into any) error {
	err := json.Unmarshal(body, into)
	if err == nil {
		return nil
	}
	if syntax := new(jsontext.SyntacticError); errors.As(err, &syntax) || !jsontext.Value(body).IsValid() {
		return wire.Fail(wire.Unavailable, "bad_json")
	}
	return errShape
}

type fetched struct{ link, digest string }

// fetch asks for an address and decodes the answer, binding it to the response bytes.
func (c *Client) fetch(ctx context.Context, address string, into any) (fetched, error) {
	address, err := c.check(address)
	if err != nil {
		return fetched{}, err
	}
	old, known := c.cache.get(address)
	req := Request{URL: address, Headers: map[string]string{"accept": "application/vnd.github+json", "x-github-api-version": "2022-11-28"}, order: next(ctx)}
	if known {
		req.Headers["if-none-match"] = old.etag
	}
	r, err := c.exchange(ctx, req)
	if err != nil {
		return fetched{}, err
	}
	link := r.Headers["link"]
	switch r.Status {
	case 200:
	case 304:
		if !known {
			return fetched{}, wire.Fail(wire.Unavailable, "not_modified_without_cache")
		}
		r.Body, link = old.body, old.link
	case 404, 410:
		return fetched{}, wire.Fail(wire.Unavailable, "not_found")
	default:
		return fetched{}, wire.Fail(wire.Unavailable, "unexpected_status", strconv.Itoa(r.Status))
	}
	body := []byte(r.Body)
	err = decode(body, into)
	if err != nil && wire.CodeOf(err) == "bad_json" {
		return fetched{}, err
	}
	if tag := r.Headers["etag"]; r.Status == 200 && tag != "" {
		c.cache.set(address, cached{tag, r.Body, link})
	}
	sum := wire.SHA256Hex(body)
	c.mu.Lock()
	c.seen = append(c.seen, seen{address, sum, r.At, r.Status})
	c.mu.Unlock()
	return fetched{link, sum}, err
}

// get reads one object of the repository.
func (c *Client) get(ctx context.Context, path string, into any) error {
	_, err := c.fetch(ctx, c.root+path, into)
	return err
}

// key identifies a row. GitHub uses numbers, and a name when there is no number.
type key string

func (k *key) UnmarshalJSON(b []byte) error {
	if jsontext.Value(b).Kind() == '"' {
		var s string
		err := json.Unmarshal(b, &s)
		*k = key(s)
		return err
	}
	*k = ""
	if jsontext.Value(b).Kind() != 'n' {
		*k = key(b)
	}
	return nil
}

// row is an entry of a list. ok is false when a field that decides something is missing.
type row interface {
	rowID() string
	ok() bool
}

// rows is a list that was read page by page. An incomplete list is unknown, not empty.
type rows[T any] struct {
	items    []T
	complete bool
	reason   string // why it is not complete
}

func linkNext(header string) string {
	for header != "" {
		part := header
		if at := partEnd.FindStringIndex(header); at != nil {
			part, header = header[:at[0]], header[at[1]-1:]
		} else {
			header = ""
		}
		if m := nextForm.FindStringSubmatch(part); m != nil {
			return m[1]
		}
	}
	return ""
}

var partEnd, nextForm = regexp.MustCompile(`,\s*<`), regexp.MustCompile(`^<([^>]+)>\s*;.*\brel="next"`)

// readPage reads one page. A page that is not a list of usable rows is a failure with the code unexpected_shape.
func readPage[T row](ctx context.Context, c *Client, address, member string) (page []T, total *int64, answer fetched, err error) {
	var body jsontext.Value
	if answer, err = c.fetch(ctx, address, &body); err != nil {
		return nil, nil, fetched{}, err
	}
	if member != "" {
		var o map[string]jsontext.Value
		if decode(body, &o) != nil {
			return nil, nil, fetched{}, errShape
		}
		body = o[member]
		var n int64
		if o["total_count"].Kind() == '0' && json.Unmarshal(o["total_count"], &n) == nil {
			total = &n
		}
	}
	if body.Kind() != '[' || decode(body, &page) != nil || slices.ContainsFunc(page, func(r T) bool { return !r.ok() }) {
		return nil, nil, fetched{}, errShape
	}
	return page, total, answer, nil
}

func ids[T row](page []T) []string {
	out := make([]string, len(page))
	for i, r := range page {
		out[i] = r.rowID()
	}
	return out
}

// pageScope binds a pagination link to its collection and fixed filters. Only the cursor may change.
func pageScope(address string) (scope string, page int64, err error) {
	u, _ := url.Parse(address) // check already validated the address and query
	q := u.Query()
	if given := q["page"]; len(given) > 0 {
		page, err = strconv.ParseInt(given[0], 10, 64)
		if len(given) != 1 || err != nil || page < 1 || !number.MatchString(given[0]) || q.Has("after") || q.Has("before") {
			return "", 0, wire.Fail(wire.Refused, "pagination_scope_changed")
		}
	} else if !q.Has("after") && !q.Has("before") {
		page = 1
	}
	for _, cursor := range []string{"page", "after", "before"} {
		q.Del(cursor)
	}
	return strings.ToLower(u.Path) + "?" + q.Encode(), page, nil
}

// list reads all pages of a list. Pages come one after the other, because only a page names the next one.
func list[T row](ctx context.Context, c *Client, path, member string) (rows[T], error) {
	type visit struct {
		url, digest, next string
	}
	const changed = "list_changed_between_pages"
	var (
		out     rows[T]
		index   = map[string]int{}
		visited = map[string]bool{}
		pages   []visit
		total   *int64
		scope   string
		last    int64
	)
	for address := c.root + path; address != ""; {
		if len(pages) >= c.maxPages {
			out.reason = "page_limit"
			break
		}
		at, err := c.check(address)
		if err != nil {
			return out, err // a page link that leaves the repository
		}
		if visited[at] {
			out.reason = "pagination_loop"
			break
		}
		if len(pages) > 0 {
			if len(pages) == 1 {
				scope, last, err = pageScope(pages[0].url)
				if err != nil {
					return out, err
				}
			}
			actual, number, err := pageScope(at)
			if err != nil {
				return out, err
			}
			if actual != scope || (last != 0 && number != 0 && number != last+1) {
				return out, wire.Fail(wire.Refused, "pagination_scope_changed")
			}
			last = number
		}
		visited[at] = true
		page, n, answer, err := readPage[T](ctx, c, at, member)
		if errors.Is(err, errShape) {
			out.reason = "unexpected_shape"
			break
		} else if err != nil {
			if len(pages) == 0 || isStop(ctx, err) {
				return out, err
			}
			out.reason = "page_missing"
			break
		}
		if n != nil {
			if total != nil && *total != *n {
				out.reason = "total_changed"
			}
			total = n
		}
		names := ids(page)
		for i, r := range page {
			if k, twice := index[names[i]]; twice {
				out.items[k] = r
				out.reason = cmp.Or(out.reason, changed)
			} else {
				index[names[i]] = len(out.items)
				out.items = append(out.items, r)
			}
		}
		address = linkNext(answer.link)
		pages = append(pages, visit{at, answer.digest, address})
	}
	if out.reason == "" && total != nil && *total != int64(len(out.items)) {
		out.reason = "short_of_total"
	}
	// An entry that disappears moves the others forward, so one can slip between two pages. Then an earlier page looks different now.
	if out.reason == "" && total == nil {
		for _, p := range pages[:max(len(pages)-1, 0)] {
			_, _, answer, err := readPage[T](ctx, c, p.url, member)
			if err != nil && isStop(ctx, err) {
				return out, err
			}
			if err != nil || answer.digest != p.digest || linkNext(answer.link) != p.next {
				out.reason = changed
				break
			}
		}
	}
	out.complete = out.reason == ""
	return out, nil
}

// sources lists every address used so far with the digest of its latest answer, and the time of the oldest answer.
func (c *Client) sources() (rows []Source, observedAt string) {
	c.mu.Lock()
	defer c.mu.Unlock()
	// One address is never asked twice at the same time, so the last entry of an address is its latest answer.
	latest := map[string]string{}
	for _, s := range c.seen {
		latest[s.url] = s.sum
		if observedAt == "" || wire.Compare(s.at, observedAt) < 0 {
			observedAt = s.at
		}
	}
	for u, sum := range latest {
		rows = append(rows, Source{u, sum})
	}
	slices.SortFunc(rows, func(a, b Source) int { return wire.Compare(a.URL, b.URL) })
	return rows, observedAt
}
