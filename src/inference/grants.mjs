// The gateway's side of the capability broker (#3).
//
// A broker answers authorize(permission) in one of two ways:
// - a Decision v1 alone, for a fixed policy such as the one behind `dsi ask`; or
// - { record, grant }, where record is the Decision v1. Then redeem(), check() and settle() are required:
//   redeem just before the work, check while it runs, settle once afterwards, also after a failure.
import { decisionAllows } from "../contracts/index.mjs";
import { failure } from "./errors.mjs";
import { aborted, deadlineIn } from "./ports.mjs";

/** Names from the capability policy of #3. A decision covers the exact request, so no adapter can translate them. */
export const OPERATION = Object.freeze({ operation: "model_infer", tool: "model-gateway", host: "local-model" });
const UNUSED = Object.freeze({ calls: 0, bytes: 0, tokens: 0, wall_ms: 0 });
/** A broker is a local policy check. One that takes longer is treated as broken, so it cannot hold a slot. */
const BROKER_MS = 5000;
async function answer(fn, limit_ms) {
  const { signal, clear } = deadlineIn(limit_ms);
  try { return await Promise.race([Promise.resolve().then(fn), aborted(signal).then(() => { throw new Error("broker timeout"); })]); } finally { clear(); }
}
const reason = (code) => (/^[a-z][a-z0-9_]{0,79}$/.test(code ?? "") ? code : "broker_denied");

/** Joins a session of the capability broker to the port above. The host opens the session and keeps its token. */
export const sessionBroker = (broker, session) => {
  const request = (permission) => ({ permission, session, lease: null, approval: null });
  return Object.freeze({
    authorize: (p) => broker.authorize(request(p)), redeem: (id, p) => broker.redeem(id, request(p)),
    check: (id) => broker.check(id), settle: (id, actual) => broker.settle(id, actual),
  });
};

/**
 * Asks for one permission. Returns { error } or { grant }, where grant has start(), watch() and settle().
 * A plain decision gives a grant whose steps do nothing.
 */
export async function requestGrant(broker, permission, { clock, poll_ms = 250, limit_ms = BROKER_MS }) {
  const deny = (why) => ({ error: failure("policy_denied", why) });
  let r;
  try { r = await answer(() => broker.authorize(permission), limit_ms); } catch { return deny("broker_error"); }
  const enveloped = r !== null && typeof r === "object" && Object.hasOwn(r, "record");
  if (enveloped && r.decision !== "allow") return deny(reason(r.code));
  const v = decisionAllows(enveloped ? r.record : r, { kind: "permission", subjectKind: "permission", subject: permission, at: new Date(clock()).toISOString() });
  const id = enveloped ? r.grant?.grant_id : null;
  let settled = false;
  /** False when the broker did not record the use. The full reservation then stays charged, so nothing is given back. */
  const settle = async (actual = UNUSED) => {
    if (id === null || settled) return true;
    settled = true;
    try { return (await answer(() => broker.settle(id, actual), limit_ms)).decision === "allow"; } catch { return false; }
  };
  if (enveloped && typeof id !== "string") return deny("grant_missing");
  if (!v.ok) { await settle(); return deny(v.reason); }
  return {
    grant: {
      settle,
      async start() {
        if (id === null) return null;
        try { const x = await answer(() => broker.redeem(id, permission), limit_ms); return x?.decision === "allow" ? null : failure("policy_denied", reason(x?.code)); } catch { return failure("policy_denied", "broker_error"); }
      },
      /** Calls onLost once when the broker withdraws the grant or stops answering. Returns a function that ends the watch. */
      watch(onLost) {
        if (id === null) return () => {};
        let over = false, busy = false;
        const timer = setInterval(async () => {
          if (busy || over) return;
          busy = true;
          let c; try { c = await answer(() => broker.check(id), limit_ms); } catch { c = null; }
          busy = false;
          if (over || c?.ok === true) return;
          over = true; clearInterval(timer);
          onLost(failure("policy_denied", reason(c?.code ?? "broker_error")));
        }, poll_ms);
        return () => { over = true; clearInterval(timer); };
      },
    },
  };
}
