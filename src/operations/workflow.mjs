// Drives a workflow from one state to the next. It keeps nothing in memory between steps: every step reads the ledger
// and the simulated service again, so a new process can go on wherever the last one stopped. An inbound event is only
// a reason to look. Its content is never believed.
import { compare, digest } from "../lib/canonical.mjs";
import { DsiError, fail } from "../lib/errors.mjs";
import { problems } from "../contracts/index.mjs";
import { analyze, gate } from "./ci.mjs";
import { Escalation, Executor } from "./executor.mjs";
import { buildIncident } from "./incident.mjs";
import { marker, operationKey } from "./operations.mjs";
import { buildRelease } from "./release.mjs";
import { judge, plain, same, selectReviewers } from "./reviews.mjs";
import { LIMITS, PRECONDITIONS, STATES } from "./states.mjs";

export const WAIT = Object.freeze({ dependency: 24 * 3600_000, review: 8 * 3600_000, ci: 2 * 3600_000, decision: 48 * 3600_000 });
const LEASE_MS = 30 * 60_000;
const prefixOf = (wf) => `dsi/${wf.slice(3)}/`;
export const patchDigest = ({ repo, base_sha, files }) => digest({ schema: "dsi.candidate.v1", repo, base_sha, files: files.map(({ path, mode, digest: d }) => ({ path, mode, digest: d })).sort((a, b) => compare(a.path, b.path)) });

/**
 * A copy of the registry, so a later change of the list does not count. Without the person behind an account, or with one ID twice,
 * nobody can tell whether the author verifies or reviews their own work.
 */
function registered(list) {
  const word = (x) => typeof x === "string" && plain(x) !== "";
  if (!Array.isArray(list) || list.some((r) => !word(r?.id) || !word(r.person) || !word(r.role))) fail("usage", "registry_not_valid");
  if (new Set(list.map((r) => plain(r.id))).size !== list.length) fail("usage", "registry_has_an_id_twice");
  return list.map((r) => ({ ...r }));
}

export class Engine {
  #fences = new Map();
  /**
   * tools: { prepare(view), verify(view) } stand for the writer (#17) and the verifier (#18). Their output is checked, not trusted.
   * registry: reviewers and verifiers, each with the person behind the account. required: CI checks as { name, workflow }. ownership(path) returns the issue that owns a path.
   */
  constructor({ ledger, transport, authority, clock, actor, holder, tools, registry, required, ownership, tree = [], notes = {}, crash = null }) {
    Object.assign(this, { ledger, transport, authority, clock, actor, holder, tools, registry: registered(registry), required, ownership, tree, notes, crash: crash ?? (() => {}) });
    this.exec = new Executor({ ledger, transport, authority, clock, actor, crash });
  }

  start(wf, { task, issue, dependencies = [], author, author_person }) {
    if (problems("task", task).length) fail("usage", "invalid_task");
    if (task.target.repo !== this.transport.repo) fail("refused", "wrong_repository");
    this.ledger.create(wf, { task, issue, dependencies, author, author_person, repo: task.target.repo, base_sha: task.target.base_sha, base_branch: this.transport.base_branch }, this.clock.now());
  }
  #fence(wf) {
    const now = this.clock.now(); const l = this.ledger.view(wf).lease;
    // Another worker with the same name is another process: a fence that this one did not get is not its own.
    if (!l || this.#fences.get(wf) !== l.fence || now > l.expires_at - LEASE_MS / 2) {
      if (l && this.#fences.has(wf) && this.#fences.get(wf) !== l.fence) fail("drift", "lease_lost");
      this.#fences.set(wf, this.ledger.acquire(wf, this.holder, LEASE_MS, now));
    }
    return this.#fences.get(wf);
  }
  #go(wf, event, facts) { const to = this.ledger.transition(wf, this.#fence(wf), event, facts, this.clock.now(), facts.verdict?.status === "approved" ? this.#said(this.ledger.view(wf).pull) : {}); return { status: STATES[to] === "open" ? "advanced" : "stopped", state: to }; }
  #do(v, kind, args) { return this.exec.perform(v.id, this.#fence(v.id), kind, args); }
  /** What reviewers said on the pull request. */
  #said(pull) { return { envelopes: this.transport.reviews(pull), threads: this.transport.pull(pull)?.threads ?? [{ id: "pull_request_gone", resolved: false }] }; }
  #judge(v) { return judge({ view: v, ...this.#said(v.pull), authority: this.authority, epoch: this.ledger.status().generation, now: this.clock.now() }); }
  #gate(v) { return gate(this.transport.checks(v.head, this.required), { head: v.head, required: this.required }); }

  /** An event arrived. Returns false for a repeat. Either way nothing is taken from its payload. */
  deliver(wf, { delivery, type, payload = null }) { return this.ledger.observe(wf, { delivery, type, payload_digest: digest(payload) }, this.clock.now()); }

  /** What a person needs after a stop: the recorded facts, the open questions and no guess about the cause. */
  incident(wf) { return buildIncident(this.ledger, wf, { at: this.clock.now() }); }

  /** One step. { status: "advanced" | "waiting" | "stopped", state }. A step that stops the workflow also returns `incident`. */
  async step(wf) {
    const v = this.ledger.view(wf);
    if (STATES[v.state] !== "open") return { status: "stopped", state: v.state };
    if (this.ledger.status().halted) return { status: "stopped", state: v.state };
    try {
      this.#fence(wf);
      this.#guardRemote(v);
      return await this[`_${v.state}`](v);
    } catch (e) {
      if (e instanceof Escalation) return { ...this.#go(wf, "escalate", { reason: e.reason }), incident: this.incident(wf) };
      if (e instanceof DsiError && e.code === "emergency_stop") return { status: "stopped", state: v.state };
      throw e;
    }
  }
  async run(wf, { max = 200, idle = null } = {}) {
    for (let i = 0; i < max; i++) {
      const r = await this.step(wf);
      if (r.status === "stopped") return r;
      if (r.status === "waiting" && !(await idle?.(this.ledger.view(wf)))) return r;
    }
    return fail("internal", "workflow_does_not_settle");
  }

  /** What this workflow left on the service. A branch counts only if it was or may have been made here, or if a restore lost that record. */
  #left(v) {
    const x = this.transport.traces(v.id, prefixOf(v.id), this.actor.id);
    const announced = new Set(Object.values(v.ops).filter((o) => o.kind === "create_branch" && (o.ambiguous || o.state !== "rejected")).map((o) => o.args.branch));
    const branches = x.branches.filter((b) => announced.has(b) || v.history_lost);
    return { releases: x.releases, pulls: x.pulls, branches, n: x.releases.length + x.pulls.length + branches.length };
  }
  #abort(v, reason) { return this.#go(v.id, "abort", { reason, remote_left: this.#left(v).n }); }
  /** What else must still hold when a release is prepared and when it is decided. */
  #guardGround(v) {
    if (this.#dependencies(v).some((d) => d.state !== "done")) throw new Escalation("dependency_disappeared");
    if (this.transport.issue(v.issue)?.state !== "open") throw new Escalation("issue_not_open");
    if (this.transport.branchHead(v.base_branch) !== v.base_sha) throw new Escalation("base_moved");
    if (this.#competing(v).length) throw new Escalation("competing_pull_request");
  }
  /** The branch and the pull request must be as this workflow left them. Somebody else's change is never overwritten. */
  #guardRemote(v) {
    if (!v.branch) return;
    const head = this.transport.branchHead(v.branch);
    // Our own commit whose transition was not recorded before a crash.
    const pending = Object.values(v.ops).some((o) => o.kind === "push_commit" && o.args.sha === head && o.args.expected_head === v.head);
    if (head === null) throw new Escalation("branch_disappeared");
    if (head !== v.head && !pending) throw new Escalation("branch_head_moved");
    if (v.pull && this.transport.pull(v.pull)?.state !== "open") throw new Escalation("pull_request_closed_by_someone");
  }
  #waiting(v, limit, reason) {
    if (this.clock.now() - v.entered_at >= limit) throw new Escalation(reason);
    return { status: "waiting", state: v.state };
  }

  _task_proposed(v) {
    const issue = this.transport.issue(v.issue); const base_head = this.transport.branchHead(v.base_branch);
    // Nothing exists yet, so a task that is out of date simply ends.
    if (issue?.state !== "open") return this.#abort(v, "issue_not_open");
    if (base_head !== v.base_sha) return this.#abort(v, "base_moved");
    return this.#go(v.id, "verify_scope", { task: v.task, issue_open: true, base_head, snapshot_digest: digest({ issue, base_head }) });
  }
  /** Other open pull requests for this issue or these files. One that does not say what it changes can touch anything. */
  #competing(v) {
    // A pull request can name a directory above or below a path of this one, with or without the last slash.
    const dir = (p) => `${p.replace(/\/+$/, "")}/`, touches = (p) => typeof p !== "string" || /^[./\s]*$/.test(p) || v.task.scope.write.some((w) => dir(p).startsWith(dir(w)) || dir(w).startsWith(dir(p)));
    return this.transport.openPulls().filter((p) => p.number !== v.pull && (p.issue === v.issue || !Array.isArray(p.paths) || p.paths.some(touches))).map((p) => p.number);
  }
  _scope_verified(v) {
    const owners = v.task.scope.write.map((path) => ({ path, issue: this.ownership(path) }));
    const competing = this.#competing(v);
    if (owners.some((o) => o.issue !== v.issue)) throw new Escalation("path_owned_by_another_issue");
    if (competing.length) throw new Escalation("competing_pull_request");
    return this.#go(v.id, "verify_ownership", { owners, competing, ownership_digest: digest(owners) });
  }
  #dependencies(v) { return v.dependencies.map((issue) => ({ issue, state: this.transport.dependency(issue) })); }
  _ownership_verified(v) {
    const dependencies = this.#dependencies(v);
    if (dependencies.some((d) => d.state === "missing")) throw new Escalation("dependency_disappeared");
    if (dependencies.some((d) => d.state !== "done")) return this.#waiting(v, WAIT.dependency, "dependency_not_ready");
    return this.#go(v.id, "ready_dependencies", { dependencies });
  }
  async _dependency_ready(v) {
    if (this.transport.branchHead(v.base_branch) !== v.base_sha && !Object.keys(v.ops).length) return this.#abort(v, "base_moved");
    const branch = `${prefixOf(v.id)}work`;
    const { operation } = await this.#do(v, "create_branch", { branch, sha: v.base_sha });
    return this.#go(v.id, "propose_branch", { operation, branch });
  }

  /** Asks the writer for a candidate and pushes it on the head that this workflow knows. */
  async #candidate(v) {
    // A commit that was announced before a crash is finished first. Asking the writer again could give another one.
    const begun = Object.values(v.ops).find((o) => o.kind === "push_commit" && o.args.expected_head === v.head);
    const files = begun ? begun.args.files : await this.tools.prepare(v);
    if (!Array.isArray(files) || !files.length) throw new Escalation("writer_has_no_candidate");
    if (files.length > v.task.budget.max_files) throw new Escalation("candidate_too_large");
    const patch_digest = patchDigest({ repo: v.repo, base_sha: v.base_sha, files });
    if (v.candidates.includes(patch_digest)) throw new Escalation("writer_repeats_itself");
    // The scope is checked before anything leaves, not only by the transition afterwards.
    if (!PRECONDITIONS.files_in_scope(v, { files })) throw new Escalation("candidate_outside_scope");
    const head = digest({ parent: v.head, patch_digest }).slice(0, 40);
    const { operation } = await this.#do(v, "push_commit", { branch: v.branch, expected_head: v.head, sha: head, patch_digest, files });
    return { operation, head, patch_digest, files };
  }
  async _branch_proposed(v) { return this.#go(v.id, "prepare_commit", await this.#candidate(v)); }
  _commit_prepared(v) { return this.#go(v.id, "start_tests", { head: this.transport.branchHead(v.branch) }); }
  _revised_candidate(v) { return this._commit_prepared(v); }
  #verifier(receipt) { return this.registry.find((r) => receipt?.verifier?.id !== undefined && same(r.id, receipt.verifier.id)) ?? null; }
  async _tests_running(v) {
    this.crash("during_verification", "verify");
    const receipt = await this.tools.verify(v);
    // One person can have two accounts, so an account that nobody registered is not accepted. The author's own ID fails with the receipt.
    const by = receipt?.verifier?.id, known = this.#verifier(receipt);
    if (known && same(known.person, v.author_person)) throw new Escalation("verifier_is_the_author");
    if (by !== undefined && !known && !same(by, v.author.id)) throw new Escalation("verifier_not_registered");
    // A run that could not finish says nothing about the candidate.
    if (receipt?.result === "incomplete") throw new Escalation("verification_incomplete");
    const event = receipt?.result === "passed" ? "pass_tests" : "fail_tests";
    try { return this.#go(v.id, event, { receipt: receipt ?? null }); } catch (e) { if (/^(receipt_|evidence_missing)/.test(e.code ?? "")) throw new Escalation("verification_not_valid"); throw e; }
  }
  async #revise(v, answers) {
    if (v.round >= LIMITS.rounds) throw new Escalation("rounds_exhausted");
    const c = await this.#candidate(v);
    if (v.pull) await this.#do(v, "create_comment", { pull: v.pull, body: `Revision ${v.round + 1} at ${c.head}. Earlier reviews no longer count. Answers: ${answers.map((a) => a.slice(0, 12)).join(", ") || "none"}` });
    return this.#go(v.id, "revise", { ...c, answers });
  }
  _tests_failed(v) { return this.#revise(v, [digest(v.receipt)]); }
  _changes_requested(v) { return this.#revise(v, v.verdict.objections.map((o) => o.digest)); }

  async _tests_passed(v) {
    const { operation, number } = await this.#do(v, "create_draft_pull", { branch: v.branch, base: v.base_branch, title: v.task.title.replace(/[@#<>`]/g, " ").slice(0, 120), body: `Simulated draft for issue ${v.issue}. A person must review and merge it.` });
    return this.#go(v.id, "open_draft", { operation, pull: number });
  }
  #reviewers(v, without = []) {
    // Who ran the tests does not review as well.
    const tested = this.#verifier(v.receipt), excluded = [...without, ...(tested ? [tested.person] : [])];
    const r = selectReviewers({ registry: this.registry, author: { id: v.author.id, person: v.author_person }, paths: v.files.map((f) => f.path), excluded, keep: v.reviewers.map((x) => x.id), isRevoked: (id) => this.authority.isRevoked(id) });
    if (r.missing.length) throw new Escalation("reviewer_missing");
    return r.reviewers;
  }
  async _draft_pr_prepared(v) {
    const reviewers = this.#reviewers(v);
    const { operation } = await this.#do(v, "request_reviewers", { pull: v.pull, reviewers: reviewers.map((r) => r.id).sort(compare) });
    return this.#go(v.id, "request_review", { operation, reviewers });
  }
  async _review_requested(v) {
    const verdict = this.#judge(v);
    if (verdict.status === "approved") return this.#go(v.id, "accept_review", { verdict });
    if (verdict.status === "rejected") throw new Escalation("review_rejected");
    if (verdict.status === "changes_requested") return this.#go(v.id, "request_changes", { verdict });
    // Replace a reviewer who abstained, lost the right to review or never answered.
    const late = this.clock.now() - v.entered_at >= WAIT.review;
    const gone = verdict.waiting.filter((w) => w.abstained || this.authority.isRevoked(w.by) || late).map((w) => v.reviewers.find((r) => r.id === w.by).person);
    if (!gone.length) return this.#waiting(v, WAIT.review, "threads_not_resolved");
    return this.#replace(v, gone);
  }
  async #replace(v, gone) {
    // Everybody who was ever asked and is not in the current pair has already been replaced once.
    const asked = new Set(Object.values(v.ops).filter((o) => o.kind === "request_reviewers").flatMap((o) => o.args.reviewers));
    const past = this.registry.filter((r) => asked.has(r.id) && !v.reviewers.some((x) => x.id === r.id)).map((r) => r.person);
    const reviewers = this.#reviewers(v, [...gone, ...past]);
    const { operation } = await this.#do(v, "request_reviewers", { pull: v.pull, reviewers: reviewers.map((r) => r.id).sort(compare) });
    return this.#go(v.id, "replace_reviewers", { operation, reviewers });
  }

  /** Before every promotion: is the review still good? */
  #stillApproved(v) { const verdict = this.#judge(v); return verdict.status === "approved" ? { verdict } : { back: () => { if (v.reopened >= LIMITS.reopenings) throw new Escalation("review_keeps_lapsing"); return this.#go(v.id, "reopen_review", { verdict }); } }; }
  _ci_pending(v) {
    const s = this.#stillApproved(v); if (s.back) return s.back();
    const g = this.#gate(v);
    if (g.accepted) return this.#go(v.id, "accept_ci", { ci: g });
    const waited = this.clock.now() - v.entered_at >= WAIT.ci;
    if (g.pending && !waited) return { status: "waiting", state: v.state };
    const logs = g.checks.map((c) => ({ check: c.name, workflow: c.workflow, text: c.attempt ? this.transport.log(v.head, c.workflow, c.name, c.attempt) : null }));
    return this.#go(v.id, "fail_ci", { ci: g, analysis: analyze({ ci: this.transport.checks(v.head, this.required), gate: g, logs, tree: this.tree, waited }) });
  }
  async _ci_failed(v) {
    if (v.analysis.next === "new_candidate") return this.#revise(v, [digest(v.analysis)]);
    if (v.analysis.next !== "rerun_once") throw new Escalation(`ci_${v.analysis.kind}`);
    if (v.reruns >= LIMITS.reruns) throw new Escalation("ci_failed_again");
    const { operation } = await this.#do(v, "rerun_checks", { sha: v.head, after_attempt: v.reruns + 1 });
    return this.#go(v.id, "rerun_ci", { operation });
  }

  async _ci_accepted(v) {
    const s = this.#stillApproved(v); if (s.back) return s.back();
    this.#guardGround(v);
    const ci = this.#gate(v);
    if (!ci.accepted) throw new Escalation("ci_changed_after_acceptance");
    const release = buildRelease({
      view: v, receipt: v.receipt, ci, verdict: s.verdict, candidate: v.releases + 1, supersedes: v.release?.release_digest ?? null,
      ...Object.fromEntries(["dependency_notes", "migration_plan", "compatibility"].filter((k) => this.notes[k] !== undefined).map((k) => [k, this.notes[k]])),
      limitations: ["Simulated GitHub, CI, reviewers and approvals. No real service was used.", this.authority.kind === "mock" ? "The authorization contract of #47 is not connected." : "The authorization of #47 is connected with test identities only.", ...(this.notes.limitations ?? [])],
      rollback: ["Delete the draft release.", "Close the draft pull request.", `Delete the branch at ${v.head}.`, "Comments and reviewer requests stay visible.", ...(this.notes.rollback ?? [])],
    });
    if (!release.ready) throw new Escalation(`release_${release.blockers[0]}`);
    const args = { tag: `${v.id.slice(3)}-rc.${release.version.candidate}`, sha: v.head, body: `Release candidate ${release.release_digest}. Draft in a simulation.` };
    // One draft at a time: an earlier candidate that a new review replaced is removed first.
    // They are found on the service, because a restored ledger may not know them.
    const mark = marker(v.id, operationKey(v.id, "create_draft_release", args)); const drafts = this.transport.releases();
    for (const release of this.#left(v).releases) if (!drafts.find((r) => r.id === release).body.includes(mark)) await this.#do(v, "delete_draft_release", { release });
    const { operation } = await this.#do(v, "create_draft_release", args);
    return this.#go(v.id, "prepare_release", { operation, release, verdict: s.verdict, ci });
  }
  _release_prepared(v) {
    const s = this.#stillApproved(v); if (s.back) return s.back();
    return this.#go(v.id, "await_decision", { release_digest: v.release_digest });
  }
  _decision_pending(v) {
    if (this.clock.now() - v.asked_at >= WAIT.decision) throw new Escalation("no_human_decision");
    const s = this.#stillApproved(v); if (s.back) return s.back();
    this.#guardGround(v);
    if (!this.#gate(v).accepted) throw new Escalation("ci_changed_after_acceptance");
    return { status: "waiting", state: v.state };
  }

  /** A person decides about the release. "deny" stops the workflow. Undoing it is a separate decision. */
  decide(wf, envelope) {
    const v = this.ledger.view(wf);
    if (v.state !== "decision_pending") fail("refused", "transition_not_allowed");
    const now = this.clock.now(); const fence = this.#fence(wf); const signed = { envelope, action: "release" };
    if (envelope?.decision?.outcome !== "allow") return { status: "stopped", state: this.ledger.transition(wf, fence, "escalate", { reason: "person_declined_release" }, now, { signed }) };
    // Something changed since the last step. The approval is not used, and a person looks again.
    try { this.#guardRemote(v); this.#guardGround(v); } catch (e) { if (e instanceof Escalation) return this.#go(wf, "escalate", { reason: e.reason }); throw e; }
    return { status: "stopped", state: this.ledger.transition(wf, fence, "complete", { verdict: this.#judge(v), ci: this.#gate(v), release_digest: v.release_digest }, now, { signed, ...this.#said(v.pull) }) };
  }
  /** Before a person decides about a stopped workflow: find out what really happened to every unclear operation. */
  async inspect(wf) {
    if (this.ledger.view(wf).state !== "escalated") fail("refused", "transition_not_allowed");
    await this.exec.finalLook(wf);
    return this.ledger.view(wf);
  }
  /** A person moves a stopped workflow: "resume", "rollback", or "close" if nothing was left behind. A rollback that was interrupted needs no second approval. */
  async resolve(wf, action, envelope = null) {
    const v = this.ledger.view(wf);
    if (v.state !== "escalated") fail("refused", "transition_not_allowed");
    if (action === "rollback") { if (!v.rolling_back) this.ledger.startRollback(wf, this.#fence(wf), envelope, this.clock.now()); return this.#rollBack(wf); }
    if (action === "close") return { status: "stopped", state: this.ledger.transition(wf, this.#fence(wf), "close", { remote_left: this.#left(v).n }, this.clock.now(), { signed: { envelope, action } }) };
    if (action !== "resume") fail("usage", "unknown_action");
    return { status: "advanced", state: this.ledger.transition(wf, this.#fence(wf), "resume", {}, this.clock.now(), { signed: { envelope, action } }) };
  }
  /** Undoes in reverse order whatever this workflow left behind, also effects that a restored ledger no longer knows. */
  async #rollBack(wf) {
    const t = this.transport;
    try {
      await this.exec.finalLook(wf);
      const v = this.ledger.view(wf);
      const left = () => this.#left(this.ledger.view(wf));
      const known = new Set([v.head, v.base_sha, ...Object.values(v.ops).filter((o) => o.kind === "push_commit").map((o) => o.args.sha)]);
      // Twice, because a request that timed out can still arrive after the first pass.
      for (let pass = 0; pass < 2 && (pass === 0 || left().n); pass++) {
        for (const release of left().releases) await this.#do(v, "delete_draft_release", { release });
        for (const pull of left().pulls) await this.#do(v, "close_pull", { pull });
        for (const branch of left().branches) {
          const expected_head = t.branchHead(branch);
          // A commit that this workflow did not make belongs to somebody else. A person has to look at it.
          if (!known.has(expected_head) && t.commit(expected_head)?.workflow !== wf) return { status: "stopped", state: "escalated", incomplete: "branch_has_foreign_commits" };
          await this.#do(v, "delete_branch", { branch, expected_head });
        }
        // Something that this workflow made and somebody else already removed: record that it is gone.
        for (const l of this.ledger.view(wf).live) {
          const id = l.target.slice(l.target.indexOf(":") + 1);
          if (l.kind === "create_draft_release") await this.#do(v, "delete_draft_release", { release: Number(id) });
          if (l.kind === "create_draft_pull") await this.#do(v, "close_pull", { pull: Number(id) });
          if (l.kind === "create_branch") await this.#do(v, "delete_branch", { branch: id, expected_head: v.head });
        }
        await this.exec.finalLook(wf);
      }
      const after = this.ledger.view(wf); const remote_left = left().n;
      if (remote_left || after.live.length) return { status: "stopped", state: "escalated", incomplete: "effects_left" };
      return this.#go(wf, "roll_back", { remote_left, residue: after.residue.map((r) => r.kind) });
    } catch (e) {
      if (e instanceof Escalation) return { status: "stopped", state: "escalated", incomplete: e.reason };
      throw e;
    }
  }
}
