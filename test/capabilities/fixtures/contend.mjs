// Several processes write without a pause, the worst case for whoever waits.
// Shows how evenly they get their turn, what a reader sees, and how long a
// halt takes. Synthetic entries only. Run it by hand:
//   node test/capabilities/fixtures/contend.mjs [writers ...] [--entries N]
import { spawn } from 'node:child_process';
import { performance } from 'node:perf_hooks';
import { openAuthority } from '../../../policy/capabilities/authority.mjs';
import { harness } from './broker-harness.mjs';
import { spread } from './scale.mjs';

const SELF = import.meta.filename; const RUN_MS = 3000;
const sleep = (ms) => new Promise((r) => { setTimeout(r, ms); });

if (process.argv[2] === '--tight') {
  const [dir, anchorDir] = process.argv.slice(3); const a = openAuthority({ dir, anchorDir }); const took = []; let failed = 0;
  process.once('message', () => {
    for (const end = performance.now() + RUN_MS; performance.now() < end;) {
      const t = performance.now();
      try { a.tx((now) => a.audit({ at: now, event: 'synthetic', code: 'allowed' })); } catch { failed += 1; }
      took.push(performance.now() - t);
    }
    process.send({ took, failed }); process.disconnect(); a.close();
  });
  process.send('ready');
} else if (process.argv[1] === SELF) {
  const args = process.argv.slice(2); const at = args.indexOf('--entries'); const entries = at < 0 ? 100 : Number(args.splice(at, 2)[1]); const cleanups = [];
  for (const n of args.length ? args.map(Number) : [1, 2, 4, 8, 16]) {
    const h = harness({ after: (fn) => cleanups.push(fn) }, { start: Date.now() });
    h.authority.tx((now) => { for (let i = 0; i < entries; i++) h.authority.audit({ at: now, event: 'synthetic', code: 'allowed' }); });
    const s = h.open('repository-analyst'); const r = h.request('repository-analyst', s); const { grant } = h.broker.authorize(r); h.broker.redeem(grant.grant_id, r);
    const start = async () => {
      const ws = Array.from({ length: n }, () => spawn(process.execPath, ['--no-warnings', SELF, '--tight', h.dirs.dir, h.dirs.anchorDir], { stdio: ['ignore', 'inherit', 'inherit', 'ipc'] }));
      await Promise.all(ws.map((w) => new Promise((ok) => { w.once('message', ok); })));
      const done = ws.map((w) => new Promise((ok) => { w.once('message', ok); })); for (const w of ws) w.send('go'); return Promise.all(done);
    };
    const all = start(); const checks = []; const seen = {}; let going = true; all.then(() => { going = false; });
    while (going) { const t = performance.now(); const { code } = h.broker.check(grant.grant_id, Date.now()); checks.push(performance.now() - t); seen[code] = (seen[code] ?? 0) + 1; await sleep(5); }
    const each = await all; const counts = each.map((e) => e.took.length);
    const second = start(); await sleep(1000); const t = performance.now(); h.broker.announceHalt(); const refused = performance.now() - t; let halt = 'done'; try { h.broker.halt({ by: 'owner-1', reason: 'drill' }); } catch (e) { halt = e.code; } const halted = performance.now() - t; await second;
    console.log(JSON.stringify({ writers: n, entries, per_s: Math.round(counts.reduce((a, b) => a + b, 0) / (RUN_MS / 1000)), least_and_most: [Math.min(...counts), Math.max(...counts)], failed: each.reduce((a, e) => a + e.failed, 0), write_ms: spread(each.flatMap((e) => e.took)), check_ms: spread(checks), check_codes: seen, halt: { result: halt, refused_ms: Math.round(refused), durable_ms: Math.round(halted) } }));
    for (const fn of cleanups.splice(0)) fn();
  }
}
