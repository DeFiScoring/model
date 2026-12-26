package operations

import (
	"slices"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Kind is one of the effects that a workflow can ask for.
type Kind string

// The complete list of effects. Merge, push with force, publish, deploy and permission changes are not here, and there is no way
// to add one at run time.
const (
	CreateBranch       Kind = "create_branch"
	PushCommit         Kind = "push_commit"
	CreateDraftPull    Kind = "create_draft_pull"
	RequestReviewers   Kind = "request_reviewers"
	CreateComment      Kind = "create_comment"
	RerunChecks        Kind = "rerun_checks"
	CreateDraftRelease Kind = "create_draft_release"
	DeleteDraftRelease Kind = "delete_draft_release"
	ClosePull          Kind = "close_pull"
	DeleteBranch       Kind = "delete_branch"
)

// Repeat says what a second send does on GitHub, which knows no idempotency keys.
type Repeat string

// What a second send does.
const (
	RepeatRefused Repeat = "refused" // the service rejects it, because the name is taken or the expected head has moved
	RepeatSame    Repeat = "same"    // it ends in the same state
	RepeatAdds    Repeat = "adds"    // it makes a second object, so it is never sent again after an unclear reply
)

// Spec describes one kind of effect.
type Spec struct {
	Repeat Repeat
	Args   []string
	// ReversedBy and Reverses name the effect that undoes this one and the effect that this one undoes.
	ReversedBy, Reverses Kind
	// Residue stays visible after a rollback and is listed there.
	Residue bool
}

var kinds = []Kind{CreateBranch, PushCommit, CreateDraftPull, RequestReviewers, CreateComment, RerunChecks, CreateDraftRelease, DeleteDraftRelease, ClosePull, DeleteBranch}

var specs = map[Kind]Spec{
	CreateBranch:       {Repeat: RepeatRefused, Args: []string{"branch", "sha"}, ReversedBy: DeleteBranch},
	PushCommit:         {Repeat: RepeatRefused, Args: []string{"branch", "expected_head", "files", "patch_digest", "sha"}},
	CreateDraftPull:    {Repeat: RepeatRefused, Args: []string{"base", "body", "branch", "title"}, ReversedBy: ClosePull},
	RequestReviewers:   {Repeat: RepeatSame, Args: []string{"pull", "reviewers"}, Residue: true},
	CreateComment:      {Repeat: RepeatAdds, Args: []string{"body", "pull"}, Residue: true},
	RerunChecks:        {Repeat: RepeatAdds, Args: []string{"after_attempt", "sha"}, Residue: true},
	CreateDraftRelease: {Repeat: RepeatAdds, Args: []string{"body", "sha", "tag"}, ReversedBy: DeleteDraftRelease},
	DeleteDraftRelease: {Repeat: RepeatSame, Args: []string{"release"}, Reverses: CreateDraftRelease},
	ClosePull:          {Repeat: RepeatSame, Args: []string{"pull"}, Reverses: CreateDraftPull},
	DeleteBranch:       {Repeat: RepeatRefused, Args: []string{"branch", "expected_head"}, Reverses: CreateBranch},
}

// Kinds lists every effect in a fixed order.
func Kinds() []Kind { return slices.Clone(kinds) }

// SpecOf describes a kind. It is false for anything that is not in the list.
func SpecOf(k Kind) (Spec, bool) {
	s, ok := specs[k]
	s.Args = slices.Clone(s.Args)
	return s, ok
}

// SettledMS is the time after which a request that timed out can no longer arrive. An assumption about the service, stated in the guide.
const SettledMS = 150_000

// Args are the arguments of an effect. Each kind uses the ones that its Spec lists and no other.
type Args struct {
	Branch       string       `json:"branch,omitzero"`
	SHA          string       `json:"sha,omitzero"`
	ExpectedHead string       `json:"expected_head,omitzero"`
	PatchDigest  string       `json:"patch_digest,omitzero"`
	Files        []FileChange `json:"files,omitzero"`
	Base         string       `json:"base,omitzero"`
	Title        string       `json:"title,omitzero"`
	Body         string       `json:"body,omitzero"`
	Pull         int64        `json:"pull,omitzero"`
	Reviewers    []string     `json:"reviewers,omitzero"`
	AfterAttempt int64        `json:"after_attempt,omitzero"`
	Tag          string       `json:"tag,omitzero"`
	Release      int64        `json:"release,omitzero"`
}

// names lists the members that are set, in order.
func (a Args) names() []string {
	var out []string
	for _, m := range []struct {
		name string
		set  bool
	}{
		{"after_attempt", a.AfterAttempt != 0}, {"base", a.Base != ""}, {"body", a.Body != ""}, {"branch", a.Branch != ""}, {"expected_head", a.ExpectedHead != ""},
		{"files", a.Files != nil}, {"patch_digest", a.PatchDigest != ""}, {"pull", a.Pull != 0}, {"release", a.Release != 0}, {"reviewers", a.Reviewers != nil},
		{"sha", a.SHA != ""}, {"tag", a.Tag != ""}, {"title", a.Title != ""},
	} {
		if m.set {
			out = append(out, m.name)
		}
	}
	return out
}

type keyed struct {
	Schema   string `json:"schema"`
	Workflow string `json:"workflow"`
	Kind     Kind   `json:"kind"`
	Args     Args   `json:"args"`
}

// OperationKey is the idempotency key of a request. The same request has the same key on every machine and after every restart.
func OperationKey(workflow string, kind Kind, args Args) (string, error) {
	spec, ok := specs[kind]
	if !ok {
		return "", wire.Fail(wire.Refused, "operation_disabled")
	}
	if !slices.Equal(args.names(), spec.Args) {
		return "", wire.Fail(wire.Usage, "operation_arguments")
	}
	key, err := wire.Digest(keyed{"dsi.operation.v1", workflow, kind, args})
	if err != nil {
		return "", wire.Fail(wire.Usage, "operation_arguments")
	}
	return key, nil
}

// Marker is written into the visible text of a pull request, comment or release, so that a lost reply can be cleared up by looking.
func Marker(workflow, key string) string { return "dsi-operation: " + workflow + " " + key }
