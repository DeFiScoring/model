package engineering

import (
	"fmt"
	"slices"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/operations"
	"github.com/DeFiScoring/model/native/go/internal/planning"
	"github.com/DeFiScoring/model/native/go/internal/repair"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// This file makes the draft pull request as data: patch, evidence, what a person must do and how to undo it. Nothing is published. Each
// claim names its evidence. ClaimProblems looks every claim up again, so a sentence without evidence is found.

// BundleSchema names the draft.
const BundleSchema = "dsi.engineering-bundle.v1"

// complete lists the only states in which tests, reviews and CI have all passed for the same patch.
var complete = []string{"release_prepared", "decision_pending", "completed_simulation"}

var labels = strings.NewReplacer("_", " ", "-", " ")

// Signer is the account that signed something. Its kind and the person behind it come from a registry, never from the envelope alone.
type Signer struct{ ID, Person, Kind string }

// Answer answers one question to the reviewers.
type Answer struct {
	Question string // QuestionID
	Meant    bool
	Why      string
	Envelope any // signed for AnswerSubject
}

// Parts are everything that a bundle is made from. The same parts give the same bytes.
type Parts struct {
	View          *operations.View
	Dossier       *Dossier
	DossierDigest string
	Patch         *repair.Patch // the current candidate, or nil
	Origin        *Origin
	Events        []*operations.Event
	Integration   string // what stood for the authority
	Answers       []Answer
	// Signer tells who signed exactly this subject, or nil. The host asks the authority. Without a signer no answer counts.
	Signer func(envelope any, subject string) *Signer
}

// ClaimSubject says what a claim is about.
type ClaimSubject struct {
	Kind    string  `json:"kind"`
	Digest  string  `json:"digest"`
	BaseSHA *string `json:"base_sha,omitzero"`
	Head    *string `json:"head,omitzero"`
}

// ClaimDecision is one approval behind a claim.
type ClaimDecision struct {
	By        string `json:"by"`
	Role      string `json:"role"`
	Digest    string `json:"digest"`
	ExpiresAt string `json:"expires_at"`
}

// ClaimEvidence names the evidence of a claim.
type ClaimEvidence struct {
	Type      string          `json:"type"`
	ID        string          `json:"id,omitzero"`
	Digest    string          `json:"digest"`
	By        string          `json:"by,omitzero"`
	Authority string          `json:"authority,omitzero"`
	Decisions []ClaimDecision `json:"decisions,omitzero"`
	Checks    []string        `json:"checks"`
}

// Claim is a sentence with its evidence. Strength is observed when it ran here and can run again, reviewed for the judgement of somebody
// else, and simulated for a stand-in, which proves only that the process works. Recheck says how a reader finds out alone.
type Claim struct {
	Kind     string        `json:"kind"`
	Text     string        `json:"text"`
	Subject  ClaimSubject  `json:"subject"`
	Strength string        `json:"strength"`
	Evidence ClaimEvidence `json:"evidence"`
	Recheck  string        `json:"recheck"`
}

// claimKinds are all needed for a bundle that is ready.
var claimKinds = []string{"reproduced", "verified", "reviewed", "ci_passed"}

func claims(p *Parts) ([]Claim, error) {
	v, r, out := p.View, p.Dossier.Reproduction, []Claim{}
	candidate := ClaimSubject{"patch", v.PatchDigest, &v.BaseSHA, orNull(v.Head)}
	var failed error
	sum := func(x any) string {
		d, err := wire.Digest(x)
		if err != nil {
			failed = err
		}
		return d
	}
	if r != nil && r.Stop == nil {
		c := Claim{Kind: "reproduced", Subject: ClaimSubject{Kind: "revision", Digest: p.Dossier.BaseSHA}, Strength: "observed", Evidence: ClaimEvidence{Type: "reproduction", Digest: sum(r), Checks: []string{}}}
		if r.Kind == "test" {
			c.Text, c.Recheck = fmt.Sprintf("The failure %s happened in every run on the base revision.", planning.Code(r.Target.Test)), fmt.Sprintf("Run %s on the base revision with the test of the request.", r.TestFile)
		} else {
			c.Text, c.Recheck = fmt.Sprintf("%d references pointed to files that do not exist.", len(*r.References)), "Look up each reference on the base revision."
		}
		out = append(out, c)
	}
	if t := v.Receipt; operations.ReceiptMatches(v, t) && t.Result == "passed" {
		passed := []string{}
		for _, c := range t.Checks {
			if c.Outcome == "passed" {
				passed = append(passed, c.ID)
			}
		}
		out = append(out, Claim{
			"verified", fmt.Sprintf("%d of %d checks passed for this patch.", t.Counts.Passed, len(t.Checks)), candidate, "observed",
			ClaimEvidence{Type: "receipt", ID: t.ID, Digest: sum(t), By: t.Verifier.ID, Checks: passed}, "Apply the patch to the base revision and run the same test files.",
		})
	}
	if x := v.Verdict; x != nil && x.Status == "approved" && x.PatchDigest == v.PatchDigest && x.Head == v.Head {
		var by, digests []string
		for _, a := range x.Accepted {
			by, digests = append(by, planning.Code(a.By)), append(digests, a.Digest)
		}
		short := []ClaimDecision{}
		for _, a := range x.Accepted {
			short = append(short, ClaimDecision{a.By, a.Role, a.Digest, a.ExpiresAt})
		}
		out = append(out, Claim{
			"reviewed", fmt.Sprintf("%d separate reviewers approved this patch: %s.", len(by), strings.Join(by, ", ")), candidate, "simulated",
			ClaimEvidence{Type: "decisions", Digest: sum(digests), Authority: p.Integration, Decisions: short, Checks: []string{}}, "Check the signature, the subject and the end date of each decision.",
		})
	}
	if x := v.Release; x != nil && x.Ready && x.Revision.Head == v.Head && x.PatchDigest == v.PatchDigest {
		names := []string{}
		for _, c := range x.CI.Checks {
			names = append(names, c.Name)
		}
		out = append(out, Claim{
			"ci_passed", fmt.Sprintf("%d required checks passed on this head in the simulation.", len(names)), candidate, "simulated",
			ClaimEvidence{Type: "ci", Digest: sum(x.CI), Checks: names}, "Run the required checks on the head in the real repository.",
		})
	}
	return out, failed
}

func orNull(s string) *string {
	if s == "" {
		return nil
	}
	return &s
}

func asked(v *operations.View) (out []string) {
	if v.Receipt == nil {
		return nil
	}
	for _, l := range v.Receipt.Limitations {
		if q, ok := strings.CutPrefix(l, QuestionPrefix); ok {
			out = append(out, q)
		}
	}
	return out
}

func aboutTheWhole(question string) bool { return strings.HasPrefix(question, repair.WholeQuestion) }

// neverAsked is true for a patch whose receipt does not ask for the whole change. This application did not make it, or somebody took the
// question out.
func neverAsked(v *operations.View) bool {
	return v.Receipt != nil && !slices.ContainsFunc(asked(v), aboutTheWhole)
}

// QuestionID is the name of a question: its text and the exact patch. An answer for another patch answers nothing.
func QuestionID(v *operations.View, text string) string {
	return wire.MustDigest(object{"patch": orNull(v.PatchDigest), "text": text})
}

// AnswerSubject is what a reviewer signs to answer a question. It holds the question, which names the patch, and the reason.
func AnswerSubject(a Answer) string {
	return wire.MustDigest(object{"schema": "dsi.question-answer.v1", "question": a.Question, "meant": a.Meant, "why": a.Why})
}

func (p *Parts) signedBy(a Answer) *Signer {
	if p.Signer == nil {
		return nil
	}
	return p.Signer(a.Envelope, AnswerSubject(a))
}

// OpenQuestions are the questions that no accepted reviewer has answered. An approval alone is no answer, because it does not say that the
// question was read. The question about the whole change needs a person who is neither the author nor another account of the author. A model
// that approves the patch cannot answer it.
func OpenQuestions(p *Parts) []string {
	v, out := p.View, []string{}
	allowed := func(text string, by *Signer) bool {
		switch {
		case by == nil:
			return false
		case aboutTheWhole(text):
			return by.Kind == "human" && v.Author.ID != "" && v.AuthorPerson != "" && operations.Plain(by.ID) != "" && operations.Plain(by.Person) != "" && !operations.Same(by.ID, v.Author.ID) && !operations.Same(by.Person, v.AuthorPerson)
		}
		return v.Verdict != nil && slices.ContainsFunc(v.Verdict.Accepted, func(a operations.Accepted) bool { return a.By == by.ID })
	}
	for _, text := range asked(v) {
		id := QuestionID(v, text)
		if !slices.ContainsFunc(p.Answers, func(a Answer) bool {
			return a.Question == id && a.Meant && trim(a.Why) != "" && allowed(text, p.signedBy(a))
		}) {
			out = append(out, text)
		}
	}
	return out
}

// Unknown is something that nobody knows. A reader must not take silence for a result.
type Unknown struct {
	Kind string `json:"kind"`
	ID   string `json:"id,omitzero"`
	Text string `json:"text"`
}

func unknowns(p *Parts) []Unknown {
	out := []Unknown{}
	for _, text := range asked(p.View) {
		out = append(out, Unknown{"question", QuestionID(p.View, text), text})
	}
	if e := p.Dossier.Evidence; e != nil && !e.Known {
		out = append(out, Unknown{Kind: "no_sources", Text: "No approved source was found for this work: " + labels.Replace(orEmpty(e.Reason)) + "."})
	}
	if e := p.Dossier.Experience; e != nil && !e.Known {
		out = append(out, Unknown{Kind: "no_experience", Text: "Earlier work on these files is not known: " + labels.Replace(orEmpty(e.Reason)) + "."})
	}
	return out
}

// BundleFile is one file of the patch.
type BundleFile struct {
	Path         string  `json:"path"`
	BeforeBlob   *string `json:"before_blob"`
	AfterSHA256  string  `json:"after_sha256"`
	ChangedLines int     `json:"changed_lines"`
	Diff         string  `json:"diff"`
}

// BundlePatch is the patch of a bundle.
type BundlePatch struct {
	Digest string       `json:"digest"`
	Files  []BundleFile `json:"files"`
}

// BundleApproval says what a person signed, and for what. The ledger checked each one before it counted.
type BundleApproval struct {
	Step          string  `json:"step"`
	Outcome       string  `json:"outcome"`
	By            string  `json:"by"`
	Digest        string  `json:"digest"`
	Simulated     bool    `json:"simulated"`
	At            string  `json:"at"`
	ReleaseDigest *string `json:"release_digest"`
	PatchDigest   *string `json:"patch_digest"`
	Head          *string `json:"head"`
}

// BundleAnswer is an answer with the account that signed it.
type BundleAnswer struct {
	Question       string  `json:"question"`
	By             *string `json:"by"`
	Kind           *string `json:"kind"`
	Meant          bool    `json:"meant"`
	Why            string  `json:"why"`
	EnvelopeDigest string  `json:"envelope_digest"`
}

// BundleCheck is the result of one check.
type BundleCheck struct {
	ID      string `json:"id"`
	Outcome string `json:"outcome"`
}

// BundleStep is one step of the lifecycle.
type BundleStep struct {
	At     string  `json:"at"`
	Event  string  `json:"event"`
	To     string  `json:"to"`
	Reason *string `json:"reason"`
}

// Undone says what is still visible after a rollback.
type Undone struct {
	LeftVisible []string `json:"left_visible"`
}

// BundleContent is what the digest of a bundle covers.
type BundleContent struct {
	Schema              string               `json:"schema"`
	Workflow            string               `json:"workflow"`
	Draft               bool                 `json:"draft"`
	Simulation          bool                 `json:"simulation"`
	Qualified           bool                 `json:"qualified"`
	Authorizes          string               `json:"authorizes"`
	Authority           string               `json:"authority"`
	State               string               `json:"state"`
	StoppedBecause      *string              `json:"stopped_because"`
	Repo                string               `json:"repo"`
	BaseSHA             string               `json:"base_sha"`
	Issue               int64                `json:"issue"`
	Family              string               `json:"family"`
	Title               string               `json:"title"`
	DossierDigest       string               `json:"dossier_digest"`
	SpecificationDigest *string              `json:"specification_digest"`
	Patch               *BundlePatch         `json:"patch"`
	Origin              *Origin              `json:"origin"`
	Claims              []Claim              `json:"claims"`
	Approvals           []BundleApproval     `json:"approvals"`
	Unknown             []Unknown            `json:"unknown"`
	Answers             []BundleAnswer       `json:"answers"`
	Checks              []BundleCheck        `json:"checks"`
	Rounds              int                  `json:"rounds"`
	History             []BundleStep         `json:"history"`
	Person              []string             `json:"person"`
	Related             []planning.Candidate `json:"related"`
	Limitations         []string             `json:"limitations"`
	Rollback            []string             `json:"rollback"`
	Undone              *Undone              `json:"undone"`
	Blockers            []string             `json:"blockers"`
}

// Bundle is a draft pull request with its digest. Ready means that nothing blocks it, not that anybody allowed it.
type Bundle struct {
	BundleContent
	Ready        bool   `json:"ready"`
	BundleDigest string `json:"bundle_digest"`
}

func approvalOf(e *operations.Event) (*operations.Approval, string) {
	switch {
	case e.Transition != nil:
		return e.Transition.Facts.Approval, e.Transition.Event
	case e.Rollback != nil:
		return &e.Rollback.Approval, e.Type
	}
	return nil, ""
}

// BuildBundle makes the draft.
func BuildBundle(p *Parts) (*Bundle, error) {
	v, d := p.View, p.Dossier
	if x, err := wire.Digest(d); err != nil || x != p.DossierDigest || len(v.Task.EvidenceIDs) == 0 || v.Task.EvidenceIDs[0] != dossierPrefix+x {
		return nil, wire.Fail(wire.Drift, "dossier_of_another_workflow")
	}
	if p.Integration == "" {
		return nil, wire.Fail(wire.Usage, "authority_not_named")
	}
	own, err := claims(p)
	if err != nil {
		return nil, err
	}
	c := BundleContent{
		Schema: BundleSchema, Workflow: v.ID, Draft: true, Simulation: true, Authorizes: "nothing", Authority: p.Integration, State: v.State, StoppedBecause: orNull(v.Reason),
		Repo: v.Repo, BaseSHA: v.BaseSHA, Issue: v.Issue, Family: d.Request.Family, Title: v.Task.Title, DossierDigest: p.DossierDigest, Origin: p.Origin,
		Claims: own, Approvals: []BundleApproval{}, Unknown: unknowns(p), Answers: []BundleAnswer{}, Checks: []BundleCheck{}, Rounds: len(v.Candidates), History: []BundleStep{}, Person: d.Person, Related: []planning.Candidate{},
		Limitations: []string{}, Rollback: []string{}, Blockers: []string{},
	}
	if d.Specification != nil {
		c.SpecificationDigest = &d.Specification.Digest
	}
	if d.Related != nil {
		c.Related = some(d.Related.Candidates, 5)
	}
	if p.Patch == nil {
		c.Blockers = append(c.Blockers, "no_candidate")
	} else {
		if seal, err := SealOf(*p.Patch); err != nil || seal != v.PatchDigest {
			return nil, wire.Fail(wire.Drift, "patch_of_another_candidate")
		}
		c.Patch = &BundlePatch{v.PatchDigest, []BundleFile{}}
		changed := 0
		for _, f := range p.Patch.Files {
			c.Patch.Files = append(c.Patch.Files, BundleFile{f.Path, f.BeforeBlob, wire.SHA256Hex([]byte(f.After)), f.ChangedLines, f.Diff})
			if f.BeforeBlob != nil {
				changed++
			}
		}
		c.Rollback = append(c.Rollback, fmt.Sprintf("After a merge: revert the merge commit. That restores %d changed files and removes %d new ones.", changed, len(p.Patch.Files)-changed))
		c.Rollback = append(append(c.Rollback, stringsOf(d.Request.Inputs["undo"])...), fmt.Sprintf("Before a merge: close the draft and delete its branch. Its head is %s.", v.Head))
	}
	for _, k := range claimKinds {
		if !slices.ContainsFunc(own, func(c Claim) bool { return c.Kind == k }) {
			c.Blockers = append(c.Blockers, "not_"+k)
		}
	}
	if !slices.Contains(complete, v.State) {
		c.Blockers = append(c.Blockers, "state_"+v.State)
	}
	if len(OpenQuestions(p)) > 0 {
		c.Blockers = append(c.Blockers, "questions_not_answered")
	}
	if neverAsked(v) {
		c.Blockers = append(c.Blockers, "whole_change_not_asked")
	}
	var release, patch, head string
	for _, e := range p.Events {
		if e.Workflow != v.ID {
			continue
		}
		at := wire.FormatUTC(e.At)
		if a, step := approvalOf(e); a != nil {
			c.Approvals = append(c.Approvals, BundleApproval{step, a.Outcome, a.By, a.Digest, true, at, orNull(release), orNull(patch), orNull(head)})
		}
		if t := e.Transition; t != nil {
			switch t.Event {
			case "propose_branch":
				head = v.BaseSHA
			case "prepare_commit", "revise":
				release, patch, head = "", t.Facts.PatchDigest, t.Facts.Head
			case "prepare_release":
				if t.Facts.Release != nil {
					release = t.Facts.Release.ReleaseDigest
				}
			}
			c.History = append(c.History, BundleStep{at, t.Event, t.To, orNull(t.Facts.Reason)})
		}
	}
	for _, a := range p.Answers {
		envelope, err := wire.Digest(a.Envelope)
		if err != nil {
			return nil, wire.Fail(wire.Usage, "answer_malformed")
		}
		x := BundleAnswer{Question: a.Question, Meant: a.Meant, Why: a.Why, EnvelopeDigest: envelope}
		if by := p.signedBy(a); by != nil {
			x.By, x.Kind = &by.ID, &by.Kind
		}
		c.Answers = append(c.Answers, x)
	}
	if v.Receipt != nil {
		for _, x := range v.Receipt.Checks {
			c.Checks = append(c.Checks, BundleCheck{x.ID, x.Outcome})
		}
		for _, l := range v.Receipt.Limitations {
			if !strings.HasPrefix(l, QuestionPrefix) {
				c.Limitations = append(c.Limitations, l)
			}
		}
	}
	if p.Origin != nil && p.Origin.Generation != nil {
		c.Limitations = append(c.Limitations, "A model that is not qualified wrote this patch.")
	}
	c.Limitations = unique(append(c.Limitations, "Tests are the main evidence. Behavior that no test covers can still be wrong.", "GitHub, CI, reviewers and approvals were simulated."))
	if v.State == "rolled_back" {
		c.Undone = &Undone{[]string{}}
		for _, r := range v.Residue {
			c.Undone.LeftVisible = append(c.Undone.LeftVisible, string(r.Kind))
		}
	}
	sum, err := wire.Digest(c)
	if err != nil {
		return nil, wire.Fail(wire.Internal, "bundle_not_canonical")
	}
	return &Bundle{c, len(c.Blockers) == 0, sum}, nil
}

// ClaimProblems lists claims that the parts do not support, and a digest that does not fit. None means that each claim has its evidence.
func ClaimProblems(b *Bundle, p *Parts) []string {
	out := []string{}
	same := func(a, b any) bool {
		x, err := wire.Digest(a)
		y, other := wire.Digest(b)
		return err == nil && other == nil && x == y
	}
	own, err := claims(p)
	if err != nil {
		return []string{"evidence_unreadable"}
	}
	for _, c := range b.Claims {
		if !slices.ContainsFunc(own, func(r Claim) bool { return r.Kind == c.Kind && same(r, c) }) {
			out = append(out, "unsupported_"+c.Kind)
		}
	}
	if sum, err := wire.Digest(b.BundleContent); err != nil || sum != b.BundleDigest {
		out = append(out, "bundle_digest")
	}
	if b.Ready {
		if len(own) != len(claimKinds) {
			out = append(out, "ready_without_evidence")
		}
		if len(OpenQuestions(p)) > 0 {
			out = append(out, "ready_with_open_questions")
		}
		if neverAsked(p.View) {
			out = append(out, "ready_without_the_whole_change")
		}
	}
	return out
}

// Render writes a bundle with the headings of the pull request template. Text from the issue is escaped.
func (b *Bundle) Render() string {
	var out []string
	add := func(lines ...string) { out = append(out, lines...) }
	list := func(lines []string, clean func(string) string) {
		if len(lines) == 0 {
			add("- None.")
		}
		for _, l := range lines {
			add("- " + clean(l))
		}
		add("")
	}
	raw := func(s string) string { return s }
	family := b.Family
	if f, err := FamilyOf(b.Family); err == nil {
		family = f.Label
	}
	state := "Ready for review."
	if !b.Ready {
		state = "**Not ready:** " + labels.Replace(strings.Join(b.Blockers, ", "))
		if b.StoppedBecause != nil {
			state += ". Reason: " + labels.Replace(*b.StoppedBecause)
		}
		state += "."
	}
	add("> Draft from a simulation. It authorizes nothing. A person must review and merge it.", "", "## Issue", "", fmt.Sprintf("Issue %d: %s", b.Issue, planning.Safe(b.Title)), "", "## Change", "", family+". "+state, "")
	if b.Patch != nil {
		for _, f := range b.Patch.Files {
			how := "new"
			if f.BeforeBlob != nil {
				how = "changed"
			}
			add(fmt.Sprintf("- %s: %d lines, %s", planning.Code(f.Path), f.ChangedLines, how))
		}
		add("")
	}
	add("## Verification", "", "Base revision: "+planning.Code(b.BaseSHA), "")
	var lines []string
	for _, c := range b.Claims {
		lines = append(lines, fmt.Sprintf("%s (%s) Evidence: %s %s", c.Text, c.Strength, c.Evidence.Type, planning.Code(c.Evidence.Digest)))
	}
	list(lines, raw)
	texts := map[string]string{}
	if len(b.Unknown) > 0 {
		add("Not known, or a question for you:", "")
		lines = nil
		for _, u := range b.Unknown {
			lines = append(lines, u.Text)
			if u.ID != "" {
				texts[u.ID] = u.Text
			}
		}
		list(lines, planning.Safe)
	}
	if len(b.Checks) > 0 {
		add("| Check | Result |", "|---|---|")
		for _, c := range b.Checks {
			add(fmt.Sprintf("| %s | %s |", planning.Code(c.ID), c.Outcome))
		}
		add("")
	}
	if len(b.Answers) > 0 {
		add("Answers:", "")
		lines = nil
		for _, a := range b.Answers {
			what, by := "Question "+cut(a.Question, 12), "no valid signature"
			if aboutTheWhole(texts[a.Question]) {
				what = "The whole change"
			}
			if a.By != nil {
				kind := *a.Kind
				if kind == "human" {
					kind = "person"
				}
				by = fmt.Sprintf("%s (%s)", planning.Code(*a.By), kind)
			}
			lines = append(lines, what+": "+by)
		}
		list(lines, raw)
	}
	add("## Limitations and rollback", "")
	list(b.Limitations, planning.Safe)
	add("A person must do this:", "")
	list(b.Person, planning.Safe)
	add("To undo it:", "")
	list(b.Rollback, planning.Safe)
	return strings.Join(out, "\n")
}
