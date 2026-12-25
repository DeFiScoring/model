import test from "node:test";
import assert from "node:assert/strict";
import { setTimeout as sleep } from "node:timers/promises";
import { OPERATION, sessionBroker } from "../../src/inference/grants.mjs";
import { digest } from "../../src/lib/canonical.mjs";
import { allowBroker, ask, rig, task } from "./support.mjs";

/** Follows the interface of the capability broker (#3). The real one is not part of this branch. */
function granting({ deny = {}, live = () => ({ ok: true, code: "allowed" }) } = {}) {
  const log = [], requests = new Map();
  let n = 0;
  return {
    log, requests,
    authorize(r) {
      const { permission } = r;
      log.push("authorize");
      if (deny.authorize) return { decision: "deny", code: deny.authorize, record: null };
      const grant_id = `g-${++n}`;
      requests.set(grant_id, r);
      return { decision: "allow", code: "allowed", record: allowBroker.authorize(permission), grant: { grant_id } };
    },
    redeem(id, r) { log.push(`redeem ${id}`); return deny.redeem || digest(r) !== digest(requests.get(id)) ? { decision: "deny", code: deny.redeem ?? "grant_mismatch" } : { decision: "allow", code: "allowed" }; },
    check: () => live(),
    settle(id, actual) { log.push(`settle ${id} ${actual.calls}`); this.used = actual; return { decision: "allow" }; },
  };
}
const SESSION = "5".repeat(64);
const withBroker = (b, o = {}) => rig({ ...o, gateway: { broker: sessionBroker(b, SESSION), grant_poll_ms: 5, ...o.gateway } });

test("a grant is redeemed just before the work and settled once with the real use", async () => {
  const b = granting(), { gateway } = withBroker(b, { respond: () => ({ text: "hi" }) });
  const r = await gateway.submit(task({ purpose: "answer" }), ask());
  assert.equal(r.ok, true, JSON.stringify(r.error));
  assert.deepEqual(b.log, ["authorize", "settle g-1 0", "authorize", "redeem g-2", "settle g-2 1"]);
  assert.equal(b.used.tokens, r.tokens_in + r.tokens_out);
  const { permission: p, ...rest } = b.requests.get("g-2");
  assert.deepEqual(rest, { session: SESSION, lease: null, approval: null });
  assert.deepEqual([p.operation, p.tool.name, p.host, p.purpose], [OPERATION.operation, OPERATION.tool, OPERATION.host, "answer"]);
  assert.deepEqual(p.tool, gateway.tool, "the pinned digest is the one that is sent");
  assert.notEqual(p.inputs[0].digest, b.requests.get("g-1").permission.inputs[0].digest, "the second request names the model");
});

test("a denial at either step dispatches nothing, and an unused grant goes back", async () => {
  const early = granting({ deny: { authorize: "halted" } }), a = withBroker(early);
  assert.deepEqual((await a.gateway.submit(task(), ask())).error.detail, "halted");
  const late = granting({ deny: { redeem: "session_revoked" } }), c = withBroker(late);
  const r = await c.gateway.submit(task(), ask());
  assert.deepEqual([r.error.code, r.error.detail], ["policy_denied", "session_revoked"]);
  assert.equal(late.log.at(-1), "settle g-2 0");
  assert.equal(c.ledger.events().find((e) => e.kind === "settle").tokens_charged, 0);
});

test("work stops when the grant is withdrawn or the broker stops answering", async () => {
  for (const [live, why] of [[() => ({ ok: false, code: "halted" }), "halted"], [() => { throw new Error("gone"); }, "broker_error"]]) {
    const b = granting({ live }), { gateway, meter } = withBroker(b, { latency_ms: 5000 });
    const t0 = performance.now(), r = await gateway.submit(task(), ask());
    assert.deepEqual([r.ok, r.error.code, r.error.detail], [false, "policy_denied", why]);
    assert.ok(performance.now() - t0 < 2000);
    assert.equal(b.log.filter((x) => x === "settle g-2 1").length, 1);
    assert.equal(meter.snapshot().pools.inference.used_bytes, 0);
  }
});

test("cancelled work settles its grant too", async () => {
  const b = granting(), { gateway } = withBroker(b, { latency_ms: 5000 }), c = new AbortController();
  const p = gateway.submit(task(), ask(), { signal: c.signal });
  await sleep(30); c.abort();
  assert.equal((await p).error.code, "cancelled");
  await gateway.idle(); await sleep(5);
  assert.equal(b.log.filter((x) => x.startsWith("settle g-2")).length, 1);
});

test("an allowed answer without a grant is refused", async () => {
  const b = { authorize: (p) => ({ decision: "allow", code: "allowed", record: allowBroker.authorize(p) }) };
  assert.equal((await rig({ gateway: { broker: b } }).gateway.submit(task(), ask())).error.detail, "grant_missing");
});
