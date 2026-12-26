// The authorization boundary of the lifecycle, and an isolated stand-in for it.
//
// MOCK. The real verifier belongs to #47, and port.mjs connects it. This stand-in checks real Ed25519 signatures in the
// envelope format of #40, with throwaway keys that exist only in memory. A pass here qualifies nothing.
import { createPublicKey, sign, verify } from "node:crypto";
import { problems, utcMillis } from "../contracts/index.mjs";
import { canonical, digest } from "../lib/canonical.mjs";
import { same } from "./reviews.mjs";

const payload = (decision, epoch) => Buffer.from(`dsi.signed-decision.v1\n${canonical({ decision, epoch })}`);
/** For simulated people and tests only. */
export const signDecision = (decision, epoch, privateKey) => ({ schema: "dsi.signed-decision.v1", decision, epoch, signature: sign(null, payload(decision, epoch), privateKey).toString("base64") });
export const MAX_APPROVAL_MS = 24 * 3600_000;

export class MockAuthority {
  kind = "mock"; integration = "pending #47"; grants = [];
  #principals; #revoked = new Set(); #policy;
  /** principals: [{ id, person, kind, role, public_key, approves }]. policy: { [actor id]: [operation] }. Nothing else is allowed. */
  constructor({ principals, policy }) { this.#principals = new Map(principals.map((p) => [p.id, p])); this.#policy = policy; this.policy_digest = digest(policy); }
  revoke(id) { this.#revoked.add(id); }
  isRevoked(id) { return this.#revoked.has(id); }

  /** One grant for one attempt of one operation. */
  authorize({ actor, operation, workflow, key, attempt }, now) {
    const code = this.#revoked.has(actor) ? "actor_revoked" : !this.#policy[actor]?.includes(operation) ? "operation_not_allowed" : null;
    const grant = { id: digest({ actor, operation, workflow, key, attempt, n: this.grants.length }), actor, operation, workflow, key, attempt, at: now, decision: code ? "deny" : "allow", code };
    this.grants.push(grant);
    return { ...grant };
  }

  /** Null when the envelope is a valid decision for exactly this, otherwise a reason. */
  verify(e, { kind, subject_kind, subject, action = null, exclude, epoch, now }) {
    if (!e || typeof e !== "object" || e.schema !== "dsi.signed-decision.v1" || !Number.isSafeInteger(e.epoch) || typeof e.signature !== "string" || problems("decision", e.decision).length) return "malformed";
    const d = e.decision; const who = this.#principals.get(d.decided_by.id);
    if (!who || who.kind !== d.decided_by.kind || who.role !== d.decided_by.role) return "not_registered";
    if (this.#revoked.has(who.id)) return "revoked";
    if (exclude && (who.id.toLowerCase() === exclude.id.toLowerCase() || same(who.person, exclude.person))) return "not_independent";
    if (d.kind !== kind) return "wrong_kind";
    if (kind === "human-approval" && (who.kind !== "human" || who.role !== "human-owner" || !who.approves?.includes(action))) return "not_allowed_to_approve";
    try { const k = createPublicKey(who.public_key); if (k.asymmetricKeyType !== "ed25519" || !verify(null, payload(d, e.epoch), k, Buffer.from(e.signature, "base64"))) return "bad_signature"; } catch { return "bad_signature"; }
    if (d.subject.kind !== subject_kind || d.subject.digest !== subject) return "for_something_else";
    if (e.epoch !== epoch) return "from_an_earlier_epoch";
    const [from, to] = [utcMillis(d.decided_at), utcMillis(d.expires_at)];
    if (to <= from || to - from > MAX_APPROVAL_MS) return "bad_lifetime";
    return now < from ? "not_yet_valid" : now >= to ? "expired" : null;
  }
}
