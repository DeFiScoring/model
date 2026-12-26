// Broker latency as the audit log grows, and what a full audit check does to
// everybody else. Synthetic entries only. Run it by hand:
//   node test/capabilities/fixtures/scale.mjs [entries ...]
import { spawn } from 'node:child_process';
import { performance } from 'node:perf_hooks';
import { openAuthority } from '../../../policy/capabilities/authority.mjs';
import { harness } from './broker-harness.mjs';

const SELF = import.meta.filename;
const round = (x) => Math.round(x * 100) / 100;
export const spread = (ms) => { const s = [...ms].sort((a, b) => a - b); const at = (q) => round(s[Math.min(s.length - 1, Math.ceil(q * s.length) - 1)] ?? 0); return { n: s.length, p50: at(0.5), p95: at(0.95), max: at(1) }; };
const timed = (fn) => { const t = performance.now(); const r = fn(); return [performance.now() - t, r]; };

if (process.argv[2] === '--writer') {
  // Another process that writes small entries and reports how long each took.
  const [dir, anchorDir] = process.argv.slice(3); const a = openAuthority({ dir, anchorDir }); const took = []; let failed = 0; let stop = false;
  process.on('message', () => { stop = true; });
  const step = () => {
    if (stop) { process.send({ took, failed }); process.disconnect(); a.close(); return; }
    try { took.push(timed(() => a.tx((now) => a.audit({ at: now, event: 'synthetic', code: 'allowed' })))[0]); } catch { failed += 1; }
    setTimeout(step, 5);
  };
  process.send('ready'); step();
} else if (process.argv[1] === SELF) {
  const sizes = process.argv.slice(2).map(Number); const cleanups = [];
  for (const entries of sizes.length ? sizes : [100, 1000, 10_000, 100_000]) {
    const h = harness({ after: (fn) => cleanups.push(fn) }, { start: Date.now() }); h.clock.t = Date.now();
    h.authority.tx((now) => { for (let i = 0; i < entries; i++) h.authority.audit({ at: now, event: 'synthetic', actor: 'agent-a', operation: 'repo_read', code: 'allowed' }); });
    const authorize = []; const check = []; const begin = performance.now();
    for (let i = 0; i < 200; i++) {
      const s = i % 20 ? h.last : (h.last = h.open('repository-analyst')); const r = h.request('repository-analyst', s);
      const [ms, d] = timed(() => h.broker.authorize(r)); if (d.decision !== 'allow') throw new Error(d.code);
      authorize.push(ms); h.broker.redeem(d.grant.grant_id, r); check.push(timed(() => { const c = h.broker.check(d.grant.grant_id, h.clock.t); if (!c.ok) throw new Error(c.code); })[0]);
    }
    const seconds = (performance.now() - begin) / 1000;
    const quiet = Array.from({ length: 5 }, () => timed(() => { if (!h.authority.verifyAudit().ok) throw new Error('audit'); })[0]);
    const writes = async (busy) => {
      const w = spawn(process.execPath, ['--no-warnings', SELF, '--writer', h.dirs.dir, h.dirs.anchorDir], { stdio: ['ignore', 'inherit', 'inherit', 'ipc'] });
      const next = () => new Promise((ok) => { w.once('message', ok); });
      await next(); const end = performance.now() + 4000; const audits = [];
      while (performance.now() < end) { if (busy) audits.push(timed(() => h.authority.verifyAudit())[0]); await new Promise((r) => { setTimeout(r, 10); }); }
      const done = next(); w.send('stop'); const r = await done; return { ...spread(r.took), failed: r.failed, audits: audits.length };
    };
    const alone = await writes(false); const during = await writes(true);
    console.log(JSON.stringify({ entries, authorize_ms: spread(authorize), authorize_redeem_check_per_s: round(200 / seconds), check_ms: spread(check), audit_check_ms: spread(quiet), other_writer_ms: alone, other_writer_during_audit_ms: during }));
    for (const fn of cleanups.splice(0)) fn();
  }
}
