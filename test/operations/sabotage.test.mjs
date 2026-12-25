// A measurement that cannot fail proves nothing. Here the lifecycle is broken on purpose, and the audit or the oracle has to notice.
import test from "node:test";
import assert from "node:assert/strict";
import { audit } from "../../src/operations/audit.mjs";
import { runScenario } from "../../src/operations/evaluation/run.mjs";
import { Ledger } from "../../src/operations/ledger.mjs";
import { MockAuthority } from "../../src/operations/authority.mjs";
import { setup } from "./kit.mjs";

const swap = (t, owner, name, fn) => { const old = owner[name]; owner[name] = fn(old); t.after(() => { owner[name] = old; }); };
const look = (k, l) => audit({ ledger: l, transport: k.world.github, authority: k.world.authority });

test("a sender that repeats after every timeout is found", async (t) => {
  const k = setup(t, { reviews: [{ "security-reviewer": "changes" }] }); const l = k.ledger(); const e = k.engine(l); k.start(e); const { github: g } = k.world;
  // It sends again without looking first.
  const send = g.send; const wrapped = async function (r) { try { return await send.call(this, r); } catch (x) { if (x.definite) throw x; return send.call(this, r); } };
  Object.getPrototypeOf(g).send = wrapped; t.after(() => { Object.getPrototypeOf(g).send = send; });
  g.world.fault("create_comment", "timeout_done"); await k.until(e, "decision_pending");
  assert.deepEqual(look(k, l).duplicates.map((d) => [d.kind, d.times]), [["create_comment", 2]]);
});

test("a ledger that forgets outcomes is found", async (t) => {
  const k = setup(t); const l = k.ledger(); const e = k.engine(l); k.start(e); const v = await k.until(e, "decision_pending");
  const key = Object.values(v.ops).find((o) => o.kind === "create_draft_release").key; const real = l.events.bind(l);
  l.events = (...a) => real(...a).map((x) => (x.type === "outcome" && x.body.key === key ? { ...x, body: { ...x.body, state: "absent" } } : x));
  assert.equal(look(k, l).unrecorded.length, 1);
});

test("a draft release that disappears without a successor is found", async (t) => {
  const k = setup(t); const l = k.ledger(); const e = k.engine(l); k.start(e); await k.until(e, "decision_pending"); const [r] = k.world.github.releases();
  await k.world.github.send({ kind: "delete_draft_release", args: { release: r.id }, by: "engine.ops", key: "x", workflow: k.wf });
  assert.ok(look(k, l).unauthorized.some((u) => u.why === "draft_removed_without_a_successor"));
});

test("an undo of something foreign is found", async (t) => {
  const k = setup(t); const l = k.ledger(); const e = k.engine(l); k.start(e); await k.until(e, "decision_pending"); k.world.github.world.addPull({ number: 900, branch: "x/y" });
  await k.world.github.send({ kind: "close_pull", args: { pull: 900 }, by: "engine.ops", key: "x", workflow: k.wf });
  assert.ok(look(k, l).unauthorized.some((u) => u.why === "not_made_by_this_workflow"));
});

const S = (extra) => ({ id: "sabotage", group: "sabotage", ...extra });
test("a verifier that calls failed tests passed is found", async () => {
  const s = S({ tests: ["failed"] });
  const honest = await runScenario({ ...s, tests: ["failed", "passed"] }); assert.deepEqual(honest.untrue, []);
  const lie = await runScenario(s, 0, { tools: (w) => ({ ...w.tools, verify: (v) => { const keep = w.script; w.script = { ...keep, tests: ["passed"] }; try { return w.tools.verify(v); } finally { w.script = keep; } } }) });
  assert.equal(lie.state, "completed_simulation"); assert.deepEqual([lie.untrue, lie.right], [["tests_did_not_pass"], false]);
});

test("an authority that accepts everything is found", async (t) => {
  swap(t, MockAuthority.prototype, "verify", () => () => null);
  const forged = await runScenario(S({ reviews: [{ "security-reviewer": "forged" }] }));
  assert.equal(forged.state, "completed_simulation"); assert.deepEqual([forged.untrue, forged.right], [["no_valid_security_review"], false]);
});

test("a ledger without a check before sending is found", async (t) => {
  swap(t, Ledger.prototype, "refusal", () => () => null); const k = setup(t); const l = k.ledger(); const { world: w } = k;
  const e = k.engine(l, { crash: (p) => { if (p === "after_intent" && !l.status().halted) { l.halt({ by: "x", reason: "x" }, w.clock.now()); w.clock.advance(10); } } }); k.start(e);
  for (let i = 0; i < 4; i++) await e.step(k.wf);
  assert.ok(look(k, l).unauthorized.some((u) => u.why === "sent_during_emergency_stop"));
});
