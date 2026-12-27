// Package operations takes one change from a proposed task to a release decision, against a GitHub that exists only in memory.
//
// It cannot merge, deploy, publish or force a push, because those operations do not exist in it. It has no network code, and it
// refuses every service except its own simulator. Go authorizes nothing here: each effect, each review and each approval of a
// person is a question to bridge.Authority, and without an answer the lifecycle stops.
package operations

import (
	"context"
	"reflect"
)

// Actor is somebody or something that acts, as in the shared contracts.
type Actor struct {
	ID   string `json:"id"`
	Role string `json:"role"`
	Kind string `json:"kind"`
}

// Task is contracts/schemas/task.v1. Every member is required there, so this type keeps the digest of a valid task.
type Task struct {
	Schema          string      `json:"schema"`
	ID              string      `json:"id"`
	Parent          *string     `json:"parent"`
	Title           string      `json:"title"`
	Goal            string      `json:"goal"`
	Profile         string      `json:"profile"`
	Mode            string      `json:"mode"`
	State           string      `json:"state"`
	Target          TaskTarget  `json:"target"`
	Scope           TaskScope   `json:"scope"`
	DependsOn       []string    `json:"depends_on"`
	EvidenceIDs     []string    `json:"evidence_ids"`
	MissingEvidence []string    `json:"missing_evidence"`
	Budget          TaskBudget  `json:"budget"`
	Lease           *TaskLease  `json:"lease"`
	Checkpoint      *Checkpoint `json:"checkpoint"`
	TerminalReason  *string     `json:"terminal_reason"`
	CreatedAt       string      `json:"created_at"`
	UpdatedAt       string      `json:"updated_at"`
}

// TaskTarget is the repository and the exact commit of a task.
type TaskTarget struct {
	Repo    string `json:"repo"`
	BaseSHA string `json:"base_sha"`
}

// TaskScope lists the paths of a task.
type TaskScope struct {
	Read    []string `json:"read"`
	Write   []string `json:"write"`
	Exclude []string `json:"exclude"`
}

// TaskBudget limits the work on a task.
type TaskBudget struct {
	MaxSteps        int64 `json:"max_steps"`
	MaxWallMS       int64 `json:"max_wall_ms"`
	MaxTokens       int64 `json:"max_tokens"`
	MaxFiles        int64 `json:"max_files"`
	MaxChangedLines int64 `json:"max_changed_lines"`
}

// TaskLease is the lease of the scheduler. It is not the lease of a workflow.
type TaskLease struct {
	Worktree     string `json:"worktree"`
	Holder       string `json:"holder"`
	FencingToken int64  `json:"fencing_token"`
	ExpiresAt    string `json:"expires_at"`
}

// Checkpoint is the last saved step of a task.
type Checkpoint struct {
	Step        int64  `json:"step"`
	StateDigest string `json:"state_digest"`
	At          string `json:"at"`
}

// Subject names what a receipt or a decision is about.
type Subject struct {
	Kind   string `json:"kind"`
	Digest string `json:"digest"`
}

// Receipt is contracts/schemas/receipt.v1: what was run, and what happened.
type Receipt struct {
	Schema        string         `json:"schema"`
	ID            string         `json:"id"`
	TaskID        string         `json:"task_id"`
	Subject       Subject        `json:"subject"`
	Repo          string         `json:"repo"`
	BaseSHA       string         `json:"base_sha"`
	Author        Actor          `json:"author"`
	Verifier      Actor          `json:"verifier"`
	Independent   bool           `json:"independent"`
	Checks        []ReceiptCheck `json:"checks"`
	Counts        Counts         `json:"counts"`
	Result        string         `json:"result"`
	InputDigests  []string       `json:"input_digests"`
	OutputDigests []string       `json:"output_digests"`
	Environment   Environment    `json:"environment"`
	Limitations   []string       `json:"limitations"`
	StartedAt     string         `json:"started_at"`
	FinishedAt    string         `json:"finished_at"`
}

// ReceiptCheck is one check of a receipt.
type ReceiptCheck struct {
	ID           string    `json:"id"`
	Argv         *[]string `json:"argv"`
	Required     bool      `json:"required"`
	Outcome      string    `json:"outcome"`
	ExitCode     *int64    `json:"exit_code"`
	OutputDigest *string   `json:"output_digest"`
}

// Counts are the outcomes of a receipt.
type Counts struct {
	Passed  int64 `json:"passed"`
	Failed  int64 `json:"failed"`
	Skipped int64 `json:"skipped"`
	NotRun  int64 `json:"not_run"`
}

// Environment says where the checks of a receipt ran.
type Environment struct {
	Platform  string `json:"platform"`
	Runtime   string `json:"runtime"`
	Isolation string `json:"isolation"`
	Network   string `json:"network"`
}

// FileChange is one file of a candidate. A nil digest means that the file is deleted.
type FileChange struct {
	Path   string  `json:"path"`
	Mode   *string `json:"mode"`
	Digest *string `json:"digest"`
}

// Reviewer is one person or model that was asked for a review.
type Reviewer struct {
	ID     string `json:"id"`
	Person string `json:"person"`
	Role   string `json:"role"`
}

// Approval is what the ledger keeps of a decision by a person.
type Approval struct {
	Verified  bool   `json:"verified"`
	By        string `json:"by"`
	ByKind    string `json:"by_kind"`
	Outcome   string `json:"outcome"`
	Digest    string `json:"digest"`
	Simulated bool   `json:"simulated"`
}

// Owner tells which issue owns a path. Zero means that nobody does.
type Owner struct {
	Path  string `json:"path"`
	Issue int64  `json:"issue"`
}

// Dependency is another issue and its state: done, open or missing.
type Dependency struct {
	Issue int64  `json:"issue"`
	State string `json:"state"`
}

// Clock gives the time in milliseconds. Sleep returns early with the error of the context.
type Clock interface {
	Now() int64
	Sleep(ctx context.Context, ms int64) error
}

// clone copies a value with everything below it, so that no caller can change what the ledger remembers.
func clone[T any](v T) T {
	out := reflect.New(reflect.TypeFor[T]()).Elem()
	copyInto(out, reflect.ValueOf(&v).Elem())
	return out.Interface().(T)
}

func copyInto(to, from reflect.Value) {
	switch from.Kind() {
	case reflect.Pointer:
		if !from.IsNil() {
			to.Set(reflect.New(from.Type().Elem()))
			copyInto(to.Elem(), from.Elem())
		}
	case reflect.Interface:
		if !from.IsNil() {
			v := reflect.New(from.Elem().Type()).Elem()
			copyInto(v, from.Elem())
			to.Set(v)
		}
	case reflect.Slice:
		if !from.IsNil() {
			to.Set(reflect.MakeSlice(from.Type(), from.Len(), from.Len()))
			for i := range from.Len() {
				copyInto(to.Index(i), from.Index(i))
			}
		}
	case reflect.Map:
		if !from.IsNil() {
			to.Set(reflect.MakeMapWithSize(from.Type(), from.Len()))
			for it := from.MapRange(); it.Next(); {
				v := reflect.New(from.Type().Elem()).Elem()
				copyInto(v, it.Value())
				to.SetMapIndex(it.Key(), v)
			}
		}
	case reflect.Struct:
		for i := range from.NumField() {
			copyInto(to.Field(i), from.Field(i))
		}
	default:
		to.Set(from)
	}
}
