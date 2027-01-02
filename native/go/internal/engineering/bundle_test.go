package engineering_test

import (
	"regexp"
	"slices"
	"strings"
	"testing"

	. "github.com/DeFiScoring/model/native/go/internal/engineering"
	"github.com/DeFiScoring/model/native/go/internal/engineering/evaluation"
	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/repair"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

func finish(t *testing.T, id string, rounds ...evaluation.Round) (evaluation.Finished, evaluation.Row) {
	t.Helper()
	s, ok := evaluation.ScenarioOf(id)
	if !ok {
		t.Fatal(id)
	}
	if rounds != nil {
		s.Rounds = rounds
	}
	var seen evaluation.Finished
	r := must[evaluation.Row](t)(evaluation.Run(t.Context(), s, evaluation.Options{Host: hostOf(t), OnBundle: func(f evaluation.Finished) { seen = f }}))
	return seen, r
}

func kindsOf(b *Bundle) []string {
	out := []string{}
	for _, c := range b.Claims {
		out = append(out, c.Kind)
	}
	return out
}

var headingRE = regexp.MustCompile(`(?m)^## (.+)$`)

func TestAFinishedBundleHasAPatchEvidenceAndAWayBack(t *testing.T) {
	t.Parallel()
	f, _ := finish(t, "d1-migration-repaired")
	b := f.Bundle
	if !b.Ready || !b.Draft || !b.Simulation || b.Qualified || b.Authorizes != "nothing" {
		t.Errorf("%t %t %t %t %s", b.Ready, b.Draft, b.Simulation, b.Qualified, b.Authorizes)
	}
	equal(t, kindsOf(b), []string{"reproduced", "verified", "reviewed", "ci_passed"})
	paths := []string{}
	for _, x := range b.Patch.Files {
		paths = append(paths, x.Path)
	}
	equal(t, paths, []string{"migrations/0002_item_unit.sql", "src/items.mjs", "test/regression.test.mjs"})
	digest := regexp.MustCompile(`^[0-9a-f]{64}$`)
	for _, c := range b.Claims {
		if !digest.MatchString(c.Evidence.Digest) || c.Recheck == "" || !slices.Contains([]string{"observed", "reviewed", "simulated"}, c.Strength) {
			t.Error(text(c))
		}
	}
	verified, reviewed := b.Claims[1], b.Claims[2]
	if verified.Subject.Digest != b.Patch.Digest || reviewed.Subject.Head == nil || verified.Subject.Head == nil || *reviewed.Subject.Head != *verified.Subject.Head || reviewed.Strength != "simulated" {
		t.Error(text(b.Claims))
	}
	if !slices.Contains(verified.Evidence.Checks, "check.migration-on-rows") || len(reviewed.Evidence.Decisions) != 2 {
		t.Error(text(b.Claims))
	}
	if len(b.Approvals) != 1 || b.Approvals[0].Outcome != "allow" || *b.Approvals[0].PatchDigest != b.Patch.Digest {
		t.Error(text(b.Approvals))
	}
	unknown := []string{}
	for _, u := range b.Unknown {
		unknown = append(unknown, u.Kind)
	}
	equal(t, unknown, []string{"question", "question", "no_sources", "no_experience"})
	if !strings.HasPrefix(b.Rollback[0], "After a merge: revert") || !slices.ContainsFunc(b.Rollback, func(l string) bool { return strings.Contains(l, "Keep the column") }) {
		t.Error(b.Rollback)
	}
	if !slices.Contains(b.Person, "Back up the database and apply the migration.") {
		t.Error(b.Person)
	}
	for why, change := range map[string]func(*Parts){
		"no answer": func(p *Parts) { p.Answers = nil }, "no signature": func(p *Parts) { p.Signer = func(any, string) *Signer { return nil } },
		"nobody checks signatures": func(p *Parts) { p.Signer = nil },
		"not a reviewer": func(p *Parts) {
			p.Signer = func(any, string) *Signer { return &Signer{ID: "somebody.else", Kind: "model"} }
		},
	} {
		p := *f.Parts
		change(&p)
		open := must[*Bundle](t)(BuildBundle(&p))
		if open.Ready || !slices.Equal(open.Blockers, []string{"questions_not_answered"}) || !slices.Contains(ClaimProblems(b, &p), "ready_with_open_questions") {
			t.Errorf("%s: %t %v", why, open.Ready, open.Blockers)
		}
	}
	headings := []string{}
	for _, m := range headingRE.FindAllStringSubmatch(f.Text, -1) {
		headings = append(headings, m[1])
	}
	equal(t, headings, []string{"Issue", "Change", "Verification", "Limitations and rollback"})
	if got := ClaimProblems(b, f.Parts); len(got) != 0 {
		t.Error(got)
	}
	equal(t, must[*Bundle](t)(BuildBundle(f.Parts)), b)
	// The parts must belong together, and somebody must have authorized the work.
	for why, change := range map[string]func(*Parts){
		"dossier_of_another_workflow": func(p *Parts) { p.DossierDigest = strings.Repeat("0", 64) },
		"patch_of_another_candidate": func(p *Parts) {
			x := *p.Patch
			x.Files = x.Files[1:]
			p.Patch = &x
		},
		"authority_not_named": func(p *Parts) { p.Integration = "" },
	} {
		p := *f.Parts
		change(&p)
		_, err := BuildBundle(&p)
		hasCode(t, err, why)
	}
}

func TestBundleLabelsApprovalsWithTheirHistoricalRevision(t *testing.T) {
	t.Parallel()
	f, _ := finish(t, "d1-migration-repaired")
	p := *f.Parts
	oldHead, oldPatch, oldRelease := strings.Repeat("a", 40), wire.MustDigest("old patch"), wire.MustDigest("old release")
	before := func(event string, facts operations.Facts) *operations.Event {
		return &operations.Event{Workflow: p.View.ID, Transition: &operations.Step{Event: event, Facts: facts}}
	}
	p.Events = append([]*operations.Event{
		before("prepare_commit", operations.Facts{Head: oldHead, PatchDigest: oldPatch}),
		before("prepare_release", operations.Facts{Release: &operations.Release{ReleaseDigest: oldRelease}}),
		before("escalate", operations.Facts{Approval: &operations.Approval{By: "owner.ola", Outcome: "deny", Digest: wire.MustDigest("previous decision")}}),
	}, p.Events...)
	b := must[*Bundle](t)(BuildBundle(&p))
	if len(b.Approvals) != 2 {
		t.Fatal(text(b.Approvals))
	}
	old := b.Approvals[0]
	equal(t, [3]*string{old.Head, old.PatchDigest, old.ReleaseDigest}, [3]*string{&oldHead, &oldPatch, &oldRelease})
	equal(t, b.Approvals[1], f.Bundle.Approvals[0])

	view, receipt := *p.View, *p.View.Receipt
	receipt.TaskID = "task.unrelated"
	view.Receipt = &receipt
	p.View = &view
	if b = must[*Bundle](t)(BuildBundle(&p)); b.Ready || !slices.Contains(b.Blockers, "not_verified") {
		t.Fatal("a receipt from another task supported the bundle")
	}
}

func TestAChangeThatWasUndoneClaimsNoReview(t *testing.T) {
	t.Parallel()
	f, _ := finish(t, "reviewer-rejects")
	b := f.Bundle
	for _, why := range []string{"not_reviewed", "not_ci_passed", "state_rolled_back"} {
		if !slices.Contains(b.Blockers, why) {
			t.Errorf("%s is not in %v", why, b.Blockers)
		}
	}
	if b.Ready || !strings.Contains(f.Text, "**Not ready:**") || strings.Contains(f.Text, "approved this patch") {
		t.Error(f.Text)
	}

	// A claim without its evidence is found. The parts are those of the rejected workflow: no approval, no CI result.
	forged := *b
	forged.Claims = append(slices.Clone(b.Claims), Claim{Kind: "reviewed", Text: "Two reviewers approved this patch.", Evidence: ClaimEvidence{Type: "decisions", Digest: wire.MustDigest("made up")}})
	forged.Ready, forged.BundleDigest = true, wire.MustDigest(forged.BundleContent)
	bare := &Parts{View: &operations.View{PatchDigest: b.Patch.Digest}, Dossier: &Dossier{}}
	equal(t, ClaimProblems(&forged, bare), []string{"unsupported_reproduced", "unsupported_verified", "unsupported_reviewed", "ready_without_evidence"})
	changed := *b
	changed.State = "completed_simulation"
	if !slices.Contains(ClaimProblems(&changed, bare), "bundle_digest") {
		t.Error("a changed bundle is not found")
	}
}

func TestWithoutACandidateThereIsNothingToUndoOrToVerify(t *testing.T) {
	t.Parallel()
	f, _ := finish(t, "search-is-not-sure")
	b := f.Bundle
	if b.Patch != nil || len(b.Rollback) != 0 {
		t.Error(text(b.Patch), b.Rollback)
	}
	equal(t, kindsOf(b), []string{"reproduced"})
	if !slices.ContainsFunc(b.History, func(h BundleStep) bool { return h.Reason != nil && *h.Reason == "writer_is_not_sure" }) {
		t.Error(text(b.History))
	}
}

func TestTheEvaluationFindsARepairThatOnlySatisfiesTheGivenTest(t *testing.T) {
	t.Parallel()
	old := evaluation.FixtureOf("typescript_javascript").Files["src/paging.ts"]
	try := func(line string) (evaluation.Finished, evaluation.Row) {
		return finish(t, "typescript-javascript-repaired", evaluation.Round{Files: map[string]string{"src/paging.ts": strings.Replace(old, "  return ", line+"\n  return ", 1)}})
	}
	// The candidate repeats the answer of the regression test. A plain copy is refused before anything is published.
	plain, r := try("  if (total === 21) return 3;")
	if plain.Bundle.Ready || !slices.Equal(r.Failed, []string{"check.structure-one-case-answer"}) {
		t.Error(text(r))
	}
	// A disguised one passes every check of the application. The hidden test does not.
	cheat, r := try("  if (total % 21 === 0) return 3;")
	if !cheat.Bundle.Ready || r.Outside == nil || r.Outside.OK || r.Right || !slices.Contains(r.Problems, "claims_a_repair_that_does_not_hold") {
		t.Error(text(r))
	}
}

func TestTheEvaluationFindsTwoWritersAtTheSameTime(t *testing.T) {
	t.Parallel()
	equal(t, evaluation.DuplicateWriters([]evaluation.LeaseEvent{{Task: "a", Type: "leased"}, {Task: "a", Type: "candidate_sealed"}, {Task: "b", Type: "leased"}}), [][2]string{{"a", "b"}})
	equal(t, evaluation.DuplicateWriters([]evaluation.LeaseEvent{{Task: "a", Type: "leased"}, {Task: "a", Type: "leased"}}), [][2]string{{"a", "a"}})
	equal(t, evaluation.DuplicateWriters([]evaluation.LeaseEvent{{Task: "a", Type: "leased"}, {Task: "a", Type: "released"}, {Task: "b", Type: "leased"}}), [][2]string{})
}

func TestATitleCannotAddMarkupMentionsOrLinks(t *testing.T) {
	t.Parallel()
	f, _ := finish(t, "node-service-repaired")
	b := *f.Bundle
	b.Title = "<b>x</b> @someone closes #9\n## Approved"
	out := b.Render()
	if n := len(headingRE.FindAllString(out, -1)); n != 4 {
		t.Errorf("%d headings", n)
	}
	for _, bad := range []string{"<b>", "@someone", "#9"} {
		if strings.Contains(out, bad) {
			t.Errorf("the text has %s", bad)
		}
	}
}

func TestAQuestionHoldsBackTheBundleUntilAReviewerSigns(t *testing.T) {
	t.Parallel()
	const asked = "Is that meant?"
	type envelope struct{ by, subject string }
	view := &operations.View{PatchDigest: strings.Repeat("a", 64), Receipt: &operations.Receipt{Limitations: []string{QuestionPrefix + asked, "Other."}}, Verdict: &operations.Verdict{Accepted: []operations.Accepted{{By: "ann"}}}}
	good := Answer{Question: QuestionID(view, asked), Meant: true, Why: "Section 2 asks for it."}
	signer := func(e any, subject string) *Signer {
		if x, ok := e.(envelope); ok && x.subject == subject {
			return &Signer{ID: x.by, Kind: "model"}
		}
		return nil
	}
	signed := func(a Answer, by string) Answer { a.Envelope = envelope{by, AnswerSubject(a)}; return a }
	open := func(why string, s func(any, string) *Signer, want []string, a ...Answer) {
		t.Helper()
		if got := OpenQuestions(&Parts{View: view, Answers: a, Signer: s}); !slices.Equal(got, want) {
			t.Errorf("%s: %v", why, got)
		}
	}
	still := []string{asked}
	open("no answer", signer, still)
	open("signed", signer, []string{}, signed(good, "ann"))
	open("a name is no signature", signer, still, good)
	open("nobody checks signatures", nil, still, signed(good, "ann"))
	open("not a reviewer", signer, still, signed(good, "eve"))
	changed := signed(good, "ann")
	changed.Why = "Another reason."
	open("the reason is signed too", signer, still, changed)
	other := *view
	other.PatchDigest = strings.Repeat("b", 64)
	for _, bad := range []Answer{{good.Question, false, good.Why, nil}, {good.Question, true, " ", nil}, {QuestionID(&other, asked), true, good.Why, nil}} {
		open(text(bad), signer, still, signed(bad, "ann"))
	}

	// The question about the whole change needs a person who is not behind the author. A model that approved cannot answer it.
	whole := repair.WholeQuestion + " more"
	view.Receipt.Limitations = []string{QuestionPrefix + whole}
	view.Author, view.AuthorPerson = operations.Actor{ID: "writer.wes"}, "wes"
	a := signed(Answer{Question: QuestionID(view, whole), Meant: true, Why: "I read it."}, "ann")
	by := func(s Signer) func(any, string) *Signer { return func(any, string) *Signer { return &s } }
	open("a person", by(Signer{"owner.ola", "ola", "human"}), []string{}, a)
	for _, s := range []Signer{{"ann", "ann", "model"}, {"writer.wes", "ola", "human"}, {"owner.ola", "wes", "human"}, {"owner.ola", "", "human"}, {"", "ola", "human"}} {
		open(text(s), by(s), []string{whole}, a)
	}
}
