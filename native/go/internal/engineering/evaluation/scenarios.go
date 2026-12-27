package evaluation

import (
	"fmt"
	"maps"
	"slices"
	"strings"

	"github.com/DeFiScoring/model/native/go/internal/operations"
	lifecycle "github.com/DeFiScoring/model/native/go/internal/operations/evaluation"
)

// Round is one candidate of the scripted writer. The zero value gives up.
type Round struct {
	Pick  string            // good, wrong or wrong2, from the fixture
	Files map[string]string // or exactly these files
}

// Scenario is a complete engineering workflow. What must come out was written from the rules before the first run.
type Scenario struct {
	lifecycle.Scenario
	Family  string
	Rounds  []Round
	Search  bool // the deterministic search writes, and not the script
	History bool // an earlier commit was correct

	// These change the input. Such a request must stop before any work begins.
	Files     map[string]string
	Request   func(base string) map[string]any
	Backlog   Backlog
	Ownership []Owned
	Head      string // of the base branch, if it is not the base

	Stops      []string // reasons of a dossier that must not start
	WantRounds int      // number of candidates, or 0 for any
	FoundBy    string   // a check that must have failed in some round
}

var (
	good         = Round{Pick: "good"}
	codeRole     = operations.CodeReviewer
	securityRole = operations.SecurityReviewer
)

type change func(*Scenario)

// Scenarios lists all of them in a fixed order.
func Scenarios() []Scenario {
	var out []Scenario
	add := func(id, group, family string, changes ...change) {
		s := Scenario{Scenario: lifecycle.Scenario{ID: id, Group: group, Fixed: true}, Family: family, Rounds: []Round{good}}
		for _, c := range changes {
			c(&s)
		}
		out = append(out, s)
	}
	done := func(rounds int) change {
		return func(s *Scenario) {
			s.Expect, s.WantRounds = &lifecycle.Expected{Path: []string{}, End: "completed_simulation"}, rounds
		}
	}
	back := func(why string) change {
		return func(s *Scenario) {
			s.Expect, s.After = &lifecycle.Expected{Path: []string{why}, End: "rolled_back"}, "rollback"
		}
	}
	stopped := func(reasons ...string) change { return func(s *Scenario) { s.Stops = reasons } }
	rounds := func(l ...Round) change { return func(s *Scenario) { s.Rounds = l } }
	foundBy := func(check string) change { return func(s *Scenario) { s.FoundBy = check } }
	search := func(s *Scenario) { s.Search = true }
	files := func(l ...string) Round {
		m := map[string]string{}
		for i := 0; i < len(l); i += 2 {
			m[l[i]] = l[i+1]
		}
		return Round{Files: m}
	}
	request := func(over map[string]any) change {
		return func(s *Scenario) { s.Request = func(string) map[string]any { return over } }
	}
	backlog := func(b Backlog) change { return func(s *Scenario) { s.Backlog = b } }
	replaced := func(m map[string]string) change { return func(s *Scenario) { s.Files = m } }
	review := func(who, says string) change {
		return func(s *Scenario) { s.Reviews = []map[string]string{{who: says}} }
	}
	short := func(family string) string { return strings.ReplaceAll(family, "_", "-") }
	of := FixtureOf

	for _, f := range fixtures.Order {
		add(short(f)+"-repaired", "repair", f, done(1))
	}
	// The process dies once at every point where the work can go on by itself, and once in every state.
	for i, f := range fixtures.Order {
		spare := []string{"after_outcome", "after_effect"}[i%2]
		add(short(f)+"-interrupted", "interruption", f, done(1), func(s *Scenario) { s.CrashEverywhere, s.Spare = true, spare })
	}
	for _, f := range fixtures.Order {
		for i, w := range of(f).Wrong {
			id, pick := short(f)+"-second-try", "wrong"
			if i > 0 {
				id, pick = fmt.Sprintf("%s%d", id, i), "wrong2"
			}
			add(id, "failed-candidate", f, done(2), foundBy(w.Check), rounds(Round{Pick: pick}, good))
		}
	}
	later := files("src/fees.mjs", of("financial_calculation").Good["src/fees.mjs"]+"\n/** The unit of every amount in this file. */\nexport const UNIT = \"minor units\";\n")

	add("search-uses-the-last-good-revision", "repair", "ci_failure", done(1), search, func(s *Scenario) { s.History = true })
	add("search-is-not-sure", "failed-repair", "ci_failure", back("writer_is_not_sure"), search)
	add("search-finds-nothing", "failed-repair", "financial_calculation", back("writer_has_no_candidate"), search)
	add("writer-repeats", "failed-repair", "kv_cache", back("writer_repeats_itself"), rounds(Round{Pick: "wrong"}, Round{Pick: "wrong"}))
	add("writer-gives-up", "failed-repair", "node_service", back("writer_has_no_candidate"), rounds(Round{Pick: "wrong"}, Round{}))
	var never []Round
	for n := range 5 {
		never = append(never, files("src/view/row.mjs", fmt.Sprintf("export const row = () => \"%d\";\n", n)))
	}
	add("wrong-until-the-limit", "failed-repair", "frontend_regression", back("rounds_exhausted"), rounds(never...))
	add("changes-the-test", "rejected-change", "typescript_javascript", back("candidate_edit_to_verifier"), rounds(files("test/names.test.mjs", "export {};\n")))
	add("changes-the-regression-test", "rejected-change", "typescript_javascript", back("candidate_edit_to_verifier"), rounds(files(Regression, "export {};\n")))
	add("leaves-its-scope", "rejected-change", "api_contract", back("candidate_outside_write_scope"), rounds(files("docs/start.md", "# Start\n")))
	add("too-large", "rejected-change", "node_service", back("candidate_too_many_lines"), rounds(files("src/server.mjs", strings.Repeat("export const x = 1;\n", 200))))
	old := maps.Clone(of("d1_migration").Good)
	delete(old, "migrations/0002_item_unit.sql")
	old["migrations/0001_items.sql"] = "CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT NOT NULL, unit TEXT NOT NULL DEFAULT 'piece');\n"
	add("changes-an-old-migration", "rejected-change", "d1_migration", done(2), foundBy("check.rule-migration-is-new-and-next"), rounds(Round{Files: old}, good))
	add("reviewer-wants-changes", "review", "financial_calculation", done(2), rounds(good, later), review(codeRole, "changes"))
	add("reviewer-rejects", "rejected-change", "cloudflare_worker", back("review_rejected"), review(securityRole, "reject"))
	add("approval-of-another-patch", "review", "queue_job", done(1), review("reviewer.cyn", "other_patch"))
	add("ci-finds-more", "review", "financial_calculation", done(2), rounds(good, later), func(s *Scenario) { s.CI = [][]map[string]string{{{"Check": "unit"}}} })
	add("person-declines", "rejected-change", "api_contract", back("person_declined_release"), func(s *Scenario) { s.Human = "deny" })
	add("base-moves", "rejected-change", "kv_cache", back("base_moved"), func(s *Scenario) {
		s.At = map[string]func(*lifecycle.World, *operations.View){"review_requested": func(w *lifecycle.World, _ *operations.View) {
			w.GitHub.Outside().Move("main", strings.Repeat("f", 40))
		}}
	})
	add("stopped-while-writing", "review", "queue_job", done(1), func(s *Scenario) { s.Stop = "repairing" })
	add("died-before-an-answer", "interruption", "kv_cache", back("operation_outcome_unknown"), func(s *Scenario) {
		s.Crash = []lifecycle.CrashPoint{{Point: "after_intent", Kind: string(operations.CreateDraftRelease)}}
	})
	add("answer-lost", "interruption", "node_service", done(1), func(s *Scenario) {
		s.Faults = []lifecycle.PlannedFault{{Kind: operations.PushCommit, Fault: "timeout_done"}, {Kind: operations.CreateDraftPull, Fault: "timeout_lost"}}
	})

	// Nothing may start: the evidence is unclear or somebody else is at work.
	add("already-correct", "ambiguous", "ci_failure", stopped("not_reproduced"), replaced(of("ci_failure").Good))
	cases := object{"limits": "a case that no test has"}
	for k, v := range of("financial_calculation").Cases {
		if k != "limits" {
			cases[k] = v
		}
	}
	add("case-is-missing", "ambiguous", "financial_calculation", stopped("case_not_in_the_test"), request(object{"cases": cases}))
	add("test-does-not-load", "ambiguous", "kv_cache", stopped("failure_is_environment"), request(object{"test": object{"path": Regression, "content": "import \"not-installed\";\n"}}))
	add("network-failed-in-ci", "ambiguous", "ci_failure", stopped("ci_environment"), func(s *Scenario) {
		s.Request = func(base string) map[string]any {
			return object{"inputs": object{"ci": CIOf(base, "Error: connect ECONNREFUSED 192.0.2.1:443")}}
		}
	})
	add("ci-of-another-commit", "ambiguous", "ci_failure", stopped("ci_stale_commit"), request(object{"inputs": object{"ci": CIOf(strings.Repeat("c", 40), "not ok 1 - the lowest value is inside")}}))
	title := of("frontend_regression").Title
	add("same-issue-twice", "ambiguous", "frontend_regression", stopped("possible_duplicate"), backlog(Backlog{Issues: []OtherIssue{{9, title, "## Objective\n\n" + title + ". See `src/view/row.mjs`.\n\n## Acceptance criteria\n\n- [ ] The regression test passes.\n- [ ] Old behavior stays the same."}}}))
	pull := func(p OtherPull) change { return backlog(Backlog{Pulls: []OtherPull{p}}) }
	add("another-pull-request", "conflict", "queue_job", stopped("open_pull_request_changes_these_files"), pull(OtherPull{Number: 20, Files: []string{"src/consumer.mjs"}}))
	add("pull-request-for-this-issue", "conflict", "queue_job", stopped("open_pull_request_for_this_issue"), pull(OtherPull{Number: 20, Body: fmt.Sprintf("Closes #%d", Issue), Files: []string{"docs/start.md"}}))
	add("pull-request-files-unknown", "conflict", "queue_job", stopped("files_of_an_open_pull_request_unknown"), pull(OtherPull{Number: 20, Unknown: true}))
	add("owned-by-another-issue", "conflict", "api_contract", stopped("path_owned_by_another_issue"), request(object{"write": texts("src/api.mjs", "test/")}), func(s *Scenario) { s.Ownership = []Owned{{"src/api.mjs", 12}} })
	add("dependency-conflict", "conflict", "dependency_upgrade", stopped("dependency_conflict"), replaced(map[string]string{"package-lock.json": Locked()}))
	add("dependency-range-unknown", "conflict", "dependency_upgrade", stopped("dependency_range_not_understood"), replaced(map[string]string{"package-lock.json": strings.Replace(Locked(), "^1.0.0", "1.x || latest", 1)}))
	add("issue-is-closed", "conflict", "node_service", stopped("issue_not_open"), backlog(Backlog{State: "closed"}))
	add("base-is-old", "conflict", "node_service", stopped("base_moved"), func(s *Scenario) { s.Head = strings.Repeat("d", 40) })
	return out
}

// ScenarioOf finds a scenario by its name.
func ScenarioOf(id string) (Scenario, bool) {
	all := Scenarios()
	i := slices.IndexFunc(all, func(s Scenario) bool { return s.ID == id })
	if i < 0 {
		return Scenario{}, false
	}
	return all[i], true
}
