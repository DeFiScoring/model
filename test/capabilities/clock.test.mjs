// A clock that ran ahead: everything is refused until a person has confirmed
// the right time, and nothing old counts again afterwards.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import { signDecision } from '../../policy/capabilities/approval.mjs';
import { Broker } from '../../policy/capabilities/broker.mjs';
import { harness, TOOLS } from './fixtures/broker-harness.mjs';

/** The owner of this one may also confirm the time. */
const clockBroker = (h) => new Broker({ authority: h.authority, tools: TOOLS, principals: { ...h.principals, 'owner-1': { ...h.principals['owner-1'], approves: [...h.principals['owner-1'].approves, 'clock_reset'] } } });
const YEAR = 365 * 86_400_000;
/** Runs ahead by a year, is used meanwhile, and is then corrected. */
function jumped(t) {
  const h = harness(t); const right = h.clock.t;
  h.clock.t = right + YEAR; const s = h.open('repository-analyst'); const r = h.request('repository-analyst', s); const { grant } = h.broker.authorize(r); assert.equal(h.broker.redeem(grant.grant_id, r).code, 'allowed');
  h.clock.t = right + 60_000;
  return { h, right, s, r, grant };
}
const sign = (h, to, over = {}, epoch) => { const e = h.broker.clockBinding(to); return signDecision(h.decision(e.subject, { id: 'clock.one', ...over }), epoch ?? e.epoch, h.owner.privateKey); };

test('clock: after it ran ahead, only a stop, a signed time and a signed restart bring work back', (t) => {
  const { h, right, s, r, grant } = jumped(t); const b = clockBroker(h); const to = h.utc(right + 60_000);
  assert.deepEqual([b.authorize(r).code, b.check(grant.grant_id, h.clock.t).code], ['clock_invalid', 'clock_invalid']);
  assert.equal(b.resetClock(sign(h, to), { to }).code, 'not_halted');
  b.halt({ by: 'owner-1', reason: 'clock' });
  assert.equal(h.resume('resume.early', b).code, 'clock_invalid', 'a restart alone does not help');
  assert.equal(b.resetClock(null, { to }).code, 'approval_required');
  assert.equal(b.resetClock(sign(h, h.utc(right + 120_000)), { to }).code, 'approval_mismatch', 'signed for another time');
  const e = b.resumeBinding(); assert.equal(b.resetClock(signDecision(h.decision(e.subject), e.epoch, h.owner.privateKey), { to }).code, 'approval_mismatch', 'a restart is not a clock reset');
  for (const wrong of [h.utc(right + YEAR), h.utc(right - 3_600_000), 'yesterday', null]) assert.equal(b.resetClock(sign(h, wrong), { to: wrong }).code, 'clock_not_confirmed', String(wrong));
  assert.equal(h.authority.meta().last_seen_ms, right + YEAR, 'no refusal moved the time');
  const good = sign(h, to); assert.equal(b.resetClock(good, { to }).code, 'allowed');
  assert.deepEqual([h.authority.meta().halted, h.authority.meta().last_seen_ms], [1, h.clock.t]);
  assert.notEqual(b.resetClock(good, { to }).decision, 'allow');
  assert.equal(b.authorize(r).code, 'halted'); assert.equal(h.resume('resume.later', b).code, 'allowed');
  // The old session and grant would still be inside their time.
  assert.deepEqual([b.authorize(r).code, b.check(grant.grant_id, h.clock.t).ok], ['session_revoked', false]); assert.ok(s.session);
  assert.equal(h.authority.verifyAudit().ok, true);
});

test('clock: a reset revives no used, expired or withdrawn permission', (t) => {
  const h = harness(t); const b = clockBroker(h); const right = h.clock.t;
  const pr = h.open('pr-submitter'); const r = h.submitRequest(pr); const used = h.withApproval(r, h.approve(r)); assert.equal(b.authorize(used).code, 'allowed');
  const unused = h.approve(r, { id: 'approval.unused' }); b.revoke({ kind: 'actor', id: 'agent-b', by: 'owner-1', reason: 'left' });
  h.clock.t = right + YEAR; assert.equal(b.authorize(r).decision, 'deny'); h.clock.t = right + 1000; b.halt({ by: 'owner-1', reason: 'clock' });
  const to = h.utc(h.clock.t); assert.equal(b.resetClock(sign(h, to), { to }).code, 'allowed'); assert.equal(h.resume('resume.later', b).code, 'allowed');
  const again = b.openSession({ actor: 'agent-a', role: 'pr-submitter', purpose: 'submit', task_id: 'task-1', ttl_ms: 60_000 });
  for (const a of [used.approval, unused]) assert.equal(b.authorize({ ...h.withApproval(r, a), session: again.session }).code, 'approval_stale_epoch');
  assert.equal(b.openSession({ actor: 'agent-b', role: 'repository-analyst', purpose: 'answer', task_id: 'task-2', ttl_ms: 1000 }).code, 'actor_revoked');
});

test('clock: a sound clock cannot be turned back, and nobody has the right by default', (t) => {
  const h = harness(t); h.broker.halt({ by: 'owner-1', reason: 'drill' }); const to = h.utc(h.clock.t);
  assert.equal(h.broker.resetClock(sign(h, to), { to }).code, 'clock_not_ahead');
  const j = jumped(t); j.h.broker.halt({ by: 'owner-1', reason: 'clock' }); const at = j.h.utc(j.h.clock.t);
  assert.equal(j.h.broker.resetClock(sign(j.h, at), { to: at }).code, 'approver_not_authorized', 'the right to restart is not enough');
});
