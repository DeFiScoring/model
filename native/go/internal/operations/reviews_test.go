package operations_test

import (
	"regexp"
	"slices"
	"testing"

	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/operations/evaluation"
)

// reviewers fit the change, are two different people and never the author
func TestReviewersFitTheChange(t *testing.T) {
	t.Parallel()
	k := setup(t, evaluation.Scenario{})
	type selection = operations.Selection
	pick := func(changes ...func(*selection)) ([]string, []string) {
		s := selection{Registry: k.w.Registry, AuthorID: "writer.wes", AuthorName: "wes", Paths: []string{"src/app/main.mjs"}}
		for _, f := range changes {
			f(&s)
		}
		chosen, missing, err := operations.SelectReviewers(s)
		must(t, err)
		return ids(chosen, func(r operations.Reviewer) string { return r.ID }), missing
	}
	for i, x := range []struct {
		change func(*selection)
		want   []string
	}{
		// The author's second account has the lowest load and the widest expertise, and is still not chosen.
		{func(*selection) {}, []string{"reviewer.ada", "reviewer.cyn"}},
		{func(s *selection) { s.Excluded = []string{"ada"} }, []string{"reviewer.ben", "reviewer.cyn"}},
		{func(s *selection) { s.Keep = []string{"reviewer.ben"} }, []string{"reviewer.ben", "reviewer.cyn"}},
		{func(s *selection) { s.Revoked = func(id string) (bool, error) { return id == "reviewer.cyn", nil } }, []string{"reviewer.ada", "reviewer.dov"}},
		{func(s *selection) { s.AuthorID = "WRITER.WES" }, []string{"reviewer.ada", "reviewer.cyn"}},
		// The order of the registry does not matter.
		{func(s *selection) { s.Registry = slices.Clone(s.Registry); slices.Reverse(s.Registry) }, []string{"reviewer.ada", "reviewer.cyn"}},
	} {
		got, missing := pick(x.change)
		equal(t, got, x.want, i)
		equal(t, len(missing), 0, i)
	}
	// Nobody is better than somebody without the expertise.
	got, missing := pick(func(s *selection) { s.Paths = []string{"docs/x.md"} })
	equal(t, got, []string{})
	equal(t, missing, []string{codeR, secR})
	// One person cannot fill both roles.
	_, missing = pick(func(s *selection) {
		s.Registry = []operations.Account{{ID: "x.1", Person: "x", Role: codeR, Expertise: []string{"src/"}}, {ID: "x.2", Person: "x", Role: secR, Expertise: []string{"src/"}}}
	})
	equal(t, missing, []string{secR})
}

// the judgement follows the newest valid review of this patch
func TestNewestReviewCounts(t *testing.T) {
	t.Parallel()
	k, _, _, v := ready(t, evaluation.Scenario{Reviews: []plan{{codeR: "silent", secR: "silent"}}}, "review_requested")
	sign := func(by string, s evaluation.Statement) any {
		s.Kind, s.SubjectKind, s.Subject = "review", "patch", v.PatchDigest
		return k.w.Sign(by, s)
	}
	changes := evaluation.Statement{Outcome: "deny", Reason: "changes_requested"}
	older := changes
	older.Back = 5 * minute
	a, c, no := sign("reviewer.ada", evaluation.Statement{}), sign("reviewer.cyn", evaluation.Statement{}), sign("reviewer.ada", changes)
	for _, x := range []struct {
		note, want string
		envelopes  []any
		threads    []operations.Thread
	}{
		{"both", "approved", []any{a, c}, nil}, {"one", "pending", []any{a}, nil}, {"none", "pending", nil, nil},
		{"an open thread", "pending", []any{a, c}, []operations.Thread{{ID: "t"}}},
		{"an older objection was replaced", "approved", []any{a, c, sign("reviewer.ada", older)}, nil},
		{"a newer objection", "changes_requested", []any{sign("reviewer.ada", evaluation.Statement{Back: 5 * minute}), c, no}, nil},
		{"at the same moment the stricter one counts", "changes_requested", []any{a, no, c}, nil},
		{"an objection counts although somebody else was assigned", "rejected", []any{a, c, sign("reviewer.dov", evaluation.Statement{Outcome: "deny", Reason: "unsafe"})}, nil},
		{"two code reviews are not a security review", "pending", []any{a, sign("reviewer.ben", evaluation.Statement{})}, nil},
	} {
		equal(t, k.judge(v, x.envelopes, 1, x.threads...).Status, x.want, x.note)
	}
	r := k.judge(v, []any{sign("reviewer.wes2", evaluation.Statement{}), sign("reviewer.ada", evaluation.Statement{Key: "stranger.sam"}), sign("reviewer.cyn", evaluation.Statement{Epoch: 2}), map[string]any{"junk": 1}, nil}, 1).Refused
	codes := ids(r, func(x operations.RefusedReview) string { return x.Code })
	slices.Sort(codes)
	equal(t, codes, []string{"bad_signature", "from_an_earlier_epoch", "malformed", "malformed", "not_independent"})
	// A new candidate makes every earlier review worthless.
	next := *v
	next.PatchDigest = long("0", 64)
	equal(t, k.judge(&next, []any{a, c}, 1).Status, "pending")
}

// a release candidate is bound to its parts and lists what is missing
func TestReleaseIsBoundToItsParts(t *testing.T) {
	t.Parallel()
	k, _, _, v := ready(t, evaluation.Scenario{}, "decision_pending")
	verdict := k.judge(v, k.w.GitHub.Reviews(v.Pull), 1)
	base := operations.Parts{View: v, Receipt: v.Receipt, CI: &operations.Gate{Accepted: true, SHA: v.Head}, Verdict: &verdict, Limitations: []string{"Simulated."}, Rollback: []string{"Delete the branch."}, Candidate: 1}
	r := operations.BuildRelease(base)
	equal(t, []bool{r.Ready, r.Simulation, r.Qualified, r.HumanApproval.Required}, []bool{true, true, false, true})
	equal(t, []any{r.Blockers, r.Authorizes, r.HumanApproval.Given, r.Revision.Head, len(r.Reviews)}, []any{[]string{}, "nothing", []string{}, v.Head, 2})
	if len(r.Observability) == 0 || !operations.ReleaseMatches(r, base) {
		t.Fatal(r)
	}
	edited := r
	edited.Limitations = []string{}
	if operations.ReleaseMatches(edited, base) {
		t.Fatal("an edited release matches")
	}
	file := func(p *operations.Parts, path string) {
		x := *v
		x.Files = []operations.FileChange{{Path: path, Digest: ptr("x")}}
		p.View = &x
	}
	reviews := func(f func(*operations.Verdict)) func(*operations.Parts) {
		return func(p *operations.Parts) { x := verdict; f(&x); p.Verdict = &x }
	}
	build := func(f func(*operations.Parts)) operations.Release {
		p := base
		f(&p)
		return operations.BuildRelease(p)
	}
	const migration, lock = "db/migrations/1.sql", "package-lock.json"
	for _, x := range []struct {
		code   string
		change func(*operations.Parts)
	}{
		{"tests_not_proven", func(p *operations.Parts) { p.Receipt = nil }},
		{"tests_not_proven", func(p *operations.Parts) { x := *v.Receipt; x.BaseSHA = long("0", 40); p.Receipt = &x }},
		{"ci_not_accepted", func(p *operations.Parts) { p.CI = &operations.Gate{SHA: v.Head} }}, {"ci_not_accepted", func(p *operations.Parts) { p.CI = &operations.Gate{Accepted: true, SHA: "x"} }},
		{"review_not_approved", reviews(func(x *operations.Verdict) { x.Status = "pending" })}, {"review_not_approved", reviews(func(x *operations.Verdict) { x.Head = "x" })},
		{"review_role_missing", reviews(func(x *operations.Verdict) { x.Accepted = x.Accepted[1:] })},
		{"limitations_not_stated", func(p *operations.Parts) { p.Limitations = nil }}, {"rollback_not_stated", func(p *operations.Parts) { p.Rollback = nil }},
		{"dependency_change_not_explained", func(p *operations.Parts) { file(p, lock) }}, {"migration_without_reversal", func(p *operations.Parts) { file(p, migration) }},
		{"migration_without_reversal", func(p *operations.Parts) {
			file(p, migration)
			p.MigrationPlan = &operations.MigrationPlan{Steps: []string{"x"}}
		}},
		{"shared_contract_without_compatibility_evidence", func(p *operations.Parts) { file(p, "contracts/a.json") }}, {"nothing_changed", func(p *operations.Parts) { x := *v; x.Files = nil; p.View = &x }},
	} {
		if got := build(x.change); got.Ready || !slices.Contains(got.Blockers, x.code) {
			t.Error(x.code, got.Blockers)
		}
	}
	if !build(func(p *operations.Parts) {
		file(p, "package.json")
		p.DependencyNotes = []operations.DependencyNote{{Path: "package.json", Note: "why"}}
	}).Ready || !build(func(p *operations.Parts) {
		file(p, migration)
		p.MigrationPlan = &operations.MigrationPlan{Reversible: true, Steps: []string{"drop"}}
	}).Ready {
		t.Fatal("an explained change is blocked")
	}
	l := build(func(p *operations.Parts) {
		p.CI = &operations.Gate{Accepted: true, SHA: v.Head, Mixed: []string{"Check"}}
	}).Limitations
	if !regexp.MustCompile("both outcomes").MatchString(l[len(l)-1]) {
		t.Fatal(l)
	}
	if build(func(p *operations.Parts) { p.Candidate, p.Supersedes = 2, r.ReleaseDigest }).ReleaseDigest == r.ReleaseDigest {
		t.Fatal("two candidates have one digest")
	}
}

// a replaced candidate leaves one draft release, and the new one names the old
func TestReplacedCandidate(t *testing.T) {
	t.Parallel()
	k, _, e, v := ready(t, evaluation.Scenario{}, "decision_pending")
	k.w.Revoke("reviewer.cyn")
	k.until(e, "review_requested")
	n := k.until(e, "decision_pending")
	equal(t, n.Release.Version, operations.ReleaseVersion{Candidate: 2, Supersedes: &v.ReleaseDigest})
	equal(t, len(k.w.GitHub.Releases()), 1)
	_, err := e.Decide(t.Context(), k.wf, k.w.Approve("release", v.ReleaseDigest, "", evaluation.Statement{}))
	refused(t, err, "approval_for_something_else")
}

// an objection is not lost by order, notation or time
func TestObjectionIsNotLost(t *testing.T) {
	t.Parallel()
	k, _, _, v := ready(t, evaluation.Scenario{Reviews: []plan{{codeR: "silent", secR: "silent"}}}, "review_requested")
	sign := func(by string, s evaluation.Statement) any {
		s.Kind, s.SubjectKind, s.Subject = "review", "patch", v.PatchDigest
		return k.w.Sign(by, s)
	}
	deny := func(back int64, life *int64, key string) any {
		return sign("reviewer.cyn", evaluation.Statement{Outcome: "deny", Reason: "unsafe", Back: back, Life: life, Key: key})
	}
	a, c := sign("reviewer.ada", evaluation.Statement{}), sign("reviewer.cyn", evaluation.Statement{})
	no, abstain := deny(0, nil, ""), sign("reviewer.cyn", evaluation.Statement{Outcome: "abstain", Reason: "x"})
	old, kept := deny(120*minute, ptr(10*minute), ""), sign("reviewer.cyn", evaluation.Statement{Back: 60 * minute, Life: ptr(10 * minute)})
	for _, x := range []struct {
		note, want string
		epoch      int64
		envelopes  []any
	}{
		{"order", "rejected", 1, []any{a, no, abstain}}, {"order", "rejected", 1, []any{a, abstain, no}}, {"order", "rejected", 1, []any{a, c, no}}, {"order", "rejected", 1, []any{a, no, c}},
		{"an approval that ran out does not bring back the objection it replaced", "pending", 1, []any{a, old, kept}},
		{"a new generation", "rejected", 2, []any{a, no, c}}, {"nor does a new generation", "pending", 2, []any{a, old, c}},
		{"time does not end an objection", "rejected", 1, []any{a, old}}, {"its author can", "approved", 1, []any{a, old, c}},
		{"a new generation does not end it", "rejected", 2, []any{old}}, {"but it ends approvals", "pending", 2, []any{a, c}},
		{"one from the future does not count yet", "approved", 1, []any{a, deny(-10*minute, nil, ""), c}},
		{"a forged one never counts", "approved", 1, []any{a, deny(5*minute, ptr(minute), "stranger.sam"), c}},
	} {
		equal(t, k.judge(v, x.envelopes, x.epoch).Status, x.want, x.note)
	}
}
