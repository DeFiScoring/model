package operations

import (
	"bytes"
	"regexp"
	"slices"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// The engineering lifecycle as data: states, transitions, the evidence that each one needs and the preconditions that are checked
// again whenever it is tried. Everything that is not listed is denied.

// Mode says who can move a workflow in a state.
type Mode string

// Modes of a state.
const (
	Open     Mode = "open"     // the engine can act
	Stopped  Mode = "stopped"  // only a person moves it
	Terminal Mode = "terminal" // nothing moves it
)

var stateNames = []string{
	"task_proposed", "scope_verified", "ownership_verified", "dependency_ready", "branch_proposed", "commit_prepared",
	"tests_running", "tests_passed", "tests_failed", "draft_pr_prepared", "review_requested", "changes_requested", "revised_candidate",
	"ci_pending", "ci_failed", "ci_accepted", "release_prepared", "decision_pending",
	"escalated", "rolled_back", "aborted", "completed_simulation",
}

// StateNames lists all 22 states in the order of the lifecycle.
func StateNames() []string { return slices.Clone(stateNames) }

// ModeOf is the mode of a state, or "" for one that does not exist.
func ModeOf(state string) Mode {
	switch state {
	case "escalated":
		return Stopped
	case "rolled_back", "aborted", "completed_simulation":
		return Terminal
	}
	if slices.Contains(stateNames, state) {
		return Open
	}
	return ""
}

// Limits of one workflow. After them a person decides.
const (
	MaxRounds     = 3
	MaxReruns     = 1
	MaxReopenings = 3
	MaxAttempts   = 3
	MaxOperations = 60
)

// Facts are the evidence of a transition. A fact that is not given is absent from the stored event, and a transition that needs it is denied.
type Facts struct {
	Task            *Task        `json:"task,omitzero"`
	IssueOpen       bool         `json:"issue_open,omitzero"`
	BaseHead        string       `json:"base_head,omitzero"`
	SnapshotDigest  string       `json:"snapshot_digest,omitzero"`
	Owners          []Owner      `json:"owners,omitzero"`
	Competing       []int64      `json:"competing,omitzero"` // empty, not nil, when there is none
	OwnershipDigest string       `json:"ownership_digest,omitzero"`
	Dependencies    []Dependency `json:"dependencies,omitzero"`
	Operation       string       `json:"operation,omitzero"`
	Branch          string       `json:"branch,omitzero"`
	Head            string       `json:"head,omitzero"`
	PatchDigest     string       `json:"patch_digest,omitzero"`
	Files           []FileChange `json:"files,omitzero"`
	Answers         []string     `json:"answers,omitzero"`
	Receipt         *Receipt     `json:"receipt,omitzero"`
	Pull            int64        `json:"pull,omitzero"`
	Reviewers       []Reviewer   `json:"reviewers,omitzero"`
	Verdict         *Verdict     `json:"verdict,omitzero"`
	CI              *Gate        `json:"ci,omitzero"`
	Analysis        *Analysis    `json:"analysis,omitzero"`
	Release         *Release     `json:"release,omitzero"`
	ReleaseDigest   string       `json:"release_digest,omitzero"`
	Reason          string       `json:"reason,omitzero"`
	Approval        *Approval    `json:"approval,omitzero"` // only the ledger sets it, after the authority confirmed it
	RemoteLeft      *int         `json:"remote_left,omitzero"`
	Residue         []string     `json:"residue,omitzero"`
}

// has tells whether a piece of evidence is given.
func (f *Facts) has(name string) bool {
	switch name {
	case "task":
		return f.Task != nil
	case "base_head":
		return f.BaseHead != ""
	case "snapshot_digest":
		return f.SnapshotDigest != ""
	case "owners":
		return f.Owners != nil
	case "competing":
		return f.Competing != nil
	case "ownership_digest":
		return f.OwnershipDigest != ""
	case "dependencies":
		return f.Dependencies != nil
	case "operation":
		return f.Operation != ""
	case "branch":
		return f.Branch != ""
	case "head":
		return f.Head != ""
	case "patch_digest":
		return f.PatchDigest != ""
	case "files":
		return f.Files != nil
	case "answers":
		return f.Answers != nil
	case "receipt":
		return f.Receipt != nil
	case "pull":
		return f.Pull != 0
	case "reviewers":
		return f.Reviewers != nil
	case "verdict":
		return f.Verdict != nil
	case "ci":
		return f.CI != nil
	case "analysis":
		return f.Analysis != nil
	case "release":
		return f.Release != nil
	case "release_digest":
		return f.ReleaseDigest != ""
	case "reason":
		return f.Reason != ""
	case "approval":
		return f.Approval != nil
	case "remote_left":
		return f.RemoteLeft != nil
	case "residue":
		return f.Residue != nil
	}
	return false
}

// op is a confirmed operation of this kind that did what the facts say, not just any operation of the kind.
func op(kind Kind, fits func(*View, *Facts, *Operation) bool) func(*View, *Facts) bool {
	return func(v *View, f *Facts) bool {
		o := v.Ops.Get(f.Operation)
		return o != nil && o.State == "confirmed" && o.Kind == kind && o.Result != nil && fits(v, f, o)
	}
}

func intact(r *Release) bool {
	d, err := wire.Digest(r.ReleaseContent)
	return r.Ready && len(r.Blockers) == 0 && err == nil && d == r.ReleaseDigest
}

// ReceiptMatches checks the independent receipt against the task and candidate.
func ReceiptMatches(v *View, r *Receipt) bool {
	if r == nil || len(wire.Problems("receipt", r)) > 0 {
		return false
	}
	done, ok := wire.UTCMillis(r.FinishedAt)
	return r.TaskID == v.Task.ID && r.Repo == v.Repo && r.BaseSHA == v.BaseSHA && r.Subject.Kind == "patch" && r.Subject.Digest == v.PatchDigest &&
		r.Independent && r.Author.ID == v.Author.ID &&
		// An older receipt says nothing about this candidate. The ledger refuses one from the future, because it knows the time.
		ok && done >= v.CandidateAt && lower(r.Verifier.ID) != lower(v.Author.ID)
}

func approved(v *View, f *Facts) bool {
	return f.Verdict != nil && f.Verdict.Status == "approved" && f.Verdict.PatchDigest == v.PatchDigest && f.Verdict.Head == v.Head
}

func filesInScope(v *View, files []FileChange) bool {
	return len(files) > 0 && !slices.ContainsFunc(files, func(p FileChange) bool {
		return !wire.InScope(p.Path, v.Task.Scope.Write) || wire.InScope(p.Path, v.Task.Scope.Exclude)
	})
}

func all[T any](xs []T, ok func(T) bool) bool {
	return !slices.ContainsFunc(xs, func(x T) bool { return !ok(x) })
}

func sameJSON(a, b any) bool {
	x, err1 := wire.Canonical(a)
	y, err2 := wire.Canonical(b)
	return err1 == nil && err2 == nil && bytes.Equal(x, y)
}

var digestForm = regexp.MustCompile(`^[0-9a-f]{64}$`)

// preconditions look at the workflow and the facts. The name is the reason of a denial.
var preconditions = []struct {
	name string
	ok   func(v *View, f *Facts) bool
}{
	{"task_is_a_valid_write_task", func(v *View, f *Facts) bool {
		return f.Task != nil && len(wire.Problems("task", f.Task)) == 0 && f.Task.Mode == "write" && sameJSON(f.Task, v.Task)
	}},
	{"base_is_current", func(v *View, f *Facts) bool { return f.BaseHead == v.BaseSHA }},
	{"issue_is_open", func(_ *View, f *Facts) bool { return f.IssueOpen }},
	{"issue_owns_every_path", func(v *View, f *Facts) bool {
		return len(v.Task.Scope.Write) > 0 && all(v.Task.Scope.Write, func(p string) bool { return slices.Contains(f.Owners, Owner{p, v.Issue}) })
	}},
	{"no_competing_pull_request", func(_ *View, f *Facts) bool { return f.Competing != nil && len(f.Competing) == 0 }},
	{"dependencies_done", func(v *View, f *Facts) bool {
		return all(v.Dependencies, func(n int64) bool { return slices.Contains(f.Dependencies, Dependency{n, "done"}) })
	}},
	{"branch_confirmed", op(CreateBranch, func(v *View, f *Facts, o *Operation) bool {
		return o.Args.Branch == f.Branch && o.Args.SHA == v.BaseSHA
	})},
	{"commit_confirmed", op(PushCommit, func(v *View, f *Facts, o *Operation) bool {
		return o.Args.SHA == f.Head && o.Args.ExpectedHead == v.Head && o.Args.PatchDigest == f.PatchDigest && sameJSON(o.Args.Files, f.Files)
	})},
	{"draft_confirmed", op(CreateDraftPull, func(_ *View, f *Facts, o *Operation) bool { return o.Result.Number == f.Pull })},
	{"review_request_confirmed", op(RequestReviewers, func(v *View, f *Facts, o *Operation) bool {
		return o.Args.Pull == v.Pull && len(f.Reviewers) == len(o.Args.Reviewers) && all(f.Reviewers, func(r Reviewer) bool { return slices.Contains(o.Args.Reviewers, r.ID) })
	})},
	{"rerun_confirmed", op(RerunChecks, func(v *View, _ *Facts, o *Operation) bool {
		return o.Args.SHA == v.Head && o.Args.AfterAttempt == int64(v.Reruns)+1
	})},
	{"draft_release_confirmed", op(CreateDraftRelease, func(v *View, f *Facts, o *Operation) bool {
		return f.Release != nil && o.Args.SHA == v.Head && f.Release.ReleaseDigest != "" && strings.Contains(o.Args.Body, f.Release.ReleaseDigest)
	})},
	{"files_in_scope", func(v *View, f *Facts) bool { return filesInScope(v, f.Files) }},
	{"candidate_changed", func(v *View, f *Facts) bool {
		return digestForm.MatchString(f.PatchDigest) && !slices.Contains(v.Candidates, f.PatchDigest)
	}},
	{"rounds_left", func(v *View, _ *Facts) bool { return v.Round < MaxRounds }},
	{"reopenings_left", func(v *View, _ *Facts) bool { return v.Reopened < MaxReopenings }},
	{"reruns_left", func(v *View, _ *Facts) bool { return v.Reruns < MaxReruns }},
	{"head_unchanged", func(v *View, f *Facts) bool { return f.Head == v.Head }},
	{"receipt_passed", func(v *View, f *Facts) bool { return ReceiptMatches(v, f.Receipt) && f.Receipt.Result == "passed" }},
	{"receipt_not_passed", func(v *View, f *Facts) bool { return ReceiptMatches(v, f.Receipt) && f.Receipt.Result != "passed" }},
	{"reviewers_cover_roles", func(_ *View, f *Facts) bool {
		people := map[string]bool{}
		for _, r := range f.Reviewers {
			people[Plain(r.Person)] = true
		}
		return len(people) == len(f.Reviewers) && all(RequiredRoles[:], func(role string) bool {
			return slices.ContainsFunc(f.Reviewers, func(r Reviewer) bool { return r.Role == role })
		})
	}},
	{"author_does_not_review", func(v *View, f *Facts) bool {
		return len(f.Reviewers) > 0 && all(f.Reviewers, func(r Reviewer) bool { return lower(r.ID) != lower(v.Author.ID) && !Same(r.Person, v.AuthorPerson) })
	}},
	{"changes_were_requested", func(v *View, f *Facts) bool {
		return f.Verdict != nil && f.Verdict.Status == "changes_requested" && f.Verdict.PatchDigest == v.PatchDigest
	}},
	{"review_approved", approved},
	{"review_no_longer_approved", func(v *View, f *Facts) bool {
		return f.Verdict != nil && f.Verdict.Head == v.Head && f.Verdict.Status != "approved"
	}},
	{"ci_passed_on_head", func(v *View, f *Facts) bool { return f.CI != nil && f.CI.Accepted && f.CI.SHA == v.Head }},
	{"ci_not_passed", func(v *View, f *Facts) bool { return f.CI != nil && !f.CI.Accepted && f.CI.SHA == v.Head }},
	{"failure_can_be_rerun", func(v *View, _ *Facts) bool { return slices.Contains(Rerunnable[:], v.Failure) }},
	{"release_ready", func(v *View, f *Facts) bool {
		return f.Release != nil && intact(f.Release) && f.Release.Revision.Head == v.Head && f.Release.PatchDigest == v.PatchDigest
	}},
	{"release_is_current", func(v *View, f *Facts) bool { return f.ReleaseDigest != "" && f.ReleaseDigest == v.ReleaseDigest }},
	{"person_allowed_it", func(_ *View, f *Facts) bool {
		return f.Approval != nil && f.Approval.Verified && f.Approval.ByKind == "human" && f.Approval.Outcome == "allow"
	}},
	{"no_unknown_operation", func(v *View, _ *Facts) bool { return all(v.Ops, func(o *Operation) bool { return !o.unclear() }) }},
	{"no_effect_left", func(v *View, f *Facts) bool { return len(v.Live) == 0 && f.RemoteLeft != nil && *f.RemoteLeft == 0 }},
	{"outcomes_are_certain", func(v *View, _ *Facts) bool {
		return all(v.Ops, func(o *Operation) bool { return o.State == "confirmed" || !o.Ambiguous || o.Certain })
	}},
}

// Preconditions lists the names of all preconditions.
func Preconditions() []string {
	out := make([]string, len(preconditions))
	for i, p := range preconditions {
		out[i] = p.name
	}
	return out
}

func holds(name string, v *View, f *Facts) bool {
	for _, p := range preconditions {
		if p.name == name {
			return p.ok(v, f)
		}
	}
	return false
}

// escalatedFrom stands for the state in which a workflow was stopped.
const escalatedFrom = "@escalated_from"

// Transition is one allowed move.
type Transition struct {
	Event         string   `json:"event"`
	From          []string `json:"from"`
	To            string   `json:"to"`
	Evidence      []string `json:"evidence"`
	Preconditions []string `json:"preconditions"`
}

var transitions = func() []Transition {
	var open []string
	for _, s := range stateNames {
		if ModeOf(s) == Open {
			open = append(open, s)
		}
	}
	list := func(s string) []string {
		if s == "" {
			return []string{}
		}
		return strings.Fields(s)
	}
	t := func(event, from, to, evidence, conditions string) Transition {
		x := Transition{event, list(from), to, list(evidence), list(conditions)}
		if from == "@open" {
			x.From = open
		}
		return x
	}
	return []Transition{
		t("verify_scope", "task_proposed", "scope_verified", "task base_head snapshot_digest", "task_is_a_valid_write_task issue_is_open base_is_current"),
		t("verify_ownership", "scope_verified", "ownership_verified", "owners competing ownership_digest", "issue_owns_every_path no_competing_pull_request"),
		t("ready_dependencies", "ownership_verified", "dependency_ready", "dependencies", "dependencies_done"),
		t("propose_branch", "dependency_ready", "branch_proposed", "operation branch", "branch_confirmed"),
		t("prepare_commit", "branch_proposed", "commit_prepared", "operation head patch_digest files", "commit_confirmed files_in_scope"),
		t("start_tests", "commit_prepared revised_candidate", "tests_running", "head", "head_unchanged"),
		t("pass_tests", "tests_running", "tests_passed", "receipt", "receipt_passed"),
		t("fail_tests", "tests_running", "tests_failed", "receipt", "receipt_not_passed"),
		t("open_draft", "tests_passed", "draft_pr_prepared", "operation pull", "draft_confirmed"),
		t("request_review", "draft_pr_prepared", "review_requested", "operation reviewers", "review_request_confirmed reviewers_cover_roles author_does_not_review"),
		t("replace_reviewers", "review_requested", "review_requested", "operation reviewers", "review_request_confirmed reviewers_cover_roles author_does_not_review"),
		t("request_changes", "review_requested", "changes_requested", "verdict", "changes_were_requested"),
		t("accept_review", "review_requested", "ci_pending", "verdict", "review_approved"),
		t("revise", "tests_failed changes_requested ci_failed", "revised_candidate", "operation head patch_digest files answers", "rounds_left commit_confirmed candidate_changed files_in_scope"),
		t("fail_ci", "ci_pending", "ci_failed", "ci analysis", "ci_not_passed"),
		t("accept_ci", "ci_pending", "ci_accepted", "ci", "ci_passed_on_head"),
		t("rerun_ci", "ci_failed", "ci_pending", "operation", "reruns_left failure_can_be_rerun rerun_confirmed"),
		t("reopen_review", "ci_pending ci_accepted release_prepared decision_pending", "review_requested", "verdict", "reopenings_left review_no_longer_approved"),
		t("prepare_release", "ci_accepted", "release_prepared", "operation release verdict ci", "review_approved ci_passed_on_head release_ready draft_release_confirmed"),
		t("await_decision", "release_prepared", "decision_pending", "release_digest", "release_is_current"),
		// The gates are checked again at the moment of the decision, not only when the release was prepared.
		t("complete", "decision_pending", "completed_simulation", "approval verdict ci release_digest", "person_allowed_it release_is_current review_approved ci_passed_on_head no_unknown_operation"),
		t("escalate", "@open", "escalated", "reason", ""),
		t("resume", "escalated", escalatedFrom, "approval", "person_allowed_it no_unknown_operation"),
		t("roll_back", "escalated", "rolled_back", "approval remote_left residue", "person_allowed_it no_unknown_operation outcomes_are_certain no_effect_left"),
		// Ends a workflow that left nothing behind. The engine may do it before it stops, afterwards only a person.
		t("abort", "@open", "aborted", "reason remote_left", "no_unknown_operation outcomes_are_certain no_effect_left"),
		t("close", "escalated", "aborted", "approval remote_left", "person_allowed_it no_unknown_operation outcomes_are_certain no_effect_left"),
	}
}()

// Transitions lists every allowed move.
func Transitions() []Transition { return clone(transitions) }

// Check tells where an event would take a workflow, or why it is denied. A missing fact is a denial.
func Check(v *View, event string, f *Facts) (to, denied string) {
	i := slices.IndexFunc(transitions, func(t Transition) bool { return t.Event == event })
	if i < 0 {
		return "", "unknown_event"
	}
	t := &transitions[i]
	switch {
	case !slices.Contains(t.From, v.State) && ModeOf(v.State) == Terminal:
		return "", "workflow_is_finished"
	case !slices.Contains(t.From, v.State):
		return "", "transition_not_allowed"
	case v.RollingBack != nil && event != "roll_back":
		return "", "rollback_in_progress"
	}
	if f == nil {
		f = &Facts{}
	}
	for _, e := range t.Evidence {
		if !f.has(e) {
			return "", "evidence_missing_" + e
		}
	}
	for _, p := range t.Preconditions {
		if !holds(p, v, f) {
			return "", p
		}
	}
	if t.To == escalatedFrom {
		if v.EscalatedFrom == "decision_pending" && v.Reason == "release_evidence_changed" {
			return "ci_pending", ""
		}
		return v.EscalatedFrom, ""
	}
	return t.To, ""
}

// Pair is one cell of the table of states and events.
type Pair struct {
	State   string `json:"state"`
	Event   string `json:"event"`
	Allowed bool   `json:"allowed"`
}

// Matrix has every pair of a state and an event.
func Matrix() []Pair {
	var out []Pair
	for _, s := range stateNames {
		for _, t := range transitions {
			out = append(out, Pair{s, t.Event, slices.Contains(t.From, s)})
		}
	}
	return out
}
