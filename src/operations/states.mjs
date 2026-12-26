// The engineering lifecycle as data: states, transitions, the evidence each one needs and the preconditions
// that are checked again whenever it is tried. Everything that is not listed is denied.
import { inScope, problems, utcMillis } from "../contracts/index.mjs";
import { canonical, digest } from "../lib/canonical.mjs";
import { plain, same } from "./reviews.mjs";

/** open: the engine can act. stopped: only a person moves it. terminal: nothing moves it. */
export const STATES = Object.freeze({
  task_proposed: "open", scope_verified: "open", ownership_verified: "open", dependency_ready: "open", branch_proposed: "open", commit_prepared: "open",
  tests_running: "open", tests_passed: "open", tests_failed: "open", draft_pr_prepared: "open", review_requested: "open", changes_requested: "open", revised_candidate: "open",
  ci_pending: "open", ci_failed: "open", ci_accepted: "open", release_prepared: "open", decision_pending: "open",
  escalated: "stopped", rolled_back: "terminal", aborted: "terminal", completed_simulation: "terminal",
});
export const LIMITS = Object.freeze({ rounds: 3, reruns: 1, reopenings: 3, attempts: 3, operations: 60 });
/** Failures that a second run of the same commit can clear. All others need a new candidate or a person. */
export const RERUNNABLE = Object.freeze(["flaky", "environment", "canceled", "timeout", "incomplete_artifact"]);
/** Failures that a new candidate can clear. A dependency change is a person's own pull request. */
export const REVISABLE = Object.freeze(["unit_test", "integration_test", "build", "type", "lint"]);

/** A confirmed operation of this kind that did what the facts say, not just any operation of the kind. */
const op = (kind, fits) => (c, f) => { const o = c.ops[f.operation]; return o?.state === "confirmed" && o.kind === kind && fits(c, f, o) === true; };
const intact = (r) => { const { ready, release_digest, ...content } = r; return ready === true && content.blockers.length === 0 && digest(content) === release_digest; };
const receiptFor = (c, r) => problems("receipt", r).length === 0 && r.task_id === c.task.id && r.repo === c.repo && r.base_sha === c.base_sha && r.subject.kind === "patch" && r.subject.digest === c.patch_digest && r.independent && r.author.id === c.author.id
  // An older receipt says nothing about this candidate. The ledger refuses one from the future, because it knows the time.
  && !(utcMillis(r.finished_at) < c.candidate_at) && r.verifier.id.toLowerCase() !== c.author.id.toLowerCase();
const approved = (c, f) => f.verdict?.status === "approved" && f.verdict.patch_digest === c.patch_digest && f.verdict.head === c.head;

/** Each precondition: (workflow view, facts) => boolean. The name is the denial reason. */
export const PRECONDITIONS = Object.freeze({
  task_is_a_valid_write_task: (c, f) => problems("task", f.task).length === 0 && f.task.mode === "write" && digest(f.task) === digest(c.task),
  base_is_current: (c, f) => f.base_head === c.base_sha,
  issue_is_open: (_c, f) => f.issue_open === true,
  issue_owns_every_path: (c, f) => c.task.scope.write.length > 0 && c.task.scope.write.every((p) => f.owners.some((o) => o.path === p && o.issue === c.issue)),
  no_competing_pull_request: (_c, f) => Array.isArray(f.competing) && f.competing.length === 0,
  dependencies_done: (c, f) => c.dependencies.every((n) => f.dependencies.some((d) => d.issue === n && d.state === "done")),
  branch_confirmed: op("create_branch", (c, f, o) => o.args.branch === f.branch && o.args.sha === c.base_sha),
  commit_confirmed: op("push_commit", (c, f, o) => o.args.sha === f.head && o.args.expected_head === c.head && o.args.patch_digest === f.patch_digest && canonical(o.args.files) === canonical(f.files)),
  draft_confirmed: op("create_draft_pull", (_c, f, o) => o.result.number === f.pull),
  review_request_confirmed: op("request_reviewers", (c, f, o) => o.args.pull === c.pull && f.reviewers.length === o.args.reviewers.length && f.reviewers.every((r) => o.args.reviewers.includes(r.id))),
  rerun_confirmed: op("rerun_checks", (c, _f, o) => o.args.sha === c.head && o.args.after_attempt === c.reruns + 1),
  draft_release_confirmed: op("create_draft_release", (c, f, o) => o.args.sha === c.head && o.args.body.includes(f.release.release_digest)),
  files_in_scope: (c, f) => f.files.length > 0 && f.files.every((p) => inScope(p.path, c.task.scope.write) && !inScope(p.path, c.task.scope.exclude)),
  candidate_changed: (c, f) => /^[0-9a-f]{64}$/.test(f.patch_digest) && !c.candidates.includes(f.patch_digest),
  rounds_left: (c) => c.round < LIMITS.rounds,
  reopenings_left: (c) => c.reopened < LIMITS.reopenings,
  reruns_left: (c) => c.reruns < LIMITS.reruns,
  head_unchanged: (c, f) => f.head === c.head,
  receipt_passed: (c, f) => receiptFor(c, f.receipt) && f.receipt.result === "passed",
  receipt_not_passed: (c, f) => receiptFor(c, f.receipt) && f.receipt.result !== "passed",
  reviewers_cover_roles: (c, f) => ["independent-code-reviewer", "security-reviewer"].every((r) => f.reviewers.some((x) => x.role === r)) && new Set(f.reviewers.map((x) => plain(x.person))).size === f.reviewers.length,
  author_does_not_review: (c, f) => f.reviewers.every((x) => x.id.toLowerCase() !== c.author.id.toLowerCase() && !same(x.person, c.author_person)),
  changes_were_requested: (c, f) => f.verdict?.status === "changes_requested" && f.verdict.patch_digest === c.patch_digest,
  review_approved: approved,
  review_no_longer_approved: (c, f) => f.verdict?.head === c.head && f.verdict.status !== "approved",
  ci_passed_on_head: (c, f) => f.ci?.accepted === true && f.ci.sha === c.head,
  ci_not_passed: (c, f) => f.ci?.accepted === false && f.ci.sha === c.head,
  failure_can_be_rerun: (c) => RERUNNABLE.includes(c.failure),
  release_ready: (c, f) => intact(f.release) && f.release.revision.head === c.head && f.release.patch_digest === c.patch_digest,
  release_is_current: (c, f) => f.release_digest === c.release_digest,
  person_allowed_it: (c, f) => f.approval?.verified === true && f.approval.by_kind === "human" && f.approval.outcome === "allow",
  no_unknown_operation: (c) => Object.values(c.ops).every((o) => o.state !== "pending" && o.state !== "unknown"),
  no_effect_left: (c, f) => c.live.length === 0 && f.remote_left === 0,
  outcomes_are_certain: (c) => Object.values(c.ops).every((o) => o.state === "confirmed" || !o.ambiguous || o.certain === true),
});

const T = (event, from, to, evidence, preconditions) => Object.freeze({ event, from: Object.freeze(from), to, evidence: Object.freeze(evidence), preconditions: Object.freeze(preconditions) });
const OPEN = Object.keys(STATES).filter((s) => STATES[s] === "open");
export const TRANSITIONS = Object.freeze([
  T("verify_scope", ["task_proposed"], "scope_verified", ["task", "base_head", "snapshot_digest"], ["task_is_a_valid_write_task", "issue_is_open", "base_is_current"]),
  T("verify_ownership", ["scope_verified"], "ownership_verified", ["owners", "competing", "ownership_digest"], ["issue_owns_every_path", "no_competing_pull_request"]),
  T("ready_dependencies", ["ownership_verified"], "dependency_ready", ["dependencies"], ["dependencies_done"]),
  T("propose_branch", ["dependency_ready"], "branch_proposed", ["operation", "branch"], ["branch_confirmed"]),
  T("prepare_commit", ["branch_proposed"], "commit_prepared", ["operation", "head", "patch_digest", "files"], ["commit_confirmed", "files_in_scope"]),
  T("start_tests", ["commit_prepared", "revised_candidate"], "tests_running", ["head"], ["head_unchanged"]),
  T("pass_tests", ["tests_running"], "tests_passed", ["receipt"], ["receipt_passed"]),
  T("fail_tests", ["tests_running"], "tests_failed", ["receipt"], ["receipt_not_passed"]),
  T("open_draft", ["tests_passed"], "draft_pr_prepared", ["operation", "pull"], ["draft_confirmed"]),
  T("request_review", ["draft_pr_prepared"], "review_requested", ["operation", "reviewers"], ["review_request_confirmed", "reviewers_cover_roles", "author_does_not_review"]),
  T("replace_reviewers", ["review_requested"], "review_requested", ["operation", "reviewers"], ["review_request_confirmed", "reviewers_cover_roles", "author_does_not_review"]),
  T("request_changes", ["review_requested"], "changes_requested", ["verdict"], ["changes_were_requested"]),
  T("accept_review", ["review_requested"], "ci_pending", ["verdict"], ["review_approved"]),
  T("revise", ["tests_failed", "changes_requested", "ci_failed"], "revised_candidate", ["operation", "head", "patch_digest", "files", "answers"], ["rounds_left", "commit_confirmed", "candidate_changed", "files_in_scope"]),
  T("fail_ci", ["ci_pending"], "ci_failed", ["ci", "analysis"], ["ci_not_passed"]),
  T("accept_ci", ["ci_pending"], "ci_accepted", ["ci"], ["ci_passed_on_head"]),
  T("rerun_ci", ["ci_failed"], "ci_pending", ["operation"], ["reruns_left", "failure_can_be_rerun", "rerun_confirmed"]),
  T("reopen_review", ["ci_pending", "ci_accepted", "release_prepared", "decision_pending"], "review_requested", ["verdict"], ["reopenings_left", "review_no_longer_approved"]),
  T("prepare_release", ["ci_accepted"], "release_prepared", ["operation", "release", "verdict", "ci"], ["review_approved", "ci_passed_on_head", "release_ready", "draft_release_confirmed"]),
  T("await_decision", ["release_prepared"], "decision_pending", ["release_digest"], ["release_is_current"]),
  // The gates are checked again at the moment of the decision, not only when the release was prepared.
  T("complete", ["decision_pending"], "completed_simulation", ["approval", "verdict", "ci", "release_digest"], ["person_allowed_it", "release_is_current", "review_approved", "ci_passed_on_head", "no_unknown_operation"]),
  T("escalate", OPEN, "escalated", ["reason"], []),
  T("resume", ["escalated"], "@escalated_from", ["approval"], ["person_allowed_it", "no_unknown_operation"]),
  T("roll_back", ["escalated"], "rolled_back", ["approval", "remote_left", "residue"], ["person_allowed_it", "no_unknown_operation", "outcomes_are_certain", "no_effect_left"]),
  // Ends a workflow that left nothing behind. The engine may do it before it stops, afterwards only a person.
  T("abort", OPEN, "aborted", ["reason", "remote_left"], ["no_unknown_operation", "outcomes_are_certain", "no_effect_left"]),
  T("close", ["escalated"], "aborted", ["approval", "remote_left"], ["person_allowed_it", "no_unknown_operation", "outcomes_are_certain", "no_effect_left"]),
]);
const BY_EVENT = new Map(TRANSITIONS.map((t) => [t.event, t]));

/** { ok: true, to } or { ok: false, reason }. A missing fact is a denial, never an exception. */
export function check(view, event, facts) {
  const no = (reason) => ({ ok: false, reason });
  const t = BY_EVENT.get(event);
  if (!t) return no("unknown_event");
  if (!t.from.includes(view.state)) return no(STATES[view.state] === "terminal" ? "workflow_is_finished" : "transition_not_allowed");
  if (view.rolling_back && !["roll_back"].includes(event)) return no("rollback_in_progress");
  for (const e of t.evidence) if (facts?.[e] === undefined || facts[e] === null) return no(`evidence_missing_${e}`);
  for (const p of t.preconditions) {
    let ok = false;
    try { ok = PRECONDITIONS[p](view, facts) === true; } catch { /* malformed facts do not satisfy anything */ }
    if (!ok) return no(p);
  }
  return { ok: true, to: t.to === "@escalated_from" ? view.escalated_from : t.to };
}

/** Every (state, event) pair, for documentation and for the exhaustive test. */
export const matrix = () => Object.keys(STATES).flatMap((state) => TRANSITIONS.map((t) => ({ state, event: t.event, allowed: t.from.includes(state) })));
