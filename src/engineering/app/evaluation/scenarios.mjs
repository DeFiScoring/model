// Complete engineering workflows with synthetic repositories. `expect` was written from the rules before the first run.
//   rounds   the writer's candidates: "good", "wrong" (first wrong one), "wrong2", null (gives up) or path → text. "search" uses the deterministic search
//   request, backlog, files, ownership   change the input. Such a request must stop before any work begins
//   The other fields are those of src/operations/evaluation/scenarios.mjs
import { FIXTURES, LOCKED, ciOf, ISSUE } from "./fixtures.mjs";

const done = (rounds = 1) => ({ path: [], end: "completed_simulation", rounds });
const back = (...path) => ({ path, end: "rolled_back" });
const stopped = (...reasons) => ({ stopped: reasons });
const S = (id, group, family, expect, script = {}) => Object.freeze({ id, group, family, expect, rounds: ["good"], fixed: true, ...script });
const ids = Object.keys(FIXTURES), short = (f) => f.replaceAll("_", "-");
const later = { "src/fees.mjs": `${FIXTURES.financial_calculation.good["src/fees.mjs"]}\n/** The unit of every amount in this file. */\nexport const UNIT = "minor units";\n` };
const CODE = "independent-code-reviewer", SEC = "security-reviewer";

export const SCENARIOS = Object.freeze([
  ...ids.map((f) => S(`${short(f)}-repaired`, "repair", f, done())),
  // The process dies once at every point where the work can go on by itself, and once in every state.
  ...ids.map((f, i) => S(`${short(f)}-interrupted`, "interruption", f, done(), { crash: "everywhere", spare: i % 2 ? "after_effect" : "after_outcome" })),
  ...ids.flatMap((f) => FIXTURES[f].wrong.map(([check], i) => S(`${short(f)}-second-try${i || ""}`, "failed-candidate", f, { ...done(2), found_by: check }, { rounds: [i ? "wrong2" : "wrong", "good"] }))),
  S("search-uses-the-last-good-revision", "repair", "ci_failure", done(), { rounds: "search", history: true }),
  S("search-is-not-sure", "failed-repair", "ci_failure", back("writer_is_not_sure"), { rounds: "search", after: "rollback" }),
  S("search-finds-nothing", "failed-repair", "financial_calculation", back("writer_has_no_candidate"), { rounds: "search", after: "rollback" }),
  S("writer-repeats", "failed-repair", "kv_cache", back("writer_repeats_itself"), { rounds: ["wrong", "wrong"], after: "rollback" }),
  S("writer-gives-up", "failed-repair", "node_service", back("writer_has_no_candidate"), { rounds: ["wrong", null], after: "rollback" }),
  S("wrong-until-the-limit", "failed-repair", "frontend_regression", back("rounds_exhausted"), { rounds: [0, 1, 2, 3, 4].map((n) => ({ "src/view/row.mjs": `export const row = () => "${n}";\n` })), after: "rollback" }),
  S("changes-the-test", "rejected-change", "typescript_javascript", back("candidate_edit_to_verifier"), { rounds: [{ "test/names.test.mjs": "export {};\n" }], after: "rollback" }),
  S("changes-the-regression-test", "rejected-change", "typescript_javascript", back("candidate_edit_to_verifier"), { rounds: [{ "test/regression.test.mjs": "export {};\n" }], after: "rollback" }),
  S("leaves-its-scope", "rejected-change", "api_contract", back("candidate_outside_write_scope"), { rounds: [{ "docs/start.md": "# Start\n" }], after: "rollback" }),
  S("too-large", "rejected-change", "node_service", back("candidate_too_many_lines"), { rounds: [{ "src/server.mjs": "export const x = 1;\n".repeat(200) }], after: "rollback" }),
  S("changes-an-old-migration", "rejected-change", "d1_migration", { ...done(2), found_by: "check.rule-migration-is-new-and-next" }, { rounds: [{ ...FIXTURES.d1_migration.good, "migrations/0002_item_unit.sql": undefined, "migrations/0001_items.sql": "CREATE TABLE items (id INTEGER PRIMARY KEY, name TEXT NOT NULL, unit TEXT NOT NULL DEFAULT 'piece');\n" }, "good"] }),
  S("reviewer-wants-changes", "review", "financial_calculation", done(2), { rounds: ["good", later], reviews: [{ [CODE]: "changes" }] }),
  S("reviewer-rejects", "rejected-change", "cloudflare_worker", back("review_rejected"), { reviews: [{ [SEC]: "reject" }], after: "rollback" }),
  S("approval-of-another-patch", "review", "queue_job", done(), { reviews: [{ "reviewer.cyn": "other_patch" }] }),
  S("ci-finds-more", "review", "financial_calculation", done(2), { rounds: ["good", later], ci: [[{ Check: "unit" }]] }),
  S("person-declines", "rejected-change", "api_contract", back("person_declined_release"), { human: "deny", after: "rollback" }),
  S("base-moves", "rejected-change", "kv_cache", back("base_moved"), { at: { review_requested: (w) => w.github.world.move("main", "f".repeat(40)) }, after: "rollback" }),
  S("stopped-while-writing", "review", "queue_job", done(), { stop: "repairing" }),
  S("died-before-an-answer", "interruption", "kv_cache", back("operation_outcome_unknown"), { crash: [["after_intent", "create_draft_release"]], after: "rollback" }),
  S("answer-lost", "interruption", "node_service", done(), { faults: [["push_commit", "timeout_done"], ["create_draft_pull", "timeout_lost"]] }),
  // Nothing may start: the evidence is unclear or somebody else is at work.
  S("already-correct", "ambiguous", "ci_failure", stopped("not_reproduced"), { files: FIXTURES.ci_failure.good }),
  S("case-is-missing", "ambiguous", "financial_calculation", stopped("case_not_in_the_test"), { request: { cases: { ...FIXTURES.financial_calculation.cases, limits: "a case that no test has" } } }),
  S("test-does-not-load", "ambiguous", "kv_cache", stopped("failure_is_environment"), { request: { test: { path: "test/regression.test.mjs", content: 'import "not-installed";\n' } } }),
  S("network-failed-in-ci", "ambiguous", "ci_failure", stopped("ci_environment"), { request: (base) => ({ inputs: { ci: ciOf(base, "Error: connect ECONNREFUSED 192.0.2.1:443") } }) }),
  S("ci-of-another-commit", "ambiguous", "ci_failure", stopped("ci_stale_commit"), { request: { inputs: { ci: ciOf("c".repeat(40), "not ok 1 - the lowest value is inside") } } }),
  S("same-issue-twice", "ambiguous", "frontend_regression", stopped("possible_duplicate"), { backlog: { issues: [{ number: 9, title: FIXTURES.frontend_regression.title, body: `## Objective\n\n${FIXTURES.frontend_regression.title}. See \`src/view/row.mjs\`.\n\n## Acceptance criteria\n\n- [ ] The regression test passes.\n- [ ] Old behavior stays the same.` }] } }),
  S("another-pull-request", "conflict", "queue_job", stopped("open_pull_request_changes_these_files"), { backlog: { pulls: [{ number: 20, files: ["src/consumer.mjs"] }] } }),
  S("pull-request-for-this-issue", "conflict", "queue_job", stopped("open_pull_request_for_this_issue"), { backlog: { pulls: [{ number: 20, body: `Closes #${ISSUE}`, files: ["docs/start.md"] }] } }),
  S("pull-request-files-unknown", "conflict", "queue_job", stopped("files_of_an_open_pull_request_unknown"), { backlog: { pulls: [{ number: 20, known: false }] } }),
  S("owned-by-another-issue", "conflict", "api_contract", stopped("path_owned_by_another_issue"), { ownership: [{ prefix: "src/api.mjs", issue: 12 }], request: { write: ["src/api.mjs", "test/"] } }),
  S("dependency-conflict", "conflict", "dependency_upgrade", stopped("dependency_conflict"), { files: { "package-lock.json": LOCKED } }),
  S("dependency-range-unknown", "conflict", "dependency_upgrade", stopped("dependency_range_not_understood"), { files: { "package-lock.json": LOCKED.replace("^1.0.0", "1.x || latest") } }),
  S("issue-is-closed", "conflict", "node_service", stopped("issue_not_open"), { backlog: { state: "closed" } }),
  S("base-is-old", "conflict", "node_service", stopped("base_moved"), { head: "d".repeat(40) }),
]);
