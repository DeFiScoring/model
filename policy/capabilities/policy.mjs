// Loads and validates the capability policy. The hard limits below are code,
// not configuration: a policy file that contradicts them is refused whole.
import { readFileSync } from 'node:fs';
import { digest } from '../../src/lib/canonical.mjs';
import { hasExactKeys, isCount, isObject } from './shapes.mjs';

// No role, approval or policy edit can enable these.
export const NEVER_OPERATIONS = Object.freeze([
  'credential_read', 'customer_read', 'wallet_sign', 'transaction_send', 'score_publish', 'grade_authorize',
  'model_promote', 'release_publish', 'deploy', 'github_merge', 'github_push_protected', 'payment_create',
  'evidence_admit', 'approval_sign', 'policy_write', 'holdout_read',
]);
export const NEVER_CLASSES = Object.freeze(['customer-data', 'credential', 'signing-key', 'holdout-answer']);
export const LIMIT_KEYS = Object.freeze(['calls', 'bytes', 'tokens', 'wall_ms']);
export const MODES = Object.freeze(['read', 'write', 'execute']);
export const DUTIES = Object.freeze(['coordinate', 'research', 'write', 'verify', 'admit', 'submit']);

const subset = (a, b) => Array.isArray(a) && a.every((x) => b.includes(x)) && new Set(a).size === a.length;

/** Returns a list of problems; empty means valid. */
export function policyProblems(p) {
  const bad = [];
  if (!hasExactKeys(p, ['schema', 'version', 'status', 'issue', '$comment', 'website_baseline', 'data_classes', 'approval', 'grant', 'session', 'clock', 'workspaces', 'destinations', 'operations', 'conflicting_duties', 'roles'])) return ['shape'];
  if (p.schema !== 'dsi.capability-policy.v1' || p.version !== 1) bad.push('version');
  if (!Array.isArray(p.data_classes) || p.data_classes.some((c) => NEVER_CLASSES.includes(c))) return [...bad, 'data_classes'];
  for (const [k, max] of [['approval.max_age_ms', 86400000], ['grant.max_ttl_ms', 7200000], ['session.max_ttl_ms', 86400000], ['clock.max_backward_ms', 60000]]) {
    const [a, b] = k.split('.');
    if (!isCount(p[a]?.[b]) || p[a][b] > max) bad.push(k);
  }
  const ws = Object.keys(p.workspaces); const dest = Object.keys(p.destinations); const ops = Object.keys(p.operations);
  for (const [id, w] of Object.entries(p.workspaces)) {
    if (!hasExactKeys(w, ['zone', 'data_class', 'modes', 'lease']) || !p.data_classes.includes(w.data_class) || !subset(w.modes, MODES) || typeof w.lease !== 'boolean') bad.push(`workspace:${id}`);
  }
  for (const [id, d] of Object.entries(p.destinations)) {
    if (!hasExactKeys(d, ['zone', 'kind', 'enabled', 'clearance', 'approval']) || !['loopback', 'in-process', 'network'].includes(d.kind) || typeof d.enabled !== 'boolean' || typeof d.approval !== 'boolean' || !p.data_classes.includes(d.clearance)) bad.push(`destination:${id}`);
    // Version 1 has no live external destination and none without approval.
    else if (d.kind === 'network' && (d.enabled || !d.approval)) bad.push(`destination-live:${id}`);
  }
  for (const [id, o] of Object.entries(p.operations)) {
    const keys = 'destinations' in o ? ['tools', 'mode', 'workspaces', 'destinations'] : ['tools', 'mode', 'workspaces'];
    if (NEVER_OPERATIONS.includes(id)) bad.push(`operation-forbidden:${id}`);
    if (!hasExactKeys(o, keys) || !Array.isArray(o.tools) || !o.tools.length || !(o.mode === null || MODES.includes(o.mode)) || (o.mode === null) !== (o.workspaces.length === 0) || !subset(o.workspaces, ws) || !subset(o.destinations ?? [], dest)) bad.push(`operation:${id}`);
  }
  for (const pair of p.conflicting_duties) if (!subset(pair, DUTIES) || pair.length !== 2) bad.push('conflicting_duties');
  // Writing and verifying the same task must always conflict.
  if (!p.conflicting_duties.some((x) => x.includes('write') && x.includes('verify'))) bad.push('separation_of_duties_missing');
  for (const [id, r] of Object.entries(p.roles)) {
    if (!hasExactKeys(r, ['duty', 'purposes', 'operations', 'workspaces', 'clearance', 'limits']) || !DUTIES.includes(r.duty) || !r.purposes?.length || !subset(r.operations, ops) || !p.data_classes.includes(r.clearance) || !hasExactKeys(r.limits, LIMIT_KEYS) || !Object.values(r.limits).every(isCount)) { bad.push(`role:${id}`); continue; }
    for (const [w, modes] of Object.entries(r.workspaces)) if (!ws.includes(w) || !subset(modes, p.workspaces[w].modes)) bad.push(`role-workspace:${id}:${w}`);
  }
  return bad;
}

function deepFreeze(o) {
  if (isObject(o) || Array.isArray(o)) { Object.values(o).forEach(deepFreeze); Object.freeze(o); }
  return o;
}

export function loadPolicy(source = new URL('./policy.v1.json', import.meta.url)) {
  const p = structuredClone(isObject(source) && !(source instanceof URL) ? source : JSON.parse(readFileSync(source, 'utf8')));
  let bad;
  try { bad = policyProblems(p); } catch { bad = ['shape']; }
  if (bad.length) throw Object.assign(new Error(`policy-invalid: ${bad.join(', ')}`), { code: 'policy_invalid', problems: bad });
  return { policy: deepFreeze(p), digest: digest(p) };
}
