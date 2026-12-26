// Carries out one operation at most once: announce it in the ledger, send it, record the outcome.
// When the outcome is unclear it looks before it does anything else. See OPERATIONS for what may be sent again.
import { fail } from "../lib/errors.mjs";
import { MockAuthority } from "./authority.mjs";
import { AuthorityPort } from "./port.mjs";
import { GitHubSimulator, TransportError } from "./simulator.mjs";
import { marker, operationKey, OPERATIONS, SETTLED_MS } from "./operations.mjs";
import { LIMITS } from "./states.mjs";

const LOOKS = [2_000, 8_000, 30_000];
/** The workflow cannot go on by itself. */
export class Escalation extends Error { constructor(reason) { super(reason); this.name = "Escalation"; this.reason = reason; } }

/** Looks for the effect of an operation. A marker can be copied, so the object must also come from this actor. Returns its result, or null when it is not there. "taken" means that something else is. */
export function lookup(t, workflow, key, kind, a, actor) {
  const mark = marker(workflow, key); const ours = (x) => x.by === actor && x.body.includes(mark);
  const list = {
    create_branch: () => { const h = t.branchHead(a.branch); return h === null ? null : h === a.sha ? { target: `branch:${a.branch}` } : "taken"; },
    push_commit: () => { const h = t.branchHead(a.branch); return h === a.sha ? { target: `commit:${a.sha}` } : h === a.expected_head ? null : "taken"; },
    create_draft_pull: () => { const p = t.pullsByBranch(a.branch).filter((x) => x.state === "open"); return !p.length ? null : p.length === 1 && ours(p[0]) ? { target: `pull:${p[0].number}`, number: p[0].number } : "taken"; },
    request_reviewers: () => { const p = t.pull(a.pull); return p && a.reviewers.every((r) => p.reviewers.includes(r)) ? { target: `reviewers:${a.pull}` } : null; },
    create_comment: () => { const c = t.pull(a.pull)?.comments.find(ours); return c ? { target: `comment:${c.id}` } : null; },
    // Somebody else can start a rerun as well. One newer attempt is all that the workflow needs, so either serves.
    rerun_checks: () => { const n = t.attempts(a.sha); return n > a.after_attempt ? { target: `rerun:${a.sha}:${n}`, attempt: n } : null; },
    create_draft_release: () => { const r = t.releases().find(ours); return r ? { target: `release:${r.id}`, id: r.id } : null; },
    delete_draft_release: () => (t.releases().some((r) => r.id === a.release) ? null : { target: `release:${a.release}` }),
    close_pull: () => (t.pull(a.pull)?.state === "open" ? null : { target: `pull:${a.pull}` }),
    delete_branch: () => { const h = t.branchHead(a.branch); return h === null ? { target: `branch:${a.branch}` } : h === a.expected_head ? null : "taken"; },
  };
  return list[kind]();
}

export class Executor {
  /** crash(point, kind) may throw to imitate a process that dies. It is null outside tests. */
  constructor({ ledger, transport, authority, clock, actor, crash = null }) {
    if (Object.getPrototypeOf(transport ?? {}) !== GitHubSimulator.prototype || Object.hasOwn(transport, "send") || transport.kind !== "simulation") fail("refused", "live_transport_disabled");
    if (![MockAuthority.prototype, AuthorityPort.prototype].includes(Object.getPrototypeOf(authority ?? {})) || Object.getOwnPropertyNames(Object.getPrototypeOf(authority)).some((n) => Object.hasOwn(authority, n))) fail("refused", "authority_integration_pending");
    Object.assign(this, { ledger, transport, authority, clock, actor, crash: crash ?? (() => {}) });
    this.look = (wf, key, kind, args) => lookup(transport, wf, key, kind, args, actor.id);
  }

  /** `text` fields of args get the marker added by the caller through withMarker(). Returns the confirmed result. */
  async perform(wf, fence, kind, args) {
    const { ledger, transport: t, clock } = this;
    const key = operationKey(wf, kind, args); const spec = OPERATIONS[kind];
    const sent = this.#sentArgs(wf, key, kind, args);
    for (let sends = 0; ; sends++) {
      if (sends > LIMITS.attempts) throw new Escalation("attempts_exhausted");
      if (!ledger.holds(wf, fence, clock.now())) fail("drift", "lease_lost");
      const { ops: { [key]: o }, history_lost } = ledger.view(wf);
      if (o?.state === "confirmed") return { ...o.result, operation: key };
      if (o?.state === "unknown") throw new Escalation("operation_outcome_unknown");
      if (o?.state === "pending") { const r = await this.#clear(wf, fence, key, kind, args); if (r) return r; continue; }
      const there = this.look(wf, key, kind, args);
      // Nobody can tell who made a branch. It is this workflow's own only if an earlier
      // request was unclear or the record of it was lost.
      if (kind === "create_branch" && there && !o?.ambiguous && !history_lost) throw new Escalation(`${kind}_conflict`);
      if (there === "taken") throw new Escalation(`${kind}_conflict`);
      const attempt = (o?.attempts ?? 0) + 1;
      // An effect without a ledger entry: a restored history, or something that has already been undone.
      const grant = this.authority.authorize({ actor: this.actor.id, operation: kind, workflow: wf, key, attempt }, clock.now());
      if (grant.code === "authority_halted") fail("refused", "emergency_stop");
      if (grant.decision !== "allow") throw new Escalation(grant.code);
      this.crash("before_intent", kind);
      try { ledger.intend(wf, fence, { key, kind, args, grant: grant.id }, clock.now()); } catch (e) { if (["attempts_exhausted", "operation_budget_exhausted"].includes(e.code)) throw new Escalation(e.code); throw e; }
      if (there) { ledger.settle(wf, key, { state: "confirmed", result: there, via: "already_there" }, clock.now()); return { ...there, operation: key }; }
      this.crash("after_intent", kind);
      let result;
      try {
        // As close to the effect as it can be: a stop, or another worker that took over while this one slept.
        const why = ledger.refusal(wf, fence, key, attempt, clock.now()) ?? (this.authority.halted?.() ? "emergency_stop" : null);
        if (why === "emergency_stop") { ledger.settle(wf, key, { state: "rejected", code: why, via: "not_sent", attempt }, clock.now()); fail("refused", why); }
        if (why) fail("drift", why);
        result = await t.send({ kind, args: sent, by: this.actor.id, key, workflow: wf });
      } catch (e) {
        if (!(e instanceof TransportError)) throw e;
        if (!e.definite) { const r = await this.#clear(wf, fence, key, kind, args, e.code); if (r) return r; continue; }
        ledger.settle(wf, key, { state: "rejected", code: e.code, via: "reply", attempt }, clock.now());
        if (!e.retry) {
          // "Already exists" after an earlier timeout can be our own late request.
          const mine = spec.repeat === "refused" && (kind !== "create_branch" || o?.ambiguous) ? this.look(wf, key, kind, args) : null;
          if (mine && mine !== "taken") continue;
          throw new Escalation(`${kind}_${e.code}`);
        }
        await clock.sleep(1_000 * 4 ** attempt);
        continue;
      }
      this.crash("after_effect", kind);
      ledger.settle(wf, key, { state: "confirmed", result, via: "reply", attempt }, clock.now());
      this.crash("after_outcome", kind);
      return { ...result, operation: key };
    }
  }

  /** The visible marker goes into the text, so it is part of what is sent but not of the key. */
  #sentArgs(wf, key, kind, args) { return typeof args.body === "string" ? { ...args, body: `${args.body}\n\n${marker(wf, key)}` } : args; }

  /** An announced operation without a clear outcome. Looks a few times. Returns the result, null to send again, or escalates. */
  async #clear(wf, fence, key, kind, args, code = "interrupted") {
    const { ledger, clock } = this;
    for (const wait of [0, ...LOOKS]) {
      if (wait) await clock.sleep(wait);
      const r = this.look(wf, key, kind, args);
      if (r === "taken") { ledger.settle(wf, key, { state: "unknown", code, via: "lookup", ambiguous: true }, clock.now()); throw new Escalation(`${kind}_conflict`); }
      if (r) { ledger.settle(wf, key, { state: "confirmed", result: r, code, via: "lookup", ambiguous: true }, clock.now()); return { ...r, operation: key }; }
    }
    // Only the worker that still holds the workflow may say that nothing is there.
    if (!ledger.holds(wf, fence, clock.now())) fail("drift", "lease_lost");
    const again = OPERATIONS[kind].repeat !== "adds";
    ledger.settle(wf, key, { state: again ? "absent" : "unknown", code, via: "lookup", ambiguous: true }, clock.now());
    if (!again) throw new Escalation("operation_outcome_unknown");
    return null;
  }

  /** For a stopped workflow: a last look at every unclear operation, once no late request can arrive any more. */
  async finalLook(wf) {
    const { ledger, clock } = this;
    const unsure = Object.values(ledger.view(wf).ops).filter((o) => o.state === "unknown" || o.state === "pending" || (o.ambiguous && !o.certain));
    if (!unsure.length) return;
    await clock.sleep(SETTLED_MS);
    for (const o of unsure) {
      const r = this.look(wf, o.key, o.kind, o.args);
      if (r && r !== "taken") ledger.settle(wf, o.key, { state: "confirmed", result: r, via: "final_look", ambiguous: true }, clock.now());
      else if (o.state === "unknown" || o.state === "pending") ledger.settle(wf, o.key, { state: "absent", code: r === "taken" ? "taken" : "not_there", via: "final_look", ambiguous: true }, clock.now());
    }
    ledger.looked(wf, clock.now());
  }
}
