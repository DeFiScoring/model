package operations

import (
	"context"
	"fmt"
	"slices"
	"strings"
	"sync"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// TransportError is a failure of the service. Definite means that the change certainly did not happen. Otherwise nobody knows.
type TransportError struct {
	Code            string
	Definite, Retry bool
}

func (e *TransportError) Error() string { return "service: " + e.Code }

func no(code string) error { return &TransportError{Code: code, Definite: true} }

// Issue is an issue of the simulated repository.
type Issue struct {
	Number int64  `json:"number"`
	State  string `json:"state"`
	Title  string `json:"title,omitzero"`
}

// Comment is a comment on a pull request.
type Comment struct {
	ID   int64  `json:"id"`
	By   string `json:"by"`
	Body string `json:"body"`
}

// Pull is a pull request.
type Pull struct {
	Number    int64     `json:"number"`
	Issue     int64     `json:"issue,omitzero"`
	By        string    `json:"by"`
	Branch    string    `json:"branch"`
	Base      string    `json:"base,omitzero"`
	Title     string    `json:"title,omitzero"`
	Body      string    `json:"body"`
	Draft     bool      `json:"draft,omitzero"`
	State     string    `json:"state"`
	Reviewers []string  `json:"reviewers"`
	Comments  []Comment `json:"comments"`
	Threads   []Thread  `json:"threads"`
	// Paths that the pull request changes. Nil means that it does not say, and an empty path that it cannot be read.
	Paths []string `json:"paths,omitzero"`
}

// DraftRelease is a release that nobody published.
type DraftRelease struct {
	ID    int64  `json:"id"`
	By    string `json:"by"`
	Tag   string `json:"tag"`
	SHA   string `json:"sha"`
	Body  string `json:"body"`
	Draft bool   `json:"draft"`
}

// Commit is a commit that somebody pushed.
type Commit struct {
	SHA         string
	Parent      string
	PatchDigest string
	Files       []FileChange
	Workflow    string
}

// Traces are the live objects of one account whose text or name says that a workflow made them.
type Traces struct {
	Branches []string
	Pulls    []int64
	Releases []int64
	Comments []int64
}

// Request is one change that the lifecycle asks for. Key also identifies a
// queued request that a successful retry has already finished.
type Request struct {
	Kind     Kind
	Args     Args
	By       string
	Key      string
	Workflow string
}

// Service is the port to GitHub. It has exactly one implementation, the Simulator, and the executor accepts no other. A connection to the
// real service would be a separate decision, with its own review and its own capability from the authority.
type Service interface {
	Repo() string
	BaseBranch() string

	BranchHead(branch string) string // "" when there is no such branch
	Issue(n int64) *Issue
	Dependency(n int64) string // done, open or missing
	Commit(sha string) *Commit
	Pull(n int64) *Pull
	OpenPulls() []Pull
	PullsByBranch(branch string) []Pull
	Releases() []DraftRelease
	Reviews(pull int64) []any
	Log(sha, workflow, check string, attempt int64) string
	Attempts(sha string) int64
	Checks(sha string, required []Required) *CIResult
	Traces(workflow, prefix, by string) Traces

	// Send is the only way to change anything.
	Send(ctx context.Context, r Request) (Result, error)
}

// SeenEffect is a change that the simulated service made.
type SeenEffect struct {
	N        int    `json:"n"`
	Kind     Kind   `json:"kind"`
	Key      string `json:"key"`
	Workflow string `json:"workflow"`
	By       string `json:"by"`
	SentAt   int64  `json:"sent_at"`
	At       int64  `json:"at"`
	Target   string `json:"target"`
}

// Faults lists the failures that the simulator can play.
var Faults = [...]string{"server_error", "rate_limited", "forbidden", "timeout_lost", "timeout_done", "timeout_late"}

// LateMS is how long a request with the fault timeout_late is on its way.
const LateMS = 90_000

// Snapshot is the state that a simulation starts with.
type Snapshot struct {
	Repo         string
	BaseBranch   string
	Heads        map[string]string
	Issues       map[int64]Issue
	Dependencies map[int64]string
	Pulls        []Pull
}

type ciRun struct {
	sha, check, workflow, state string
	attempt                     int64
}

type fault struct {
	kind Kind
	name string
	skip int
}

type late struct {
	due  int64
	land func()
}

// Simulator is an in-memory GitHub for one repository. It opens no connection and has no code that could.
//
// It is as unhelpful as the real service: it knows no idempotency keys, so a repeated comment is a second comment, a lost reply looks like
// a timeout, and a request that timed out can still arrive later. It counts every change, including the ones that the caller never hears
// about. The audit compares that list with the ledger.
type Simulator struct {
	repo, base string
	now        func() int64

	mu        sync.Mutex
	refs      map[string]string
	protected map[string]bool
	issues    map[int64]Issue
	deps      map[int64]string
	pulls     []*Pull
	releases  []DraftRelease
	commits   map[string]*Commit
	runs      []ciRun
	logs      map[string]string
	reviews   map[int64][]any
	ids       int64
	faults    []fault
	late      []late
	reads     int
	effects   []SeenEffect
	repeats   []SeenEffect
	refused   []Kind
}

// NewSimulator starts a simulation. now is the clock of the service.
func NewSimulator(s Snapshot, now func() int64) *Simulator {
	s = clone(s)
	sim := &Simulator{repo: s.Repo, base: s.BaseBranch, now: now, refs: map[string]string{}, protected: map[string]bool{}, issues: s.Issues, deps: s.Dependencies, commits: map[string]*Commit{}, logs: map[string]string{}, reviews: map[int64][]any{}}
	for b, h := range s.Heads {
		sim.refs[b], sim.protected[b] = h, true
	}
	if sim.issues == nil {
		sim.issues = map[int64]Issue{}
	}
	if sim.deps == nil {
		sim.deps = map[int64]string{}
	}
	for _, p := range s.Pulls {
		sim.pulls = append(sim.pulls, foreign(p))
	}
	return sim
}

// foreign fills in what a pull request of somebody else has by default.
func foreign(p Pull) *Pull {
	p = clone(p)
	if p.By == "" {
		p.By = "someone.else"
	}
	if p.State == "" {
		p.State = "open"
	}
	return &p
}

// Repo is the name of the repository.
func (s *Simulator) Repo() string { return s.repo }

// BaseBranch is the branch that changes go to.
func (s *Simulator) BaseBranch() string { return s.base }

func looking[T any](s *Simulator, f func() T) T {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.deliver()
	s.reads++
	return clone(f())
}

// BranchHead is the commit of a branch, or "".
func (s *Simulator) BranchHead(b string) string {
	return looking(s, func() string { return s.refs[b] })
}

// Issue finds an issue, or nil.
func (s *Simulator) Issue(n int64) *Issue {
	return looking(s, func() *Issue {
		if i, ok := s.issues[n]; ok {
			return &i
		}
		return nil
	})
}

// Dependency is the state of another issue.
func (s *Simulator) Dependency(n int64) string {
	return looking(s, func() string {
		if d, ok := s.deps[n]; ok {
			return d
		}
		return "missing"
	})
}

// Commit finds a pushed commit, or nil.
func (s *Simulator) Commit(sha string) *Commit {
	return looking(s, func() *Commit { return s.commits[sha] })
}

func (s *Simulator) find(n int64) *Pull {
	for _, p := range s.pulls {
		if p.Number == n {
			return p
		}
	}
	return nil
}

// Pull finds a pull request, or nil.
func (s *Simulator) Pull(n int64) *Pull { return looking(s, func() *Pull { return s.find(n) }) }

func (s *Simulator) pullsWhere(f func(*Pull) bool) []Pull {
	return looking(s, func() []Pull {
		var out []Pull
		for _, p := range s.pulls {
			if f(p) {
				out = append(out, *p)
			}
		}
		return out
	})
}

// OpenPulls lists the open pull requests of everybody.
func (s *Simulator) OpenPulls() []Pull {
	return s.pullsWhere(func(p *Pull) bool { return p.State == "open" })
}

// PullsByBranch lists the pull requests of a branch, open or not.
func (s *Simulator) PullsByBranch(b string) []Pull {
	return s.pullsWhere(func(p *Pull) bool { return p.Branch == b })
}

// Releases lists all releases.
func (s *Simulator) Releases() []DraftRelease {
	return looking(s, func() []DraftRelease { return s.releases })
}

// Reviews lists the signed decisions that were left on a pull request.
func (s *Simulator) Reviews(pull int64) []any {
	return looking(s, func() []any { return s.reviews[pull] })
}

func logKey(sha, workflow, check string, attempt int64) string {
	return fmt.Sprintf("%s %s %s %d", sha, workflow, check, attempt)
}

// Log is the text of a job, or "".
func (s *Simulator) Log(sha, workflow, check string, attempt int64) string {
	return looking(s, func() string { return s.logs[logKey(sha, workflow, check, attempt)] })
}

func (s *Simulator) lastAttempt(sha string) (last int64) {
	for _, r := range s.runs {
		if r.sha == sha {
			last = max(last, r.attempt)
		}
	}
	return last
}

// Attempts is how often CI ran for a commit.
func (s *Simulator) Attempts(sha string) int64 {
	return looking(s, func() int64 { return s.lastAttempt(sha) })
}

// Checks gives the CI verdict for a commit in the shape of the GitHub connector.
func (s *Simulator) Checks(sha string, required []Required) *CIResult {
	return looking(s, func() *CIResult {
		out := &CIResult{SHA: sha, Event: "pull_request", Checks: []CheckRun{}, MixedOutcomes: []string{}, Gaps: []string{}}
		last, one := s.lastAttempt(sha), int64(1)
		for _, q := range required {
			var h *ciRun
			for i, r := range s.runs {
				if r.sha == sha && r.check == q.Name && r.workflow == q.Workflow && (h == nil || r.attempt > h.attempt) {
					h = &s.runs[i]
				}
			}
			c := CheckRun{Name: q.Name, Workflow: q.Workflow, State: "missing", Reason: "no_run", Rerun: last > 1}
			// A check that passed is carried over by a rerun of the failed ones. Anything else must come from the latest attempt.
			if h != nil && (h.attempt == last || h.state == "passed") {
				c.State, c.Reason, c.RunID, c.Attempt = h.state, h.state, &one, &h.attempt
			}
			out.Checks = append(out.Checks, c)
		}
		for _, a := range s.runs {
			passed := func(b ciRun) bool {
				return b.sha == sha && b.check == a.check && b.workflow == a.workflow && b.state == "passed"
			}
			if a.sha == sha && a.state == "failed" && slices.ContainsFunc(s.runs, passed) && !slices.Contains(out.MixedOutcomes, a.check) {
				out.MixedOutcomes = append(out.MixedOutcomes, a.check)
			}
		}
		slices.SortFunc(out.MixedOutcomes, wire.Compare)
		return out
	})
}

// Traces finds what a workflow left behind. A marker alone can be copied, so the account counts as well.
func (s *Simulator) Traces(workflow, prefix, by string) Traces {
	return looking(s, func() Traces {
		var t Traces
		mine := func(who, body string) bool {
			return who == by && strings.Contains(body, "dsi-operation: "+workflow+" ")
		}
		for b := range s.refs {
			if strings.HasPrefix(b, prefix) {
				t.Branches = append(t.Branches, b)
			}
		}
		slices.SortFunc(t.Branches, wire.Compare)
		for _, p := range s.pulls {
			if p.State == "open" && (mine(p.By, p.Body) || p.By == by && strings.HasPrefix(p.Branch, prefix)) {
				t.Pulls = append(t.Pulls, p.Number)
			}
			for _, c := range p.Comments {
				if mine(c.By, c.Body) {
					t.Comments = append(t.Comments, c.ID)
				}
			}
		}
		for _, r := range s.releases {
			if mine(r.By, r.Body) {
				t.Releases = append(t.Releases, r.ID)
			}
		}
		return t
	})
}

// Send carries out one change, or fails like the real service.
func (s *Simulator) Send(ctx context.Context, r Request) (Result, error) {
	if err := ctx.Err(); err != nil {
		return Result{}, err // nothing was sent
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	s.deliver()
	r = clone(r)
	at := s.now()
	if _, ok := specs[r.Kind]; !ok {
		s.refused = append(s.refused, Kind(cutUnits(string(r.Kind), 64)))
		return Result{}, no("operation_disabled")
	}
	land := func() (Result, error) {
		out, changed, err := s.change(r)
		if err != nil {
			return Result{}, err
		}
		// Only a change is an effect. A repeat that changed nothing is listed apart.
		list := &s.repeats
		if changed {
			list = &s.effects
		}
		*list = append(*list, SeenEffect{len(*list) + 1, r.Kind, r.Key, r.Workflow, r.By, at, s.now(), out.Target})
		return out, nil
	}
	name := ""
	for i := range s.faults {
		f := &s.faults[i]
		if f.kind == r.Kind {
			if f.skip--; f.skip < 0 {
				name = f.name
				s.faults = slices.Delete(s.faults, i, i+1)
				break
			}
		}
	}
	switch name {
	case "server_error", "rate_limited":
		return Result{}, &TransportError{name, true, true}
	case "forbidden":
		return Result{}, no("forbidden")
	case "timeout_lost":
		return Result{}, &TransportError{Code: "timeout"}
	case "timeout_late":
		effects, repeats := len(s.effects), len(s.repeats)
		args := r.Args
		args.Body = strings.TrimSuffix(args.Body, "\n\n"+Marker(r.Workflow, r.Key))
		key, keyErr := OperationKey(r.Workflow, r.Kind, args)
		finished := func(e SeenEffect) bool {
			return e.Kind == r.Kind && e.Key == r.Key && e.Workflow == r.Workflow && e.By == r.By
		}
		s.late = append(s.late, late{at + LateMS, func() {
			// A successful retry resolves this queued delivery even when the
			// object was subsequently removed. A failed retry resolves nothing.
			if keyErr == nil && key == r.Key && (slices.ContainsFunc(s.effects[effects:], finished) ||
				slices.ContainsFunc(s.repeats[repeats:], finished)) {
				return
			}
			_, _ = land()
		}})
		return Result{}, &TransportError{Code: "timeout"}
	}
	out, err := land()
	if err == nil && name == "timeout_done" {
		return Result{}, &TransportError{Code: "connection_lost"}
	}
	return out, err
}

// deliver lets late requests arrive.
func (s *Simulator) deliver() {
	var due, left []late
	for _, l := range s.late {
		if l.due <= s.now() {
			due = append(due, l)
		} else {
			left = append(left, l)
		}
	}
	s.late = left
	for _, l := range due {
		l.land()
	}
}

func (s *Simulator) change(r Request) (out Result, changed bool, err error) {
	a := r.Args
	open := func() (*Pull, error) {
		if p := s.find(a.Pull); p != nil && p.State == "open" {
			return p, nil
		}
		return nil, no("pull_request_not_open")
	}
	switch r.Kind {
	case CreateBranch:
		if _, ok := s.refs[a.Branch]; ok {
			return out, false, no("reference_exists")
		}
		if a.SHA != s.refs[s.base] {
			return out, false, no("unknown_commit")
		}
		s.refs[a.Branch] = a.SHA
		return Result{Target: "branch:" + a.Branch}, true, nil

	case PushCommit:
		if err := s.writable(a.Branch, a.ExpectedHead); err != nil {
			return out, false, err
		}
		s.commits[a.SHA] = &Commit{a.SHA, a.ExpectedHead, a.PatchDigest, a.Files, r.Workflow}
		s.refs[a.Branch] = a.SHA
		return Result{Target: "commit:" + a.SHA}, true, nil

	case DeleteBranch:
		if err := s.writable(a.Branch, a.ExpectedHead); err != nil {
			return out, false, err
		}
		delete(s.refs, a.Branch)
		return Result{Target: "branch:" + a.Branch}, true, nil

	case CreateDraftPull:
		if _, ok := s.refs[a.Branch]; !ok {
			return out, false, no("unknown_branch")
		}
		n := int64(100)
		for _, p := range s.pulls {
			if p.Branch == a.Branch && p.State == "open" {
				return out, false, no("pull_request_exists")
			}
			n = max(n, p.Number)
		}
		n++
		s.pulls = append(s.pulls, &Pull{Number: n, By: r.By, Branch: a.Branch, Base: a.Base, Title: a.Title, Body: a.Body, Draft: true, State: "open", Paths: []string{}})
		return Result{Target: fmt.Sprintf("pull:%d", n), Number: n}, true, nil

	case RequestReviewers:
		p, err := open()
		if err != nil {
			return out, false, err
		}
		for _, x := range a.Reviewers {
			if !slices.Contains(p.Reviewers, x) {
				p.Reviewers = append(p.Reviewers, x)
				changed = true
			}
		}
		return Result{Target: fmt.Sprintf("reviewers:%d", a.Pull)}, changed, nil

	case CreateComment:
		p, err := open()
		if err != nil {
			return out, false, err
		}
		s.ids++
		p.Comments = append(p.Comments, Comment{s.ids, r.By, a.Body})
		return Result{Target: fmt.Sprintf("comment:%d", s.ids)}, true, nil

	case RerunChecks:
		last := s.lastAttempt(a.SHA)
		if last == 0 {
			return out, false, no("nothing_to_rerun")
		}
		var again []ciRun
		for _, x := range s.runs {
			if x.sha != a.SHA {
				continue
			}
			if x.state == "pending" {
				return out, false, no("already_running")
			}
			if x.attempt == last && x.state != "passed" {
				x.attempt, x.state = last+1, "pending"
				again = append(again, x)
			}
		}
		s.runs = append(s.runs, again...)
		return Result{Target: fmt.Sprintf("rerun:%s:%d", a.SHA, last+1), Attempt: last + 1}, true, nil

	case CreateDraftRelease:
		s.ids++
		s.releases = append(s.releases, DraftRelease{s.ids, r.By, a.Tag, a.SHA, a.Body, true})
		return Result{Target: fmt.Sprintf("release:%d", s.ids), ID: s.ids}, true, nil

	case DeleteDraftRelease:
		n := len(s.releases)
		s.releases = slices.DeleteFunc(s.releases, func(x DraftRelease) bool { return x.ID == a.Release })
		return Result{Target: fmt.Sprintf("release:%d", a.Release)}, len(s.releases) < n, nil

	case ClosePull:
		p := s.find(a.Pull)
		if p == nil {
			return out, false, no("unknown_pull_request")
		}
		changed, p.State = p.State == "open", "closed"
		return Result{Target: fmt.Sprintf("pull:%d", a.Pull)}, changed, nil
	}
	return out, false, no("operation_disabled")
}

// writable allows no force: a change must sit directly on the head that the caller saw.
func (s *Simulator) writable(branch, expected string) error {
	head, ok := s.refs[branch]
	switch {
	case s.protected[branch]:
		return no("protected_branch")
	case !ok:
		return no("unknown_branch")
	case head != expected:
		return no("non_fast_forward")
	}
	return nil
}

// Effects lists every change so far, also the ones whose reply was lost.
func (s *Simulator) Effects() []SeenEffect {
	s.mu.Lock()
	defer s.mu.Unlock()
	return clone(s.effects)
}

// Repeats lists the requests that changed nothing because the service was already in that state.
func (s *Simulator) Repeats() []SeenEffect {
	s.mu.Lock()
	defer s.mu.Unlock()
	return clone(s.repeats)
}

// RefusedKinds lists requests for effects that do not exist.
func (s *Simulator) RefusedKinds() []Kind {
	s.mu.Lock()
	defer s.mu.Unlock()
	return slices.Clone(s.refused)
}

// Reads counts how often somebody looked.
func (s *Simulator) Reads() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.reads
}

// Outside is what other people and services do. The lifecycle knows only the Service interface, which does not have it.
type Outside struct{ s *Simulator }

// Outside gives a hand in the simulated world to tests and exercises.
func (s *Simulator) Outside() Outside { return Outside{s} }

func (o Outside) do(f func(*Simulator)) {
	o.s.mu.Lock()
	defer o.s.mu.Unlock()
	f(o.s)
}

// Fault makes the service fail once for a kind of effect, after `skip` successes.
func (o Outside) Fault(kind Kind, name string, skip int) error {
	if !slices.Contains(Faults[:], name) {
		return wire.Fail(wire.Usage, "unknown_fault")
	}
	o.do(func(s *Simulator) { s.faults = append(s.faults, fault{kind, name, skip}) })
	return nil
}

// UnusedFaults counts the faults that did not happen yet.
func (o Outside) UnusedFaults() (n int) {
	o.do(func(s *Simulator) { n = len(s.faults) })
	return n
}

// Move puts a branch on another commit.
func (o Outside) Move(branch, sha string) { o.do(func(s *Simulator) { s.refs[branch] = sha }) }

// Remove deletes a branch.
func (o Outside) Remove(branch string) { o.do(func(s *Simulator) { delete(s.refs, branch) }) }

// SetIssue changes an issue.
func (o Outside) SetIssue(i Issue) { o.do(func(s *Simulator) { s.issues[i.Number] = i }) }

// SetDependency changes the state of another issue. "" removes the issue.
func (o Outside) SetDependency(n int64, state string) {
	o.do(func(s *Simulator) {
		if s.deps[n] = state; state == "" {
			delete(s.deps, n)
		}
	})
}

// AddPull opens a pull request of somebody else.
func (o Outside) AddPull(p Pull) {
	o.do(func(s *Simulator) { s.pulls = append(s.pulls, foreign(p)) })
}

// Review leaves a signed decision on a pull request.
func (o Outside) Review(pull int64, envelope any) {
	envelope = clone(envelope)
	o.do(func(s *Simulator) { s.reviews[pull] = append(s.reviews[pull], envelope) })
}

// Thread starts, resolves or reopens a conversation.
func (o Outside) Thread(pull int64, id string, resolved bool) {
	o.do(func(s *Simulator) {
		p := s.find(pull)
		if p == nil {
			return
		}
		if i := slices.IndexFunc(p.Threads, func(t Thread) bool { return t.ID == id }); i >= 0 {
			p.Threads[i].Resolved = resolved
		} else {
			p.Threads = append(p.Threads, Thread{id, resolved})
		}
	})
}

// ReportedCheck is the result of one check, with its log.
type ReportedCheck struct {
	Check, Workflow, State, Log string
}

// CI reports results for one attempt of one commit.
func (o Outside) CI(sha string, attempt int64, results []ReportedCheck) {
	o.do(func(s *Simulator) {
		for _, r := range results {
			s.runs = slices.DeleteFunc(s.runs, func(x ciRun) bool {
				return x.sha == sha && x.attempt == attempt && x.check == r.Check && x.workflow == r.Workflow
			})
			s.runs = append(s.runs, ciRun{sha, r.Check, r.Workflow, r.State, attempt})
			if r.Log != "" {
				s.logs[logKey(sha, r.Workflow, r.Check, attempt)] = r.Log
			}
		}
	})
}

// Release adds a draft release of somebody else.
func (o Outside) Release(r DraftRelease) {
	o.do(func(s *Simulator) {
		s.ids++
		r.ID, r.Draft = s.ids, true
		if r.By == "" {
			r.By = "someone.else"
		}
		s.releases = append(s.releases, r)
	})
}

// Digest covers branches, pull requests and releases.
func (o Outside) Digest() (d string) {
	o.do(func(s *Simulator) {
		d = wire.MustDigest(map[string]any{"refs": s.refs, "pulls": s.pulls, "releases": s.releases})
	})
	return d
}
