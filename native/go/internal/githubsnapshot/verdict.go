package githubsnapshot

import (
	"cmp"
	"regexp"
	"slices"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/wire"
)

// Run is a workflow run as GitHub reports it.
type Run struct {
	ID         int64   `json:"id"`
	Number     int64   `json:"run_number"`
	Attempt    int64   `json:"run_attempt"`
	HeadSHA    string  `json:"head_sha"`
	HeadBranch string  `json:"head_branch"`
	Event      string  `json:"event"`
	Path       string  `json:"path"`
	Status     string  `json:"status"`
	Conclusion *string `json:"conclusion"`
	Referenced []struct {
		Path string `json:"path"`
		SHA  string `json:"sha"`
	} `json:"referenced_workflows"`
}

// Job is one job of one attempt of a run.
type Job struct {
	ID         key     `json:"id"`
	RunID      int64   `json:"run_id"`
	Attempt    int64   `json:"run_attempt"`
	HeadSHA    string  `json:"head_sha"`
	Name       string  `json:"name"`
	Status     string  `json:"status"`
	Conclusion *string `json:"conclusion"`
}

// RunJobs is a run with its jobs. Complete is false when some jobs may be missing.
type RunJobs struct {
	Run      Run
	Jobs     []Job
	Complete bool
}

// VerdictInput asks for the state of the required checks on one commit and one event. Another event is another verdict.
type VerdictInput struct {
	SHA, Event string
	Required   []Required
	Runs       []RunJobs
	Complete   bool // all runs of the commit are listed
}

func (r Run) file() string {
	f, _, _ := strings.Cut(r.Path, "@")
	return f
}

func (r Run) concluded(as ...string) bool {
	return r.Conclusion != nil && slices.Contains(as, *r.Conclusion)
}

// state maps what GitHub says. Only an explicit success is a pass, and a word that we do not know is not one.
func (j Job) state() string {
	if j.Status != "completed" {
		return "pending"
	}
	if j.Conclusion != nil {
		switch *j.Conclusion {
		case "success":
			return "passed"
		case "failure", "timed_out", "startup_failure", "action_required":
			return "failed"
		case "stale", "cancelled", "skipped":
			return *j.Conclusion
		case "neutral":
			return "skipped"
		}
	}
	return "unknown"
}

// newerAttempt is true when a rerun started after the run object was read.
func (r RunJobs) newerAttempt() bool {
	return slices.ContainsFunc(r.Jobs, func(j Job) bool { return j.RunID == r.Run.ID && j.Attempt > r.Run.Attempt })
}

type set map[string]bool

func (s set) sorted() []string {
	out := make([]string, 0, len(s))
	for k := range s {
		out = append(out, k)
	}
	slices.SortFunc(out, wire.Compare)
	return out
}

var shaForm = regexp.MustCompile(`^[0-9a-f]{40}$`)

// Verdict joins workflow jobs to one exact commit. A missing, skipped, cancelled, neutral or pending check, and a check
// of another commit or event, is never a pass.
func Verdict(in VerdictInput) CI {
	gaps := set{}
	ci := CI{SHA: in.SHA, Event: in.Event, Checks: []Check{}, Attempts: []Attempt{}, Workflows: []Workflow{}}
	var mine []RunJobs
	for _, r := range in.Runs {
		if r.Run.HeadSHA != in.SHA {
			gaps["run_for_another_commit"] = true
			continue
		}
		w := workflowOf(r.Run)
		ci.Workflows = append(ci.Workflows, w)
		// The run was read before its jobs. A newer attempt in the job list means that the run object is out of date.
		if r.newerAttempt() {
			gaps["newer_attempt_started"] = true
		}
		for _, j := range r.Jobs {
			if j.RunID != r.Run.ID || j.HeadSHA != in.SHA {
				gaps["job_for_another_commit"] = true
				continue
			}
			ci.Attempts = append(ci.Attempts, Attempt{w.Workflow, r.Run.Event, r.Run.ID, r.Run.Number, j.Attempt, Line(j.Name, 200), j.state()})
		}
		if !r.Complete {
			gaps["jobs_incomplete"] = true
		}
		if r.Run.Event == in.Event {
			mine = append(mine, r)
		}
	}
	if !in.Complete {
		gaps["runs_incomplete"] = true
	}
	if len(in.Required) == 0 {
		gaps["required_checks_unknown"] = true
	}
	for _, q := range in.Required {
		ci.Checks = append(ci.Checks, check(in, q, mine))
	}
	failed := func(c Check) bool { return c.State == "failed" }
	notPassed := func(c Check) bool { return c.State != "passed" }
	switch {
	case slices.ContainsFunc(ci.Checks, failed):
		ci.Result = ResultFailed
	case len(gaps) == 0 && !slices.ContainsFunc(ci.Checks, notPassed):
		ci.Result = ResultPassed // without a required check there is a gap
	default:
		ci.Result = ResultIncomplete
	}
	if unlistedFailure(in.Required, mine) {
		gaps["check_failed_that_is_not_listed_as_required"] = true
	}
	ci.MixedOutcomes = mixed(ci.Attempts)
	slices.SortStableFunc(ci.Attempts, func(a, b Attempt) int {
		return cmp.Or(cmp.Compare(a.RunID, b.RunID), cmp.Compare(a.Attempt, b.Attempt), wire.Compare(a.Check, b.Check))
	})
	slices.SortStableFunc(ci.Workflows, func(a, b Workflow) int { return cmp.Compare(a.RunID, b.RunID) })
	ci.Gaps = gaps.sorted()
	return ci
}

func workflowOf(r Run) Workflow {
	path, _ := CleanPath(r.file())
	w := Workflow{RunID: r.ID, Workflow: path, Commit: r.HeadSHA, Called: []CalledWorkflow{}}
	if parts := strings.Split(r.Path, "@"); len(parts) > 1 {
		ref := Line(parts[1], 200)
		w.Ref = &ref
	}
	// GitHub names the commit of a called workflow, but only the ref of the workflow itself.
	for _, c := range r.Referenced {
		called := CalledWorkflow{Path: Line(c.Path, 300)}
		if shaForm.MatchString(c.SHA) {
			called.SHA = &c.SHA
		}
		w.Called = append(w.Called, called)
	}
	slices.SortStableFunc(w.Called, func(a, b CalledWorkflow) int { return wire.Compare(a.Path, b.Path) })
	return w
}

// check decides one required check from the newest run of its workflow and the latest attempt of that run.
func check(in VerdictInput, q Required, mine []RunJobs) Check {
	c := Check{Name: Line(q.Name, 200), Workflow: q.Workflow}
	var newest *RunJobs
	for i, r := range mine {
		if r.Run.file() == q.Workflow && (newest == nil || cmp.Or(cmp.Compare(r.Run.Number, newest.Run.Number), cmp.Compare(r.Run.ID, newest.Run.ID)) > 0) {
			newest = &mine[i]
		}
	}
	if newest == nil {
		c.State, c.Reason = "missing", "no_run"
		if slices.ContainsFunc(in.Runs, func(r RunJobs) bool { return r.Run.file() == q.Workflow }) {
			c.Reason = "only_other_events_or_commits"
		}
		return c
	}
	run := newest.Run
	c.RunID, c.Attempt, c.Rerun = &run.ID, &run.Attempt, run.Attempt > 1
	answer := func(state, reason string) Check {
		c.State, c.Reason = state, reason
		return c
	}
	if newest.newerAttempt() {
		return answer("unknown", "newer_attempt_started")
	}
	// The jobs with this name in an attempt. Two of them do not say which one is meant.
	named := func(attempt int64) (found []Job) {
		for _, j := range newest.Jobs {
			if j.RunID == run.ID && j.HeadSHA == in.SHA && j.Name == q.Name && j.Attempt == attempt {
				found = append(found, j)
			}
		}
		return found
	}
	switch latest := named(run.Attempt); len(latest) {
	case 0:
	case 1:
		reason := latest[0].Status
		if latest[0].Conclusion != nil {
			reason = *latest[0].Conclusion
		}
		return answer(latest[0].state(), reason)
	default:
		return answer("unknown", "ambiguous_name")
	}
	if run.Status != "completed" {
		return answer("pending", "run_in_progress")
	}
	// "Re-run failed jobs" does not repeat a job that passed. That carries over only when the whole run succeeded.
	var before int64
	for _, j := range newest.Jobs {
		if j.RunID == run.ID && j.HeadSHA == in.SHA && j.Name == q.Name {
			before = max(before, j.Attempt)
		}
	}
	earlier := named(before)
	if len(earlier) > 1 {
		c.Attempt = &before
		return answer("unknown", "ambiguous_name")
	}
	if len(earlier) == 1 && run.concluded("success") && earlier[0].state() == "passed" {
		c.Attempt = &before
		return answer("passed", "carried_from_earlier_attempt")
	}
	if run.concluded("cancelled") {
		return answer("cancelled", "job_absent_from_latest_attempt")
	}
	return answer("missing", "job_absent_from_latest_attempt")
}

// unlistedFailure finds a failure outside the required checks. The caller can forget one, so this is said, but it decides nothing.
func unlistedFailure(required []Required, mine []RunJobs) bool {
	newest := map[string]RunJobs{}
	for _, r := range mine {
		if old, ok := newest[r.Run.Path]; !ok || old.Run.Number <= r.Run.Number {
			newest[r.Run.Path] = r
		}
	}
	for _, r := range newest {
		if r.Run.concluded("failure", "timed_out", "startup_failure") && slices.ContainsFunc(r.Jobs, func(j Job) bool {
			return j.Attempt == r.Run.Attempt && j.Conclusion != nil && (*j.Conclusion == "failure" || *j.Conclusion == "timed_out") &&
				!slices.Contains(required, Required{j.Name, r.Run.file()})
		}) {
			return true
		}
	}
	return false
}

// mixed names the checks that both failed and passed. That is evidence of a flaky or environmental failure, not of a fix.
func mixed(attempts []Attempt) []string {
	type id struct{ check, workflow, event string }
	passed, out := map[id]bool{}, set{}
	for _, a := range attempts {
		if a.State == "passed" {
			passed[id{a.Check, a.Workflow, a.Event}] = true
		}
	}
	for _, a := range attempts {
		if a.State == "failed" && passed[id{a.Check, a.Workflow, a.Event}] {
			out[a.Check] = true
		}
	}
	return out.sorted()
}
