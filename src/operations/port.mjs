// Connects the lifecycle to the authority of #47. The authority keeps its own files, keys, revocations and halt.
//
// Reviews are checked and stay reusable, because one review counts at every gate. A person's approval is consumed by the
// authority when the lifecycle records the step it allows. If that step fails, the authority records "not_done", and a new
// approval can be signed. Effects on the simulated service still come from a local table, because #47 has no operation for them.
//
// NOT QUALIFIED. The trust policy accepts test identities only, and nobody independent has reviewed this connection.
import { canonical, digest } from "../lib/canonical.mjs";
import { fail } from "../lib/errors.mjs";
import { checkDecision } from "../authority/decision.mjs";
import { isEnvelope } from "../authority/envelope.mjs";
import { Ledger } from "../authority/ledger.mjs";

export const CARRIER = "dsi.operations-approval.v1";
const SUBJECT = Object.freeze({ patch: "patch", release: "evidence", task: "task", evidence: "evidence" });
const TIME = Object.freeze({ decision_expired: "expired", decision_not_yet_valid: "not_yet_valid" });
const statementOf = (e) => { try { return JSON.parse(Buffer.from(e.payload, "base64").toString("utf8")); } catch { return null; } };
const quiet = (f) => { try { return f(); } catch { return null; } };

/**
 * What must be signed. #47 has no operation for a release, a rollback, a restart or a closed workflow, so `task_resolve` stands
 * for all of them. input_digest names which one, so an approval for a task of the scheduler (#16) never fits here.
 * A review with the subject `evidence` is a reviewer's answer to a question. It never counts as a review of the patch.
 * about: { task_id, issue, repo, revision, question }, or null for a decision about the whole ledger. `question` counts how often the
 * workflow was stopped, so a second question about the same release after a "no" is a new one.
 */
export function approvalRequest({ kind, subject_kind, subject, epoch, about = null, authors = [] }, host) {
  if (!Object.hasOwn(SUBJECT, subject_kind) || !["review", "human-approval"].includes(kind)) fail("usage", "unknown_approval");
  if (subject_kind === "evidence" && kind !== "review") fail("usage", "unknown_approval");
  const review = kind === "review", { purpose, actor, ...whole } = host, { task_id, issue, repo, revision } = about ?? { ...whole, task_id: "task.operations-ledger" };
  return {
    operation: review ? "task_review" : "task_resolve", audience: "scheduler", purpose, actor, task_id, issue, repo, revision,
    input_digest: digest({ schema: CARRIER, kind, subject_kind, subject, epoch, question: subject_kind === "release" ? about?.question ?? null : null }), patch_digest: subject_kind === "patch" ? subject : null, subject: { kind: SUBJECT[subject_kind], digest: subject }, authors: authors.length ? authors : [actor],
  };
}
/** An envelope of #47 together with the readable decision in it. verify() compares the two. */
export const carry = (envelope, epoch) => ({ schema: CARRIER, epoch, decision: statementOf(envelope).decision, envelope });

export class AuthorityPort {
  kind = "test-authority"; integration = "connected to #47, test identities only, not qualified"; grants = [];
  #ledger; #host; #effects; #open = [];
  /** ledger: a Ledger of #47. host: { actor, purpose, issue, repo, revision }. effects: { [actor id]: [operation] }. Nothing else is allowed. */
  constructor({ ledger, host, effects }) {
    if (!(ledger instanceof Ledger) || ledger.trust.policy.environment !== "test") fail("refused", "test_authority_required");
    this.#ledger = ledger; this.#host = Object.freeze({ ...host }); this.#effects = structuredClone(effects); this.policy_digest = ledger.trust.digest;
  }
  isRevoked(id) { const { trust, authority } = this.#ledger; return trust.aliasesOf(id).some((x) => authority.isRevoked("actor", x)); }
  /** A stop is announced first and becomes durable later. It counts from the announcement on. */
  halted() { const { authority } = this.#ledger; return authority.stopping() || authority.meta().halted === 1; }

  /** One grant for one attempt of one simulated operation. */
  authorize({ actor, operation, workflow, key, attempt }, now) {
    const code = this.halted() ? "authority_halted" : this.isRevoked(actor) ? "actor_revoked" : !(Object.hasOwn(this.#effects, actor) && this.#effects[actor].includes(operation)) ? "operation_not_allowed" : null;
    const grant = { id: digest({ actor, operation, workflow, key, attempt, n: this.grants.length }), actor, operation, workflow, key, attempt, at: now, decision: code ? "deny" : "allow", code };
    this.grants.push(grant);
    return { ...grant };
  }

  /**
   * Null when the approval holds for exactly this, otherwise a reason. A person's approval is consumed here, and settle() must follow.
   * historic: was it valid at `now`? For an objection from before a halt or a restore, which must not disappear.
   */
  verify(e, { kind, subject_kind, subject, epoch, now, about = null, exclude = null, historic = false }) {
    if (e?.schema !== CARRIER || !Number.isSafeInteger(e.epoch) || !isEnvelope(e.envelope)) return "malformed";
    const signed = statementOf(e.envelope), { trust, authority } = this.#ledger, meta = authority.meta(), current = authority.get("SELECT epoch, digest FROM anchor.trust");
    if (current?.digest !== trust.digest || current.epoch !== trust.epoch) return "trust_policy_changed";
    if (canonical(signed?.decision ?? null) !== quiet(() => canonical(e.decision))) return "malformed";
    const request = approvalRequest({ kind, subject_kind, subject, epoch: e.epoch, about, authors: exclude ? [exclude.id] : [] }, this.#host);
    const authorityEpoch = Number.isSafeInteger(signed.authority_epoch) ? Math.min(signed.authority_epoch, meta.epoch) : meta.epoch;
    const { code } = checkDecision(e.envelope, request, { trust, authorityEpoch, now, revoked: (k, id) => authority.isRevoked(k, id) });
    if (code && !Object.hasOwn(TIME, code)) return code;
    if (!historic && (e.epoch !== epoch || authorityEpoch !== meta.epoch)) return "from_an_earlier_epoch";
    if (code) return TIME[code];
    if (historic) return null;
    if (kind === "review") return this.halted() ? "authority_halted" : null;
    const used = this.#ledger.begin(e.envelope, request);
    if (used.status !== "started") return used.status === "refused" ? used.code : `authority_${used.status}`;
    this.#open.push(used.ticket);
    const why = this.#ledger.check(used.ticket);
    return why;
  }
  /** The lifecycle has recorded the step, or has not. A record that cannot be written stays open for recover(). */
  settle(recorded) { for (const t of this.#open.splice(0)) quiet(() => this.#ledger.finish(t, recorded ? "done" : "not_done", recorded ? {} : { code: "step_not_recorded" })); }

  /** After a crash between the two records: asks the lifecycle's ledger what happened. It repeats nothing. */
  async recover(operations) {
    const rows = this.#ledger.authority.all("SELECT DISTINCT op_key, decision_id FROM anchor.operations WHERE state IN ('started', 'unknown') AND operation = 'task_resolve' AND actor = ? ORDER BY op_key", this.#host.actor);
    const out = [];
    for (const r of rows) out.push({ op_key: r.op_key, ...await this.#ledger.reconcile(r.op_key, () => (operations.recorded(`approval:${r.decision_id}`) ? "done" : "not_done"), { by: this.#host.actor }) });
    return out;
  }
}
