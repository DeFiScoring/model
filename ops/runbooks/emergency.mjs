// Stop everything, and show what is left. Stopping never needs an approval,
// and it still kills running jobs when the authority itself is broken.
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { join } from 'node:path';
import { setTimeout as sleep } from 'node:timers/promises';
import { announceStop } from '../../policy/capabilities/authority.mjs';
import { killCgroup, listCgroups } from '../../src/isolation/host.mjs';

/**
 * A switch file stops a service that does not ask the broker while it runs.
 * Anything but "enabled" means stopped. It is written in place: a missing
 * file already means stopped, and a full disk still allows the truncation.
 */
function throwSwitch(file) {
  try { if (existsSync(file)) writeFileSync(file, 'stopped\n'); } catch { /* read back below */ }
  try { return readFileSync(file, 'utf8').trim() !== 'enabled'; } catch (e) { return e.code === 'ENOENT'; }
}

/** anchorDir: also works when the authority cannot be opened. stateDir limits the kill to one runner. Leave it out in a real emergency: then every DSI job on this host ends. */
export async function emergencyStop({ broker = null, anchorDir = null, by, reason, switches = [], stateDir = null, clock = () => performance.now() }) {
  const t = clock(); let halted = false; let audit_id = null; let announced = false;
  // The durable halt can wait up to 10 s for a lock. Whatever needs no lock comes first.
  try { if (anchorDir) announceStop(anchorDir); else broker.announceHalt(); announced = true; } catch { /* halt() below still works */ }
  const still_enabled = switches.filter((f) => !throwSwitch(f)).length;
  const jobs = () => listCgroups().filter((id) => !stateDir || existsSync(join(stateDir, 'jobs', id)));
  const killed = new Set(); let survived = [];
  for (const id of jobs()) { try { killCgroup(id); killed.add(id); } catch { /* the passes below try again */ } }
  const first_kill_ms = Math.round(clock() - t);
  try { audit_id = broker.halt({ by, reason }).audit_id; halted = true; } catch { /* reported below; the jobs still have to die */ }
  // Several passes: a job can start between the listing and the halt.
  for (let i = 0; i < 40; i += 1) {
    const now = jobs(); survived = [];
    if (!now.length) break;
    for (const id of now) { try { killCgroup(id); killed.add(id); } catch { survived.push(id); } }
    await sleep(25); // supervisors remove their own cgroups
  }
  return { halted, announced, audit_id, jobs_killed: killed.size, survived, switches_thrown: switches.length - still_enabled, first_kill_ms, ms: Math.round(clock() - t), ok: halted && !survived.length && !still_enabled };
}

/** What an operator needs to see. No payload, path or token is included. */
export function status(authority, now = Date.now()) { return { ...authority.read(() => readStatus(authority, now)), stopping: authority.stopping(), refusals_not_in_audit: authority.refusalsPending(), audit: authority.verifyAudit() }; }
function readStatus(authority, now) {
  const m = authority.meta(); const n = (sql, ...a) => authority.get(sql, ...a).n;
  const open = authority.all("SELECT cost FROM grants WHERE state != 'settled'").map((g) => JSON.parse(g.cost));
  return {
    halted: m.halted === 1, epoch: m.epoch,
    // More than a few seconds: this host's clock ran ahead before and everything is refused. See INCIDENT.md.
    clock_ahead_ms: Math.max(0, m.last_seen_ms - now), generation: m.generation,
    sessions: n('SELECT COUNT(*) n FROM sessions WHERE revoked = 0 AND epoch = ? AND expires_at > ?', m.epoch, m.last_seen_ms),
    leases: n("SELECT COUNT(*) n FROM leases WHERE state = 'active' AND epoch = ? AND expires_at > ?", m.epoch, m.last_seen_ms),
    // Work that never reported its use stays charged in full until a person looks at it.
    unsettled: { grants: open.length, ...open.reduce((a, c) => Object.fromEntries(Object.entries(a).map(([k, v]) => [k, v + c[k]])), { calls: 0, bytes: 0, tokens: 0, wall_ms: 0 }) },
  };
}
