// Many workers, each with its own database connection, deliver the same
// approved operation at the same moment. Run it directly for a measurement:
//   node test/authority/fixtures/contention.mjs [workers]
import { appendFileSync, existsSync, readFileSync, realpathSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { join } from 'node:path';
import { isMainThread, parentPort, Worker, workerData } from 'node:worker_threads';
import { openAuthority } from '../../../policy/capabilities/authority.mjs';
import { Ledger } from '../../../src/authority/ledger.mjs';
import { request, world } from './kit.mjs';

const SELF = fileURLToPath(import.meta.url);

if (!isMainThread) {
  const { dirs, now, policy, envelope, gate, file, mode } = workerData; const g = new Int32Array(gate);
  const authority = openAuthority({ ...dirs, now: () => now }); const ledger = new Ledger({ authority, policy });
  // The effect is a real append, counted outside the ledger.
  const effect = { scope: 'simulated', perform: async ({ idempotency_key }) => { appendFileSync(file, `${idempotency_key}\n`); return { ok: true }; } };
  Atomics.add(g, 0, 1); Atomics.notify(g, 0); Atomics.wait(g, 1, 0);
  const t = performance.now(); let status; let waits = 0;
  if (mode === 'baseline') { authority.tx((at) => authority.audit({ at, event: 'baseline', code: 'done' })); status = 'baseline'; } else {
    // On a busy machine the wait for the lock can reach its limit of 10 s. That is a refusal without an effect, and the
    // caller delivers again. A refusal that comes sooner, or for another reason, is reported as it is.
    for (;;) { const begin = performance.now(); const out = await ledger.run(envelope, request(), effect); ({ status } = out); if (out.code !== 'authority_unavailable' || performance.now() - begin < 9_000 || waits === 10) break; waits += 1; }
  }
  parentPort.postMessage({ status, waits, ms: performance.now() - t }); authority.close();
}

const rank = (list, q) => list[Math.min(list.length - 1, Math.ceil(q * list.length) - 1)];
export async function contend(w, { workers = 100, mode = 'duplicate' } = {}) {
  const gate = new SharedArrayBuffer(8); const g = new Int32Array(gate); const file = join(w.root, `effects-${mode}.log`); const envelope = w.approve(request());
  const jobs = Array.from({ length: workers }, () => new Promise((resolve, reject) => {
    const k = new Worker(SELF, { workerData: { dirs: w.dirs, now: w.clock.t, policy: w.policy, envelope, gate, file, mode } });
    k.once('message', resolve); k.once('error', reject);
  }));
  const failed = Promise.race(jobs.map((j) => j.then(() => new Promise(() => {}))));
  while (Atomics.load(g, 0) < workers) await Promise.race([new Promise((r) => { setTimeout(r, 5); }), failed]);
  const t = performance.now(); Atomics.store(g, 1, 1); Atomics.notify(g, 1);
  const out = await Promise.all(jobs); const ms = out.map((o) => o.ms).sort((a, b) => a - b); const counts = {};
  for (const o of out) counts[o.status] = (counts[o.status] ?? 0) + 1;
  const round = (n) => Math.round(n * 10) / 10;
  return { mode, workers, counts, lock_waits_at_limit: out.reduce((n, o) => n + (o.waits ?? 0), 0), effects: existsSync(file) ? readFileSync(file, 'utf8').trim().split('\n').length : 0, p50_ms: round(rank(ms, 0.5)), p95_ms: round(rank(ms, 0.95)), max_ms: round(ms.at(-1)), total_ms: round(performance.now() - t) };
}

if (isMainThread && process.argv[1] && SELF === realpathSync(process.argv[1])) {
  const after = []; const workers = Number(process.argv[2] ?? 100);
  for (let i = 0; i < 3; i += 1) for (const mode of ['baseline', 'duplicate']) console.log(JSON.stringify({ run: i + 1, ...await contend(world({ after: (f) => after.push(f) }), { workers, mode }) }));
  for (const f of after) f();
}
