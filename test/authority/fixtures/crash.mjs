// A separate process that is killed at a chosen moment.
// argv: file with { dirs, now, policy, envelope, request, log }, moment
import { appendFileSync, readFileSync } from 'node:fs';
import { openAuthority } from '../../../policy/capabilities/authority.mjs';
import { Ledger } from '../../../src/authority/ledger.mjs';

const [file, moment] = process.argv.slice(2);
const { dirs, now, policy, envelope, request, log } = JSON.parse(readFileSync(file, 'utf8'));
const die = () => process.kill(process.pid, 'SIGKILL');
const authority = openAuthority({ ...dirs, now: () => now });
if (moment === 'in-transaction') {
  // The row and its audit entry are written, but not committed.
  authority.tx((at) => { new Ledger({ authority, policy }); authority.audit({ at, event: 'half', code: 'half' }); authority.run('UPDATE anchor.floor SET epoch = 99'); die(); });
}
await new Ledger({ authority, policy }).run(envelope, request, {
  scope: 'simulated', perform: () => { if (moment === 'before-effect') die(); appendFileSync(log, 'effect\n'); if (moment === 'after-effect') die(); return {}; },
}, { faults: (at) => { if (at === moment) die(); } });
