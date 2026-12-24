// Stop everything, and show what is left. Stopping never needs an approval,
// and it still kills running jobs when the authority itself is broken.
import { existsSync } from 'node:fs';
import { join } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';
import { killCgroup, listCgroups } from '../../src/isolation/host.mjs';

/** stateDir limits the kill to one runner. Leave it out in a real emergency: then every DSI job on this host ends. */
export async function emergencyStop({ broker = null, by, reason, stateDir = null, clock = () => performance.now() }) {
  const t = clock(); let halted = false; let audit_id = null;
  try { audit_id = broker.halt({ by, reason }).audit_id; halted = true; } catch { /* reported below; the jobs still have to die */ }
  const jobs = () => listCgroups().filter((id) => !stateDir || existsSync(join(stateDir, 'jobs', id)));
  const killed = new Set(); let survived = [];
  // Several passes: a job can start between the listing and the halt.
  for (let i = 0; i < 40; i += 1) {
    const now = jobs(); survived = [];
    if (!now.length) break;
    for (const id of now) { try { killCgroup(id); killed.add(id); } catch { survived.push(id); } }
    await sleep(25); // supervisors remove their own cgroups
  }
  return { halted, audit_id, jobs_killed: killed.size, survived, ms: Math.round(clock() - t), ok: halted && !survived.length };
}

/** What an operator needs to see. No payload, path or token is included. */
export function status(authority) {
  const m = authority.meta(); const n = (sql, ...a) => authority.get(sql, ...a).n;
  const open = authority.all("SELECT cost FROM grants WHERE state != 'settled'").map((g) => JSON.parse(g.cost));
  const audit = authority.verifyAudit();
  return {
    halted: m.halted === 1, epoch: m.epoch, generation: m.generation, audit,
    sessions: n('SELECT COUNT(*) n FROM sessions WHERE revoked = 0 AND epoch = ? AND expires_at > ?', m.epoch, m.last_seen_ms),
    leases: n("SELECT COUNT(*) n FROM leases WHERE state = 'active' AND epoch = ? AND expires_at > ?", m.epoch, m.last_seen_ms),
    // Work that never reported its use stays charged in full until a person looks at it.
    unsettled: { grants: open.length, ...open.reduce((a, c) => Object.fromEntries(Object.entries(a).map(([k, v]) => [k, v + c[k]])), { calls: 0, bytes: 0, tokens: 0, wall_ms: 0 }) },
  };
}
