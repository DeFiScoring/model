// For an operator. Reads only: nothing here approves, resumes or records.
import { readFileSync } from 'node:fs';
import { parseArgs } from 'node:util';
import { openAuthority } from '../../policy/capabilities/authority.mjs';
import { pretty } from '../lib/canonical.mjs';
import { EXIT, fail } from '../lib/errors.mjs';
import { explain } from './denials.mjs';
import { Ledger } from './ledger.mjs';
import { loadTrustPolicy, trustPolicyProblems } from './trust-policy.mjs';

export const name = 'authority';
export const summary = 'Approvals: authority check-policy FILE | status --state DIR --anchor DIR --policy FILE | explain CODE';

function readJson(file) {
  let text;
  try { text = readFileSync(file ?? fail('usage', 'file_required'), 'utf8'); } catch (e) { if (e.exit) throw e; fail('unavailable', 'file_unreadable'); }
  if (text.length > 1_048_576) fail('usage', 'file_too_large');
  // The parser's own message would quote the file.
  try { return JSON.parse(text); } catch { return fail('usage', 'file_is_not_json'); }
}

export function run(argv, io) {
  const { values, positionals } = parseArgs({ args: argv, allowPositionals: true, options: { state: { type: 'string' }, anchor: { type: 'string' }, policy: { type: 'string' } } });
  const [action, file] = positionals;
  if (action === 'check-policy') {
    const policy = readJson(file); const problems = trustPolicyProblems(policy);
    io.out(pretty(problems.length ? { ok: false, problems } : { ok: true, digest: loadTrustPolicy(policy).digest, epoch: policy.epoch, environment: policy.environment, qualified: false }));
    return problems.length ? EXIT.refused : EXIT.ok;
  }
  if (action === 'status') {
    if (!values.state || !values.anchor || !values.policy) fail('usage', 'state_anchor_and_policy_required');
    const authority = openAuthority({ dir: values.state, anchorDir: values.anchor });
    try {
      const r = new Ledger({ authority, policy: readJson(values.policy) }).report();
      io.out(pretty(r));
      return r.audit.ok && !r.open.length && !r.doubtful.length && !r.halted ? EXIT.ok : EXIT.failed;
    } finally { authority.close(); }
  }
  if (action === 'explain') { const e = explain(file); io.out(pretty(e)); return e.code ? EXIT.ok : EXIT.usage; }
  return fail('usage', 'unknown_action', 'check-policy, status or explain');
}
