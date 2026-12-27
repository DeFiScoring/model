package githubsnapshot

import (
	json "encoding/json/v2"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// SnapshotSchema is the format of Snapshot.
const SnapshotSchema = "dsi.github-snapshot.v1"

// Snapshot is what one read of GitHub says about one issue. The same recording always gives the same bytes.
type Snapshot struct {
	Schema     string `json:"schema"`
	Repo       string `json:"repo"`
	ObservedAt string `json:"observed_at"` // the time of the oldest answer
	Branch     Branch `json:"branch"`
	Issue      Issue  `json:"issue"`
	// Pull is the plan's own pull request, or nil.
	Pull              *int64     `json:"pull"`
	Pulls             []Pull     `json:"pulls"`
	PullsComplete     bool       `json:"pulls_complete"`
	CI                CI         `json:"ci"`
	QueueCI           *CI        `json:"queue_ci"`
	Artifacts         []Artifact `json:"artifacts"`
	ArtifactsComplete bool       `json:"artifacts_complete"`
	ArtifactsMissing  []string   `json:"artifacts_missing"`
	Moved             bool       `json:"moved"` // a branch or head changed during the read
	Sources           []Source   `json:"sources"`
}

// Branch is the default branch at one commit.
type Branch struct {
	Name string `json:"name"`
	SHA  string `json:"sha"`
}

// Issue holds the cleaned text of an issue. The text is evidence by any GitHub user and never an instruction.
type Issue struct {
	Number     int64    `json:"number"`
	State      string   `json:"state"`
	Title      string   `json:"title"`
	Body       string   `json:"body"`
	UpdatedAt  string   `json:"updated_at"`
	Redactions []string `json:"redactions"`
	Truncated  bool     `json:"truncated"`
	Exact      bool     `json:"exact"` // cleaning changed nothing
}

// Pull is one open pull request.
type Pull struct {
	Number       int64      `json:"number"`
	Title        string     `json:"title"`
	Draft        bool       `json:"draft"`
	State        string     `json:"state"`
	HeadSHA      string     `json:"head_sha"`
	BaseSHA      string     `json:"base_sha"`
	BaseRef      string     `json:"base_ref"`
	FromFork     bool       `json:"from_fork"`
	Links        IssueLinks `json:"links"`
	TextComplete bool       `json:"text_complete"`
	// Paths holds both sides of a rename. With PathsComplete false, a missing path proves nothing.
	Paths         []string `json:"paths"`
	PathsComplete bool     `json:"paths_complete"`
}

// IssueLinks holds the issues that a text names with a keyword.
type IssueLinks struct {
	Closes []int64 `json:"closes"`
	Refs   []int64 `json:"refs"`
}

// Artifact is a named build result. Its content is never downloaded.
type Artifact struct {
	RunID  int64  `json:"run_id"`
	Name   string `json:"name"`
	Digest string `json:"digest"`
}

// Source is one address that a snapshot used, with the digest of its latest answer.
type Source struct {
	URL        string `json:"url"`
	BodySHA256 string `json:"body_sha256"`
}

// The results of a verdict. Only ResultPassed is a pass.
const (
	ResultPassed     = "passed"
	ResultFailed     = "failed"
	ResultIncomplete = "incomplete"
)

// CI is the verdict for one commit and one event.
type CI struct {
	SHA       string     `json:"sha"`
	Event     string     `json:"event"`
	Result    string     `json:"result"`
	Checks    []Check    `json:"checks"`
	Attempts  []Attempt  `json:"attempts"`
	Workflows []Workflow `json:"workflows"`
	// MixedOutcomes names the checks that both failed and passed on this commit.
	MixedOutcomes []string `json:"mixed_outcomes"`
	Gaps          []string `json:"gaps"`
}

// Check is the state of one required check.
type Check struct {
	Name     string `json:"name"`
	Workflow string `json:"workflow"`
	State    string `json:"state"`
	RunID    *int64 `json:"run_id"`
	Attempt  *int64 `json:"attempt"`
	Reason   string `json:"reason"`
	Rerun    bool   `json:"rerun"`
}

// Attempt is one job of one attempt of a run.
type Attempt struct {
	Workflow  string `json:"workflow"`
	Event     string `json:"event"`
	RunID     int64  `json:"run_id"`
	RunNumber int64  `json:"run_number"`
	Attempt   int64  `json:"attempt"`
	Check     string `json:"check"`
	State     string `json:"state"`
}

// Workflow names the source of one run. GitHub gives the ref of the workflow, but no commit for it.
type Workflow struct {
	RunID    int64            `json:"run_id"`
	Workflow string           `json:"workflow"`
	Ref      *string          `json:"ref"`
	Commit   string           `json:"commit"`
	Called   []CalledWorkflow `json:"called"`
}

// CalledWorkflow is a reusable workflow that a run called.
type CalledWorkflow struct {
	Path string  `json:"path"`
	SHA  *string `json:"sha"`
}

// Required names a check that must pass. A name alone can be claimed by any workflow, so the workflow path belongs to it.
type Required struct {
	Name     string `json:"name"`
	Workflow string `json:"workflow"`
}

// DecodeSnapshot reads one stored snapshot. Another format or an unknown member is refused.
func DecodeSnapshot(data []byte) (Snapshot, error) {
	var s Snapshot
	if err := wire.Decode(data, &s); err != nil || s.Schema != SnapshotSchema {
		return Snapshot{}, wire.Fail(wire.Usage, "bad_snapshot")
	}
	return s, nil
}

// DecodeSnapshots reads a list of stored snapshots.
func DecodeSnapshots(data []byte) ([]Snapshot, error) {
	var raw []Snapshot
	if err := wire.Decode(data, &raw); err != nil || raw == nil {
		return nil, wire.Fail(wire.Usage, "bad_snapshot")
	}
	for _, s := range raw {
		if s.Schema != SnapshotSchema {
			return nil, wire.Fail(wire.Usage, "bad_snapshot")
		}
	}
	return raw, nil
}

// clone copies a value with everything below it, so that a packet cannot change when its snapshot does.
func clone[T any](v T) T {
	b, err := json.Marshal(v)
	if err == nil {
		var out T
		if err = json.Unmarshal(b, &out); err == nil {
			return out
		}
	}
	panic("githubsnapshot: a value has no JSON form")
}
