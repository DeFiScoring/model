package operations

import (
	"context"
	"fmt"
	"regexp"
	"slices"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// This file writes an incident report from the ledger. It states what was recorded. What it does not know, it lists as open.

// Cause is what somebody who investigated believes. Confidence is unknown, low, medium or high.
type Cause struct {
	Statement  string
	Confidence string
	Evidence   []string // digests
}

// RanReproduction is what happened when somebody tried to see the failure again.
type RanReproduction struct {
	Ran            bool
	Runs, Failures int
}

// Action is something that follows from an incident.
type Action struct {
	What string
	Done bool
}

// Findings are what people add to a report.
type Findings struct {
	Cause           *Cause
	Reproduction    RanReproduction
	Remediation     []string
	RegressionTests []string
	Actions         []Action
	// Clean removes keys and addresses from what people wrote and keeps at most `limit` characters. A report with their text needs it. The
	// GitHub ingestion has one, but it can open connections, so this package does not import it.
	Clean func(text string, limit int) string
}

// TimelineEntry is one line of the history of a workflow.
type TimelineEntry struct {
	Seq  int64  `json:"seq"`
	At   string `json:"at"`
	What string `json:"what"`
}

// IncidentAnalysis is the CI analysis inside a report.
type IncidentAnalysis struct {
	Kind            string        `json:"kind"`
	Confidence      string        `json:"confidence"`
	FirstFailure    *FirstFailure `json:"first_failure"`
	Alternatives    []string      `json:"alternatives"`
	MissingEvidence []string      `json:"missing_evidence"`
}

// IncidentRevision is the code that an incident is about.
type IncidentRevision struct {
	Repo string  `json:"repo"`
	Base string  `json:"base"`
	Head *string `json:"head"`
}

// IncidentWindow is the time of an incident.
type IncidentWindow struct {
	FirstSymptom string `json:"first_symptom"`
	LastEvent    string `json:"last_event"`
}

// IncidentReproduction compares the proposed reproduction with the one that ran.
type IncidentReproduction struct {
	Proposed *Reproduction `json:"proposed"`
	Ran      bool          `json:"ran"`
	Runs     int           `json:"runs"`
	Failures int           `json:"failures"`
}

// RootCause is the cause with the confidence that the evidence supports.
type RootCause struct {
	Statement  *string  `json:"statement"`
	Confidence string   `json:"confidence"`
	Evidence   []string `json:"evidence"`
}

// EffectInPlace is something that is still on the service.
type EffectInPlace struct {
	Kind   Kind   `json:"kind"`
	Target string `json:"target"`
}

// IncidentEffects are the traces of a workflow on the service.
type IncidentEffects struct {
	StillInPlace         []EffectInPlace `json:"still_in_place"`
	VisibleAfterRollback []Kind          `json:"visible_after_rollback"`
	Unknown              []Kind          `json:"unknown"`
}

// CorrectiveActions are what was done and what is still open.
type CorrectiveActions struct {
	Done []string `json:"done"`
	Open []string `json:"open"`
}

// IncidentContent is what the digest of a report covers.
type IncidentContent struct {
	Schema            string               `json:"schema"`
	Workflow          string               `json:"workflow"`
	Simulation        bool                 `json:"simulation"`
	ReportedAt        string               `json:"reported_at"`
	State             string               `json:"state"`
	Revision          IncidentRevision     `json:"revision"`
	Window            IncidentWindow       `json:"window"`
	Symptoms          []string             `json:"symptoms"`
	Timeline          []TimelineEntry      `json:"timeline"`
	Analysis          *IncidentAnalysis    `json:"analysis"`
	Reproduction      IncidentReproduction `json:"reproduction"`
	RootCause         RootCause            `json:"root_cause"`
	Remediation       []string             `json:"remediation"`
	RegressionTests   []string             `json:"regression_tests"`
	Effects           IncidentEffects      `json:"effects"`
	CorrectiveActions CorrectiveActions    `json:"corrective_actions"`
}

// Incident is a report with its digest.
type Incident struct {
	IncidentContent
	Digest string `json:"digest"`
}

func (e *Event) describe() string {
	reason := func(s, before, after string) string {
		if s == "" {
			return ""
		}
		return before + s + after
	}
	switch {
	case e.Created != nil:
		return "Workflow proposed"
	case e.Lease != nil:
		return fmt.Sprintf("Worker took over with fence %d", e.Lease.Fence)
	case e.Intent != nil:
		return fmt.Sprintf("Announced %s, attempt %d", e.Intent.Kind, e.Intent.Attempt)
	case e.Observed != nil:
		return "Received " + e.Observed.Type
	case e.Rollback != nil:
		return "Rollback started by a person"
	case e.Looked != nil:
		return fmt.Sprintf("Last look at %d unclear operations", len(e.Looked.Keys))
	case e.Outcome != nil:
		return "Outcome " + e.Outcome.State + reason(value(e.Outcome.Code), " (", ")") + ", known by " + e.Outcome.Via
	case e.Transition != nil:
		return e.Transition.From + " to " + e.Transition.To + reason(e.Transition.Facts.Reason, " because of ", "")
	}
	return e.Type
}

// symptom is what an event says about trouble, or "".
func (e *Event) symptom(v *View) string {
	if o := e.Outcome; o != nil && (o.Ambiguous || o.State != "confirmed") {
		what := value(o.Code)
		if what == "" {
			what = o.State
		}
		if x := v.Ops.Get(o.Key); x != nil {
			return string(x.Kind) + ": " + what
		}
		return what
	}
	if t := e.Transition; t != nil {
		switch {
		case t.Event == "fail_ci" && t.Facts.Analysis != nil:
			return "CI failure of kind " + t.Facts.Analysis.Kind
		case t.Event == "escalate":
			return "Stopped: " + t.Facts.Reason
		case t.Event == "fail_tests" || t.Event == "fail_ci":
			return "Tests did not pass"
		}
	}
	return ""
}

// BuildIncident reports on a workflow in which something went wrong. "high" confidence needs a reproduction that ran and showed the failure
// every time, and "medium" needs evidence. Otherwise the report lowers it.
func BuildIncident(ctx context.Context, l *Ledger, wf string, f Findings, at int64) (*Incident, error) {
	v, err := l.View(ctx, wf)
	if err != nil {
		return nil, err
	}
	events, err := l.Events(ctx, wf)
	if err != nil {
		return nil, err
	}
	symptoms, first := []string{}, int64(0)
	timeline := make([]TimelineEntry, len(events))
	for i, e := range events {
		timeline[i] = TimelineEntry{e.Seq, wire.FormatUTC(e.At), e.describe()}
		if s := e.symptom(v); s != "" {
			if len(symptoms) == 0 {
				first = e.At
			}
			if !slices.Contains(symptoms, s) {
				symptoms = append(symptoms, s)
			}
		}
	}
	if len(symptoms) == 0 {
		return nil, wire.Fail(wire.Usage, "no_incident_recorded")
	}
	confidence, evidence := "unknown", []string{}
	if f.Cause != nil {
		if confidence = f.Cause.Confidence; !slices.Contains([]string{"unknown", "low", "medium", "high"}, confidence) {
			return nil, wire.Fail(wire.Usage, "invalid_confidence")
		}
		evidence = append(evidence, f.Cause.Evidence...)
	}
	p := f.Reproduction
	reproduced := p.Ran && p.Failures > 0 && p.Failures == p.Runs
	if confidence == "high" && !reproduced {
		confidence = "medium"
	}
	if confidence != "unknown" && len(evidence) == 0 {
		confidence = "low"
	}
	done, open := []string{}, []string{}
	for _, a := range f.Actions {
		if a.Done {
			done = append(done, a.What)
		} else {
			open = append(open, a.What)
		}
	}
	written := len(open) // the rest is our own text
	if confidence != "high" {
		open = append(open, "Confirm the root cause")
	}
	if !reproduced {
		open = append(open, "Reproduce the failure in a disposable workspace")
	}
	if len(f.RegressionTests) == 0 {
		open = append(open, "Add a regression test that fails without the fix")
	}
	effects := IncidentEffects{[]EffectInPlace{}, []Kind{}, []Kind{}}
	for _, o := range v.Ops {
		if o.unclear() {
			effects.Unknown = append(effects.Unknown, o.Kind)
			open = append(open, fmt.Sprintf("Find out by hand whether %s happened", o.Kind))
		}
	}
	for _, x := range v.Live {
		effects.StillInPlace = append(effects.StillInPlace, EffectInPlace{x.Kind, x.Target})
	}
	for _, x := range v.Residue {
		effects.VisibleAfterRollback = append(effects.VisibleAfterRollback, x.Kind)
	}
	if n := len(v.Live); n > 0 {
		open = append(open, fmt.Sprintf("Decide about %d effects that are still in place", n))
	}
	// What people write into a report can hold a key or an address. The digest covers the cleaned text.
	var statement *string
	remediation, tests := append([]string{}, f.Remediation...), append([]string{}, f.RegressionTests...)
	if f.Cause != nil && f.Cause.Statement != "" {
		s := f.Cause.Statement
		statement = &s
	}
	if f.Clean == nil && len(remediation)+len(tests)+len(done)+written > 0 || f.Clean == nil && statement != nil {
		return nil, wire.Fail(wire.Usage, "text_cleaner_required")
	}
	if statement != nil {
		*statement = f.Clean(*statement, 2000)
	}
	for _, list := range [][]string{remediation, tests, done, open[:written]} {
		for i := range list {
			list[i] = f.Clean(list[i], 2000)
		}
	}
	c := IncidentContent{
		Schema: "dsi.incident.v1", Workflow: wf, Simulation: true, ReportedAt: wire.FormatUTC(at), State: v.State, Revision: IncidentRevision{v.Repo, v.BaseSHA, optional(v.Head)},
		Window: IncidentWindow{wire.FormatUTC(first), wire.FormatUTC(events[len(events)-1].At)}, Symptoms: symptoms, Timeline: timeline,
		Reproduction: IncidentReproduction{Ran: p.Ran, Runs: p.Runs, Failures: p.Failures}, RootCause: RootCause{statement, confidence, evidence},
		Remediation: remediation, RegressionTests: tests, Effects: effects, CorrectiveActions: CorrectiveActions{done, open},
	}
	if a := v.Analysis; a != nil {
		c.Analysis = &IncidentAnalysis{a.Kind, a.Confidence, a.FirstFailure, a.Alternatives, a.MissingEvidence}
		c.Reproduction.Proposed = &a.Reproduction
	}
	d, err := wire.Digest(c)
	if err != nil {
		return nil, wire.Fail(wire.Usage, "invalid_incident")
	}
	return &Incident{c, d}, nil
}

var (
	lineMarks = strings.NewReplacer("|", " ", "\n", " ", "\r", " ")
	unsafe    = strings.NewReplacer("<", "", ">", "", "`", "")
	www       = regexp.MustCompile(`(?i)\bwww\.`)
	formats   = regexp.MustCompile(`[\\*_[\]~!#]`)
)

// cell makes free text one line in which no link, image, mention or formatting works.
func cell(s string) string {
	s = unsafe.Replace(lineMarks.Replace(s))
	s = strings.ReplaceAll(strings.ReplaceAll(s, "@", "(at)"), "://", ":/ /")
	return formats.ReplaceAllString(www.ReplaceAllString(s, "www "), `\$0`)
}

// Render writes a report for people, in Markdown.
func (r *Incident) Render() string {
	list := func(xs []string) string {
		if len(xs) == 0 {
			return "- None recorded"
		}
		lines := make([]string, len(xs))
		for i, x := range xs {
			lines[i] = "- " + cell(x)
		}
		return strings.Join(lines, "\n")
	}
	rows := make([]string, len(r.Timeline))
	for i, t := range r.Timeline {
		rows[i] = fmt.Sprintf("| %d | %s | %s |", t.Seq, t.At, cell(t.What))
	}
	ran := "Not run."
	if r.Reproduction.Ran {
		ran = fmt.Sprintf("%d of %d runs failed.", r.Reproduction.Failures, r.Reproduction.Runs)
	}
	out := []string{
		"# Incident " + cell(r.Workflow), "State: " + cell(r.State) + ". Simulation only. Digest: " + r.Digest,
		"## Symptoms", list(r.Symptoms), "## Timeline", "| Event | Time | What |\n|---|---|---|\n" + strings.Join(rows, "\n"),
		"## Reproduction", ran,
	}
	if p := r.Reproduction.Proposed; p != nil && p.Argv != nil {
		out = append(out, "Proposed: "+cell(strings.Join(p.Argv, " ")))
	}
	cause := "Not known"
	if r.RootCause.Statement != nil {
		cause = *r.RootCause.Statement
	}
	left := make([]string, len(r.Effects.StillInPlace))
	for i, e := range r.Effects.StillInPlace {
		left[i] = string(e.Kind) + " " + e.Target
	}
	return strings.Join(append(out,
		"## Root cause", cell(cause)+". Confidence: "+r.RootCause.Confidence+".",
		"## Remediation", list(r.Remediation), "## Regression tests", list(r.RegressionTests),
		"## Effects still in place", list(left), "## Open corrective actions", list(r.CorrectiveActions.Open), "",
	), "\n\n")
}
