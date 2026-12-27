// Package orchestration keeps durable task state and runs tasks: who may write, when, and what must be reviewed.
//
// It replaces src/orchestration. A store that the first implementation wrote opens here and continues.
// The store records who may write and grants nothing. RunTask and Dispatcher ask bridge.Authority before each consequential step.
package orchestration

import (
	"slices"

	json "encoding/json/v2"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// The states of a task. The last three never change again.
const (
	Proposed      = "proposed"
	Scoped        = "scoped"
	Leased        = "leased"
	Running       = "running"
	AwaitingHuman = "awaiting_human"
	Verified      = "verified"
	Rejected      = "rejected"
	Expired       = "expired"
)

// The two modes of a task.
const (
	ReadOnly = "read-only"
	Write    = "write"
)

// Actor is somebody who acts. The store trusts the ID that it receives.
type Actor struct {
	ID   string `json:"id"`
	Role string `json:"role"`
	Kind string `json:"kind"`
}

// Target is the exact commit that a task starts from.
type Target struct {
	Repo    string `json:"repo"`
	BaseSHA string `json:"base_sha"`
}

// Scope lists exact paths, and directories that end in "/".
type Scope struct {
	Read    []string `json:"read"`
	Write   []string `json:"write"`
	Exclude []string `json:"exclude"`
}

// Budget bounds one task.
type Budget struct {
	MaxSteps        int64 `json:"max_steps"`
	MaxWallMS       int64 `json:"max_wall_ms"`
	MaxTokens       int64 `json:"max_tokens"`
	MaxFiles        int64 `json:"max_files"`
	MaxChangedLines int64 `json:"max_changed_lines"`
}

// Lease names the one writer of a worktree. A later lease of the same worktree has a higher fencing token.
type Lease struct {
	Worktree     string `json:"worktree"`
	Holder       string `json:"holder"`
	FencingToken int64  `json:"fencing_token"`
	ExpiresAt    string `json:"expires_at"`
}

// Checkpoint is the last saved step.
type Checkpoint struct {
	Step        int64  `json:"step"`
	StateDigest string `json:"state_digest"`
	At          string `json:"at"`
}

// Task is dsi.task.v1. Every member is required there, so this form loses nothing.
type Task struct {
	Schema          string      `json:"schema"`
	ID              string      `json:"id"`
	Parent          *string     `json:"parent"`
	Title           string      `json:"title"`
	Goal            string      `json:"goal"`
	Profile         string      `json:"profile"`
	Mode            string      `json:"mode"`
	State           string      `json:"state"`
	Target          Target      `json:"target"`
	Scope           Scope       `json:"scope"`
	DependsOn       []string    `json:"depends_on"`
	EvidenceIDs     []string    `json:"evidence_ids"`
	MissingEvidence []string    `json:"missing_evidence"`
	Budget          Budget      `json:"budget"`
	Lease           *Lease      `json:"lease"`
	Checkpoint      *Checkpoint `json:"checkpoint"`
	TerminalReason  *string     `json:"terminal_reason"`
	CreatedAt       string      `json:"created_at"`
	UpdatedAt       string      `json:"updated_at"`
}

// Ended is true when the task never changes again.
func (t Task) Ended() bool { return ended(t.State) }

func ended(state string) bool { return slices.Contains(wire.TerminalStates, state) }

// ParseTask reads a task from untrusted JSON and checks it against the shared contract.
func ParseTask(data []byte) (Task, error) {
	v, err := wire.Parse(data)
	if err != nil {
		return Task{}, wire.Fail(wire.Usage, "invalid_task", "not JSON")
	}
	if err := wire.AssertContract("task", v); err != nil {
		return Task{}, err
	}
	var t Task
	if err := wire.Decode(data, &t); err != nil {
		return Task{}, wire.Fail(wire.Usage, "invalid_task", "a number is out of range")
	}
	return t, nil
}

// storedTask reads what this store wrote and checked before.
func storedTask(doc string) (Task, error) {
	var t Task
	err := json.Unmarshal([]byte(doc), &t)
	return t, err
}

func ptr[T any](v T) *T { return &v }

func canonical(v any) (string, error) {
	b, err := wire.Canonical(v)
	if err != nil {
		return "", wire.Fail(wire.Usage, "value_not_canonical")
	}
	return string(b), nil
}

func digest(v any) (string, error) {
	d, err := wire.Digest(v)
	if err != nil {
		return "", wire.Fail(wire.Usage, "value_not_canonical")
	}
	return d, nil
}
