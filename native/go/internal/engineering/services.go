package engineering

import (
	"context"
	"errors"
	"sync"

	"github.com/DeFiScoring/model/native/go/internal/bridge"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// This file is what Go needs from the Python services. The README of this package holds the same as a request to their owners (#117 to
// #120). It has no inference, no routing, no ranking and no count of tokens: Python owns those. Every answer is untrusted. Go reads it
// strictly, so a member that is not listed here is refused, and then checks it against what it knows itself. An error of a service stops
// the work. It never counts as "nothing found".
//
// The service of today answers none of these methods. It answers cli.run, which gives citations without their text: see ask.go. A method
// that it does not know is refused as service_method_missing.
const (
	// MethodPropose asks a qualified gateway for one candidate patch: ProposeQuestion to ProposeAnswer.
	MethodPropose = "inference.propose_patch"
	// MethodSearch asks for released text and code: SearchQuestion to SearchAnswer.
	MethodSearch = "retrieval.search"
	// MethodResolve asks for the text behind citations at this moment: ResolveQuestion to ResolveAnswer.
	MethodResolve = "retrieval.resolve"
	// MethodMemory asks for reviewed experience: MemoryQuestion to MemoryAnswer.
	MethodMemory = "memory.lookup"
)

// Message is one message to a model.
type Message struct {
	Role    string `json:"role"`
	Content string `json:"content"`
}

// ProposeQuestion is one request to one model. The model gets text only: no tool, no file, no clone and no other host.
// The service must refuse it when the model is not the named one, when a stop is set, and when its own token budget is used up.
type ProposeQuestion struct {
	Purpose          string    `json:"purpose"`        // always patch_proposal
	Risk             string    `json:"risk"`           // always low: the answer is a proposal
	Classification   string    `json:"classification"` // always public
	Actor            string    `json:"actor"`
	TaskID           string    `json:"task_id"`
	Attempt          int       `json:"attempt"`
	ModelID          string    `json:"model_id"`
	ModelDigest      string    `json:"model_digest"`
	AllowUnqualified bool      `json:"allow_unqualified"` // always true until a model is qualified, because an operator opted in
	Messages         []Message `json:"messages"`
	Schema           any       `json:"schema"` // JSON Schema of the output
	MaxOutputTokens  int       `json:"max_output_tokens"`
	TimeoutMS        int64     `json:"timeout_ms"`
	Temperature      int       `json:"temperature"`
}

// ProposeAnswer has either an error code such as truncated, timeout or halted, or the exact text of the model with its run. The names are
// those of the result of the gateway.
type ProposeAnswer struct {
	OK    bool `json:"ok"`
	Error *struct {
		Code string `json:"code"`
	} `json:"error"`
	Text  *string `json:"text"` // exact
	Tools []any   `json:"tool_proposals"`
	Run   *struct {
		RequestDigest string `json:"request_digest"` // digest of the canonical ProposeQuestion
		OutputDigest  string `json:"output_digest"`  // SHA-256 of Text
		ModelID       string `json:"model_id"`
		ModelDigest   string `json:"model_digest"`
		Synthetic     bool   `json:"synthetic"`
	} `json:"run"`
	TokensIn  *int64 `json:"tokens_in"`
	TokensOut *int64 `json:"tokens_out"`
}

// Release names one release of the research.
type Release struct {
	Generation     int64  `json:"generation"`
	ManifestSHA256 string `json:"manifest_sha256"`
}

// Notice is the signed revocation notice that an answer was checked against. After ExpiresAt nobody knows what was withdrawn.
type Notice struct {
	Sequence  int64  `json:"sequence"`
	ExpiresAt string `json:"expires_at"`
}

// SearchQuestion asks for passages. Sources is the checked configuration of the operator, or null. Clone is a local directory that the
// service reads through Git objects at Revision. The service writes nothing.
type SearchQuestion struct {
	Repo     string         `json:"repo"`
	Clone    string         `json:"clone"`
	Revision string         `json:"revision"`
	AsOf     string         `json:"as_of"`
	Query    string         `json:"query"`
	K        int            `json:"k"`
	Sources  *SourcesConfig `json:"sources"`
}

// FoundPassage is one passage with its exact text.
type FoundPassage struct {
	ID               string `json:"id"`
	Kind             string `json:"kind"` // doc, code or proposal
	Source           any    `json:"source"`
	Digest           string `json:"digest"` // SHA-256 of Text
	Text             string `json:"text"`
	State            string `json:"state"`
	Trust            string `json:"trust"`
	Supported        bool   `json:"supported"`
	Disputed         bool   `json:"disputed"`
	InjectionSuspect bool   `json:"injection_suspect"`
}

// SearchAnswer has passages when Status is ok. Every other status is an abstention, and Code says why.
// A Release needs a Notice. Without a release the passages can only be code of the revision.
type SearchAnswer struct {
	Status   string         `json:"status"`
	Code     *string        `json:"code"`
	Revision *string        `json:"revision"`
	Release  *Release       `json:"release"`
	Notice   *Notice        `json:"notice"`
	Passages []FoundPassage `json:"passages"`
	Excluded []LeftOut      `json:"excluded"`
}

// LeftOut names a passage that may not be used, and why.
type LeftOut struct {
	ID     string `json:"id"`
	Reason string `json:"reason"`
}

// ResolveQuestion asks for the text behind citations now. The answer has one item for each source, in the same order.
type ResolveQuestion struct {
	Repo      string         `json:"repo"`
	Clone     string         `json:"clone"`
	Revision  string         `json:"revision"`
	AsOf      string         `json:"as_of"`
	Citations []any          `json:"citations"`
	Sources   *SourcesConfig `json:"sources"`
}

// ResolveAnswer says for each citation whether it still holds.
type ResolveAnswer struct {
	Release *Release   `json:"release"`
	Notice  *Notice    `json:"notice"`
	Items   []Resolved `json:"items"`
}

// Resolved is the text behind one citation. OK false means that it was withdrawn, changed or never released, and Code says which.
// State is the one of now, because a finding can be superseded after it was found.
type Resolved struct {
	OK     bool    `json:"ok"`
	Code   *string `json:"code"`
	ID     *string `json:"id"`
	Digest *string `json:"digest"`
	Text   *string `json:"text"`
	State  *string `json:"state"`
}

// MemoryQuestion asks for reviewed entries about one repository. Attempts are never part of an answer.
type MemoryQuestion struct {
	Repo    string         `json:"repo"`
	AsOf    string         `json:"as_of"`
	Sources *SourcesConfig `json:"sources"`
}

// MemoryHit is one entry. The service checks its signatures and says so in Authenticated.
type MemoryHit struct {
	ID                 string   `json:"id"`
	Kind               string   `json:"kind"`
	Scope              []string `json:"scope"`
	Counterevidence    []string `json:"counterevidence"`
	EnvironmentMatches *bool    `json:"environment_matches"`
	ReceiptDigests     []string `json:"receipt_digests"`
	DecisionDigest     *string  `json:"decision_digest"`
	Authenticated      bool     `json:"authenticated"`
	Trust              string   `json:"trust"`
	Status             string   `json:"status"`
	Cause              *string  `json:"cause"` // ID of the cause of a repair
}

// MemoryAnswer always has a Notice, because an entry falls with its evidence.
type MemoryAnswer struct {
	Repo     string      `json:"repo"`
	AsOf     string      `json:"as_of"`
	Notice   *Notice     `json:"notice"`
	Hits     []MemoryHit `json:"hits"`
	History  int         `json:"history"`
	Withheld int         `json:"withheld"`
}

// asker keeps the newest state of the withdrawals that it saw. Nothing older counts after that.
type asker struct {
	caller bridge.Caller
	now    func() int64

	mu   sync.Mutex
	seen int64
}

func (a *asker) ask(ctx context.Context, method string, in, out any) error {
	if a.caller == nil {
		return wire.Fail(wire.Unavailable, "service_not_connected")
	}
	return askService(ctx, a.caller, method, in, out)
}

var errMethodMissing = wire.Fail(wire.Unavailable, "service_method_missing")

// askService names the difference between a service that lacks a method and one that refuses a question.
func askService(ctx context.Context, to bridge.Caller, method string, in, out any) error {
	err := to.Call(ctx, method, in, out)
	if errors.Is(err, wire.Fail(wire.Usage, "unknown_command")) {
		return wire.Fail(errMethodMissing.Kind, errMethodMissing.Code, method)
	}
	return err
}

// fresh refuses an answer that cannot say what was withdrawn, or that says less than an earlier one.
func (a *asker) fresh(r *Notice) error {
	if r == nil || r.Sequence < 0 {
		return wire.Fail(wire.Refused, "revocation_state_missing")
	}
	end, ok := wire.UTCMillis(r.ExpiresAt)
	a.mu.Lock()
	defer a.mu.Unlock()
	if !ok || a.now() >= end || r.Sequence < a.seen {
		return wire.Fail(wire.Refused, "stale_revocation_state")
	}
	a.seen = r.Sequence
	return nil
}
