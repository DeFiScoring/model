#!/usr/bin/env node
// Operator command. It prints JSON and uses the shared exit codes. It takes
// every path as an option, so it never guesses which state it works on.
import { execFileSync } from 'node:child_process';
import { readFileSync, realpathSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { parseArgs } from 'node:util';
import { announceStop, createAuthority, openAuthority } from '../../policy/capabilities/authority.mjs';
import { Broker } from '../../policy/capabilities/broker.mjs';
import { DsiError, EXIT } from '../../src/lib/errors.mjs';
import { hostFacts, IsolationError } from '../../src/isolation/host.mjs';
import { hostRefusals, prepareRunner, Runner } from '../../src/isolation/runner.mjs';
import { createBackup, removePartials, restoreBackup, verifyBackup } from './backup.mjs';
import { DRILLS, runDrill } from './drills.mjs';
import { emergencyStop, status } from './emergency.mjs';
import { firstRun } from './first-run.mjs';

const usage = (m) => { throw new DsiError('usage', 'bad_arguments', m); };
const need = (o, ...keys) => { for (const k of keys) if (!o[k]) usage(`--${k} is required`); };
const attest = (o) => (o['disposable-vm'] ? { vm_is_disposable: true, attested_by: o['disposable-vm'] } : undefined);
const withAuthority = async (o, fn) => {
  need(o, 'authority', 'anchor'); const a = openAuthority({ dir: o.authority, anchorDir: o.anchor });
  try { return await fn(a); } finally { a.close(); }
};
const adminBroker = (authority, principals = {}) => new Broker({ authority, principals, tools: {} });

/** What to keep from a qualification: enough to compare two hosts, and nothing that names this one. */
function isolationEvidence(runner, revision) {
  if (!/^[0-9a-f]{40}$/.test(revision)) usage('--revision is a full commit ID');
  // The evidence is about the code that ran, so the checkout has to be exactly that revision.
  const git = (...a) => { try { return execFileSync('git', ['-C', fileURLToPath(new URL('../..', import.meta.url)), ...a], { encoding: 'utf8', stdio: ['ignore', 'pipe', 'ignore'] }).trim(); } catch { throw new DsiError('unavailable', 'revision_not_checkable'); } };
  if (git('rev-parse', 'HEAD') !== revision || git('status', '--porcelain') !== '') throw new DsiError('drift', 'revision_is_not_the_checkout');
  const { backend, image, seccomp, jail_source, kernel, cgroup } = runner.identity;
  return { schema: 'dsi.isolation-evidence.v1', revision, backend, image, seccomp, jail_source, kernel, cgroup, arch: process.arch, node: process.versions.node, probes: runner.qualification.probes.map((p) => ({ id: p.id, pass: p.pass })), independent: false };
}

// Each returns [exit kind, result].
const COMMANDS = {
  init: (o) => { need(o, 'authority', 'anchor'); createAuthority({ dir: o.authority, anchorDir: o.anchor }).close(); return ['ok', { created: true }]; },
  status: (o) => withAuthority(o, (a) => { const s = status(a); return [s.audit.ok ? 'ok' : 'drift', s]; }),
  async stop(o) {
    need(o, 'by', 'reason', 'authority', 'anchor'); let r; const what = { by: o.by, reason: o.reason, switches: o.switch ?? [], stateDir: o.runner ?? null };
    // Before the authority is opened: that can wait for a lock or fail, and running work has to stop now.
    let announced = false; try { announceStop(o.anchor); announced = true; } catch { /* reported below */ }
    try { r = await withAuthority(o, (a) => emergencyStop({ broker: adminBroker(a), ...what })); } catch (e) {
      // No usable authority: still end the jobs, and say that nothing was recorded.
      if (e.kind === 'usage') throw e;
      r = { ...await emergencyStop(what), announced, authority: e.code ?? 'unusable' };
    }
    return [r.ok ? 'ok' : 'failed', r];
  },
  revoke: (o) => withAuthority(o, (a) => { need(o, 'kind', 'id', 'by', 'reason'); return ['ok', adminBroker(a).revoke(o)]; }),
  'resume-request': (o) => withAuthority(o, (a) => ['ok', adminBroker(a).resumeBinding()]),
  resume: (o) => withAuthority(o, (a) => {
    need(o, 'principals', 'decision'); const read = (f) => JSON.parse(readFileSync(f, 'utf8'));
    const d = adminBroker(a, read(o.principals)).resume(read(o.decision));
    return [d.decision === 'allow' ? 'ok' : 'refused', d];
  }),
  // After the clock ran ahead. Stop first, correct the clock, then a person signs exactly this.
  'clock-request': (o) => withAuthority(o, (a) => { need(o, 'to'); return ['ok', { to: o.to, ...adminBroker(a).clockBinding(o.to) }]; }),
  'clock-reset': (o) => withAuthority(o, (a) => {
    need(o, 'to', 'principals', 'decision'); const read = (f) => JSON.parse(readFileSync(f, 'utf8'));
    const d = adminBroker(a, read(o.principals)).resetClock(read(o.decision), { to: o.to });
    return [d.decision === 'allow' ? 'ok' : 'refused', d];
  }),
  backup(o) {
    need(o, 'out', 'anchor', 'revision');
    const stores = (o.store ?? []).map((s) => { const [, name, kind, dir] = /^([^:=]+):([^=]+)=(.+)$/.exec(s) ?? usage('--store NAME:KIND=DIR'); if (!['authority', 'evidence', 'files'].includes(kind)) usage('store kind'); return { name, kind, dir }; });
    return ['ok', createBackup({ stores, derived: o.rebuild ?? [], floors: o.floor ?? [], out: o.out, anchorDir: o.anchor, revision: o.revision })];
  },
  verify: (o) => { need(o, 'backup'); const r = verifyBackup(o.backup); return ['ok', { digest: r.digest, created_at: r.manifest.created_at, revision: r.manifest.revision, stores: r.manifest.stores.map((s) => s.name), rebuild: r.manifest.rebuild }]; },
  restore: (o) => { need(o, 'backup', 'to', 'anchor'); removePartials(o.to); return ['ok', restoreBackup({ backup: o.backup, target: o.to, anchorDir: o.anchor, unchecked: o.unchecked ?? [] })]; },
  sweep: (o) => { need(o, 'runner'); const r = new Runner(o.runner, hostFacts(), Date.now); return ['ok', { ...r.sweep(), left: r.leftovers() }]; },
  async isolation(o) {
    need(o, 'runner'); const no = hostRefusals(hostFacts(), attest(o)); if (no.length) return ['unavailable', { qualified: false, refused: no }];
    const r = await prepareRunner({ stateDir: o.runner, disposable: attest(o) });
    try { return ['ok', { qualified: true, probes: r.qualification.probes.length, cgroup: r.identity.cgroup, runner: r.toolPin().digest, ...(o.revision ? { evidence: isolationEvidence(r, o.revision) } : {}) }]; } finally { r.close(); }
  },
  async 'first-run'(o) {
    const want = JSON.parse(readFileSync(new URL('./expected.v1.json', import.meta.url), 'utf8')); const got = await firstRun({ disposable: attest(o) });
    const match = Object.fromEntries(['answer', 'denial', 'patch'].map((k) => [k, got[k] === want[k]]));
    return [Object.values(match).every(Boolean) ? 'ok' : got.patch === 'not_run' && match.answer && match.denial ? 'unavailable' : 'failed', { ...got, match }];
  },
  async drill(o) {
    const ids = o.only ? [o.only] : Object.keys(DRILLS); if (!ids.every((id) => Object.hasOwn(DRILLS, id))) usage('unknown drill');
    // One at a time, so the measured times do not disturb each other.
    const results = []; for (const id of ids) results.push(await runDrill(id, { disposable: attest(o) }));
    const n = (x) => results.filter((r) => r.outcome === x).length;
    return [n('failed') ? 'failed' : n('not_run') ? 'unavailable' : 'ok', { results, passed: n('passed'), failed: n('failed'), not_run: n('not_run') }];
  },
};
const S = { type: 'string' }; const M = { type: 'string', multiple: true };
const OPTIONS = { authority: S, anchor: S, by: S, reason: S, kind: S, id: S, principals: S, decision: S, out: S, revision: S, store: M, rebuild: M, floor: M, switch: M, unchecked: M, backup: S, to: S, runner: S, 'disposable-vm': S, only: S };

export async function main(argv, out = (s) => process.stdout.write(s)) {
  const [name, ...rest] = argv; const print = (v) => out(`${JSON.stringify(v, null, 2)}\n`);
  try {
    if (!Object.hasOwn(COMMANDS, name ?? '')) usage(`commands: ${Object.keys(COMMANDS).join(', ')}`);
    const [kind, value] = await COMMANDS[name](parseArgs({ args: rest, options: OPTIONS, strict: true }).values);
    print(value); return EXIT[kind];
  } catch (e) {
    if (e instanceof DsiError || e instanceof IsolationError) { print({ error: e.code, detail: e.message }); return e.exit; }
    if (String(e.code).startsWith('ERR_PARSE_ARGS')) { print({ error: 'bad_arguments' }); return EXIT.usage; }
    print({ error: 'internal', type: e.name, code: e.code ?? null }); return EXIT.internal;
  }
}
if (process.argv[1] && fileURLToPath(import.meta.url) === realpathSync(process.argv[1])) process.exitCode = await main(process.argv.slice(2));
