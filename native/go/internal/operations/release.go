package operations

import (
	"fmt"
	"regexp"
	"slices"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// This file builds a release candidate: everything that a person needs to decide, bound to one exact revision. It is a proposal in a
// simulation. It authorizes nothing and it is not a qualification.

var (
	dependencyFile = regexp.MustCompile(`(?i)(^|/)(package(-lock)?\.json|yarn\.lock|pnpm-lock\.yaml|requirements[^/]*\.txt|pyproject\.toml|poetry\.lock|foundry\.toml|go\.(mod|sum)|cargo\.(toml|lock))$`)
	migrationFile  = regexp.MustCompile(`(?i)(^|/)migrations?/|\.sql$`)
	sharedFile     = regexp.MustCompile(`^(contracts|policy|\.github)/`)
)

// Signals are what somebody should watch after a merge.
var Signals = [...]string{"error rate of the changed commands", "required checks on the base branch after the merge", "new ledger entries with an unknown outcome", "refused operations by reason"}

// DependencyNote explains why a dependency file changed.
type DependencyNote struct {
	Path string `json:"path"`
	Note string `json:"note"`
}

// MigrationPlan says how a migration is undone.
type MigrationPlan struct {
	Reversible bool     `json:"reversible"`
	Steps      []string `json:"steps"`
}

// Parts are everything that a release is built from.
type Parts struct {
	View            *View
	Receipt         *Receipt
	CI              *Gate
	Verdict         *Verdict
	DependencyNotes []DependencyNote
	MigrationPlan   *MigrationPlan
	Compatibility   []string
	Limitations     []string
	Rollback        []string
	Candidate       int
	Supersedes      string // digest of the earlier candidate, or ""
}

// ReleaseVersion counts the candidates of a workflow.
type ReleaseVersion struct {
	Candidate  int     `json:"candidate"`
	Supersedes *string `json:"supersedes"`
}

// ReleaseRevision is the exact code of a release.
type ReleaseRevision struct {
	Repo   string `json:"repo"`
	Base   string `json:"base"`
	Head   string `json:"head"`
	Branch string `json:"branch"`
	Pull   int64  `json:"pull"`
}

// ChangedFile is one file of a release.
type ChangedFile struct {
	Path   string  `json:"path"`
	Change string  `json:"change"`
	Digest *string `json:"digest"`
}

// ReleaseTests names the proof of the tests.
type ReleaseTests struct {
	ReceiptDigest *string `json:"receipt_digest"`
	Result        *string `json:"result"`
	Counts        *Counts `json:"counts"`
	Verifier      *string `json:"verifier"`
}

// ReleaseCI is the CI result of a release. Inconsistent names checks that both failed and passed.
type ReleaseCI struct {
	Checks       []GateCheck `json:"checks"`
	Reruns       int         `json:"reruns"`
	Inconsistent []string    `json:"inconsistent"`
}

// ReleaseReview is one approval behind a release.
type ReleaseReview struct {
	By             string `json:"by"`
	Role           string `json:"role"`
	DecisionDigest string `json:"decision_digest"`
	ExpiresAt      string `json:"expires_at"`
}

// DependencyChange is a changed dependency file and its explanation.
type DependencyChange struct {
	Path string  `json:"path"`
	Note *string `json:"note"`
}

// ReleaseMigration holds the migrations of a release.
type ReleaseMigration struct {
	Files []string       `json:"files"`
	Plan  *MigrationPlan `json:"plan"`
}

// HumanApproval says what a person still has to decide. Given is always empty: a bundle cannot approve itself.
type HumanApproval struct {
	Required bool     `json:"required"`
	Role     string   `json:"role"`
	For      []string `json:"for"`
	Given    []string `json:"given"`
}

// ReleaseContent is what the release digest covers.
type ReleaseContent struct {
	Schema            string             `json:"schema"`
	Workflow          string             `json:"workflow"`
	Version           ReleaseVersion     `json:"version"`
	Simulation        bool               `json:"simulation"`
	Qualified         bool               `json:"qualified"`
	Authorizes        string             `json:"authorizes"`
	Revision          ReleaseRevision    `json:"revision"`
	PatchDigest       string             `json:"patch_digest"`
	ChangedFiles      []ChangedFile      `json:"changed_files"`
	Tests             ReleaseTests       `json:"tests"`
	CI                ReleaseCI          `json:"ci"`
	Reviews           []ReleaseReview    `json:"reviews"`
	DependencyChanges []DependencyChange `json:"dependency_changes"`
	Migration         ReleaseMigration   `json:"migration"`
	SharedContracts   []string           `json:"shared_contracts"`
	Compatibility     []string           `json:"compatibility"`
	Limitations       []string           `json:"limitations"`
	Rollback          []string           `json:"rollback"`
	Observability     []string           `json:"observability"`
	HumanApproval     HumanApproval      `json:"human_approval"`
	Blockers          []string           `json:"blockers"`
}

// Release is a release candidate. Ready means that nothing blocks it, not that anybody allowed it.
type Release struct {
	ReleaseContent
	Ready         bool   `json:"ready"`
	ReleaseDigest string `json:"release_digest"`
}

func releaseReviews(verdict *Verdict) []ReleaseReview {
	reviews := make([]ReleaseReview, 0, len(verdict.Accepted))
	for _, a := range verdict.Accepted {
		reviews = append(reviews, ReleaseReview{a.By, a.Role, a.Digest, a.ExpiresAt})
	}
	return reviews
}

// releaseEvidenceMatches binds completion in the ledger to the same evidence
// the owner saw, even when a caller invokes the ledger without the engine.
func releaseEvidenceMatches(v *View, ci *Gate, verdict *Verdict) bool {
	r := v.Release
	if r == nil || !intact(r) || r.ReleaseDigest != v.ReleaseDigest || !ReceiptMatches(v, v.Receipt) || v.Receipt.Result != "passed" {
		return false
	}
	receipt, err := wire.Digest(v.Receipt)
	return err == nil && value(r.Tests.ReceiptDigest) == receipt &&
		r.Revision == (ReleaseRevision{v.Repo, v.BaseSHA, v.Head, v.Branch, v.Pull}) && r.PatchDigest == v.PatchDigest &&
		ci != nil && ci.Accepted && ci.SHA == v.Head && r.CI.Reruns == v.Reruns &&
		sameJSON(r.CI.Checks, ci.Checks) && sameJSON(r.CI.Inconsistent, ci.Mixed) &&
		approved(v, &Facts{Verdict: verdict}) && sameJSON(r.Reviews, releaseReviews(verdict))
}

// BuildRelease depends only on its parts, so another person can rebuild a release and compare the digest.
func BuildRelease(p Parts) Release {
	v := p.View
	files := make([]ChangedFile, len(v.Files))
	for i, f := range v.Files {
		files[i] = ChangedFile{f.Path, "changed", f.Digest}
		if f.Digest == nil {
			files[i].Change = "deleted"
		}
	}
	slices.SortStableFunc(files, func(a, b ChangedFile) int { return wire.Compare(a.Path, b.Path) })
	pick := func(re *regexp.Regexp) []string {
		out := []string{}
		for _, f := range files {
			if re.MatchString(f.Path) {
				out = append(out, f.Path)
			}
		}
		return out
	}
	noteOf := func(path string) *string {
		for i := range p.DependencyNotes {
			if p.DependencyNotes[i].Path == path {
				return &p.DependencyNotes[i].Note
			}
		}
		return nil
	}
	dependencies, migrations, shared := pick(dependencyFile), pick(migrationFile), pick(sharedFile)
	r, ci, verdict := p.Receipt, p.CI, p.Verdict
	if verdict == nil {
		verdict = &Verdict{}
	}
	blockers := []string{}
	block := func(when bool, code string) {
		if when {
			blockers = append(blockers, code)
		}
	}
	block(!ReceiptMatches(v, r) || r.Result != "passed", "tests_not_proven")
	block(ci == nil || !ci.Accepted || ci.SHA != v.Head, "ci_not_accepted")
	block(verdict.Status != "approved" || verdict.Head != v.Head || verdict.PatchDigest != v.PatchDigest, "review_not_approved")
	block(!all(RequiredRoles[:], func(role string) bool {
		return slices.ContainsFunc(verdict.Accepted, func(a Accepted) bool { return a.Role == role })
	}), "review_role_missing")
	block(slices.ContainsFunc(dependencies, func(d string) bool { return noteOf(d) == nil }), "dependency_change_not_explained")
	block(len(migrations) > 0 && (p.MigrationPlan == nil || !p.MigrationPlan.Reversible || len(p.MigrationPlan.Steps) == 0), "migration_without_reversal")
	block(len(shared) > 0 && len(p.Compatibility) == 0, "shared_contract_without_compatibility_evidence")
	block(len(p.Limitations) == 0, "limitations_not_stated")
	block(len(p.Rollback) == 0, "rollback_not_stated")
	block(len(files) == 0, "nothing_changed")
	slices.SortFunc(blockers, wire.Compare)

	c := ReleaseContent{
		Schema: "dsi.release-candidate.v1", Workflow: v.ID, Version: ReleaseVersion{p.Candidate, optional(p.Supersedes)}, Simulation: true, Authorizes: "nothing",
		Revision: ReleaseRevision{v.Repo, v.BaseSHA, v.Head, v.Branch, v.Pull}, PatchDigest: v.PatchDigest, ChangedFiles: files,
		CI: ReleaseCI{Checks: []GateCheck{}, Reruns: v.Reruns, Inconsistent: []string{}}, Reviews: []ReleaseReview{}, DependencyChanges: []DependencyChange{},
		Migration: ReleaseMigration{Files: migrations}, SharedContracts: shared, Compatibility: append([]string{}, p.Compatibility...),
		Limitations: append([]string{}, p.Limitations...), Rollback: append([]string{}, p.Rollback...), Observability: Signals[:],
		HumanApproval: HumanApproval{Required: true, Role: "human-owner", For: []string{"release decision", "merge", "deployment"}, Given: []string{}}, Blockers: blockers,
	}
	if r != nil {
		c.Tests = ReleaseTests{Result: &r.Result, Counts: &r.Counts, Verifier: &r.Verifier.ID}
		if d, err := wire.Digest(r); err == nil {
			c.Tests.ReceiptDigest = &d
		}
	}
	if ci != nil {
		c.CI.Checks, c.CI.Inconsistent = append(c.CI.Checks, ci.Checks...), append(c.CI.Inconsistent, ci.Mixed...)
		if n := len(ci.Mixed); n > 0 {
			c.Limitations = append(c.Limitations, fmt.Sprintf("Checks with both outcomes on this commit: %d. A rerun passed, the cause is not known.", n))
		}
	}
	c.Reviews = releaseReviews(verdict)
	for _, d := range dependencies {
		c.DependencyChanges = append(c.DependencyChanges, DependencyChange{d, noteOf(d)})
	}
	if len(migrations) > 0 {
		c.Migration.Plan = p.MigrationPlan
	}
	c = clone(c) // nobody can change the parts afterwards and with them the bundle
	d, err := wire.Digest(c)
	return Release{ReleaseContent: c, Ready: len(blockers) == 0 && err == nil, ReleaseDigest: d}
}

// ReleaseMatches rebuilds a release from its parts and compares all of it. The ledger itself checks that a release fits its own digest.
func ReleaseMatches(r Release, p Parts) bool { return sameJSON(r, BuildRelease(p)) }
