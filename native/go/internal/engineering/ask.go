package engineering

import (
	"context"
	"fmt"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/telemetry"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// This file asks the Python service of today. It answers one method, cli.run, and one command behind it gives checked citations as data:
// `ask --json`. The command reads the signed release, its revocation notice and the evaluation exclusions again for each question, and
// reads each cited place again before it names it. It does not give the text, whether sources disagree, how far one was reviewed, or the
// number of the notice. So what comes from here is for a person, see CitedPassage.CitationOnly. What the command prints for people is
// never read: a failure is only the kind that its exit code names.

// ServiceConfig says how to reach the Python program. Every path is absolute, and nothing comes from the environment of the caller but the
// private directory (DSI_HOME). There is no member for another variable, so nobody can put a secret here.
type ServiceConfig struct {
	Program   string `json:"program"`    // dsi-intelligence
	Git       string `json:"git"`        // the program that the service reads the clone with
	Knowledge string `json:"knowledge"`  // the release in the form that `ask --knowledge` reads
	TimeoutMS int64  `json:"timeout_ms"` // of one call
	Calls     int    `json:"calls"`      // at the same time
}

func executable(file string) bool {
	s, err := os.Stat(file)
	return err == nil && filepath.IsAbs(file) && filepath.Clean(file) == file && s.Mode().IsRegular() && s.Mode()&0o111 != 0
}

// check refuses a program that is not there, limits without sense, and a knowledge file that names another release than the configuration.
func (c *ServiceConfig) check(r ReleaseStore, keys any) error {
	switch {
	case !executable(c.Program):
		return wire.Fail(wire.Unavailable, "service_program_not_found", "program")
	case !executable(c.Git) || filepath.Base(c.Git) != "git":
		return wire.Fail(wire.Unavailable, "service_program_not_found", "git")
	case c.TimeoutMS < 1000 || c.TimeoutMS > 600_000:
		return wire.Fail(wire.Usage, "sources_not_valid", "service timeout_ms")
	case c.Calls < 1 || c.Calls > 16:
		return wire.Fail(wire.Usage, "sources_not_valid", "service calls")
	case !filepath.IsAbs(c.Knowledge):
		return wire.Fail(wire.Usage, "sources_not_valid", "service knowledge")
	}
	b, err := os.ReadFile(c.Knowledge)
	if err != nil {
		return wire.Fail(wire.Unavailable, "sources_not_readable")
	}
	v, err := wire.Parse(b)
	want := object{"dir": r.Dir, "watermark": r.Watermark, "keyring": keys, "channel": r.Channel, "purpose": r.Purpose, "audience": r.Audience}
	if err != nil || wire.MustDigest(v) != wire.MustDigest(want) {
		return wire.Fail(wire.Refused, "knowledge_file_names_another_release")
	}
	return nil
}

// Connect returns a caller for the Python program of a configuration, or nil without one. One process answers one call. Go keeps the code
// index in the same private directory, so the service finds it there.
func (c *SourcesConfig) Connect(env wire.Env, clock func() int64, observe func(telemetry.Call)) (bridge.Caller, error) {
	if c.Service == nil {
		return nil, nil
	}
	home, err := wire.StateRoot(env)
	if err != nil {
		return nil, err
	}
	p := bridge.Process{Program: c.Service.Program, Args: []string{"serve"}, Timeout: time.Duration(c.Service.TimeoutMS) * time.Millisecond, Env: []string{
		"DSI_HOME=" + home, "HOME=" + home, "PATH=" + filepath.Dir(c.Service.Git), "LC_ALL=C.UTF-8", "PYTHONSAFEPATH=1", "PYTHONNOUSERSITE=1", "PYTHONDONTWRITEBYTECODE=1",
	}}
	return telemetry.Observe(p, c.Service.Calls, clock, observe), nil
}

const methodRun = "cli.run"

type cliCall struct {
	Schema  string   `json:"schema"`
	Command string   `json:"command"`
	Argv    []string `json:"argv"`
}

type cliResult struct {
	Schema string `json:"schema"`
	Exit   int    `json:"exit"`
	Stdout string `json:"stdout"`
	Stderr string `json:"stderr"` // for people. It is not read and not passed on
}

// Failure is the kind of the exit code. The reason stands only in a text for people, so nobody learns it here.
func (r *cliResult) Failure() error {
	if r.Schema != "dsi.cli-result.v1" {
		return wire.Fail(wire.Unavailable, "service_answer_malformed")
	}
	if r.Exit == 0 || r.Exit == wire.Exit[wire.Abstained] {
		return nil
	}
	for kind, exit := range wire.Exit {
		if exit == r.Exit {
			return wire.Fail(kind, "service_command_failed")
		}
	}
	return wire.Fail(wire.Unavailable, "service_command_failed")
}

// askAnswer is dsi.answer.v2. Every member is listed, because an unknown one is refused.
type askAnswer struct {
	Schema           string    `json:"schema"`
	Question         string    `json:"question"`
	Repo             string    `json:"repo"`
	Revision         string    `json:"revision"`
	Release          string    `json:"release"`
	AsOf             *string   `json:"as_of"`
	Status           string    `json:"status"`
	AbstentionReason *string   `json:"abstention_reason"`
	AnsweredBy       *string   `json:"answered_by"`
	Workflow         any       `json:"workflow"`
	Facts            []any     `json:"facts"`
	Claims           []any     `json:"claims"`
	ClaimsToReview   int       `json:"claims_to_review"`
	RejectedClaims   []any     `json:"rejected_claims"`
	RejectedEvidence []LeftOut `json:"rejected_evidence"`
	Gaps             []string  `json:"gaps"`
	Notes            any       `json:"unchecked_model_notes"`
	NotesWithheld    int       `json:"notes_withheld"`
	Proposals        []any     `json:"conflicting_proposals"`
	Evidence         []struct {
		ID        string `json:"id"`
		Label     string `json:"label"`
		Standing  string `json:"standing"`
		Citations []any  `json:"citations"`
	} `json:"evidence"`
	SupportCheck string `json:"support_check"`
	ModelRun     any    `json:"model_run"`
	ToolCalls    int    `json:"tool_calls_executed"`
	ToolIgnored  int    `json:"tool_proposals_ignored"`
	Receipt      any    `json:"receipt"`
}

// cited is what one question found.
type cited struct {
	passages []CitedPassage
	excluded int
	gaps     []string
	reason   string // of an abstention
}

func (r Release) id() string { return fmt.Sprintf("%d:%s", r.Generation, r.ManifestSHA256) }

// citeOne asks one question. The arguments are part of the request and never of the command line of a process.
func (s *Sources) citeOne(ctx context.Context, q About, question string) (*cited, error) {
	pin, service := s.config.Pin.id(), s.config.Service
	var r cliResult
	err := s.ask(ctx, methodRun, cliCall{"dsi.cli-call.v1", "ask", []string{
		"--json", "--website=" + q.Clone, "--repo=" + q.Name, "--revision=" + q.Commit, "--release=" + pin, "--knowledge=" + service.Knowledge,
		"--exclusion=" + s.config.Exclusions, "--as-of=" + q.AsOf, "--", question,
	}}, &r)
	if err == nil {
		err = r.Failure()
	}
	if err != nil {
		return nil, err
	}
	return readAsked([]byte(r.Stdout), r.Exit, q, pin, question)
}

// readAsked checks that an answer belongs to exactly this question, that its receipt covers it, and that no model took part.
func readAsked(data []byte, exit int, q About, pin, question string) (*cited, error) {
	malformed, invalid := wire.Fail(wire.Unavailable, "service_answer_malformed"), wire.Fail(wire.Refused, "evidence_not_valid")
	var a askAnswer
	if wire.Decode(data, &a) != nil || a.Schema != "dsi.answer.v2" {
		return nil, malformed
	}
	if a.Question != question || a.Repo != q.Name || a.Revision != q.Commit || a.Release != pin || a.AsOf == nil || *a.AsOf != q.AsOf {
		return nil, wire.Fail(wire.Drift, "answer_to_another_question")
	}
	abstained := a.Status == "abstained" && a.AbstentionReason != nil && wire.IsReason(*a.AbstentionReason) && exit == wire.Exit[wire.Abstained]
	answered := a.Status == "answered" && a.AbstentionReason == nil && exit == 0 && a.AnsweredBy != nil && *a.AnsweredBy == "repository_index"
	if !abstained && !answered {
		return nil, malformed
	}
	if a.ModelRun != nil || len(a.Claims)+len(a.RejectedClaims)+a.ToolCalls+a.ToolIgnored != 0 {
		return nil, wire.Fail(wire.Refused, "service_used_a_model")
	}
	digests, ok := covered(data, a)
	if !ok || len(a.Evidence) > maxPassages {
		return nil, invalid
	}
	out := &cited{excluded: len(a.RejectedEvidence)}
	if abstained {
		out.reason = *a.AbstentionReason
	}
	for _, x := range a.RejectedEvidence {
		if x.ID == "" || !wire.IsReason(x.Reason) {
			return nil, invalid
		}
		out.gaps = append(out.gaps, x.Reason)
	}
	for _, gap := range a.Gaps {
		if !wire.IsReason(gap) {
			return nil, invalid
		}
		// A source that could not be read is not the same as one that has nothing.
		if gap == "release_not_pinned" {
			return nil, wire.Fail(wire.Refused, gap)
		}
		if code, of := strings.CutPrefix(gap, "retrieval_"); of && !foundNothing(code) && !strings.HasPrefix(code, "degraded_") {
			return nil, wire.Fail(wire.Refused, code)
		}
		out.gaps = append(out.gaps, gap)
	}
	kinds := map[string]string{"source-code": "code", "research": "doc", "proposal": "proposal"}
	for i, x := range a.Evidence {
		if x.Standing == "history" { // code of an older commit
			out.excluded++
			continue
		}
		kind, known := kinds[x.Standing]
		if !known || len(x.Citations) != 1 || !citation(x.Citations[0], q.Name, q.Commit) || x.ID != "evidence."+wire.MustDigest(x.Citations[0])[:16] {
			return nil, invalid
		}
		source := x.Citations[0].(object)
		if git := source["kind"] == "git"; git != (kind == "code") || git && source["span_sha256"] != digests[i] {
			return nil, invalid
		}
		out.passages = append(out.passages, CitedPassage{ID: x.ID, Kind: kind, Source: source, Digest: digests[i], State: "not_stated", Trust: "not_stated", CitationOnly: true})
	}
	return out, nil
}

// covered returns the digest of the text behind each piece of evidence. The receipt holds them after the digest of the question, in the
// same order. It has to be about exactly this answer.
func covered(data []byte, a askAnswer) ([]string, bool) {
	if len(wire.Problems("receipt", a.Receipt)) > 0 {
		return nil, false
	}
	v, err := wire.Parse(data)
	if err != nil {
		return nil, false
	}
	body, r := v.(object), a.Receipt.(object)
	delete(body, "receipt")
	inputs := stringsOf(r["input_digests"])
	query := wire.MustDigest(object{"question": a.Question, "repo": a.Repo, "revision": a.Revision, "release": a.Release, "as_of": a.AsOf})
	// Two pieces with the same text have one digest in the receipt. Then nobody can tell which is which.
	if r["subject"].(object)["digest"] != wire.MustDigest(body) || len(inputs) != len(a.Evidence)+1 || inputs[0] != query {
		return nil, false
	}
	return inputs[1:], true
}

// citeAll asks several questions, side by side as far as the caller allows it. The first failure stops the others.
func (s *Sources) citeAll(ctx context.Context, q About, questions []string) ([]*cited, error) {
	ctx, stop := context.WithCancel(ctx)
	defer stop()
	var (
		wg    sync.WaitGroup
		once  sync.Once
		first error
		out   = make([]*cited, len(questions))
	)
	for i, question := range questions {
		wg.Go(func() {
			x, err := s.citeOne(ctx, q, question)
			if err != nil {
				once.Do(func() { first = err; stop() })
			}
			out[i] = x
		})
	}
	wg.Wait()
	return out, first
}

// cite collects citations through `ask --json`. e has the digest of the questions.
func (s *Sources) cite(ctx context.Context, q About, questions []string, e *Evidence) (*Evidence, error) {
	switch {
	case s.config == nil || s.config.Service == nil:
		return nil, wire.Fail(wire.Unavailable, "service_not_configured")
	case s.config.Pin == nil:
		return nil, wire.Fail(wire.Usage, "release_pin_required")
	case !filepath.IsAbs(q.Clone):
		return nil, wire.Fail(wire.Usage, "clone_path_not_absolute")
	}
	// The first question stores the word index of the commit. The others then only read it.
	found, err := s.citeAll(ctx, q, questions[:1])
	if err != nil {
		return nil, err
	}
	more, err := s.citeAll(ctx, q, questions[1:])
	if err != nil {
		return nil, err
	}
	reason := ""
	for _, x := range append(found, more...) {
		e.Excluded = max(e.Excluded, x.excluded)
		e.Gaps = append(e.Gaps, x.gaps...)
		if reason == "" {
			reason = x.reason
		}
		for _, p := range x.passages {
			if !slices.ContainsFunc(e.Passages, func(had CitedPassage) bool { return had.ID == p.ID }) {
				e.Passages = append(e.Passages, p)
			}
		}
	}
	slices.SortFunc(e.Gaps, wire.Compare)
	e.Gaps = slices.Compact(e.Gaps)
	all := len(e.Passages)
	if all > 0 {
		// A record can be withdrawn between two questions. Nothing resolves one citation alone, so the questions are asked again.
		again, err := s.citeAll(ctx, q, questions)
		if err != nil {
			return nil, err
		}
		e.Passages = slices.DeleteFunc(e.Passages, func(p CitedPassage) bool {
			return !slices.ContainsFunc(again, func(x *cited) bool {
				return slices.ContainsFunc(x.passages, func(now CitedPassage) bool { return now.ID == p.ID && now.Digest == p.Digest })
			})
		})
		e.Excluded += all - len(e.Passages)
		reason = "evidence_was_withdrawn"
	}
	if len(e.Passages) == 0 {
		e.Reason = &reason
		return e, nil
	}
	slices.SortFunc(e.Passages, func(a, b CitedPassage) int { return wire.Compare(a.ID, b.ID) })
	e.Known, e.Release = true, s.config.Pin
	return e, nil
}
