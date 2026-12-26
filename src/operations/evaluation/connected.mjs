// The same synthetic world, with the authority of #47 in place of the mock. The keys are made for one run and kept in memory.
import { generateKeyPairSync } from "node:crypto";
import { mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";
import { createAuthority } from "../../../policy/capabilities/authority.mjs";
import { Broker } from "../../../policy/capabilities/broker.mjs";
import { statementFor } from "../../authority/decision.mjs";
import { sealStatement } from "../../authority/envelope.mjs";
import { Ledger } from "../../authority/ledger.mjs";
import { AuthorityPort, approvalRequest, carry } from "../port.mjs";
import { OPERATIONS } from "../operations.mjs";
import { World } from "./world.mjs";

const PURPOSE = "delivery", DAY = 86_400_000;
const roles = ["independent-code-reviewer", "security-reviewer"];

export class ConnectedWorld extends World {
  static authority = "test-authority";
  // World sets this up in its constructor, before private fields would exist.
  /** The owner sets up a new authority. Its revocations are permanent, so rights that were lost come back only this way. */
  regrant() {
    const grants = this.authority?.grants ?? []; this.close();
    this._root = mkdtempSync(path.join(tmpdir(), "dsi-operations-authority-")); this._keys = new Map();
    const people = [...this.people.map((p) => ({ ...p })), { id: "owner.ola", person: "ola", kind: "human", role: "human-owner" }, { id: this.author.id, person: "wes", kind: this.author.kind, role: this.author.role }, { id: this.engineActor.id, person: "ops", kind: this.engineActor.kind, role: this.engineActor.role }];
    const issuers = {};
    for (const { id } of [...people, { id: "stranger.sam" }]) {
      const { privateKey, publicKey } = generateKeyPairSync("ed25519"); this._keys.set(id, privateKey);
      if (id !== "stranger.sam") issuers[`issuer.${id}`] = { principals: [id], audiences: ["scheduler"], keys: [{ keyid: `key.${id}`, public_key: publicKey.export({ format: "jwk" }).x, not_before: "2026-01-01T00:00:00Z", not_after: "2027-01-01T00:00:00Z", status: "active" }] };
    }
    const limits = (reviewer_roles) => ({ reviewer_roles, purposes: [PURPOSE], max_age_ms: DAY, max_run_ms: 60_000 });
    const policy = { schema: "dsi.trust-policy.v1", epoch: 1, environment: "test", principals: Object.fromEntries(people.map((p) => [p.id, { identity: p.person, kind: p.kind, roles: [p.role], status: "active" }])), issuers, operations: { task_review: limits(roles), task_resolve: limits(["human-owner"]) } };
    this._store = createAuthority({ dir: path.join(this._root, "authority"), anchorDir: path.join(this._root, "anchor"), now: this.clock.now });
    this._trusted = Ledger.install({ authority: this._store, policy });
    this.host = { actor: this.engineActor.id, purpose: PURPOSE, issue: 51, repo: this.task.target.repo, revision: this.base };
    this.authority = this.connect(); this.authority.grants = grants;
  }
  connect() { return new AuthorityPort({ ledger: this._trusted, host: this.host, effects: { [this.engineActor.id]: Object.keys(OPERATIONS).filter((k) => !(this.script.denied ?? []).includes(k)) } }); }
  close() { this._store?.close(); this._store = null; if (this._root) rmSync(this._root, { recursive: true, force: true }); }
  /** For what an operator does directly at the authority. */
  get trusted() { return this._trusted; }
  get broker() { return new Broker({ authority: this._store, principals: this._trusted.trust.brokerPrincipals(), tools: {}, approvals: this._trusted.brokerApprovals() }); }
  revoke(id) { this.broker.revoke({ kind: "actor", id, reason: "exercise", by: "owner.ola" }); }

  sign(by, { kind, subject_kind, subject, outcome = "allow", reason = "looks_right", life = DAY / 2, key = by, back = 0, epoch = this.generation, whole = false, question = 0 }) {
    const p = this.people.find((x) => x.id === by) ?? { role: "human-owner", kind: "human" }, at = this.clock.now() - back; this.n += 1;
    this.signed.push({ by, kind, subject, outcome, from: at, to: at + life, genuine: key === by });
    const about = whole ? null : { task_id: this.task.id, issue: 7, repo: this.task.target.repo, revision: this.base, question };
    const request = approvalRequest({ kind, subject_kind, subject, epoch, about, authors: kind === "review" || subject_kind === "release" ? [this.author.id] : [] }, this.host);
    const decision = { schema: "dsi.decision.v1", id: `decision.${this.wf.slice(3)}.${this.n}`, kind, outcome, reason, decided_by: { id: by, role: p.role, kind: p.kind }, evidence_ids: [], decided_at: new Date(at).toISOString(), expires_at: new Date(at + life).toISOString() };
    const statement = statementFor(request, { issuer: `issuer.${key}`, trust: this._trusted.trust, authority_epoch: this._store.meta().epoch, decision });
    return carry(sealStatement(statement, { keyid: `key.${by}`, privateKey: this._keys.get(key) }), epoch);
  }

}
