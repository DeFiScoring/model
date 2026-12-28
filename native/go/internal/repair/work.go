package repair

import (
	"context"
	"errors"
	"fmt"
	"github.com/DeFiScoring/model/native/go/internal/evalpath"
	"slices"
	"strings"
	"time"

	"github.com/DeFiScoring/model/native/go/internal/index"
	"github.com/DeFiScoring/model/native/go/internal/orchestration"
	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// worktreeTTL is the time of the write lease of a repair. It is renewed while the work goes on.
const worktreeTTL = 10 * time.Minute

func isAbstention(err error) bool {
	var e *wire.Error
	return errors.As(err, &e) && e.Kind == wire.Abstained
}

// propose puts the repair into the store and accepts it. The same repair can be asked again after the first one ended.
func (o Options) propose(ctx context.Context, tree Tree, target Signature) (string, error) {
	// What a dead run left is taken back when its lease is over.
	if _, err := o.Store.Sweep(ctx, o.Clock()); err != nil {
		return "", err
	}
	list, err := o.Store.List(ctx)
	if err != nil {
		return "", err
	}
	states := map[string]string{}
	for _, t := range list {
		states[t.ID] = t.State
	}
	first := "task.repair." + wire.MustDigest([]string{tree.Commit, target.Digest})[:16]
	id := o.TaskID
	if id == "" {
		id = first
		for n := 2; ; n++ {
			over := slices.Contains(wire.TerminalStates, states[id])
			if !over && states[id] != orchestration.Proposed && states[id] != orchestration.Scoped {
				break
			}
			if !over {
				if _, err := o.Store.Cancel(ctx, id, o.Actors.Lead, o.Clock()); err != nil {
					return "", err
				}
			}
			id = fmt.Sprintf("%s.%d", first, n)
		}
	}
	name, err := cleaned(target.Test)
	if err != nil {
		return "", err
	}
	profile, err := orchestration.ProfileFor("javascript-implementation", orchestration.Write)
	if err != nil {
		return "", err
	}
	missing := []string{}
	if o.CI == nil {
		missing = append(missing, "ci_evidence")
	}
	now := o.Clock()
	if _, err := o.Store.Propose(ctx, orchestration.Task{
		Schema: "dsi.task.v1", ID: id, Title: cut("Repair "+o.TestFile, 200), Goal: `Make "` + cut(name, 200) + `" pass without a change to any other test.`, Profile: profile, Mode: orchestration.Write, State: orchestration.Proposed,
		Target: orchestration.Target{Repo: o.Name, BaseSHA: tree.Commit}, Scope: o.Scope, DependsOn: []string{}, EvidenceIDs: []string{}, MissingEvidence: missing, Budget: o.Budget, CreatedAt: wire.FormatUTC(now), UpdatedAt: wire.FormatUTC(now),
	}, o.Actors.Lead, now); err != nil {
		return "", err
	}
	_, err = o.Store.Accept(ctx, id, o.Actors.Lead, o.Clock())
	return id, err
}

// worker does the three steps of one repair task. The steps run one after another.
type worker struct {
	o        Options
	d        Diagnosis
	good     Tree
	target   Signature
	suspects []Suspect
	index    *index.Index
	report   *Report
	found    *Proposal
	verdict  *Verification
}

func (w *worker) generate(ctx context.Context, _ orchestration.View) (orchestration.Found, error) {
	nothing := orchestration.Found{Facts: map[string]any{"found": false}}
	p, err := Propose(ctx, w.o.Tools, Search{
		Name: w.o.Name, Files: visible(w.d.Files), Good: visible(w.good.Files), TestFile: w.o.TestFile, Target: w.target, Known: w.d.Classification.Signatures,
		Suspects: w.suspects, Scope: w.o.Scope, Budget: w.o.Budget, Workers: w.o.workers(),
	})
	if err != nil || p == nil {
		return nothing, err
	}
	// A random failure can stop at any time, also when an unrelated line changes. What does not hold every time is not even listed.
	holds := func(changes map[string]string) (bool, error) {
		r, err := Repeated(ctx, w.o.Tools, Comparison{Name: w.o.Name, Before: w.d.Files, After: overlay(w.d.Files, changes), TestFile: w.o.TestFile, Target: w.target, Workers: w.o.workers()})
		if err == nil && (w.report.Repeated == nil || !r.OK) {
			w.report.Repeated = &r
		}
		return r.OK, err
	}
	var kept []Alternative
	for _, a := range p.Alternatives {
		ok, err := holds(a.Changes)
		if err != nil {
			return nothing, err
		}
		if ok {
			kept = append(kept, a)
		}
	}
	p.Alternatives = kept
	if p.Method != "" {
		ok, err := holds(p.Changes)
		if err != nil {
			return nothing, err
		}
		if !ok {
			return nothing, nil
		}
	}
	w.found = p
	if p.Method == "" {
		return nothing, nil
	}
	// The new regression test is part of the patch, so that a reviewer sees it fail first.
	changes := p.Changes
	if w.o.Regression != nil {
		changes = overlay(changes, map[string]string{w.o.TestFile: *w.o.Regression})
	}
	patch, err := w.patch(changes)
	if err != nil {
		return nothing, err
	}
	return orchestration.Found{Facts: map[string]any{"found": true, "method": p.Method, "runs": p.Runs}, Resolved: patch}, nil
}

// visible are the files that a writer may see, of all files of a revision.
func visible(m map[string]string) map[string]string {
	if m == nil {
		return nil
	}
	return unrestricted(m, evalpath.Paths(m))
}

func (w *worker) patch(changes map[string]string) (Patch, error) {
	all := make(map[string]*string, len(changes))
	for p, text := range changes {
		all[p] = &text
	}
	return MakePatch(w.o.Name, w.d.Tree.Commit, w.d.Tree, all)
}

// sealed reads the exact candidate that a reviewer was given, and nothing else of the author.
func (w *worker) sealed(c orchestration.Case) (Submission, error) {
	b, err := wire.Canonical(c.Body)
	if err != nil {
		return Submission{}, wire.Fail(wire.Usage, "invalid_patch")
	}
	s := Submission{Repo: w.o.Repo, Task: LimitsOf(c.Task), Sealed: c.Digest}
	if err := wire.Decode(b, &s.Patch); err != nil {
		return Submission{}, wire.Fail(wire.Usage, "invalid_patch")
	}
	return s, nil
}

func (w *worker) sign(ctx context.Context, v any, about orchestration.Asked, by orchestration.Actor) (any, error) {
	if w.o.Sign == nil {
		return v, nil
	}
	return w.o.Sign(ctx, v, about, by)
}

func (w *worker) decide(ctx context.Context, c orchestration.Case, kind string, decision, receipt any, by orchestration.Actor) (any, error) {
	about, err := orchestration.AskReview(c.Task, kind, c.Digest, receipt)
	if err != nil {
		return nil, err
	}
	return w.sign(ctx, decision, about, by)
}

func (w *worker) verify(ctx context.Context, c orchestration.Case) (out orchestration.Given, err error) {
	s, err := w.sealed(c)
	if err != nil {
		return out, err
	}
	v, err := VerifyPatch(ctx, s, Verifier{Tools: w.o.Tools, Index: w.index, Target: w.target, Author: w.o.Actors.Writer, Verifier: w.o.Actors.Verifier, Clock: w.o.Clock, Workers: w.o.workers()})
	if err != nil {
		return out, err
	}
	w.verdict = &v
	// The decision covers the receipt, so the receipt comes first.
	if out.Receipt, err = w.sign(ctx, v.Receipt, orchestration.Asked{Purpose: orchestration.PurposeReceipt}, w.o.Actors.Verifier); err != nil {
		return out, err
	}
	out.Decision, err = w.decide(ctx, c, "verification", v.Decision, out.Receipt, w.o.Actors.Verifier)
	return out, err
}

func (w *worker) security(ctx context.Context, c orchestration.Case) (out orchestration.Given, err error) {
	s, err := w.sealed(c)
	if err != nil {
		return out, err
	}
	d, findings, err := SecurityReview(ctx, s, w.o.Actors.Security, w.o.Clock)
	if err != nil {
		return out, err
	}
	w.report.SecurityFindings = append([]string{}, findings...)
	out.Decision, err = w.decide(ctx, c, "security", d, nil, w.o.Actors.Security)
	return out, err
}

type saver func(outcome string, more Record) error

// explain ends a task without a patch and says why.
func (w *worker) explain(ctx context.Context, id string, save saver) error {
	r := w.report
	if _, err := w.o.Store.Cancel(ctx, id, w.o.Actors.Lead, w.o.Clock()); err != nil {
		return err
	}
	if r.Repeated != nil && r.Repeated.BeforeFailed < r.Repeated.Rounds {
		r.Status, r.Classification.Kind, r.Classification.Reason, r.Hypotheses = "stopped", "flaky", "result_changes_without_a_change", []Hypothesis{}
	}
	if err := save(r.Status, Record{}); err != nil {
		return err
	}
	if r.Status == "stopped" {
		r.ResidualRisks = []string{"The test gives different answers for the same code, so no patch can be judged by it. Make the test decide first."}
		return nil
	}
	if w.found != nil {
		for _, a := range w.found.Alternatives {
			p, err := w.patch(a.Changes)
			if err != nil {
				return err
			}
			var diff strings.Builder
			for _, f := range p.Files {
				diff.WriteString(f.Diff)
			}
			r.Alternatives = append(r.Alternatives, Listed{a.Method, diff.String()})
		}
	}
	r.ResidualRisks = []string{"No small repair was found. The failure is still there."}
	if len(r.Alternatives) > 0 {
		r.ResidualRisks = []string{"The listed edits pass the test, but the test does not show that any of them is right. A person must choose, or add a stricter test."}
	}
	return nil
}

// notCompared stands in a report when nobody ran the old and the new code side by side.
const notCompared = "The old and the new code were not run side by side. Compare what the changed functions return for other inputs."

// conclude completes the report of a sealed patch.
func (w *worker) conclude(ctx context.Context, id string, save saver) error {
	r, tree := w.report, w.d.Tree
	c, err := w.o.Store.Candidate(ctx, id)
	if err != nil {
		return err
	}
	if c == nil || w.found == nil || w.verdict == nil {
		return wire.Fail(wire.Refused, "repair_of_another_run") // somebody else sealed or reviewed a task with this ID
	}
	s, err := w.sealed(orchestration.Case{Body: c.Body, Digest: c.Digest})
	if err != nil {
		return err
	}
	patch, found := s.Patch, w.found
	digest, err := patch.Digest()
	if err != nil {
		return err
	}
	r.Patch, r.PatchDigest, r.Method, r.Receipt, r.UnrunTests = &patch, &digest, &found.Method, &w.verdict.Receipt, w.verdict.Tests.Unrun
	risks := []string{"The tests are the only evidence. Behavior that no test covers can still be wrong."}
	if v := found.Reverted; v != nil {
		risks = append(risks, fmt.Sprintf("The patch takes back %d of %d changed regions since the last good commit. Check that nobody relied on them.", v.Kept, v.Of))
	} else {
		risks = append(risks, "The patch comes from an edit rule. Check that it matches the intended behavior.")
		if !found.Complete {
			risks = append(risks, "The search stopped at its run limit, so another edit can pass too.")
		}
	}
	r.ResidualRisks = append(risks, r.Receipt.Limitations...)

	// Tests that stay green do not show that everything else stayed the same. These are questions for a reviewer, and the state does not depend on them.
	r.Questions = []Doubt{{Text: WholeChange(patch.Files, uses(w.index.Edges))}}
	if w.o.Behavior == nil {
		r.Questions = append(r.Questions, Doubt{Text: notCompared})
	} else {
		affected := w.verdict.Tests.Affected
		more, err := w.o.Behavior(ctx, Compared{w.o.Name, tree, patch, append([]string{w.o.TestFile}, affected[:min(4, len(affected))]...)})
		if err != nil {
			return err
		}
		r.Questions = append(r.Questions, more...)
	}
	for i := range r.Hypotheses {
		h := &r.Hypotheses[i]
		if h.Path == "" || r.Status != orchestration.Verified {
			continue
		}
		// A change outside the suspect that repairs the failure speaks against that suspect.
		h.Status = "not_supported"
		for _, f := range patch.Files {
			if f.Path == h.Path && slices.ContainsFunc(Hunks(tree.Files[f.Path], f.After), func(x Hunk) bool { return x.From < h.EndLine && max(x.To, x.From+1) >= h.Line }) {
				h.Status = "supported"
			}
		}
	}
	var touched []string
	for _, f := range patch.Files {
		touched = append(touched, f.Path)
		if f.BeforeBlob == nil {
			continue
		}
		l := lines(tree.Files[f.Path])
		for _, h := range Hunks(tree.Files[f.Path], f.After) {
			if h.To == h.From {
				continue
			}
			start := len(strings.Join(l[:h.From], ""))
			cited, err := index.Cite(ctx, w.o.Repo, w.index, f.Path, start, start+len(strings.Join(l[h.From:h.To], "")))
			if err != nil {
				return err
			}
			r.Cause = append(r.Cause, *cited)
		}
	}
	slices.SortFunc(touched, wire.Compare)
	outcome := "rejected"
	if r.Status == orchestration.Verified {
		outcome = "verified"
	}
	return save(outcome, Record{Files: touched, PatchDigest: &digest, Method: &found.Method})
}

func uses(edges []index.Edge) []Use {
	out := make([]Use, 0, len(edges))
	for _, e := range edges {
		out = append(out, Use{e.From.Path, e.To.Path})
	}
	return out
}
