//go:build intelligence && authority

package engineering_test

import (
	"bytes"
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"os/exec"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/bridge/servicetest"
	. "github.com/DeFiScoring/model/native/go/internal/engineering"
	"github.com/DeFiScoring/model/native/go/internal/engineering/evaluation"
	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/orchestration"
	"github.com/DeFiScoring/model/native/go/internal/planning"
	"github.com/DeFiScoring/model/native/go/internal/repair"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// These tests start the real Python program and the real authority (#114). A model is the only part that is played: a small server on
// this machine that speaks the protocol of llama.cpp and returns a fixed text.

// placesOf names the files of an authority as the settings of Python do.
func placesOf(w *servicetest.World) object {
	p := w.Process("worker")
	o := object{"program": p.Program}
	for i := 2; i < len(p.Args); i += 2 {
		o[strings.TrimPrefix(p.Args[i], "--")] = p.Args[i+1]
	}
	return o
}

// python is the interpreter that the real program runs with.
func python(t testing.TB, home, input string, args ...string) []byte {
	t.Helper()
	c := exec.CommandContext(t.Context(), filepath.Join(filepath.Dir(realProgram(t)), "python"), args...)
	c.Env, c.Dir, c.Stdin = []string{"DSI_HOME=" + home, "PYTHONDONTWRITEBYTECODE=1"}, "/", strings.NewReader(input)
	var problems bytes.Buffer
	c.Stderr = &problems
	out, err := c.Output()
	if err != nil {
		t.Fatal(err, problems.String())
	}
	return out
}

const role = "typescript-cloudflare-engineer"

// modelServer answers each request with the same text. It is no model.
type modelServer struct {
	*httptest.Server
	mu      sync.Mutex
	text    string
	name    string        // that it says it runs
	finish  string        // why it stopped
	tools   any           // that it wants to call
	hang    chan struct{} // closed at the first request, which then gets no answer
	prompts []string
}

func (m *modelServer) set(change func()) {
	m.mu.Lock()
	defer m.mu.Unlock()
	change()
}

func (m *modelServer) serve(w http.ResponseWriter, r *http.Request) {
	if r.URL.Path == "/health" {
		return
	}
	var q struct {
		Messages []Message `json:"messages"`
		Most     int       `json:"max_tokens"`
	}
	if r.URL.Path != "/v1/chat/completions" || json.NewDecoder(r.Body).Decode(&q) != nil {
		http.Error(w, "", http.StatusBadRequest)
		return
	}
	m.mu.Lock()
	m.prompts = append(m.prompts, q.Messages[len(q.Messages)-1].Content)
	text, name, finish, tools, hang := m.text, m.name, m.finish, m.tools, m.hang
	m.mu.Unlock()
	if hang != nil {
		close(hang)
		<-r.Context().Done()
		return
	}
	used := 20
	if finish == "length" {
		used = q.Most
	}
	delta := object{"content": text}
	if tools != nil {
		delta["tool_calls"] = tools
	}
	b, _ := json.Marshal(object{"model": name, "choices": []any{object{"delta": delta, "finish_reason": finish}}, "usage": object{"prompt_tokens": 100, "completion_tokens": used}})
	_, _ = fmt.Fprintf(w, "data: %s\n\ndata: [DONE]\n\n", b)
}

// desk is the real service with an authority, a session for the model and the settings of the operator.
type desk struct {
	*live
	world  *servicetest.World
	model  *modelServer
	caller bridge.Caller
	tokens string // of the session. It may never leave
}

func (d *desk) home() string { return d.env("DSI_HOME") }

// settings writes the file of the operator.
func (d *desk) settings(mode os.FileMode) string {
	at := filepath.Join(d.home(), "engineering.v1.json")
	f := write(d.t, at, canonical(d.t, object{"backend": filepath.Join(d.home(), "backend.json"), "authority": filepath.Join(d.home(), "authority.json"), "role": role}))
	if err := os.Chmod(f, mode); err != nil {
		d.t.Fatal(err)
	}
	return f
}

func newDesk(t testing.TB, passages ...passage) *desk {
	t.Helper()
	d := &desk{live: newLive(t, passages...), model: &modelServer{text: answer(nil), name: model.ID, finish: "stop"}}
	d.model.Server = httptest.NewServer(http.HandlerFunc(d.model.serve))
	t.Cleanup(d.model.Close)
	d.world = servicetest.New(t, func(p servicetest.Object) {
		p["principals"].(servicetest.Object)[servicetest.Writer.ID].(servicetest.Object)["roles"] = []string{servicetest.Writer.Role, role}
	})
	d.backend(true)
	places := placesOf(d.world)
	// The authority allows only the gateway and the model file that somebody pinned.
	pins := object{}
	if err := json.Unmarshal(must[[]byte](t)(os.ReadFile(places["tools"].(string))), &pins); err != nil {
		t.Fatal(err)
	}
	if err := json.Unmarshal(python(t, d.home(), "", "-m", "dsi_intelligence", "inference", "pin", filepath.Join(d.home(), "backend.json")), &pins); err != nil {
		t.Fatal(err)
	}
	write(t, places["tools"].(string), canonical(t, pins))
	const task = "task.model"
	s := must[bridge.Session](t)(d.world.Remote("worker").Open(t.Context(), bridge.Opening{Actor: bridge.Actor{ID: servicetest.Writer.ID, Role: role, Kind: "model"}, Purpose: "implement", Task: task, TTLMS: 600_000}))
	d.tokens = s.Token
	write(t, filepath.Join(d.home(), "authority.json"), canonical(t, with(places, "sessions", []any{object{"role": role, "actor": servicetest.Writer.ID, "purpose": "implement", "task_id": task, "session": s.Token}})))
	d.inference("enable")
	d.settings(0o600)
	c := must[*SourcesConfig](t)(ReadSources(canonical(t, d.config)))
	d.caller = must[bridge.Caller](t)(c.Connect(d.env, now, d.observe))
	return d
}

func (d *desk) backend(allowed bool) {
	write(d.t, filepath.Join(d.home(), "backend.json"), canonical(d.t, object{
		"allow_unqualified": allowed, "dialect": "llama.cpp", "endpoint": d.model.URL, "model_id": model.ID, "model_digest": model.Digest,
		"context_tokens": 32768, "max_output_tokens": 2048, "shared_bytes": 1, "own_bytes_per_token": 1, "memory_bytes": 1_000_000_000,
	}))
}

// inference is the switch of the operator.
func (d *desk) inference(action string) {
	d.t.Helper()
	python(d.t, d.home(), "", "-m", "dsi_intelligence", "inference", action)
}

func TestRealServiceAndAuthorityGiveACheckedPatch(t *testing.T) {
	t.Parallel()
	d := newDesk(t, passage{text: note}, passage{text: order}, passage{text: "Cached settings of a reader are private.", access: "programme-internal"})
	s := d.open(nil)
	p := &place{t: t, x: d.x, ready: prepared(t, but(d.x.Work, func(w *Work) { w.Evidence = d.collect(s, question) })), clock: newClock(), dir: t.TempDir(), fixture: evaluation.FixtureOf("kv_cache"), tokens: 60_000}
	m := model
	m.Passages = func(ctx context.Context, x *Dossier) ([]Passage, error) {
		usable, _, err := s.Current(ctx, x, d.x.Work.Clone)
		return usable, err
	}
	m.Actor = orchestration.Actor{ID: servicetest.Writer.ID, Role: role, Kind: "model"}
	b := p.open(func(o *WorkbenchOptions) {
		o.Writer = must[Writer](t)(ModelWriter(d.caller, m))
		o.Authority, o.Leases, o.Clock = d.world.Remote("worker"), d.world.Remote("worker"), servicetest.Now
		o.Actors = repair.Actors{Lead: orchestration.Actor(servicetest.Host), Writer: m.Actor, Verifier: orchestration.Actor(servicetest.Verifier), Security: orchestration.Actor(servicetest.Security)}
	})
	v := p.view("wf.one")
	v.Author = operations.Actor(m.Actor)
	done, r := both(t, b, v)
	if r.Result != "passed" {
		t.Fatal(text(r))
	}
	g := must[*Origin](t)(b.Origin(t.Context(), done)).Generation
	// The service cannot know that a server on this machine is a script, so it does not call the answer synthetic.
	if g == nil || g.Qualification != "unqualified" || g.Synthetic || g.ModelDigest != model.Digest || *g.TokensOut != 20 || !slices.Contains(g.Sources, d.records[note]) {
		t.Error(text(g))
	}
	if len(d.model.prompts) != 1 || !strings.Contains(d.model.prompts[0], note) || strings.Contains(d.model.prompts[0], order) || strings.Contains(d.model.prompts[0], "are private") {
		t.Error("the prompt has other sources:", d.model.prompts)
	}
	if last := d.calls[len(d.calls)-1]; last.Method != MethodPropose || last.Task != "task.one.r0" || last.Outcome != "ok" {
		t.Errorf("%+v", last)
	}
	d.nobodyLeft()
}

func TestRealServiceAndAuthorityRefuse(t *testing.T) {
	t.Parallel()
	d, p := newDesk(t, plain(note)...), modelPlace(t)
	n := 0
	stops := func(reason string, requests int, m Model) {
		t.Helper()
		n++
		before := len(d.model.prompts)
		b := p.open(func(o *WorkbenchOptions) { o.Writer = must[Writer](t)(ModelWriter(d.caller, m)) })
		name := fmt.Sprintf("n%d", n)
		_, err := b.Tools().Prepare(t.Context(), p.view("wf."+name))
		stuckWith(t, err, reason)
		if err != nil && strings.Contains(err.Error(), d.tokens) {
			t.Error("the token of the session left")
		}
		if x := must[*orchestration.Candidate](t)(b.Store().Candidate(t.Context(), "task."+name+".r0")); x != nil {
			t.Errorf("%s: something was sealed", reason)
		}
		if got := len(d.model.prompts) - before; got != requests {
			t.Errorf("%s: %d requests to the model, want %d", reason, got, requests)
		}
	}
	other := model
	other.Digest = strings.Repeat("1", 64)
	stops("model_backend_identity_mismatch", 0, other)
	for _, c := range []struct {
		reason, text, name, finish string
		tools                      any
	}{
		{"model_truncated", `{"status":"patch","edits":[`, "", "length", nil},
		{"model_malformed_output", "I changed the file.", "", "", nil},
		{"model_schema_mismatch", `{"status":"patch"}`, "", "", nil},
		{"model_abstained", answer(object{"status": "abstain", "edits": []any{}}), "", "", nil},
		{"model_edit_does_not_fit", answer(object{"edits": []any{with(fix, "find", "nothing like this")}}), "", "", nil},
		{"model_backend_identity_mismatch", "", "another", "", nil},
		{"model_asked_for_a_tool", "", "", "", []any{object{"index": 0, "function": object{"name": "shell", "arguments": "{}"}}}},
	} {
		d.model.set(func() {
			d.model.text, d.model.name, d.model.finish, d.model.tools = or(c.text, answer(nil)), or(c.name, model.ID), or(c.finish, "stop"), c.tools
		})
		stops(c.reason, 1, model)
	}
	d.model.set(func() { d.model.text, d.model.name, d.model.finish, d.model.tools = answer(nil), model.ID, "stop", nil })
	d.settings(0o644)
	stops("model_authority_file_not_private", 0, model)
	d.settings(0o600)
	d.backend(false)
	stops("model_no_model_is_qualified", 0, model)
	d.backend(true)
	d.inference("stop")
	stops("model_halted", 0, model)
	d.inference("enable")
	d.world.Halt()
	stops("model_policy_denied", 0, model)
	d.nobodyLeft()
}

func TestRealServiceStopsAModelWithItsCaller(t *testing.T) {
	t.Parallel()
	d, p := newDesk(t, plain(note)...), modelPlace(t)
	d.model.hang = make(chan struct{})
	ctx, stop := context.WithCancel(t.Context())
	defer stop()
	go func() {
		<-d.model.hang
		stop()
	}()
	b := p.open(func(o *WorkbenchOptions) { o.Writer = must[Writer](t)(ModelWriter(d.caller, model)) })
	from := time.Now()
	if files, err := b.Tools().Prepare(ctx, p.view("wf.one")); err == nil || files != nil {
		t.Error(files, err)
	}
	if last := d.calls[len(d.calls)-1]; last.Code != "call_cancelled" || time.Since(from) > 30*time.Second {
		t.Errorf("%+v after %s", last, time.Since(from))
	}
	if c := must[*orchestration.Candidate](t)(b.Store().Candidate(t.Context(), "task.one.r0")); c != nil {
		t.Error("something was sealed")
	}
	d.nobodyLeft()
}

// notes are the memory of a test: real stores that the real program wrote.
type notes struct {
	*live
	world     *servicetest.World
	at        object
	decisions map[string]string
}

func newNotes(t testing.TB) *notes {
	t.Helper()
	n := &notes{newLive(t, plain(note)...), servicetest.New(t), object{}, map[string]string{}}
	for _, k := range []string{"attempts", "verified", "watermarks"} {
		n.at[k] = filepath.Join(n.dir, "memory", k)
		if err := os.MkdirAll(n.at[k].(string), 0o700); err != nil {
			t.Fatal(err)
		}
	}
	n.config["memory"] = n.at
	profile := placesOf(n.world)
	profile["schema"], profile["tool_list"] = "dsi.authority-host.v1", profile["tools"]
	delete(profile, "tools")
	n.authorityHost = write(t, filepath.Join(n.dir, "authority-host.json"), canonical(t, profile))
	return n
}

// admit writes one repair. Its three receipts are synthetic. A person of the test signs it, and the authority checks the signature.
// Without the authority the entry is only simulated. by changes who signs.
func (n *notes) admit(id, repo string, simulated bool, by servicetest.By) string {
	t := n.t
	t.Helper()
	const at = "2026-01-04T00:00:00Z"
	name := func(what string) string { return sum(what + id) }
	author := object{"id": servicetest.Writer.ID, "role": servicetest.Writer.Role, "kind": "model"}
	test := object{"check_id": "check.age", "argv": []any{"node", "--test", "test/age.test.mjs"}}
	receipt := func(kind, digest, outcome string) object {
		exit := map[string]int{"passed": 0, "failed": 1}[outcome]
		counts := object{"passed": 0, "failed": 0, "skipped": 0, "not_run": 0}
		counts[outcome] = 1
		return object{
			"schema": "dsi.receipt.v1", "id": "receipt." + kind, "task_id": "task.age", "subject": object{"kind": kind, "digest": digest}, "repo": repo, "base_sha": name("before")[:40],
			"author": author, "verifier": object{"id": servicetest.Verifier.ID, "role": servicetest.Verifier.Role, "kind": "tool"}, "independent": true,
			"checks": []any{object{"id": test["check_id"], "argv": test["argv"], "required": true, "outcome": outcome, "exit_code": exit, "output_digest": nil}},
			"counts": counts, "result": outcome, "input_digests": []any{}, "output_digests": []any{},
			"environment": object{"platform": "linux", "runtime": "node 22", "isolation": "none", "network": "unverified"}, "limitations": []any{}, "started_at": at, "finished_at": at,
		}
	}
	receipts := []any{receipt("task", name("task"), "failed"), receipt("patch", name("patch"), "passed"), receipt("replay", name("replay"), "passed")}
	experience := object{
		"schema": "dsi.experience.v1", "id": id, "kind": "repair", "task_id": "task.age", "repo": repo, "proposed_by": object{"id": servicetest.Writer.ID}, "scope": []any{"src/settings.mjs"},
		"counterevidence": []any{"Not for prices."}, "valid_from": "2025-01-01T00:00:00Z", "review_expires_at": "2099-01-01T00:00:00Z", "supersedes": nil, "parents": []any{n.records[note]},
		"body": object{
			"fingerprint": name("symptom"), "cause": object{"id": "cause.no-expiry", "text": "The entry never expires."}, "failed_attempts": []any{}, "pre_fix_sha": name("before")[:40],
			"post_fix_sha": name("after")[:40], "patch_digest": name("patch"), "test": test, "environment": object{"runtime": "node 22"}, "fixture_digest": name("replay"),
		},
	}
	digests := []any{}
	for _, r := range receipts {
		digests = append(digests, wire.MustDigest(r))
	}
	subject := wire.MustDigest(object{"schema": "dsi.experience-subject.v1", "experience": wire.MustDigest(experience), "receipts": digests})
	work := object{"purpose": "delivery", "actor": servicetest.Host.ID, "task_id": "task.memory", "issue": 123, "repo": repo, "revision": name("after")[:40]}
	q := bridge.DecisionRequest{
		Operation: "experience_admit", Audience: "memory", Purpose: "delivery", Actor: servicetest.Host.ID, Task: "task.memory", Issue: 123, Repo: repo, Revision: name("after")[:40],
		InputDigest: subject, Subject: bridge.Subject{Kind: "evidence", Digest: subject}, Authors: []string{servicetest.Writer.ID},
	}
	signed := n.world.Approve(q, by)
	statement := object{}
	if err := json.Unmarshal(servicetest.Payload(signed), &statement); err != nil {
		t.Fatal(err)
	}
	n.decisions[id] = statement["decision"].(object)["id"].(string)
	given := object{
		"exclusions": n.config["exclusions"], "release": n.config["release"], "memory": n.at, "authority": placesOf(n.world), "experience": experience, "receipts": receipts, "decision": signed,
		"context": work, "authors": []any{servicetest.Writer.ID},
	}
	if simulated {
		given["authority"], given["decision"] = nil, statement["decision"]
	}
	script := must[string](t)(filepath.Abs("testdata/admit_memory.py"))
	return strings.TrimSpace(string(python(t, n.env("DSI_HOME"), text(given), script)))
}

func (n *notes) lookup(s *Sources, repo string) (*planning.MemoryAnswer, error) {
	return s.Memory().Lookup(n.t.Context(), planning.MemoryQuery{Repo: repo, AsOf: wire.FormatUTC(now())})
}

func TestRealMemoryGivesReviewedExperience(t *testing.T) {
	t.Parallel()
	const elsewhere = "example/elsewhere"
	n := newNotes(t)
	// A signature with the key of somebody else admits nothing.
	if got := n.admit("exp.forged", evaluation.Name, false, servicetest.By{Key: servicetest.Writer.ID}); got != "refused signature_invalid" {
		t.Error(got)
	}
	for id, repo := range map[string]string{"exp.age": evaluation.Name, "exp.other": elsewhere} {
		if got := n.admit(id, repo, false, servicetest.By{}); got != "done" {
			t.Fatal(got)
		}
	}
	s := n.open(nil)
	a := must[*planning.MemoryAnswer](t)(n.lookup(s, evaluation.Name))
	if len(a.Hits) != 1 || a.History+a.Withheld != 0 {
		t.Fatal(text(a))
	}
	h := a.Hits[0]
	if h.ID != "exp.age" || !h.Authenticated || h.Trust != "reviewed" || h.Status != "current" || h.Cause != "cause.no-expiry" || len(h.ReceiptDigests) != 3 || h.DecisionDigest == nil {
		t.Error(text(h))
	}
	if a = must[*planning.MemoryAnswer](t)(n.lookup(s, elsewhere)); len(a.Hits) != 1 || a.Hits[0].ID != "exp.other" {
		t.Error(text(a))
	}
	if a = must[*planning.MemoryAnswer](t)(n.lookup(s, "example/nothing")); len(a.Hits)+a.History+a.Withheld != 0 {
		t.Error(text(a))
	}
	// A fresh dossier can cite the repair only after the installed authority confirms its standing.
	x := setup(t, "kv_cache", func(o *evaluation.Scenario) { o.Backlog.ObservedAt = wire.FormatUTC(now()) })
	control := prepared(t, x.Work).Dossier
	if len(control.Experience.Entries) != 0 {
		t.Error(text(control.Experience))
	}
	d := prepared(t, but(x.Work, func(w *Work) { w.Memory = s.Memory() })).Dossier
	if len(d.Experience.Entries) != 1 || d.Experience.Entries[0].ID != "exp.age" || d.Status != Ready {
		t.Error(text(d.Experience))
	}
	// The same stores, with no authority selected by the operator, withhold the repair.
	authority := n.authorityHost
	n.authorityHost = ""
	a = must[*planning.MemoryAnswer](t)(n.lookup(n.open(nil), evaluation.Name))
	if len(a.Hits) != 0 || a.Withheld != 1 {
		t.Error(text(a))
	}
	n.authorityHost = authority
	// Withdraw the admission while the signed release remains current.
	n.world.Revoke("approval", n.decisions["exp.age"])
	s = n.open(nil)
	a = must[*planning.MemoryAnswer](t)(n.lookup(s, evaluation.Name))
	if len(a.Hits) != 0 || a.Withheld != 1 || a.RevocationSequence != 1 {
		t.Error(text(a))
	}
	d = prepared(t, but(x.Work, func(w *Work) { w.Memory = s.Memory() })).Dossier
	if len(d.Experience.Entries) != 0 || d.Experience.LeftOut.Withheld != 1 {
		t.Error(text(d.Experience))
	}
	if a = must[*planning.MemoryAnswer](t)(n.lookup(s, elsewhere)); len(a.Hits) != 1 || a.Hits[0].ID != "exp.other" {
		t.Error(text(a))
	}
	// An entry falls with the record that it rests on.
	n.revoke(note)
	if a = must[*planning.MemoryAnswer](t)(n.lookup(s, evaluation.Name)); len(a.Hits) != 0 || a.Withheld != 1 || a.RevocationSequence != 2 {
		t.Error(text(a))
	}
	d = prepared(t, but(x.Work, func(w *Work) { w.Memory = s.Memory() })).Dossier
	if !d.Experience.Known || len(d.Experience.Entries) != 0 || d.Experience.LeftOut.Withheld != 1 {
		t.Error(text(d.Experience))
	}
	// A changed store and an expired notice are errors and never an empty memory.
	journal := filepath.Join(n.at["verified"].(string), "journal.jsonl")
	good := must[[]byte](t)(os.ReadFile(journal))
	write(t, journal, bytes.Replace(good, []byte("Not for prices."), []byte("Also for prices"), 1))
	_, err := n.lookup(s, evaluation.Name)
	hasCode(t, err, "journal_corrupt")
	write(t, journal, good)
	n.expires = -time.Minute
	n.publish()
	_, err = Prepare(t.Context(), but(x.Work, func(w *Work) { w.Memory = s.Memory() }))
	hasCode(t, err, "notice_expired")
}

func TestRealMemoryWithoutASignatureIsNoExperience(t *testing.T) {
	t.Parallel()
	n := newNotes(t)
	if got := n.admit("exp.age", evaluation.Name, true, servicetest.By{}); got != "admitted" {
		t.Fatal(got)
	}
	s := n.open(nil)
	if a := must[*planning.MemoryAnswer](t)(n.lookup(s, evaluation.Name)); len(a.Hits) != 1 || a.Hits[0].Authenticated || a.Hits[0].Trust != "simulated" {
		t.Error(text(a))
	}
	x := must[*planning.Experience](t)(planning.PriorExperience(t.Context(), s.Memory(), planning.MemoryQuery{Repo: evaluation.Name, AsOf: wire.FormatUTC(now())}, []string{"src/settings.mjs"}))
	if len(x.Entries) != 0 || x.LeftOut.NotAuthenticated != 1 {
		t.Error(text(x))
	}
}

// replay keeps the question of a writer, so that a benchmark asks the same again.
type replay struct{ question ProposeQuestion }

func (r *replay) Call(_ context.Context, _ string, in, _ any) error {
	r.question = in.(ProposeQuestion)
	return wire.Fail(wire.Unavailable, "only_kept")
}

func BenchmarkRealCallWithAuthority(b *testing.B) {
	b.Run("lookup", func(b *testing.B) {
		n := newNotes(b)
		n.admit("exp.age", evaluation.Name, false, servicetest.By{})
		stores := must[*SourcesConfig](b)(ReadSources(canonical(b, n.config)))
		stores.Service = nil
		measure(b, n.live, func(c bridge.Caller) error {
			var a MemoryAnswer
			err := c.Call(b.Context(), MethodMemory, MemoryQuestion{evaluation.Name, wire.FormatUTC(now()), stores}, &a)
			if err == nil && len(a.Hits) != 1 {
				return errMissing
			}
			return err
		})
	})
	b.Run("propose", func(b *testing.B) {
		d, p, r := newDesk(b, plain(note)...), modelPlace(b), &replay{}
		bench := p.open(func(o *WorkbenchOptions) { o.Writer = must[Writer](b)(ModelWriter(r, model)) })
		_, err := bench.Tools().Prepare(b.Context(), p.view("wf.one"))
		stuckWith(b, err, "model_only_kept")
		measure(b, d.live, func(c bridge.Caller) error {
			var a ProposeAnswer
			err := c.Call(b.Context(), MethodPropose, r.question, &a)
			if err == nil && !a.OK {
				return fmt.Errorf("the model gave nothing: %s", a.Error.Code)
			}
			return err
		})
	})
}
